import unittest
from datetime import date
from edgez_sweden.sie import render


class SIEExportTests(unittest.TestCase):
    def setUp(self):
        self.accounts = {"bank": {"account_number": "1930", "account_name": "Företagskonto"},
                         "sales": {"account_number": "3010", "account_name": "Försäljning"}}
        self.rows = [{"posting_date": "2026-12-01", "voucher_type": "Sales Invoice", "voucher_no": "INV-1",
                      "account": "bank", "debit": "125.00", "credit": "0", "cost_center": "Malmö"},
                     {"posting_date": "2026-12-01", "voucher_type": "Sales Invoice", "voucher_no": "INV-1",
                      "account": "sales", "debit": "0", "credit": "125.00", "cost_center": "Malmö"}]

    def export(self, **kw):
        return render(kw.get("company", 'Åke "AB"'), "556123-1234", "2026-01-01", "2026-12-31",
                      self.accounts, self.rows, date(2026, 12, 6))

    def test_encoding_headers_dimensions_and_exact_amounts(self):
        data = self.export()
        text = data.decode("cp437")
        self.assertIn('#FNAMN "Åke \\"AB\\""', text)
        self.assertIn('#GEN 20261206', text)
        self.assertIn('#SIETYP 4\r\n', text)
        self.assertIn('#OBJEKT 1 "Malmö" "Malmö"', text)
        self.assertIn('#TRANS 1930 {1 "Malmö"} 125.00', text)
        self.assertIn('#TRANS 3010 {1 "Malmö"} -125.00', text)
        self.assertNotIn('#IB ', text)  # Deliberately 4i, not an annual export.
        self.assertTrue(data.endswith(b'\r\n'))

    def test_unbalanced_voucher_is_rejected(self):
        self.rows[0]["debit"] = "124.99"
        with self.assertRaisesRegex(ValueError, "Unbalanced"):
            self.export()

    def test_unbalanced_individual_vouchers_not_hidden_by_balanced_total(self):
        self.rows[1]["voucher_no"] = "INV-2"
        with self.assertRaisesRegex(ValueError, "Unbalanced"):
            self.export()

    def test_no_silent_rounding(self):
        self.rows[0]["debit"] = "125.001"
        with self.assertRaisesRegex(ValueError, "two decimals"):
            self.export()

    def test_invalid_nonfinite_amount(self):
        self.rows[0]["debit"] = "NaN"
        with self.assertRaises(ValueError):
            self.export()

    def test_duplicate_account_numbers_rejected(self):
        self.accounts["sales"]["account_number"] = "1930"
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.export()

    def test_missing_bas_number_rejected(self):
        self.accounts["bank"]["account_number"] = None
        with self.assertRaisesRegex(ValueError, "BAS"):
            self.export()

    def test_outside_period_rejected(self):
        self.rows[0]["posting_date"] = "2025-12-31"
        with self.assertRaisesRegex(ValueError, "outside"):
            self.export()

    def test_control_injection_rejected(self):
        with self.assertRaisesRegex(ValueError, "Control"):
            self.export(company='AB\n#TRANS 1930 {} 999')

    def test_unicode_not_replaced(self):
        with self.assertRaises(UnicodeEncodeError):
            self.export(company="测试 AB")

    def test_reversal_signs_preserved(self):
        for row in self.rows:
            row["debit"], row["credit"] = row["credit"], row["debit"]
        self.assertIn('#TRANS 1930 {1 "Malmö"} -125.00', self.export().decode('cp437'))

    def test_empty_ledger_valid_interchange(self):
        self.rows = []
        self.assertNotIn('#VER', self.export().decode('cp437'))


if __name__ == "__main__":
    unittest.main()
