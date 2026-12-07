"""Conservative upgrade of the BAS 193 bank parent; never create accounts."""
import frappe


def normalize_bank_parents():
    for company in frappe.get_all("Company", filters={"country": "Sweden", "default_currency": "SEK"}, pluck="name"):
        leaves = frappe.get_all("Account", filters={"company": company, "account_number": "1930",
            "is_group": 0, "disabled": 0, "account_type": "Bank"}, fields=["parent_account"])
        if len(leaves) != 1 or not leaves[0].parent_account:
            continue
        parent = frappe.get_doc("Account", leaves[0].parent_account)
        if (parent.company != company or not parent.is_group or parent.disabled
            or parent.root_type != "Asset" or parent.account_type
            or parent.account_name != "193 Företagskonto/checkkonto/affärskonto"):
            continue
        children = frappe.get_all("Account", filters={"parent_account": parent.name},
            fields=["account_type", "is_group"])
        if children and all(row.account_type == "Bank" and not row.is_group for row in children):
            parent.account_type = "Bank"
            parent.save()
