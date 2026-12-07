"""Disposable site integration check. Run only inside the isolated CI stack."""
import frappe

frappe.init(site="frontend", sites_path="sites")
frappe.connect()
frappe.set_user("Administrator")
try:
    from edgez_sweden.setup import configure_company
    from edgez_sweden.api import export_sie

    # Follow the real setup wizard's upstream master-data initialization.
    # A new site intentionally has no warehouse types until this wizard step.
    from erpnext.setup.setup_wizard.operations.install_fixtures import install
    install(country="Sweden")
    frappe.db.set_value("Currency", "SEK", "enabled", 1)

    company = frappe.get_doc({
        "doctype": "Company", "company_name": "EdgeZ CI Sweden", "abbr": "ECS",
        "country": "Sweden", "default_currency": "SEK",
        "create_chart_of_accounts_based_on": "Standard Template",
        "chart_of_accounts": "BAS 2024 med Nummer",
        "edgez_organization_number": "556016-0680",
    }).insert()
    configured = configure_company(company.name)
    assert configure_company(company.name) == configured
    assert frappe.db.count("Account", {"company": company.name}) > 1000
    bank_leaf = frappe.get_doc("Account", frappe.db.get_value("Account",
        {"company": company.name, "account_number": "1930", "is_group": 0}, "name"))
    bank_parent = frappe.get_doc("Account", bank_leaf.parent_account)
    assert bank_parent.is_group and bank_parent.account_type == "Bank"
    # Exercise an existing pre-fix chart and repeated upgrade without new accounts.
    bank_parent.account_type = ""
    bank_parent.save()
    from edgez_sweden.banking import normalize_bank_parents
    count_before = frappe.db.count("Account", {"company": company.name})
    normalize_bank_parents()
    normalize_bank_parents()
    assert frappe.db.get_value("Account", bank_parent.name, "account_type") == "Bank"
    assert frappe.db.count("Account", {"company": company.name}) == count_before
    assert frappe.db.exists("Print Format", configured["print_format"])
    assert frappe.db.count("Item Tax Template", {"company": company.name}) >= 3
    for number in ("2611", "2621", "2631", "2641"):
        assert frappe.db.count("Account", {"company": company.name, "account_number": number, "is_group": 0}) == 1
    if not frappe.db.exists("Fiscal Year", "2026"):
        frappe.get_doc({"doctype": "Fiscal Year", "year": "2026", "year_start_date": "2026-01-01",
                        "year_end_date": "2026-12-31"}).insert()
    account = lambda number: frappe.db.get_value("Account", {"company": company.name, "account_number": number, "is_group": 0}, "name")
    cash, sales = account("1910"), account("3001")
    assert cash and sales
    journal = frappe.get_doc({"doctype": "Journal Entry", "voucher_type": "Journal Entry",
        "company": company.name, "posting_date": "2026-01-15", "accounts": [
            {"account": cash, "debit_in_account_currency": 100, "cost_center": company.cost_center},
            {"account": sales, "credit_in_account_currency": 100, "cost_center": company.cost_center},
        ]}).insert()
    journal.submit()
    export_sie(company.name, "2026-01-01", "2026-12-31")
    response = frappe.local.response
    content = response.filecontent.decode("cp437")
    assert response.filename.endswith(".si") and "#SIETYP 4" in content
    assert "#KONTO 1910 " in content and "#KONTO 3001 " in content
    assert "100.00" in content and "-100.00" in content and journal.name in content
    print("Sweden integration passed: full BAS chart, repeatable VAT setup, real GL voucher and SIE 4i download")
finally:
    frappe.db.rollback()
    frappe.destroy()
