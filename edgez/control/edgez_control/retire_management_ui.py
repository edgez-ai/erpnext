"""Remove the old Desk routes and app icons without removing finance data."""
import frappe


def remove_entries():
    for name, modules in (
        ("edgez-control", ("EdgeZ Control",)),
        ("contextforge", ("EdgeZ Control", "ContextForge")),
    ):
        if frappe.db.get_value("Page", name, "module") in modules:
            frappe.delete_doc("Page", name, ignore_permissions=True)
    for name, app in (("EdgeZ Control", "edgez_control"), ("ContextForge", "edgez_contextforge")):
        if frappe.db.get_value("Desktop Icon", name, "app") == app:
            frappe.delete_doc("Desktop Icon", name, ignore_permissions=True)
