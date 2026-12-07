#!/usr/bin/env python3
"""Owner-run, captured-pipe provisioning. Never print or package credentials."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit
from mcp_tools import definitions, SERVER_ID, PERMISSIONS

p=argparse.ArgumentParser()
p.add_argument('--compose-project',required=True)
p.add_argument('--company',required=True)
p.add_argument('--credential-output',required=True)
p.add_argument('--isolated-ci',action='store_true')
a=p.parse_args()
assert re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,127}',a.compose_project)
if a.isolated_ci:
    assert a.compose_project=='invoice-erpnext'
out=Path(a.credential_output)
assert out.is_absolute() and not out.exists(), 'Choose a new absolute owner-readable credential file'
ids={}
for service in ('backend','contextforge'):
    rows=subprocess.check_output(['docker','ps','-q','--filter','label=com.docker.compose.project='+a.compose_project,
        '--filter','label=com.docker.compose.service='+service],text=True).split()
    assert len(rows)==1,'Expected one assigned '+service
    ids[service]=rows[0]


def run(service,code,payload):
    result=subprocess.run(['docker','exec','-i',ids[service],
        'env/bin/python' if service=='backend' else 'python3','-c',code],
        input=json.dumps(payload).encode(),capture_output=True)
    if result.returncode:
        # Child exceptions can contain HTTP headers or request payloads: never relay them.
        raise RuntimeError(service+' MCP provisioning failed; inspect a sanitized device diagnostic')
    return json.loads(result.stdout)


erp=run('backend','''import json,sys,frappe
frappe.init(site="frontend",sites_path="sites");frappe.connect();frappe.set_user("Administrator")
try:
 from edgez_control.ai import provision
 payload=json.load(sys.stdin);result=provision(payload["company"])
 result["origin"]=frappe.conf.host_name
 frappe.db.commit();print(json.dumps(result))
except BaseException:frappe.db.rollback();raise
finally:frappe.destroy()
''',{'company':a.company})
origin=erp['origin'].rstrip('/')
parsed=urlsplit(origin)
assert parsed.scheme=='https' and parsed.hostname and not parsed.path and not parsed.username and not parsed.password
tool_origin='http://frontend:8080' if a.isolated_ci else origin
result=run('contextforge','''import json,sys,pathlib,httpx
payload=json.load(sys.stdin)
values=json.loads(pathlib.Path("/data/secrets.json").read_text())
c=httpx.Client(base_url="http://127.0.0.1:4444",trust_env=False,timeout=30)
r=c.post("/auth/email/login",json={"email":"admin@example.com","password":values["PLATFORM_ADMIN_PASSWORD"]});r.raise_for_status()
auth={"Authorization":"Bearer "+r.json()["access_token"]}
try:
 tools=c.get("/tools",headers=auth);tools.raise_for_status();body=tools.json()
 tools=body if isinstance(body,list) else body.get("tools",[])
 selected=[]
 for definition in payload["tools"]:
  found=[t for t in tools if t["name"]==definition["name"]]
  if found:
   assert len(found)==1 and found[0]["url"]==definition["url"] and found[0]["visibility"]=="private"
   selected.append(found[0]["id"])
  else:
   response=c.post("/tools",headers=auth,json={"tool":definition});response.raise_for_status();selected.append(response.json()["id"])
 sid=payload["server_id"]
 response=c.get("/servers/"+sid,headers=auth)
 if response.status_code==404:
  response=c.post("/servers",headers=auth,json={"server":{"id":sid,"name":"EdgeZ Finance Read Only","description":"Company-bound invoice and imported bank transaction read tools; no HR, writes or payments","associated_tools":selected},"visibility":"private"})
  response.raise_for_status()
 else:
  response.raise_for_status();server=response.json()
  assert server["name"]=="EdgeZ Finance Read Only" and set(server["associated_tools"])==set(selected)
 response=c.post("/tokens",headers=auth,json={"name":"ChatGPT finance read connection","expires_in_days":90,"scope":{"server_id":sid,"permissions":payload["permissions"]}})
 response.raise_for_status();token=response.json()
 try:
  limited={"Authorization":"Bearer "+token["access_token"]}
  assert c.get("/tokens",headers=limited).status_code==403
  assert c.post("/servers",headers=limited,json={}).status_code==403
 except BaseException:
  c.delete("/tokens/"+token["token"]["id"],headers=auth).raise_for_status()
  raise
 print(json.dumps({"token":token["access_token"],"id":token["token"]["id"],"server_id":sid,"tool_count":len(selected)}))
finally:
 c.post("/auth/logout",headers=auth);c.close()
''',{'tools':definitions(tool_origin,erp['secret']),'server_id':SERVER_ID,'permissions':PERMISSIONS})
os.umask(0o077)
with out.open('x') as stream:
    json.dump({**result,'url':origin+'/mcp/erp','expires_at':erp['expires_at']},stream)
out.chmod(0o600)
print(json.dumps({'configured':True,'tool_count':result['tool_count'],'url':origin+'/mcp/erp',
    'credential_saved':True,'expires_at':erp['expires_at']}))
