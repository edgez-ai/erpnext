import importlib
import json
from pathlib import Path
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock, patch


class BankParentTests(unittest.TestCase):
    def setUp(self):
        self.parent = Record(name="bank-parent", company="SE", is_group=1, disabled=0,
            root_type="Asset", account_type="", account_name="193 Företagskonto/checkkonto/affärskonto", save=Mock())
        self.leaves = [Record(parent_account=self.parent.name)]
        self.children = [Record(account_type="Bank", is_group=0)]
        def get_all(doctype, **kwargs):
            if doctype == "Company":
                self.assertEqual(kwargs["filters"], {"country": "Sweden", "default_currency": "SEK"})
                return ["SE"]
            return self.leaves if "account_number" in kwargs["filters"] else self.children
        self.fake = Record(get_all=get_all, get_doc=lambda *args: self.parent)
        with patch.dict("sys.modules", {"frappe": self.fake}):
            self.module = importlib.import_module("edgez_sweden.banking")
        self.patcher = patch.object(self.module, "frappe", self.fake)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_upgrade_is_idempotent(self):
        self.module.normalize_bank_parents()
        self.module.normalize_bank_parents()
        self.assertEqual(self.parent.account_type, "Bank")
        self.parent.save.assert_called_once()

    def test_custom_or_ambiguous_charts_are_preserved(self):
        for field, value in (("account_type", "Cash"), ("account_name", "Custom parent"),
                             ("company", "Other"), ("is_group", 0), ("disabled", 1), ("root_type", "Liability")):
            with self.subTest(field=field):
                original = getattr(self.parent, field)
                setattr(self.parent, field, value)
                self.module.normalize_bank_parents()
                self.parent.save.assert_not_called()
                setattr(self.parent, field, original)
        self.leaves *= 2
        self.module.normalize_bank_parents()
        self.parent.save.assert_not_called()

    def test_mixed_empty_or_nested_children_are_preserved(self):
        for rows in ([], [Record(account_type="Cash", is_group=0)], [Record(account_type="Bank", is_group=1)]):
            self.children = rows
            self.module.normalize_bank_parents()
            self.parent.save.assert_not_called()

    def test_fresh_bas_chart_has_selectable_bank_parent(self):
        root = Path(__file__).resolve().parents[3]
        chart = json.loads((root / "erpnext/accounts/doctype/account/chart_of_accounts/verified/se_kontoplan_BAS_2024_with_account_number.json").read_text())
        def find(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    if key == "193 Företagskonto/checkkonto/affärskonto":
                        yield value
                    yield from find(value)
        parents = list(find(chart))
        self.assertEqual(len(parents), 1)
        self.assertEqual(parents[0]["account_type"], "Bank")
        self.assertEqual(parents[0]["is_group"], 1)
