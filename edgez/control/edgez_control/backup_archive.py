"""Versioned, streaming authenticated encryption for complete site backups."""

import hashlib
import io
import json
import os
import tarfile
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

MAGIC = b"EZBK1"
CHUNK = 1024 * 1024
HEADER_SIZE = len(MAGIC) + 16 + 12


def file_hash(path):
	digest = hashlib.sha256()
	with open(path, "rb") as source:
		for block in iter(lambda: source.read(CHUNK), b""):
			digest.update(block)
	return digest.hexdigest()


def _key(passphrase, salt):
	if not isinstance(passphrase, str) or len(passphrase) < 32:
		raise ValueError("A backup encryption key of at least 32 characters is required")
	return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=600_000).derive(
		passphrase.encode()
	)


class _EncryptWriter:
	def __init__(self, output, encryptor):
		self.output, self.encryptor = output, encryptor

	def write(self, data):
		self.output.write(self.encryptor.update(data))
		return len(data)

	def flush(self):
		self.output.flush()


def encrypt_archive(paths, destination, passphrase, metadata=None):
	paths = [Path(path) for path in paths]
	if not paths or len({path.name for path in paths}) != len(paths):
		raise ValueError("Backup filenames must be present and unique")
	if any(path.is_symlink() or not path.is_file() for path in paths):
		raise ValueError("Backup inputs must be regular files")
	salt, nonce = os.urandom(16), os.urandom(12)
	header = MAGIC + salt + nonce
	encryptor = Cipher(algorithms.AES(_key(passphrase, salt)), modes.GCM(nonce)).encryptor()
	encryptor.authenticate_additional_data(header)
	manifest = json.dumps(
		{
			"format": 1,
			"metadata": metadata or {},
			"files": [
				{"name": path.name, "bytes": path.stat().st_size, "sha256": file_hash(path)} for path in paths
			],
		},
		sort_keys=True,
	).encode()
	fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
	try:
		with os.fdopen(fd, "wb") as output:
			output.write(header)
			with tarfile.open(fileobj=_EncryptWriter(output, encryptor), mode="w|gz") as archive:
				info = tarfile.TarInfo("manifest.json")
				info.size, info.mode = len(manifest), 0o600
				archive.addfile(info, io.BytesIO(manifest))
				for path in paths:
					archive.add(path, arcname=path.name, recursive=False)
			output.write(encryptor.finalize())
			output.write(encryptor.tag)
			output.flush()
			os.fsync(output.fileno())
	except BaseException:
		Path(destination).unlink(missing_ok=True)
		raise
	return {"sha256": file_hash(destination), "bytes": Path(destination).stat().st_size}


def decrypt_archive(source, destination, passphrase):
	"""Publish plaintext only after the complete GCM tag has been verified."""
	destination = Path(destination)
	if destination.exists():
		raise FileExistsError(destination)
	temporary = None
	try:
		with open(source, "rb") as encrypted:
			header = encrypted.read(HEADER_SIZE)
			if len(header) != HEADER_SIZE or not header.startswith(MAGIC):
				raise ValueError("Unsupported backup archive")
			encrypted.seek(-16, os.SEEK_END)
			tag = encrypted.read(16)
			remaining = encrypted.tell() - HEADER_SIZE - 16
			decryptor = Cipher(
				algorithms.AES(_key(passphrase, header[5:21])), modes.GCM(header[21:], tag)
			).decryptor()
			decryptor.authenticate_additional_data(header)
			encrypted.seek(HEADER_SIZE)
			with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as output:
				temporary = Path(output.name)
				while remaining > 0:
					block = encrypted.read(min(CHUNK, remaining))
					if not block:
						raise ValueError("Truncated backup archive")
					remaining -= len(block)
					output.write(decryptor.update(block))
				output.write(decryptor.finalize())
				output.flush()
				os.fsync(output.fileno())
			# Exclusive hard link avoids overwriting a concurrently created destination.
			os.link(temporary, destination)
	finally:
		if temporary is not None:
			temporary.unlink(missing_ok=True)
