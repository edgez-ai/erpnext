# Encrypted ERPNext backups directly to Cloudflare R2

Full-site backups include the database, public files, private files and site
configuration. AES-256-GCM encrypts the complete archive before any upload,
including configuration secrets. Backups use the same R2 S3 access-key pair
already used by the EdgeZ cloud service; no Appwrite file API is involved.

## Private host configuration

Configure `edgez_cloud_backup` in the site's private configuration. Keep both S3
credentials out of Git, logs and public documents.

```json
{
  "edgez_cloud_backup": {
    "enabled": true,
    "daily": true,
    "backend": "r2",
    "endpoint": "https://ACCOUNT_ID.r2.cloudflarestorage.com",
    "region": "auto",
    "bucket": "models-apac",
    "prefix": "erpnext-backups/invoice-52d6e3de",
    "access_key_id": "SET_PRIVATELY_FROM_EXISTING_CLOUD_KEY",
    "secret_access_key": "SET_PRIVATELY_FROM_EXISTING_CLOUD_KEY"
  }
}
```

The shared key retains its existing bucket scope. The backup code writes only
under its configured prefix. It does not change public access, other cloud
objects, lifecycle policies or retention, and does not create public URLs.
The archive remains encrypted independently of bucket settings. Confirm that the
bucket has no public domain before relying on bucket-level confidentiality.

Install the reviewed image and run `bench --site frontend migrate` to register
`daily_long`. Set `daily: false` for manual backups only. Native framework cleanup
rejects subdirectories inside `private/backups`, so staging and receipts use
`private/edgez-cloud-backups` instead.

## Run and verify

A System Manager can POST:

```text
/api/method/edgez_control.cloud_backup.enqueue_backup
```

Or an authorized server terminal can run:

```bash
bench --site frontend execute edgez_control.cloud_backup.run_backup
```

Uploads use the S3 SDK's multipart support. The complete object is downloaded
again and its byte length and SHA-256 are checked. Only then is a private receipt
written to `sites/frontend/private/edgez-cloud-backups/edgez-cloud-last-success.json`.
The receipt identifies the bucket and object key. An uploaded object or queued job
alone is not a verified backup. Failures produce sanitized errors and never
replace a previous success receipt. Local plaintext staging is removed on normal
completion/failure; abrupt host termination can leave private staging to clean up.

## Recovery

The passphrase is Frappe's `backup_encryption_key`. Get it through **Download
Backups → Get Encryption Key** and keep a copy in a separate password manager or
offline store. Losing both this key and the ERP host makes the archives unusable.
Do not store the plaintext recovery key alongside the R2 backup.

Download the object with the existing authorized R2 credentials. Compare it with
the receipt, then decrypt on an isolated host using the matching ERP image:

```python
import getpass
from edgez_control.backup_archive import decrypt_archive
decrypt_archive("backup.ezbk", "restore.tar.gz", getpass.getpass("Backup key: "))
```

The authenticated archive contains a manifest with hashes and lengths for all
four components. Verify it before restoring the database and public/private files
with Bench. Recover the original `encryption_key` from the configuration backup,
while preserving the isolated host's database and service addresses. Keep banking,
cloud backups, scheduler and outbound network disabled on the restored site.
Check representative documents, attachments and integration-secret decryption.
Upload/read-back integrity alone does not establish database restorability.

References: [Cloudflare R2 with boto3](https://developers.cloudflare.com/r2/examples/aws/boto3/),
[Frappe backup](https://docs.frappe.io/framework/user/en/bench/reference/backup).
