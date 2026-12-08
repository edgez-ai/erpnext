"""Synthetic records only: viewer data must never become model-visible output."""
import importlib
import json
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock, patch


class Denied(Exception):
    pass


class Missing(Exception):
    pass


class WidgetTests(unittest.TestCase):
    def setUp(self):
        self.grant=Record(user='manager@example.invalid',company='SE')
        self.document=Record(bank_account='Synthetic account',status='Unreconciled',
            check_permission=Mock(),get=lambda name:{'name':'ACC-BTN-2026-00001',
                'description':'private synthetic text','bank_party_iban':'SE-test'}.get(name))
        self.account=Record(company='SE',is_company_account=1,disabled=0)
        self.fake=Record(PermissionError=Denied,DoesNotExistError=Missing,
            get_single=lambda *a:Record(ai_company='SE'),
            session=Record(user='Guest'),local=Record(form_dict={'request':'original'}),
            get_doc=Mock(side_effect=lambda *a:self.document),
            db=Record(get_value=Mock(side_effect=lambda *a,**k:self.account)),
            as_json=json.dumps)
        self.fake.set_user=Mock(side_effect=lambda user:setattr(self.fake.session,'user',user))
        with patch.dict('sys.modules',{'frappe':self.fake}):
            self.module=importlib.import_module('edgez_control.finance_widget')
        self.patch=patch.object(self.module,'frappe',self.fake);self.patch.start();self.addCleanup(self.patch.stop)
        self.auth=patch.dict('sys.modules',{'edgez_control.oauth':Record(permitted=lambda user:user==self.grant.user)})
        self.auth.start();self.addCleanup(self.auth.stop)
        self.utils=patch.dict('sys.modules',{'frappe.utils':Record(get_url_to_form=lambda doctype,name:
            'https://erp.example.invalid/desk/bank-transaction/'+name)})
        self.utils.start();self.addCleanup(self.utils.stop)

    def call(self,name,args):
        return self.module.dispatch({'jsonrpc':'2.0','id':5,'method':'tools/call',
            'params':{'name':name,'arguments':args}},self.grant)

    def test_details_are_only_in_component_metadata(self):
        result=self.call(self.module.DETAIL,{'name':'ACC-BTN-2026-00001'})['result']
        self.assertEqual(result['content'],[])
        self.assertNotIn('structuredContent',result)
        self.assertEqual(result['_meta']['edgez/transaction']['bank_party_iban'],'SE-test')
        self.assertEqual(result['_meta']['edgez/transaction']['erp_url'],
            'https://erp.example.invalid/desk/bank-transaction/ACC-BTN-2026-00001')
        self.assertNotIn('private synthetic text',json.dumps({k:v for k,v in result.items() if k!='_meta'}))
        self.document.check_permission.assert_called_once_with('read')
        self.assertEqual(self.fake.session.user,'Guest')
        self.fake.set_user.assert_any_call(self.grant.user)

    def test_ownership_account_status_and_user_permissions(self):
        for field,value in [('company','OTHER'),('disabled',1),('is_company_account',0)]:
            previous=getattr(self.account,field);setattr(self.account,field,value)
            result=self.call(self.module.DETAIL,{'name':'ACC-BTN-2026-00001'})['result']
            self.assertTrue(result['isError']);self.assertNotIn('_meta',result)
            setattr(self.account,field,previous)
        for status in ('Pending','Cancelled'):
            self.document.status=status
            self.assertTrue(self.call(self.module.DETAIL,{'name':'ACC-BTN-2026-00001'})['result']['isError'])
        self.document.status='Unreconciled'
        self.document.check_permission.side_effect=Denied
        self.assertTrue(self.call(self.module.DETAIL,{'name':'ACC-BTN-2026-00001'})['result']['isError'])
        self.assertEqual(self.fake.session.user,'Guest')

    def test_missing_and_forbidden_are_indistinguishable(self):
        self.document.check_permission.side_effect=Denied
        denied=self.call(self.module.DETAIL,{'name':'ACC-BTN-2026-00001'})
        self.fake.get_doc.side_effect=Missing
        self.assertEqual(denied,self.call(self.module.DETAIL,{'name':'ACC-BTN-2026-00001'}))

    def test_inconsistent_transaction_company_is_denied(self):
        self.document.get=lambda field:'OTHER' if field=='company' else None
        self.assertTrue(self.call(self.module.DETAIL,{'name':'ACC-BTN-2026-00001'})['result']['isError'])

    def test_grant_company_change_is_denied_before_document_read(self):
        self.grant.company='OTHER'
        self.assertTrue(self.call(self.module.DETAIL,{'name':'ACC-BTN-2026-00001'})['result']['isError'])
        self.fake.get_doc.assert_not_called()

    def test_render_returns_ids_not_private_data_and_does_not_read_erp(self):
        result=self.call(self.module.VIEW,{'names':['ACC-BTN-2026-00001']})['result']
        self.assertEqual(result['structuredContent']['transaction_ids'],['ACC-BTN-2026-00001'])
        self.assertIn('%2Fbank-transactions%2F',result['structuredContent']['transaction_links']['ACC-BTN-2026-00001'])
        self.fake.get_doc.assert_not_called()
        self.assertNotIn('_meta',result)

    def test_invalid_args_and_resource_names_do_not_read_erp(self):
        for args in ({'name':'../../User'},{'name':'Salary Slip'}, {'name':'ACC-BTN-2026-00001','company':'OTHER'}):
            self.assertIn('error',self.call(self.module.DETAIL,args))
        for args in ({'names':[]},{'names':['ACC-BTN-1']*2},{'names':['ACC-BTN-1'],'payload':'secret'}):
            self.assertIn('error',self.call(self.module.VIEW,args))
        result=self.module.dispatch({'id':1,'method':'resources/read','params':{'uri':'file:///etc/passwd'}},self.grant)
        self.assertIn('error',result);self.fake.get_doc.assert_not_called()

    def test_private_tool_is_hidden_from_model(self):
        detail=next(tool for tool in self.module.tools() if tool['name']==self.module.DETAIL)
        self.assertEqual(detail['_meta']['ui']['visibility'],['app'])
        self.assertEqual(detail['_meta']['openai/visibility'],'private')
        self.assertTrue(all(tool['annotations']['readOnlyHint'] for tool in self.module.tools()))

    def test_previous_resource_uri_keeps_existing_clients_working(self):
        old_uri='ui://edgez-finance/transactions-v1.html'
        with patch.object(self.module.Path,'read_text',return_value='<html>updated viewer</html>'):
            value=self.module.dispatch({'jsonrpc':'2.0','id':1,'method':'resources/read','params':{'uri':old_uri}},self.grant)
        self.assertEqual(value['result']['contents'][0]['uri'],old_uri)
        self.assertEqual(value['result']['contents'][0]['text'],'<html>updated viewer</html>')

    def test_detail_module_has_no_inference_network_or_payload_logging(self):
        import inspect
        source=inspect.getsource(self.module)
        for forbidden in ('import requests','import httpx','ollama:','print(', 'log_error(', 'log_message('):
            self.assertNotIn(forbidden,source)

    def test_existing_bank_tool_gets_links_only_for_sanitized_result_ids(self):
        value={'content':[{'type':'text','text':json.dumps({'message':{'items':[
            {'name':'ACC-BTN-2026-00001','bank_account':'[REDACTED]'},
            {'name':'../../User','description':'ACC-BTN-2026-00002'}]}})}]}
        original=value['content'][:]
        self.module.add_list_links(value)
        self.assertEqual(value['content'],original)
        self.assertEqual(set(value['structuredContent']['transaction_links']),{'ACC-BTN-2026-00001'})
        self.fake.get_doc.assert_not_called()
        denied={'isError':True,'content':original}
        self.module.add_list_links(denied)
        self.assertNotIn('structuredContent',denied)

