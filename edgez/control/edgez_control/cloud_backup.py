"""Opt-in encrypted full-site backups directly to Cloudflare R2."""

import hashlib
import json
import os
import re
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import boto3
import frappe
from boto3.exceptions import S3UploadFailedError
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from edgez_control.backup_archive import encrypt_archive


class BackupStorageError(RuntimeError):
	pass


class PrivateStorage:
	"""Direct R2 storage using the organization's existing cloud S3 key pair."""

	def __init__(self, config):
		endpoint = config.get("endpoint", "").rstrip("/")
		url = urlsplit(endpoint)
		if (
			config.get("backend") != "r2"
			or url.scheme != "https"
			or not re.fullmatch(r"[a-f0-9]{32}\.r2\.cloudflarestorage\.com", url.hostname or "")
			or url.port not in (None, 443)
			or url.username
			or url.password
			or url.path
			or url.query
			or url.fragment
		):
			raise ValueError("Use the configured Cloudflare R2 HTTPS endpoint")
		for field in ("bucket", "prefix", "access_key_id", "secret_access_key"):
			if not isinstance(config.get(field), str) or not config[field].strip():
				raise ValueError("R2 backup configuration is incomplete")
		if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", config["bucket"]):
			raise ValueError("Invalid R2 bucket name")
		self.prefix = config["prefix"].strip("/")
		if not re.fullmatch(r"[A-Za-z0-9_/-]+", self.prefix) or "//" in self.prefix:
			raise ValueError("Use a dedicated backup object prefix")
		self.bucket = config["bucket"]
		self.client = boto3.client(
			"s3",
			endpoint_url=endpoint,
			region_name=config.get("region", "auto"),
			aws_access_key_id=config["access_key_id"],
			aws_secret_access_key=config["secret_access_key"],
			config=Config(
				signature_version="s3v4",
				connect_timeout=10,
				read_timeout=180,
				retries={"max_attempts": 3, "mode": "standard"},
				proxies={},
				s3={"addressing_style": "path"},
				request_checksum_calculation="when_required",
				response_checksum_validation="when_required",
			),
		)

	def check_bucket(self):
		try:
			self.client.head_bucket(Bucket=self.bucket)
		except (BotoCoreError, ClientError):
			raise BackupStorageError("R2 bucket access failed") from None

	def close(self):
		self.client.close()

	def upload_and_verify(self, path, expected):
		key = f"{self.prefix}/{Path(path).name.removesuffix('.ezbk')}-{uuid.uuid4().hex}.ezbk"
		body = None
		try:
			self.client.upload_file(
				str(path),
				self.bucket,
				key,
				ExtraArgs={
					"ContentType": "application/octet-stream",
					"Metadata": {"sha256": expected["sha256"]},
				},
				Config=TransferConfig(
					multipart_threshold=16 * 1024 * 1024,
					multipart_chunksize=16 * 1024 * 1024,
					max_concurrency=2,
					use_threads=False,
				),
			)
			response = self.client.get_object(Bucket=self.bucket, Key=key)
			body = response["Body"]
			digest, downloaded = hashlib.sha256(), 0
			for block in body.iter_chunks(chunk_size=1024 * 1024):
				digest.update(block)
				downloaded += len(block)
			if downloaded != expected["bytes"] or digest.hexdigest() != expected["sha256"]:
				raise BackupStorageError("R2 backup verification failed")
			return key
		except (BotoCoreError, ClientError, S3UploadFailedError):
			raise BackupStorageError("R2 backup transfer failed") from None
		finally:
			if body is not None:
				body.close()


def _config():
	config = frappe.conf.get("edgez_cloud_backup") or {}
	if config.get("enabled") is not True:
		raise ValueError("EdgeZ cloud backup is disabled")
	return config


@frappe.whitelist(methods=["POST"])
def enqueue_backup():
	frappe.only_for("System Manager")
	_config()
	_enqueue()
	return {"queued": True}


def _enqueue():
	frappe.enqueue(
		"edgez_control.cloud_backup.run_backup",
		queue="long",
		timeout=7200,
		job_id=f"edgez-cloud-backup:{frappe.local.site}",
		deduplicate=True,
		enqueue_after_commit=True,
	)


def schedule_backup():
	config = frappe.conf.get("edgez_cloud_backup") or {}
	if config.get("enabled") is True and config.get("daily") is True:
		_enqueue()


def run_backup():
	try:
		return _run_backup()
	except Exception:
		# Do not let the job framework serialize tracebacks with config/key locals.
		frappe.log_error(
			title="EdgeZ cloud backup failed",
			message="No new verified backup receipt was recorded. Check private storage connectivity and server configuration.",
		)
		return {"verified": False, "error": "Cloud backup failed; no new verified receipt was recorded"}


def _run_backup():
	config = _config()
	storage = PrivateStorage(config)
	lock = frappe.cache().lock(f"edgez-cloud-backup:{frappe.local.site}", timeout=7200, blocking_timeout=0)
	if not lock.acquire(blocking=False):
		storage.close()
		return {"locked": True}
	try:
		storage.check_bucket()  # Fail before dumping data if the existing R2 credentials cannot reach the bucket.
		from frappe.utils.backups import get_or_generate_backup_encryption_key, new_backup

		passphrase = get_or_generate_backup_encryption_key()
		root = Path(frappe.get_site_path("private", "edgez-cloud-backups"))
		root.mkdir(parents=True, exist_ok=True)
		with tempfile.TemporaryDirectory(prefix="edgez-cloud-", dir=root) as temporary:
			directory = Path(temporary)
			result = new_backup(
				force=True,
				ignore_files=False,
				ignore_conf=False,
				backup_path_db=str(directory / "database.sql.gz"),
				backup_path_files=str(directory / "public-files.tar"),
				backup_path_private_files=str(directory / "private-files.tar"),
				backup_path_conf=str(directory / "site_config_backup.json"),
			)
			paths = [
				Path(getattr(result, name))
				for name in (
					"backup_path_db",
					"backup_path_files",
					"backup_path_private_files",
					"backup_path_conf",
				)
			]
			if any(path.resolve().parent != directory.resolve() for path in paths):
				raise ValueError("Framework backup returned a path outside the private staging directory")
			timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
			archive = directory / f"erpnext-{timestamp}.ezbk"
			metadata = {
				"created_at": timestamp,
				"site": frappe.local.site,
				"apps": frappe.get_installed_apps(),
				"frappe_encrypted": bool(frappe.get_system_settings("encrypt_backup")),
			}
			expected = encrypt_archive(paths, archive, passphrase, metadata)
			object_key = storage.upload_and_verify(archive, expected)
		receipt = {
			"storage": "cloudflare-r2",
			"bucket": config["bucket"],
			"object_key": object_key,
			"created_at": timestamp,
			"verified": True,
			**expected,
		}
		fd, name = tempfile.mkstemp(prefix=".edgez-cloud-", dir=root)
		with os.fdopen(fd, "w") as output:
			json.dump(receipt, output)
			output.flush()
			os.fsync(output.fileno())
		os.replace(name, root / "edgez-cloud-last-success.json")
		return receipt
	finally:
		storage.close()
		lock.release()
