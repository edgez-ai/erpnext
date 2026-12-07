"""Image-owned, rerunnable app installation/migration; no source downloads at runtime.

Run only in the create-site job, with application workers stopped for upgrades.
Failure leaves maintenance enabled and the prior database/files backup intact.
"""
import fcntl
import json
import os
from pathlib import Path
import subprocess


def bench(*args, capture=False):
    return subprocess.run(["bench", "--site", "frontend", *args], check=True,
                          text=True, capture_output=capture).stdout


site = Path("sites/frontend")
revision = Path("apps/erpnext/edgez/image-revision").read_text().strip()
marker = site / ".edgez-apps-revision"
progress = site / ".edgez-apps-upgrading"
required = {"erpnext", "edgez_sweden", "hrms", "crm", "edgez_control", "edgez_contextforge", "enable_banking"}
with (site / ".edgez-apps-lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    installed = set(json.loads(bench("list-apps", "--format", "json", capture=True))["frontend"])
    assert {"erpnext", "edgez_sweden"} <= installed, "Base site installation is incomplete"
    if marker.exists() and marker.read_text().strip() == revision and not progress.exists():
        assert required <= installed, "Image marker does not match installed apps"
    else:
        if not progress.exists():
            config = json.loads((site / "site_config.json").read_text())
            assert not config.get("maintenance_mode"), "Resolve existing maintenance before upgrading"
            progress.write_text(revision + "\n")
        assert progress.read_text().strip() == revision, "Finish/restore the previous image upgrade first"
        bench("set-maintenance-mode", "on")
        # Preserve the original backup across retries of this image revision.
        backup_marker = site / (".edgez-backup-" + revision)
        if (site / ".edgez-initialized").exists() and not backup_marker.exists():
            bench("backup", "--with-files")
            backup_marker.touch()
        for app in ("hrms", "crm", "edgez_control", "edgez_contextforge", "enable_banking"):
            if app not in installed:
                bench("install-app", app)
        bench("migrate")
        bench("clear-cache")
        actual = set(json.loads(bench("list-apps", "--format", "json", capture=True))["frontend"])
        assert required <= actual, "Required app installation did not complete"
        temporary = marker.with_suffix(".tmp")
        temporary.write_text(revision + "\n")
        temporary.replace(marker)
        bench("set-maintenance-mode", "off")
        progress.unlink()
    bench("set-config", "host_name", os.environ["ERPNEXT_PUBLIC_URL"])
    print("Image apps ready: ERPNext, Sweden, HRMS, CRM, EdgeZ Control, ContextForge, Enable Banking")
