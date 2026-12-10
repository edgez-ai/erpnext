import hashlib
import importlib
import json
import tarfile
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from botocore.exceptions import EndpointConnectionError
from cryptography.exceptions import InvalidTag
from edgez_control import backup_archive


class ArchiveTests(unittest.TestCase):
	def setUp(self):
		self.temporary = tempfile.TemporaryDirectory()
		self.addCleanup(self.temporary.cleanup)
		self.root = Path(self.temporary.name)
		self.key = "test-only-encryption-key-" * 3
		self.source = self.root / "site_config_backup.json"
		self.source.write_text('{"encryption_key":"private-test-fixture"}')
		self.encrypted = self.root / "backup.ezbk"

	def test_roundtrip_encrypts_site_configuration_and_checksums(self):
		expected = backup_archive.encrypt_archive([self.source], self.encrypted, self.key)
		self.assertNotIn(b"private-test-fixture", self.encrypted.read_bytes())
		self.assertEqual(self.encrypted.stat().st_mode & 0o777, 0o600)
		self.assertEqual(expected["sha256"], hashlib.sha256(self.encrypted.read_bytes()).hexdigest())
		output = self.root / "decrypted.tar.gz"
		backup_archive.decrypt_archive(self.encrypted, output, self.key)
		self.assertEqual(output.stat().st_mode & 0o777, 0o600)
		with tarfile.open(output) as archive:
			self.assertEqual(archive.extractfile(self.source.name).read(), self.source.read_bytes())
			manifest = json.load(archive.extractfile("manifest.json"))
		self.assertEqual(manifest["files"][0]["sha256"], backup_archive.file_hash(self.source))

	def test_wrong_key_never_publishes_plaintext_or_leaves_temporary_file(self):
		backup_archive.encrypt_archive([self.source], self.encrypted, self.key)
		before = set(self.root.iterdir())
		with self.assertRaises(InvalidTag):
			backup_archive.decrypt_archive(self.encrypted, self.root / "output", "wrong-key-" * 8)
		self.assertEqual(set(self.root.iterdir()), before)

	def test_modified_ciphertext_cannot_be_restored(self):
		backup_archive.encrypt_archive([self.source], self.encrypted, self.key)
		contents = bytearray(self.encrypted.read_bytes())
		contents[backup_archive.HEADER_SIZE + 10] ^= 1
		self.encrypted.write_bytes(contents)
		with self.assertRaises(InvalidTag):
			backup_archive.decrypt_archive(self.encrypted, self.root / "output", self.key)
		self.assertFalse((self.root / "output").exists())

	def test_existing_restore_target_is_not_overwritten(self):
		backup_archive.encrypt_archive([self.source], self.encrypted, self.key)
		output = self.root / "existing"
		output.write_bytes(b"keep")
		with self.assertRaises(FileExistsError):
			backup_archive.decrypt_archive(self.encrypted, output, self.key)
		self.assertEqual(output.read_bytes(), b"keep")

	def test_refuses_missing_files_and_short_keys(self):
		with self.assertRaises(ValueError):
			backup_archive.encrypt_archive([self.root / "missing"], self.encrypted, self.key)
		with self.assertRaises(ValueError):
			backup_archive.encrypt_archive([self.source], self.encrypted, "short")
		self.assertFalse(self.encrypted.exists())


class CloudBackupTests(unittest.TestCase):
	def setUp(self):
		self.fake = types.ModuleType("frappe")
		self.fake.whitelist = lambda *args, **kwargs: lambda function: function
		self.fake.conf = {}
		self.fake.local = types.SimpleNamespace(site="frontend")
		self.fake.only_for = Mock()
		self.fake.enqueue = Mock()
		self.fake.log_error = Mock()
		with patch.dict("sys.modules", {"frappe": self.fake}):
			self.module = importlib.import_module("edgez_control.cloud_backup")
		self.patch = patch.object(self.module, "frappe", self.fake)
		self.patch.start()
		self.addCleanup(self.patch.stop)
		self.config = {
			"enabled": True,
			"daily": True,
			"backend": "r2",
			"endpoint": "https://" + "a" * 32 + ".r2.cloudflarestorage.com",
			"bucket": "private-backups",
			"prefix": "erpnext-backups/site",
			"access_key_id": "test-access",
			"secret_access_key": "test-only-secret",
		}

	def storage(self):
		client = Mock()
		with patch.object(self.module.boto3, "client", return_value=client) as factory:
			storage = self.module.PrivateStorage(self.config)
		self.assertEqual(factory.call_args.kwargs["config"].proxies, {})
		return storage, client

	def test_rejects_non_r2_endpoints_and_prefix_traversal(self):
		for endpoint in (
			"http://" + "a" * 32 + ".r2.cloudflarestorage.com",
			"https://elsewhere.test",
			self.config["endpoint"] + "?secret=yes",
		):
			with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
				self.module.PrivateStorage({**self.config, "endpoint": endpoint})
		for prefix in ("../other", "backup/../other", "backup//other", ""):
			with self.subTest(prefix=prefix), self.assertRaises(ValueError):
				self.module.PrivateStorage({**self.config, "prefix": prefix})

	def test_bucket_access_failure_prevents_dump_and_hides_credentials(self):
		storage, client = self.storage()
		client.head_bucket.side_effect = EndpointConnectionError(endpoint_url="contains-test-only-secret")
		with self.assertRaises(self.module.BackupStorageError) as error:
			storage.check_bucket()
		self.assertNotIn(self.config["secret_access_key"], str(error.exception))

	def test_network_errors_do_not_reveal_credentials(self):
		storage, client = self.storage()
		client.upload_file.side_effect = EndpointConnectionError(endpoint_url="contains-test-only-secret")
		with self.assertRaises(self.module.BackupStorageError) as error:
			storage.upload_and_verify("backup.ezbk", {"bytes": 1, "sha256": "test"})
		self.assertNotIn(self.config["secret_access_key"], str(error.exception))

	def test_r2_upload_has_scoped_prefix_and_full_readback_verification(self):
		storage, client = self.storage()
		payload = b"encrypted-test-data"
		body = Mock()
		body.iter_chunks.return_value = [payload[:5], payload[5:]]
		client.get_object.return_value = {"Body": body}
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "backup.ezbk"
			path.write_bytes(payload)
			expected = {"bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
			key = storage.upload_and_verify(path, expected)
		self.assertTrue(key.startswith("erpnext-backups/site/backup-"))
		self.assertTrue(key.endswith(".ezbk"))
		self.assertEqual(client.upload_file.call_args.args[1:], (self.config["bucket"], key))
		self.assertEqual(
			client.upload_file.call_args.kwargs["ExtraArgs"]["Metadata"]["sha256"], expected["sha256"]
		)
		self.assertNotIn("ACL", client.upload_file.call_args.kwargs["ExtraArgs"])
		client.get_object.assert_called_once_with(Bucket=self.config["bucket"], Key=key)
		body.close.assert_called_once()
		client.delete_object.assert_not_called()

	def test_bad_readback_cannot_be_recorded_as_success(self):
		storage, client = self.storage()
		body = Mock()
		body.iter_chunks.return_value = [b"wrong"]
		client.get_object.return_value = {"Body": body}
		with self.assertRaises(self.module.BackupStorageError):
			storage.upload_and_verify("backup.ezbk", {"bytes": 10, "sha256": "not-the-hash"})
		body.close.assert_called_once()

	def test_disabled_scheduler_and_non_admin_manual_request_do_not_queue(self):
		self.module.schedule_backup()
		self.fake.enqueue.assert_not_called()
		self.fake.only_for.side_effect = PermissionError
		with self.assertRaises(PermissionError):
			self.module.enqueue_backup()
		self.fake.enqueue.assert_not_called()

	def test_opt_in_daily_schedule_deduplicates_jobs(self):
		self.fake.conf = {"edgez_cloud_backup": self.config}
		self.module.schedule_backup()
		self.assertTrue(self.fake.enqueue.call_args.kwargs["deduplicate"])
		self.assertTrue(self.fake.enqueue.call_args.kwargs["enqueue_after_commit"])

	def test_full_backup_verifies_upload_before_writing_receipt_and_cleans_staging(self):
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			self.fake.conf = {"edgez_cloud_backup": self.config}
			self.fake.get_site_path = Mock(return_value=str(root))
			self.fake.get_installed_apps = lambda: ["frappe", "erpnext"]
			self.fake.get_system_settings = lambda field: False
			lock = Mock()
			self.fake.cache = Mock(return_value=Mock(lock=Mock(return_value=lock)))
			storage = Mock()
			storage.upload_and_verify.return_value = "verified-cloud-file"

			def new_backup(**kwargs):
				paths = {key: value for key, value in kwargs.items() if key.startswith("backup_path_")}
				self.assertEqual(len(paths), 4)
				self.assertFalse(kwargs["ignore_files"])
				self.assertFalse(kwargs["ignore_conf"])
				for value in paths.values():
					Path(value).write_bytes(b"private backup fixture")
				return types.SimpleNamespace(**paths)

			backups = types.SimpleNamespace(
				new_backup=new_backup, get_or_generate_backup_encryption_key=lambda: "test-key-" * 8
			)
			with (
				patch.dict("sys.modules", {"frappe.utils.backups": backups}),
				patch.object(self.module, "PrivateStorage", return_value=storage),
			):
				receipt = self.module.run_backup()
			self.assertTrue(receipt["verified"])
			self.fake.get_site_path.assert_called_with("private", "edgez-cloud-backups")
			self.assertEqual(json.loads((root / "edgez-cloud-last-success.json").read_text()), receipt)
			self.assertEqual([path.name for path in root.iterdir()], ["edgez-cloud-last-success.json"])
			lock.release.assert_called_once()
			self.assertEqual(storage.upload_and_verify.call_count, 1)

	def test_failed_storage_check_does_not_replace_a_previous_success_or_dump_data(self):
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			receipt = root / "edgez-cloud-last-success.json"
			receipt.write_text('{"file_id":"previous","verified":true}')
			self.fake.conf = {"edgez_cloud_backup": self.config}
			self.fake.get_site_path = Mock(return_value=str(root))
			lock = Mock()
			self.fake.cache = Mock(return_value=Mock(lock=Mock(return_value=lock)))
			storage = Mock()
			storage.check_bucket.side_effect = RuntimeError("secret-test-only-api-key")
			with patch.object(self.module, "PrivateStorage", return_value=storage):
				result = self.module.run_backup()
			self.assertFalse(result["verified"])
			self.assertEqual(json.loads(receipt.read_text())["file_id"], "previous")
			self.assertNotIn("test-only-api-key", str(result))
			self.assertNotIn("test-only-api-key", str(self.fake.log_error.call_args))
			storage.upload_and_verify.assert_not_called()
			lock.release.assert_called_once()


if __name__ == "__main__":
	unittest.main()
