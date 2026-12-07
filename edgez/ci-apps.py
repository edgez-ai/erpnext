"""Disposable CI-only upgrade acceptance for the apps baked into this image."""
from pathlib import Path
from html.parser import HTMLParser
import subprocess
from urllib.request import urlopen
import frappe


def connect():
    frappe.init(site="frontend", sites_path="sites")
    frappe.connect()
    frappe.set_user("Administrator")


connect()
assert set(frappe.get_installed_apps()) == {"frappe", "erpnext", "edgez_sweden"}
# Exercise the existing icon-grid mode used on Jetson. Fresh Apps-mode sites
# continue to read the two add_to_apps_screen entries instead.
frappe.db.set_single_value("Desktop Settings", "desktop_page", "Desktop Icons")
frappe.clear_cache()
from erpnext.setup.setup_wizard.operations.install_fixtures import install
install(country="Sweden")
frappe.db.set_value("Currency", "SEK", "enabled", 1)
company = frappe.get_doc({
    "doctype": "Company", "company_name": "Image Upgrade Acceptance", "abbr": "IUA",
    "country": "Sweden", "default_currency": "SEK",
    "create_chart_of_accounts_based_on": "Standard Template",
    "chart_of_accounts": "BAS 2024 med Nummer",
}).insert()
company_name = company.name
accounts = frappe.db.count("Account", {"company": company_name})
assert accounts > 1000
frappe.db.commit()
frappe.destroy()

# Simulate the already deployed prototype: its Page belonged to EdgeZ Control.
# The successor app must take ownership without dropping the existing settings.
subprocess.run(["bench","--site","frontend","install-app","edgez_control"],check=True)
connect()
from frappe.modules.import_file import import_doc
import_doc({"doctype":"Page","name":"contextforge","page_name":"contextforge",
            "title":"ContextForge","module":"EdgeZ Control","standard":"Yes",
            "roles":[{"role":"System Manager"}]},ignore_version=True)
control=frappe.get_single("EdgeZ Control Settings")
control.gateway_admin_email="admin@example.com"
control.gateway_admin_password="Synthetic_CI_managed_password_only_123!"
control.save();frappe.db.commit();frappe.destroy()

for _ in range(2):
    subprocess.run(["env/bin/python", "apps/erpnext/edgez/site_apps.py"], check=True)
    connect()
    assert {"hrms", "crm", "erpnext", "edgez_sweden", "edgez_control", "edgez_contextforge"} <= set(frappe.get_installed_apps())
    assert frappe.db.exists("Company", company_name)
    assert frappe.db.count("Account", {"company": company_name}) == accounts
    assert frappe.db.exists("DocType", "Salary Slip")
    assert frappe.db.exists("DocType", "CRM Lead")
    assert frappe.db.exists("DocType", "CRM Deal")
    assert frappe.db.exists("Page", "edgez-control")
    assert frappe.db.exists("Page", "contextforge")
    from frappe.apps import get_apps
    assert {"EdgeZ Control", "ContextForge"} <= {a["title"] for a in get_apps()}
    from frappe.desk.doctype.desktop_icon.desktop_icon import is_icon_permitted
    icons = [frappe.get_doc("Desktop Icon", title) for title in ("EdgeZ Control", "ContextForge")]
    for icon in icons:
        assert icon.app in ("edgez_control", "edgez_contextforge") and [r.role for r in icon.roles] == ["System Manager"]
        assert is_icon_permitted(icon, frappe._dict(module_sidebars={}), ["System Manager"], None)
    assert icons[0].app == "edgez_control" and icons[1].app == "edgez_contextforge"
    assert icons[1].link == "/desk/contextforge"
    assert frappe.db.get_value("Page", "contextforge", "module") == "ContextForge"
    assert frappe.get_single("EdgeZ Control Settings").get_password("gateway_admin_password") == "Synthetic_CI_managed_password_only_123!"
    from edgez_control.api import configuration, authorize_contextforge, launch_contextforge
    assert authorize_contextforge()["authorized"]
    assert "gateway_token" not in configuration() and "device_credential" not in configuration()
    frappe.set_user("Guest")
    for icon in icons:
        assert not is_icon_permitted(icon, frappe._dict(module_sidebars={}), ["System Manager"], None)
    for check in (configuration, authorize_contextforge, launch_contextforge):
        try:
            check()
            raise AssertionError("Guest reached privileged gateway control")
        except frappe.PermissionError:
            pass
    frappe.set_user("Administrator")
    assert not frappe.conf.maintenance_mode
    from crm.api import check_app_permission
    from hrms.hr.utils import check_app_permission as check_hr_permission
    assert check_app_permission() and check_hr_permission()
    frappe.destroy()

class Resources(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("src"):
            self.urls.add(attrs["src"])
        if tag == "link" and attrs.get("rel") in ("stylesheet", "modulepreload"):
            self.urls.add(attrs["href"])


for name in ("hrms", "crm"):
    page = Path(f"apps/{name}/{name}/www/{name}.html")
    assert page.exists() and "/assets/" in page.read_text(), f"{name} SPA assets missing"
    resources = Resources()
    resources.feed(page.read_text())
    urls = {url for url in resources.urls if url.startswith(f"/assets/{name}/")}
    assert any(url.endswith(".js") for url in urls), f"{name} entry script missing"
    for url in sorted(urls):
        # Exercise the actual Nginx public path: existing app files alone do not
        # prove that the image's assets symlinks expose built JS/CSS to browsers.
        with urlopen("http://frontend:8080" + url, timeout=30) as response:
            assert response.status == 200, url
            assert "text/html" not in response.headers.get("Content-Type", ""), url
            assert response.read(1), url
backups = list(Path("sites/frontend/private/backups").glob("*.sql.gz"))
assert backups, "Existing-site upgrade did not retain a database backup"
print("Image upgrade passed: HRMS/CRM doctypes, retained company/accounts, backup, rerun and SPA assets")
