import importlib
from datetime import datetime,timedelta
from types import SimpleNamespace as Record
import unittest
from unittest.mock import patch,Mock
import threading

class Denied(Exception):pass

class Cache:
    def __init__(self):self.values={};self.locks={}
    def set_value(self,key,value,**kw):self.values[key]=value
    def get_value(self,key):return self.values.get(key)
    def delete_value(self,key):self.values.pop(key,None)
    def lock(self,key,**kw):return self.locks.setdefault(key,threading.Lock())

class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.grant=Record(name='grant',user='alice',company='SE',status='Active',client_id='client',resource='https://erp.invalid/mcp',scope='finance.read',
            token_until=datetime.now()+timedelta(hours=1),refresh_until=datetime.now()+timedelta(days=1))
        self.fake=Record(cache=Cache(),PermissionError=Denied,AuthenticationError=Denied,
            get_doc=Mock(side_effect=lambda *a:self.grant),get_single=lambda *a:Record(ai_company='SE'))
        self.modules=patch.dict('sys.modules',{'frappe':self.fake,
            'frappe.utils':Record(get_datetime=lambda value:value,now_datetime=datetime.now),
            'edgez_control.oauth':Record(GRANT='grant-type',CLIENT='client',resource=lambda:'https://erp.invalid/mcp',permitted=lambda user:user=='alice',granted_scopes=lambda value:set(value.split()) if value=='finance.read' else set())})
        self.modules.start();self.addCleanup(self.modules.stop)
        self.m=importlib.import_module('edgez_control.finance_identity')
        self.patch=patch.object(self.m,'frappe',self.fake);self.patch.start();self.addCleanup(self.patch.stop)

    def test_one_use_exact_query_grant_context(self):
        token=self.m.issue(self.grant,'get-invoice',{'name':'invoice'})
        self.assertEqual(self.m.consume(token,'get-invoice',{'name':'invoice'}).user,'alice')
        with self.assertRaises(Denied):self.m.consume(token,'get-invoice',{'name':'invoice'})

    def test_tampered_arguments_and_missing_context_fail_closed(self):
        token=self.m.issue(self.grant,'get-invoice',{'name':'invoice'})
        with self.assertRaises(Denied):self.m.consume(token,'get-invoice',{'name':'another'})
        for bad in (None,'not-a-capability','x'*43):
            with self.assertRaises(Denied):self.m.consume(bad,'get-invoice',{'name':'invoice'})

    def test_revocation_expiration_role_and_company_are_rechecked(self):
        for key,value in [('status','Revoked'),('token_until',datetime.now()-timedelta(seconds=1)),('user','disabled'),('company','OTHER')]:
            old=getattr(self.grant,key);token=self.m.issue(self.grant,'get-invoice',{'name':'invoice'});setattr(self.grant,key,value)
            with self.assertRaises(Denied):self.m.consume(token,'get-invoice',{'name':'invoice'})
            setattr(self.grant,key,old)

    def test_concurrent_consumers_do_not_reuse_identity(self):
        token=self.m.issue(self.grant,'get-invoice',{'name':'invoice'});success=[]
        def run():
            try:success.append(self.m.consume(token,'get-invoice',{'name':'invoice'}).user)
            except Denied:pass
        workers=[threading.Thread(target=run) for _ in range(2)]
        for worker in workers:worker.start()
        for worker in workers:worker.join()
        self.assertEqual(success,['alice'])
