"""Owner-side acceptance of digest-only OAuth persistence after isolated HTTP tests."""
import re,frappe
frappe.init(site='frontend',sites_path='sites');frappe.connect();frappe.set_user('Administrator')
rows=frappe.get_all('EdgeZ OAuth Grant',fields=['name','code_hash','token_hash','status','resource','company'])
assert len(rows)==2 and all(r.status=='Revoked' for r in rows)
assert all(re.fullmatch('[a-f0-9]{64}',r.code_hash) and re.fullmatch('[a-f0-9]{64}',r.token_hash) for r in rows)
refresh=frappe.get_all('EdgeZ OAuth Refresh',fields=['token_hash','used'])
assert len(refresh)==4 and all(re.fullmatch('[a-f0-9]{64}',r.token_hash) for r in refresh)
assert frappe.db.count('OAuth Bearer Token')==0,'Finance tokens must not enter the general ERP OAuth store'
frappe.destroy()
print('OAuth storage verified: digest-only codes/access/refresh, no general ERP bearer tokens, both grants revoked')
