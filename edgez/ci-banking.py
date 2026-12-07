"""Disposable integration acceptance; never contacts a real bank or provider."""
import unittest
from unittest.mock import patch
from pathlib import Path
import httpx
import frappe

frappe.init(site='frontend', sites_path='sites')
frappe.connect()
frappe.set_user('Administrator')
assert 'enable_banking' in frappe.get_installed_apps()
from enable_banking.api import has_app_permission
from frappe.apps import get_apps
from frappe.desk.doctype.desktop_icon.desktop_icon import is_icon_permitted
assert has_app_permission()
assert 'Enable Banking' in {app['title'] for app in get_apps()}
icon = frappe.get_doc('Desktop Icon', 'Enable Banking')
assert icon.link == '/desk/enable-banking/enable-banking-settings'
assert [row.role for row in icon.roles] == ['System Manager']
assert is_icon_permitted(icon, frappe._dict(module_sidebars={}), ['System Manager'], None)
frappe.set_user('Guest')
assert not has_app_permission()
assert not is_icon_permitted(icon, frappe._dict(module_sidebars={}), ['System Manager'], None)
frappe.set_user('Administrator')
for name in ('Enable Banking Settings', 'Enable Banking Connection', 'Enable Banking Account', 'Enable Banking Authorization'):
    assert frappe.db.exists('DocType', name)
settings = frappe.get_single('Enable Banking Settings')
assert not settings.enabled and not settings.automatic_sync
assert not settings.get_password('private_key', raise_exception=False)
assert frappe.get_meta('Bank Transaction').get_field('enable_banking_transaction_key').unique
from enable_banking.onboarding import callback
assert callback in frappe.guest_methods
http = httpx.Client(base_url='http://frontend:8080', trust_env=False, timeout=30)
web_headers = {'Host':'ci.example.invalid','X-Forwarded-Proto':'https','Origin':'https://ci.example.invalid'}
response = http.post('/api/method/login', headers=web_headers, data={
    'usr':'Administrator','pwd':Path('/run/erpnext-secrets/admin_password').read_text().strip()})
assert response.status_code == 200 and response.json()['message'] == 'Logged In'
logo = http.get('/assets/enable_banking/banking.svg', headers=web_headers)
assert logo.status_code == 200 and '<svg' in logo.text
authenticated = {**web_headers,'Cookie':'sid='+http.cookies.get('sid')}
for method in ('refresh_account_details_and_balances','refresh_connection_details_and_balances','sync_account_transactions'):
    denied = http.get('/api/method/enable_banking.sync.'+method, headers=authenticated,
                      params={'integration_account':'not-a-real-account','connection':'not-a-real-connection'})
    assert denied.status_code in (403,405), 'GET must never start bank synchronization or refresh'
http.close()
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
key = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
settings.set_private_key(key)
assert settings.get_password('private_key') == key
stored = frappe.db.sql('SELECT password FROM __Auth WHERE doctype=%s AND name=%s AND fieldname=%s',
                      ('Enable Banking Settings', 'Enable Banking Settings', 'private_key'))[0][0]
assert stored != key and 'PRIVATE KEY' not in stored
settings.clear_private_key()
frappe.set_user('Guest')
try:
    settings.set_private_key(key)
    raise AssertionError('Guest saved a bank application credential')
except frappe.PermissionError:
    pass
frappe.set_user('Administrator')
suite = unittest.defaultTestLoader.discover('apps/enable_banking/enable_banking/tests', top_level_dir='apps/enable_banking')
with patch('requests.sessions.Session.request', side_effect=AssertionError('Real provider network is forbidden in CI')):
    result = unittest.TextTestRunner(verbosity=2).run(suite)
frappe.db.rollback()
frappe.destroy()
if not result.wasSuccessful():
    raise SystemExit(1)
print('Enable Banking installed disabled; provider-mocked authorization/sync/permissions/idempotency tests passed; no real bank contacted')
