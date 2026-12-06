import json
import re
from decimal import Decimal
import frappe
from edgez_sweden.vat import VAT


def validate(doc, method=None):
    company = frappe.get_doc("Company", doc.company)
    if not company.get("edgez_sweden_enabled"):
        return
    def require(condition, message):
        if not condition:
            frappe.throw(message)
    require(company.country == "Sweden" and doc.currency == "SEK" and company.default_currency == "SEK",
            "EdgeZ Sweden domestic invoices require Sweden and SEK")
    require(re.fullmatch(r"SE\d{12}", company.tax_id or ""), "Set the seller's full Swedish VAT number")
    require(re.fullmatch(r"\d{6}-?\d{4}", company.get("edgez_organization_number") or ""), "Set the Swedish organization number")
    doc.company_tax_id = company.tax_id
    doc.edgez_seller_organization_number = company.edgez_organization_number
    require(doc.customer_address and doc.company_address, "Seller and customer addresses are required")
    for address in [doc.customer_address, doc.company_address]:
        require(frappe.db.get_value("Address", address, "country") == "Sweden", "This first version supports domestic Swedish invoices only")
    require(doc.get("edgez_supply_date"), "Supply date is required for the Swedish invoice")
    require(not doc.is_pos and not doc.additional_discount_percentage and not doc.discount_amount,
            "POS and additional invoice discounts are outside this invoice format")
    require(not doc.is_return or doc.return_against, "A credit invoice must reference its original invoice")
    require(len(doc.taxes) == 3, "Use the SE Domestic VAT template and select an SE VAT item tax template on every line")
    heads = {}
    for tax in doc.taxes:
        number = frappe.db.get_value("Account", tax.account_head, "account_number")
        require(number in VAT and number not in heads, "Expected distinct BAS output VAT accounts 2611, 2621, 2631")
        require(tax.charge_type == "On Net Total" and not tax.included_in_print_rate and Decimal(str(tax.rate)) == VAT[number],
                "VAT rows must use On Net Total, excluded prices and the matching BAS header rates; item templates determine line rates")
        heads[number] = tax.account_head
    for item in doc.items:
        require(item.item_tax_template, "Select an explicit VAT category on every item; rates are never inferred from goods descriptions")
        rates = json.loads(item.item_tax_rate or "{}")
        require(set(rates) == set(heads.values()), "Item VAT mapping must cover all three output VAT accounts")
        selected = [n for n, head in heads.items() if Decimal(str(rates[head])) != 0]
        require(len(selected) == 1 and Decimal(str(rates[heads[selected[0]]])) == VAT[selected[0]],
                "Each item must use exactly one of the explicit domestic VAT rates 25%, 12%, 6%")
        require(item.description and item.qty, "Invoice items need description and quantity")
    require(doc.name and doc.posting_date and doc.due_date, "Invoice number, invoice date and due date are required")


def tax_summary(doc):
    """Taxable bases and actual ERPNext calculated VAT, in invoice currency."""
    result = []
    for tax in doc.taxes:
        base = Decimal(0)
        rate = Decimal(0)
        for item in doc.items:
            current = Decimal(str(json.loads(item.item_tax_rate or "{}").get(tax.account_head, tax.rate)))
            if current:
                base += Decimal(str(item.net_amount))
                rate = current
        if rate:
            result.append({"rate": rate, "base": base, "vat": tax.tax_amount})
    return result
