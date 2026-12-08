import importlib
from datetime import date, datetime, timedelta
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock, patch


class Rejected(Exception):
    pass


class FinanceTests(unittest.TestCase):
    def setUp(self):
        self.settings = Record(ai_company="SE", ai_reader_user="edgez-ai-reader@edgez.ai",
            ai_reader_valid_until=datetime.now()+timedelta(days=1), get_password=lambda *a, **k: "secret")
        self.fake = Record(whitelist=lambda **k: lambda f:f, PermissionError=Rejected,
            AuthenticationError=Rejected, throw=Mock(side_effect=Rejected),
            session=Record(user=self.settings.ai_reader_user), get_roles=lambda:["EdgeZ AI Reader"],
            get_single=lambda *a:self.settings, get_request_header=lambda *a:"secret",
            request=Record(path="/api/method/edgez_control.ai.list_invoices",method="GET"),
            db=Record(get_value=lambda *a:1),set_user=Mock(),local=Record(form_dict={'limit':'1'},edgez_finance_user=self.settings.ai_reader_user,edgez_finance_company='SE'),get_all=Mock(return_value=["bank"]),
            get_list=Mock(return_value=[]))
        utils=Record(get_datetime=lambda value:value,now_datetime=datetime.now,nowdate=lambda:date.today().isoformat())
        with patch.dict('sys.modules',{'frappe':self.fake,'frappe.utils':utils}):
            self.module=importlib.import_module('edgez_control.ai')
        self.patcher=patch.object(self.module,'frappe',self.fake);self.patcher.start();self.addCleanup(self.patcher.stop)
        self.consume=Mock(return_value=Record(user='actual@example.invalid',company='SE'))
        self.identity=patch.dict('sys.modules',{'edgez_control.finance_identity':Record(consume=self.consume,HEADER='X-ContextForge-Key')})
        self.identity.start();self.addCleanup(self.identity.stop)

    def test_auth_is_restricted_to_explicit_get_routes(self):
        self.module.authenticate();self.fake.set_user.assert_called_once_with('actual@example.invalid')
        for route,method in [('/api/resource/Salary Slip','GET'),('/api/method/edgez_control.ai.list_invoices','POST')]:
            self.fake.request=Record(path=route,method=method)
            with self.assertRaises(Rejected):self.module.authenticate()

    def test_auth_preserves_query_arguments_when_switching_user(self):
        original=self.fake.local.form_dict
        self.fake.set_user.side_effect=lambda *a:setattr(self.fake.local,'form_dict',{})
        self.module.authenticate()
        self.assertIs(self.fake.local.form_dict,original)
        self.assertEqual(self.fake.local.form_dict['limit'],'1')

    def test_bad_expired_or_disabled_credentials_are_rejected(self):
        self.fake.get_request_header=lambda *a:'wrong'
        with self.assertRaises(Rejected):self.module.authenticate()
        self.fake.get_request_header=lambda *a:'secret'
        self.settings.ai_reader_valid_until=datetime.now()-timedelta(days=1)
        with self.assertRaises(Rejected):self.module.authenticate()
        self.fake.set_user.assert_not_called()

    def test_non_ascii_credentials_are_rejected_without_comparison_error(self):
        self.fake.get_request_header=lambda *a:'\u00e9'
        with self.assertRaises(Rejected):self.module.authenticate()
        self.fake.set_user.assert_not_called()

    def test_normal_erp_requests_are_unchanged(self):
        self.fake.get_request_header=lambda *a:None
        self.module.authenticate();self.fake.set_user.assert_not_called()

    def test_guest_and_other_users_cannot_use_read_tools(self):
        for user in ('Guest','Administrator','other@example.invalid'):
            self.fake.session.user=user
            with self.assertRaises(Rejected):self.module.list_invoices()
        self.fake.get_list.assert_not_called()

    def test_company_and_fields_are_fixed(self):
        self.module.list_invoices('2026-01-01','2026-01-31',10,0)
        query=self.fake.get_list.call_args.kwargs
        self.assertEqual(query['filters']['company'],'SE')
        self.assertNotIn('bank_account_no',query['fields'])
        self.module.list_bank_transactions('2026-01-01','2026-01-31')
        query=self.fake.get_list.call_args.kwargs
        self.assertEqual(query['filters']['bank_account'],['in',['bank']])
        self.assertNotIn('account_metadata_json',query['fields'])

    def test_query_bounds(self):
        for values in [('2026-02-01','2026-01-01',20,0),('2020-01-01','2026-01-01',20,0),
                       (None,None,1000,0),(None,None,20,-1),('invalid',None,20,0)]:
            with self.assertRaises(Rejected):self.module.window(*values)

    def test_cross_company_invoice_is_denied(self):
        self.fake.get_doc=lambda *a:Record(company='OTHER',check_permission=Mock())
        with self.assertRaises(Rejected):self.module.get_invoice('INV-1')
