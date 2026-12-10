"""Disposable Frappe full-backup acceptance; no production cloud or bank access."""
import gzip
import hashlib
import json
import shutil
import tarfile
import tempfile
from pathlib import Path
from unittest.mock import patch

import frappe

from edgez_control import cloud_backup
from edgez_control.backup_archive import decrypt_archive, file_hash

frappe.init(site="frontend", sites_path="sites")
frappe.connect()
frappe.set_user("Administrator")
assert frappe.conf.host_name == "https://ci.example.invalid", "Disposable CI site required"
marker = "EDGEZ-SYNTHETIC-BACKUP-ACCEPTANCE"
public = Path(frappe.get_site_path("public", "files", "edgez-backup-ci.txt"))
private = Path(frappe.get_site_path("private", "files", "edgez-backup-ci.txt"))
for path in (public, private):
    assert not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(marker)
frappe.db.commit()
frappe.conf.edgez_cloud_backup = {"enabled": True, "backend": "r2", "bucket": "synthetic-ci"}

with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    ciphertext = root / "cloud-copy.ezbk"

    class CaptureStorage:
        def __init__(self, config):
            pass

        def close(self):
            pass

        def check_bucket(self):
            pass

        def upload_and_verify(self, source, expected):
            shutil.copyfile(source, ciphertext)
            assert file_hash(ciphertext) == expected["sha256"]
            assert ciphertext.stat().st_size == expected["bytes"]
            return "synthetic-ci-cloud-file"

    # Only the cloud transport is replaced. Frappe/MariaDB dump and file backup are real.
    with patch.object(cloud_backup, "PrivateStorage", CaptureStorage):
        receipt = cloud_backup._run_backup()
    assert receipt["verified"]
    assert marker.encode() not in ciphertext.read_bytes()
    decrypted = root / "authenticated.tar.gz"
    decrypt_archive(ciphertext, decrypted, frappe.conf.backup_encryption_key)
    with tarfile.open(decrypted) as outer:
        manifest = json.load(outer.extractfile("manifest.json"))
        names = {entry["name"] for entry in manifest["files"]}
        assert names == {"database.sql.gz", "public-files.tar", "private-files.tar", "site_config_backup.json"}
        for entry in manifest["files"]:
            data = outer.extractfile(entry["name"]).read()
            assert len(data) == entry["bytes"]
            assert hashlib.sha256(data).hexdigest() == entry["sha256"]
            (root / entry["name"]).write_bytes(data)
    assert b"CREATE TABLE" in gzip.decompress((root / "database.sql.gz").read_bytes())
    assert json.loads((root / "site_config_backup.json").read_text())["encryption_key"] == frappe.conf.encryption_key
    for name in ("public-files.tar", "private-files.tar"):
        with tarfile.open(root / name) as files:
            member = next(item for item in files.getmembers() if item.name.endswith("edgez-backup-ci.txt"))
            assert files.extractfile(member).read().decode() == marker
    saved = Path(frappe.get_site_path("private", "edgez-cloud-backups", "edgez-cloud-last-success.json"))
    assert json.loads(saved.read_text()) == receipt
    # Run native cleanup again: cloud staging/receipt must never break regular backups.
    from frappe.utils.backups import delete_temp_backups
    delete_temp_backups()
    assert saved.exists()

public.unlink()
private.unlink()
frappe.destroy()
print("Real Frappe full backup, authenticated decryption, SQL and public/private file integrity passed")
