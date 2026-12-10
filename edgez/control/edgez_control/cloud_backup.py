"""Opt-in full-site backups to existing private EdgeZ Appwrite Storage."""

import hashlib
import json
import os
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

import frappe
import requests

from edgez_control.backup_archive import encrypt_archive

UPLOAD_CHUNK = 5 * 1024 * 1024


class BackupStorageError(RuntimeError):
	pass


class PrivateStorage:
	def __init__(self, config):
		endpoint = config.get("endpoint", "https://appwrite.edgez.ai/v1").rstrip("/")
		url = urlsplit(endpoint)
		if (
			url.scheme != "https"
			or url.hostname not in {"appwrite.edgez.ai", "platform.edgez.ai"}
			or url.port not in (None, 443)
			or url.username
			or url.password
			or url.path != "/v1"
			or url.query
			or url.fragment
		):
			raise ValueError("Use the existing EdgeZ HTTPS Storage endpoint")
		for field in ("project_id", "bucket_id", "api_key"):
			if not isinstance(config.get(field), str) or not config[field].strip():
				raise ValueError("Cloud backup storage configuration is incomplete")
		self.base = endpoint + "/storage/buckets/" + quote(config["bucket_id"], safe="")
		self.http = requests.Session()
		self.http.trust_env = False
		self.http.headers.update(
			{"X-Appwrite-Project": config["project_id"], "X-Appwrite-Key": config["api_key"]}
		)

	def request(self, method, suffix="", **kwargs):
		try:
			response = self.http.request(
				method, self.base + suffix, timeout=(10, 180), allow_redirects=False, **kwargs
			)
		except requests.RequestException:
			raise BackupStorageError("Private cloud storage request failed") from None
		if not 200 <= response.status_code < 300:
			response.close()
			raise BackupStorageError(f"Private cloud storage returned HTTP {response.status_code}")
		return response

	def check_bucket(self):
		with self.request("GET") as response:
			bucket = response.json()
		if bucket.get("$permissions") != [] or bucket.get("enabled") is not True:
			raise BackupStorageError("Backups require an enabled bucket with no public or user grants")

	def upload_and_verify(self, path, expected):
		file_id = uuid.uuid4().hex
		size = Path(path).stat().st_size
		with open(path, "rb") as source:
			for start in range(0, size, UPLOAD_CHUNK):
				block = source.read(UPLOAD_CHUNK)
				headers = {"Content-Range": f"bytes {start}-{start + len(block) - 1}/{size}"}
				if start:
					headers["X-Appwrite-ID"] = file_id
				with self.request(
					"POST",
					"/files",
					headers=headers,
					data={"fileId": file_id},
					files={"file": (Path(path).name, block, "application/octet-stream")},
				) as response:
					receipt = response.json()
				if receipt.get("$id") != file_id or receipt.get("$permissions") != []:
					raise BackupStorageError("Cloud upload did not retain the expected private file identity")
		digest, downloaded = hashlib.sha256(), 0
		with self.request("GET", f"/files/{file_id}/download", stream=True) as response:
			for block in response.iter_content(chunk_size=1024 * 1024):
				digest.update(block)
				downloaded += len(block)
		if downloaded != expected["bytes"] or digest.hexdigest() != expected["sha256"]:
			raise BackupStorageError("Cloud backup verification failed")
		return file_id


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
		storage.http.close()
		return {"locked": True}
	try:
		storage.check_bucket()  # Fail before dumping data if the destination is not private.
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
			file_id = storage.upload_and_verify(archive, expected)
		receipt = {"file_id": file_id, "created_at": timestamp, "verified": True, **expected}
		fd, name = tempfile.mkstemp(prefix=".edgez-cloud-", dir=root)
		with os.fdopen(fd, "w") as output:
			json.dump(receipt, output)
			output.flush()
			os.fsync(output.fileno())
		os.replace(name, root / "edgez-cloud-last-success.json")
		return receipt
	finally:
		storage.http.close()
		lock.release()
