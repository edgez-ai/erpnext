"""The ERP frontend no longer hosts the management UI."""
import httpx

with httpx.Client(base_url="http://frontend:8080", trust_env=False) as client:
    headers = {"Host": "ci.example.invalid", "X-Forwarded-Proto": "https"}
    for path in ("/contextforge", "/contextforge/app/", "/desk/contextforge", "/desk/edgez-control",
                 "/_edgez_contextforge_authorize"):
        assert client.get(path, headers=headers).status_code == 404, path
    assert client.get("/.well-known/oauth-protected-resource/mcp/erp", headers=headers).status_code == 200
print("ERP management routes retired and finance OAuth discovery preserved")
