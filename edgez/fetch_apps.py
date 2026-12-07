"""Fetch only the locked official app archives while building the image."""
import hashlib
import io
import json
from pathlib import Path
import shutil
import tarfile
import tempfile
from urllib.request import urlopen

lock = json.loads(Path(__file__).with_name("apps.lock.json").read_text())
for name, app in lock.items():
    assert name in ("hrms", "crm") and app["repository"] == f"https://github.com/frappe/{name}"
    revision = app["revision"]
    assert len(revision) == 40 and all(c in "0123456789abcdef" for c in revision)
    with urlopen(f"https://codeload.github.com/frappe/{name}/tar.gz/{revision}", timeout=120) as response:
        content = response.read(64 * 1024 * 1024)
    assert hashlib.sha256(content).hexdigest() == app["sha256"], f"{name} source checksum mismatch"
    with tempfile.TemporaryDirectory() as temp:
        with tarfile.open(fileobj=io.BytesIO(content)) as archive:
            archive.extractall(temp, filter="data")
        source = Path(temp) / f"{name}-{revision}"
        shutil.copytree(source, Path("apps") / name)
    print(f"Locked {name} {app['version']} at {revision}")
