"""Read-only, company-bound finance tools. No generic document/method execution."""
from datetime import date, timedelta
import hmac
import secrets

import frappe
from frappe.utils import get_datetime, now_datetime, nowdate

ROLE = "EdgeZ AI Reader"
USER = "edgez-ai-reader@edgez.ai"
METHODS = {"list_invoices", "get_invoice", "list_bank_transactions"}


def authenticate():
    supplied = frappe.get_request_header("X-Auth-Token")
    if not supplied:
        return
    route = getattr(frappe.request, "path", "")
    allowed = {"/api/method/edgez_control.ai." + name for name in METHODS}
    if route not in allowed or frappe.request.method != "GET":
        raise frappe.AuthenticationError("This credential is limited to finance read tools")
    settings = frappe.get_single("EdgeZ Control Settings")
    expected = settings.get_password("ai_reader_secret", raise_exception=False)
    if (not expected or not isinstance(supplied, str) or len(supplied) > 256
        or not supplied.isascii() or not hmac.compare_digest(supplied, expected)
        or not settings.ai_reader_valid_until
        or get_datetime(settings.ai_reader_valid_until) <= now_datetime()):
        raise frappe.AuthenticationError("Invalid or expired finance read credential")
    if settings.ai_reader_user != USER or not frappe.db.get_value("User", USER, "enabled"):
        raise frappe.AuthenticationError("Finance reader is disabled")
    from edgez_control.finance_identity import consume,HEADER
    arguments=frappe.local.form_dict
    grant=consume(frappe.get_request_header(HEADER),route.rsplit('.',1)[-1].replace('_','-'),arguments)
    # set_user clears form_dict; preserve the already parsed request arguments,
    # as Frappe's own API-key authentication does.
    arguments = frappe.local.form_dict
    frappe.set_user(grant.user)
    frappe.local.form_dict = arguments
    frappe.local.edgez_finance_user=grant.user
    frappe.local.edgez_finance_company=grant.company


def company():
    settings = frappe.get_single("EdgeZ Control Settings")
    if (frappe.session.user != getattr(frappe.local,'edgez_finance_user',None)
        or not settings.ai_company or settings.ai_company!=getattr(frappe.local,'edgez_finance_company',None)):
        raise frappe.PermissionError("Finance read access required")
    return settings.ai_company


def window(date_from=None, date_to=None, limit=20, offset=0):
    try:
        end = date.fromisoformat(str(date_to)) if date_to else date.fromisoformat(nowdate())
        start = date.fromisoformat(str(date_from)) if date_from else end - timedelta(days=90)
        size, skip = int(limit), int(offset)
        if start > end or (end - start).days > 366 or not 1 <= size <= 100 or not 0 <= skip <= 10000:
            raise ValueError()
    except (ValueError, TypeError):
        frappe.throw("Use ISO dates within 366 days, limit 1–100 and offset 0–10000")
    return start.isoformat(), end.isoformat(), size, skip


@frappe.whitelist(methods=["GET"])
def list_invoices(date_from=None, date_to=None, limit=20, offset=0):
    assigned = company()
    start, end, size, skip = window(date_from, date_to, limit, offset)
    rows = frappe.get_list("Sales Invoice", filters={"company": assigned,
        "posting_date": ["between", [start, end]]},
        fields=["name", "posting_date", "due_date", "customer", "currency", "grand_total",
                "outstanding_amount", "status", "docstatus"],
        order_by="posting_date desc, name asc", limit_start=skip, limit_page_length=size)
    return {"items": rows, "date_from": start, "date_to": end, "limit": size, "offset": skip}


@frappe.whitelist(methods=["GET"])
def get_invoice(name):
    assigned = company()
    if not isinstance(name, str) or not name or len(name) > 140:
        frappe.throw("A valid invoice name is required")
    doc = frappe.get_doc("Sales Invoice", name)
    doc.check_permission("read")
    if doc.company != assigned:
        raise frappe.PermissionError("Invoice belongs to another company")
    fields = ("name", "posting_date", "due_date", "customer", "currency", "grand_total",
              "outstanding_amount", "status", "docstatus", "net_total", "total_taxes_and_charges")
    result = {field: doc.get(field) for field in fields}
    result["items"] = [{field: row.get(field) for field in
        ("item_code", "item_name", "description", "qty", "uom", "rate", "amount")} for row in doc.items]
    return result


@frappe.whitelist(methods=["GET"])
def list_bank_transactions(date_from=None, date_to=None, limit=20, offset=0):
    assigned = company()
    start, end, size, skip = window(date_from, date_to, limit, offset)
    # Resolve ownership internally; never expose account numbers, IBANs or provider metadata.
    accounts = frappe.get_all("Bank Account", filters={"company": assigned,
        "is_company_account": 1, "disabled": 0}, pluck="name")
    rows = frappe.get_list("Bank Transaction", filters={"bank_account": ["in", accounts],
        "date": ["between", [start, end]]}, fields=["name", "date", "bank_account", "currency",
        "deposit", "withdrawal", "description", "reference_number", "status"],
        order_by="date desc, name asc", limit_start=skip, limit_page_length=size) if accounts else []
    return {"items": rows, "date_from": start, "date_to": end, "limit": size, "offset": skip}


def provision(assigned):
    """Owner-run bootstrap, never whitelisted; secrets remain in captured device pipes."""
    frappe.only_for("System Manager")
    frappe.get_doc("Company", assigned).check_permission("write")
    settings = frappe.get_single("EdgeZ Control Settings")
    if settings.ai_company and settings.ai_company != assigned:
        frappe.throw("Finance reader is already assigned to another company")
    if not frappe.db.exists("Role", ROLE):
        frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 0}).insert()
    from frappe.permissions import add_permission
    for doctype in ("Sales Invoice", "Bank Transaction"):
        add_permission(doctype, ROLE, 0)
        rows = frappe.get_all("Custom DocPerm", filters={"parent": doctype, "role": ROLE}, pluck="name")
        for name in rows:
            permission = frappe.get_doc("Custom DocPerm", name)
            for field in ("read", "select", "write", "create", "delete", "submit", "cancel", "amend",
                          "report", "export", "import", "share", "print", "email"):
                setattr(permission, field, int(field in ("read", "select")))
            permission.save()
    if not frappe.db.exists("User", USER):
        frappe.get_doc({"doctype": "User", "email": USER, "first_name": "EdgeZ AI Reader",
            "enabled": 1, "user_type": "System User", "send_welcome_email": 0,
            "roles": [{"role": ROLE}]}).insert()
    user = frappe.get_doc("User", USER)
    if not user.enabled or {row.role for row in user.roles} - {ROLE} or user.api_key:
        frappe.throw("Existing finance reader has conflicting roles or credentials")
    if not frappe.db.exists("User Permission", {"user": USER, "allow": "Company", "for_value": assigned}):
        frappe.get_doc({"doctype": "User Permission", "user": USER, "allow": "Company",
            "for_value": assigned, "apply_to_all_doctypes": 1}).insert()
    settings.ai_company, settings.ai_reader_user = assigned, USER
    existing = settings.get_password("ai_reader_secret", raise_exception=False)
    if not existing:
        settings.ai_reader_secret = secrets.token_urlsafe(48)
        settings.ai_reader_valid_until = now_datetime() + timedelta(days=90)
    elif not settings.ai_reader_valid_until or get_datetime(settings.ai_reader_valid_until) <= now_datetime():
        frappe.throw("Finance read credential expired; rotate deliberately")
    settings.save()
    frappe.clear_cache(user=USER)
    return {"secret": settings.get_password("ai_reader_secret"), "user": USER,
            "expires_at": str(settings.ai_reader_valid_until)}
