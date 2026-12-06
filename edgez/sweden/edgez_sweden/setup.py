from pathlib import Path
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from edgez_sweden.vat import VAT


def install():
    create_custom_fields({
        "Company": [
            {"fieldname": "edgez_sweden_enabled", "label": "Enable EdgeZ Sweden domestic invoice checks", "fieldtype": "Check", "default": "0"},
            {"fieldname": "edgez_organization_number", "label": "Swedish organization number", "fieldtype": "Data"}],
        "Sales Invoice": [{"fieldname": "edgez_supply_date", "label": "Supply date (Sweden)", "fieldtype": "Date"},
            {"fieldname": "edgez_seller_organization_number", "label": "Seller organization number (snapshot)", "fieldtype": "Data", "read_only": 1}]
    })
    if not frappe.db.exists("Print Format", "EdgeZ Swedish Invoice"):
        frappe.get_doc({"doctype": "Print Format", "name": "EdgeZ Swedish Invoice", "doc_type": "Sales Invoice",
            "print_format_type": "Jinja", "custom_format": 1,
            "html": Path(__file__).with_name("invoice.html").read_text()}).insert()


@frappe.whitelist()
def configure_company(company):
    """Explicit, rerunnable setup using the company's real BAS accounts."""
    frappe.only_for("Accounts Manager")
    doc = frappe.get_doc("Company", company)
    doc.check_permission("write")
    if doc.country != "Sweden" or doc.default_currency != "SEK":
        frappe.throw("Choose Sweden, SEK and the upstream BAS chart when creating the company")
    accounts = {}
    for number in [*VAT, "2641"]:
        matches = frappe.get_all("Account", filters={"company": company, "account_number": number,
            "is_group": 0, "disabled": 0}, pluck="name")
        if len(matches) != 1:
            frappe.throw(f"Exactly one active BAS account {number} is required")
        accounts[number] = matches[0]
    suffix = doc.abbr
    sales_name = f"SE Domestic VAT - {suffix}"
    if not frappe.db.exists("Sales Taxes and Charges Template", sales_name):
        frappe.get_doc({"doctype": "Sales Taxes and Charges Template", "title": "SE Domestic VAT",
            "company": company, "is_default": 0, "taxes": [{"charge_type": "On Net Total",
                "account_head": accounts[number], "description": f"Moms {rate}%", "rate": rate}
                for number, rate in VAT.items()]}).insert()
    for number, rate in VAT.items():
        title = f"SE VAT {rate}%"
        name = f"{title} - {suffix}"
        if not frappe.db.exists("Item Tax Template", name):
            frappe.get_doc({"doctype": "Item Tax Template", "title": title, "company": company,
                "taxes": [{"tax_type": accounts[n], "tax_rate": rate if n == number else 0}
                          for n in VAT]}).insert()
        purchase_title = f"SE Input VAT {rate}%"
        if not frappe.db.exists("Purchase Taxes and Charges Template", f"{purchase_title} - {suffix}"):
            frappe.get_doc({"doctype": "Purchase Taxes and Charges Template", "title": purchase_title,
                "company": company, "is_default": 0, "taxes": [{"charge_type": "On Net Total",
                    "account_head": accounts["2641"], "description": f"Ingående moms {rate}%",
                    "rate": rate}]}).insert()
    return {"sales_template": sales_name, "print_format": "EdgeZ Swedish Invoice"}
