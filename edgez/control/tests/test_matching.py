import importlib
from datetime import datetime,date,timedelta
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock,patch

class Denied(Exception):pass
class Invalid(Exception):pass
class Missing(Exception):pass

class MatchingTests(unittest.TestCase):
    def setUp(self):
        self.fake=Record(PermissionError=Denied,ValidationError=Invalid,DoesNotExistError=Missing,
            db=Record(savepoint=Mock(),rollback=Mock(),sql=Mock(return_value=[])),
            get_single=lambda *a:Record(ai_company='SE'),session=Record(user='Guest'),local=Record(form_dict={}),
            as_json=lambda value:__import__('json').dumps(value,default=str),get_doc=Mock(),has_permission=Mock(return_value=True))
        self.fake.set_user=Mock(side_effect=lambda user:setattr(self.fake.session,'user',user))
        utils=Record(getdate=lambda value:date.fromisoformat(str(value)[:10]),now_datetime=datetime.now,
            get_datetime=lambda value:value,get_url_to_form=lambda dtype,name:'https://erp.invalid/desk/'+dtype.lower().replace(' ','-')+'/'+name)
        self.modules=patch.dict('sys.modules',{'frappe':self.fake,'frappe.utils':utils,
            'edgez_control.oauth':Record(permitted=lambda user:user=='alice',SCOPE='finance.read',RECONCILE_SCOPE='finance.reconcile',challenge=lambda scope:scope)})
        self.modules.start();self.addCleanup(self.modules.stop)
        self.m=importlib.import_module('edgez_control.matching')
        self.fr=patch.object(self.m,'frappe',self.fake);self.fr.start();self.addCleanup(self.fr.stop)
        self.grant=Record(name='grant',user='alice',company='SE',scope='finance.read finance.reconcile')

    def request(self,name,args):
        return self.m.dispatch({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':args}},self.grant)

    def test_read_grant_cannot_search_or_write_and_no_side_effects(self):
        self.grant.scope='finance.read'
        for tool in self.m.SCOPED:
            reply=self.request(tool,{})['result']
            self.assertTrue(reply['isError'])
            self.assertIn('finance.reconcile',reply['_meta']['mcp/www_authenticate'][0])
        self.fake.db.savepoint.assert_not_called();self.fake.get_doc.assert_not_called()

    def test_apply_requires_explicit_true_confirmation(self):
        with patch.object(self.m,'apply') as apply:
            value=self.request(self.m.APPLY,{'preview_id':'a'*48,'confirmed':False})['result']
        self.assertTrue(value['isError']);apply.assert_not_called();self.fake.db.rollback.assert_called_once()
        self.assertEqual(self.fake.session.user,'Guest')

    def test_private_results_never_become_model_content(self):
        with patch.object(self.m,'search',return_value={'candidates':[{'name':'invoice','party':'PRIVATE'}]}):
            result=self.request(self.m.SEARCH,{'name':'ACC-BTN-1'})['result']
        self.assertEqual(result['content'],[]);self.assertNotIn('structuredContent',result)
        self.assertEqual(result['_meta']['edgez/matching']['candidates'][0]['party'],'PRIVATE')

    def test_unknown_and_company_override_arguments_are_rejected(self):
        self.assertIn('error',self.request(self.m.SEARCH,{'name':'ACC-BTN-1','company':'OTHER'}))
        self.fake.db.savepoint.assert_not_called()

    def test_amount_validation_and_evidence_are_deterministic(self):
        for value in ('NaN','Infinity','invalid'):
            with self.assertRaises(Invalid):self.m.amount(value)
        self.assertNotEqual(self.m.amount('1.231'),self.m.amount('1.234'))
        txn=Record(unallocated_amount=42,reference_number='BILL-1234',description='Customer Example',date='2026-01-02')
        value=self.m.evidence(txn,{'name':'BILL-1234','outstanding_amount':42,'party_name':'Customer Example','posting_date':'2026-01-01'})
        self.assertTrue(value['exact_amount']);self.assertEqual(value['difference'],'0.00')
        self.assertIn('Reference appears in bank text',value['evidence'])
        self.assertNotIn('confidence',value)

    def test_cross_company_and_draft_vouchers_are_denied(self):
        doc=Record(company='OTHER',docstatus=1,check_permission=Mock())
        self.fake.get_doc.return_value=doc
        with self.assertRaises(Denied):self.m.target('Sales Invoice','invoice',self.grant)
        doc.company='SE';doc.docstatus=0
        with self.assertRaises(Denied):self.m.target('Sales Invoice','invoice',self.grant)

    def test_stale_preview_cannot_mutate_financial_records(self):
        op=Record(user='alice',company='SE',grant='grant',bank_transaction='ACC-BTN-1',target_doctype='Sales Invoice',
            target_name='invoice',action='draft_payment',status='Preview',expires_at=datetime.now()+timedelta(minutes=1),fingerprint='old')
        self.fake.get_doc.return_value=op
        with patch.object(self.m,'transaction',return_value=(Record(),Record())),patch.object(self.m,'target',return_value=Record()), \
             patch.object(self.m,'fingerprint',return_value='new'),patch.object(self.m,'verify_action') as verify:
            with self.assertRaises(Invalid):self.m.apply('a'*48,self.grant)
        verify.assert_not_called()

    def test_applied_operation_retry_returns_receipt_without_creating_again(self):
        op=Record(user='alice',company='SE',grant='grant',bank_transaction='ACC-BTN-1',target_doctype='Sales Invoice',
            target_name='invoice',action='draft_payment',status='Applied',result_doctype='Payment Entry',result_name='payment')
        receipt=Record(doctype='Payment Entry',name='payment',check_permission=Mock())
        self.fake.get_doc.side_effect=lambda doctype,*a,**kw:op if doctype==self.m.OP else receipt
        with patch.object(self.m,'transaction',return_value=(Record(),Record())),patch.object(self.m,'target',return_value=Record()), \
             patch.object(self.m,'verify_action') as verify:
            result=self.m.apply('a'*48,self.grant)
        self.assertTrue(result['replayed']);verify.assert_not_called();receipt.check_permission.assert_called_once_with('read')

    def test_existing_draft_blocks_a_second_draft(self):
        txn=Record(unallocated_amount=42,deposit=42,currency='SEK')
        invoice=Record(doctype='Sales Invoice',name='invoice',is_return=0,currency='SEK',outstanding_amount=42,get=lambda name:'customer')
        self.fake.get_doc.return_value=Record(check_permission=Mock())
        self.fake.db.sql.return_value=[('existing-draft',)]
        with self.assertRaises(Invalid):self.m.verify_action(txn,Record(),invoice,'draft_payment',self.grant)
        self.assertIn('FOR UPDATE',self.fake.db.sql.call_args.args[0])

    def test_write_tools_are_app_only_and_not_readonly(self):
        for tool in self.m.tools():
            if tool['name'] in self.m.WRITES:
                self.assertEqual(tool['_meta']['ui']['visibility'],['app'])
                self.assertFalse(tool['annotations']['readOnlyHint'])

