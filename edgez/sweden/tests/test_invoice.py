"""Domain checks with a mocked Frappe boundary, not database integration tests."""
import importlib
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch


class Record(SimpleNamespace):
    def get(self, name, default=None):
        return getattr(self, name, default)


def reject(message):
    raise ValueError(message)


class SwedishInvoiceTests(unittest.TestCase):
    def setUp(self):
        self.company = Record(edgez_sweden_enabled=True, country="Sweden", default_currency="SEK",
                              tax_id="SE556123123401", edgez_organization_number="556123-1234")
        fake = SimpleNamespace(throw=reject, get_doc=lambda *a: self.company,
            db=SimpleNamespace(get_value=lambda doctype, name, field: "Sweden" if doctype == "Address" else name))
        with patch.dict('sys.modules', {"frappe": fake}):
            self.module = importlib.import_module('edgez_sweden.invoice')
        self.patch = patch.object(self.module, 'frappe', fake)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.doc = Record(company="AB", currency="SEK", customer_address="buyer", company_address="seller",
            edgez_supply_date="2026-12-01", is_pos=False, discount_amount=0, additional_discount_percentage=0,
            is_return=False, return_against=None, name="INV-1", posting_date="2026-12-01", due_date="2026-12-31",
            taxes=[Record(account_head=n, charge_type="On Net Total", included_in_print_rate=False, rate=r,
                          tax_amount=tax) for n, r, tax in [("2611",25,25), ("2621",12,24), ("2631",6,18)]],
            items=[Record(item_tax_template="explicit", item_tax_rate=json.dumps({"2611":25,"2621":0,"2631":0}),
                          description="A", qty=1, net_amount=100),
                   Record(item_tax_template="explicit", item_tax_rate=json.dumps({"2611":0,"2621":12,"2631":0}),
                          description="B", qty=1, net_amount=200),
                   Record(item_tax_template="explicit", item_tax_rate=json.dumps({"2611":0,"2621":0,"2631":6}),
                          description="C", qty=1, net_amount=300)])

    def test_explicit_mixed_rates_and_seller_snapshot(self):
        self.module.validate(self.doc)
        self.assertEqual(self.doc.company_tax_id, self.company.tax_id)
        self.assertEqual(self.doc.edgez_seller_organization_number, "556123-1234")
        summary = self.module.tax_summary(self.doc)
        self.assertEqual([x['base'] for x in summary], [100,200,300])
        self.assertEqual([x['vat'] for x in summary], [25,24,18])

    def test_missing_explicit_category_rejected(self):
        self.doc.items[0].item_tax_template = None
        with self.assertRaisesRegex(ValueError, "explicit VAT"):
            self.module.validate(self.doc)

    def test_tax_free_item_rejected_in_domestic_vat_mode(self):
        self.doc.items[0].item_tax_rate = '{"2611":0,"2621":0,"2631":0}'
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.module.validate(self.doc)

    def test_mismatched_bas_rate_rejected(self):
        self.doc.items[0].item_tax_rate = '{"2611":12,"2621":0,"2631":0}'
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.module.validate(self.doc)

    def test_foreign_currency_rejected(self):
        self.doc.currency = "EUR"
        with self.assertRaisesRegex(ValueError, "SEK"):
            self.module.validate(self.doc)

    def test_missing_delivery_date_rejected(self):
        self.doc.edgez_supply_date = None
        with self.assertRaisesRegex(ValueError, "Supply date"):
            self.module.validate(self.doc)

    def test_credit_requires_original_reference(self):
        self.doc.is_return = True
        with self.assertRaisesRegex(ValueError, "original invoice"):
            self.module.validate(self.doc)
        self.doc.return_against = "INV-0"
        self.module.validate(self.doc)

    def test_disabled_company_unaffected(self):
        self.company.edgez_sweden_enabled = False
        self.doc.currency = "EUR"
        self.module.validate(self.doc)
