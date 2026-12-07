"""Runner-side isolated MCP acceptance; credential never printed or uploaded."""
import json
from pathlib import Path
import httpx
credential=json.loads(Path('/tmp/edgez-ci-mcp.json').read_text())
base={'Host':'ci.example.invalid','X-Forwarded-Proto':'https',
      'Accept':'application/json, text/event-stream'}
headers={**base,'X-ContextForge-Key':credential['token']}


def message(response):
    response.raise_for_status()
    if 'application/json' in response.headers.get('content-type',''):
        return response.json()
    rows=[json.loads(line[5:].strip()) for line in response.text.splitlines() if line.startswith('data:')]
    assert rows,'Missing MCP response'
    return rows[-1]


with httpx.Client(base_url='http://127.0.0.1:8080',trust_env=False,timeout=60) as c:
    init={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25',
          'capabilities':{},'clientInfo':{'name':'edgez-isolated-ci','version':'1.0'}}}
    assert c.post('/mcp/erp',headers=base,json=init).status_code==401
    result=c.post('/mcp/erp',headers=headers,json=init)
    assert 'result' in message(result)
    if result.headers.get('mcp-session-id'):
        headers['Mcp-Session-Id']=result.headers['mcp-session-id']
    headers['MCP-Protocol-Version']='2025-11-25'
    c.post('/mcp/erp',headers=headers,json={'jsonrpc':'2.0','method':'notifications/initialized'})
    result=message(c.post('/mcp/erp',headers=headers,json={'jsonrpc':'2.0','id':2,'method':'tools/list','params':{}}))
    tools=result['result']['tools']
    print('Discovered finance MCP tools:',sorted(t['name'] for t in tools),flush=True)
    assert {t['name'] for t in tools}=={'list-invoices','get-invoice','list-bank-transactions'}
    assert all(t['annotations']['readOnlyHint'] and not t['annotations']['destructiveHint'] for t in tools)
    for index,name in enumerate(('list-invoices','list-bank-transactions'),3):
        result=message(c.post('/mcp/erp',headers=headers,json={'jsonrpc':'2.0','id':index,
            'method':'tools/call','params':{'name':name,'arguments':{}}}))
        assert not result.get('error'), 'MCP tool dispatch failed'
        assert not result['result'].get('isError'), 'Finance read tool failed'
    denied=message(c.post('/mcp/erp',headers=headers,json={'jsonrpc':'2.0','id':5,'method':'tools/call',
        'params':{'name':'delete_document','arguments':{}}}))
    assert denied.get('error') or denied.get('result',{}).get('isError')
    assert c.get('/contextforge/app/',headers=headers).status_code in (401,403)
    c.delete('/mcp/erp',headers=headers)
Path('/tmp/edgez-ci-mcp.json').unlink()
print('Public-path MCP passed: anonymous denial, scoped initialize/list/read calls, write-tool denial and admin-UI isolation')
