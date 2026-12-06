import frappe
from frappe.utils import getdate
from edgez_sweden.sie import render


@frappe.whitelist()
def export_sie(company, from_date, to_date):
    """Authenticated finance export; downloads an unencrypted .si file."""
    frappe.only_for("Accounts Manager")
    doc = frappe.get_doc("Company", company)
    doc.check_permission("read")
    if doc.country != "Sweden" or doc.default_currency != "SEK":
        frappe.throw("SIE export requires a Swedish company with SEK base currency")
    start, end = getdate(from_date), getdate(to_date)
    if start > end:
        frappe.throw("Invalid export date range")
    # Require explicit permission to the full company ledger. A filtered subset must
    # never look like a complete export. Accounts Manager + Company permission is
    # the authorization boundary; the server controls all SQL filters.
    if not frappe.has_permission("GL Entry", "read"):
        frappe.throw("GL Entry read permission required", frappe.PermissionError)
    accounts = {a.name: a for a in frappe.get_all("Account", filters={"company": company},
                 fields=["name", "account_number", "account_name"])}
    rows = frappe.get_all("GL Entry", filters={"company": company,
        "posting_date": ["between", [start, end]]},
        fields=["account", "posting_date", "voucher_type", "voucher_no", "debit", "credit",
                "cost_center", "project", "is_opening"], order_by="posting_date, creation, name")
    # Include original and reversing cancellation entries; dropping is_cancelled
    # rows would silently erase historical vouchers on immutable ledgers.
    if any(r.is_opening == "Yes" for r in rows):
        frappe.throw("Opening entries are present; use a period without opening postings for SIE 4i")
    # Do not silently drop site-specific accounting dimensions.
    dimensions = frappe.get_all("Accounting Dimension", filters={"disabled": 0}, pluck="fieldname")
    if dimensions:
        frappe.throw("SIE export currently supports cost center and project only; custom dimensions are configured")
    try:
        data = render(doc.company_name, doc.get("edgez_organization_number") or "", start, end,
                      accounts, rows)
    except (ValueError, KeyError, UnicodeEncodeError) as error:
        frappe.throw(str(error))
    frappe.local.response.filename = f"sie-{start}-{end}.si"
    frappe.local.response.filecontent = data
    frappe.local.response.type = "download"
    frappe.local.response.display_content_as = "attachment"
