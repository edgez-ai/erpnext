"""Public, credential-free MCP tool contract used by provisioning and acceptance."""
SERVER_ID = "0272fa0fa3fd5e64b42898a53615960c"
PUBLIC_PATH = "/mcp/erp"
PERMISSIONS = ["servers.use", "tools.read", "tools.execute"]


def definitions(origin, secret):
    window = {"date_from": {"type": "string", "format": "date"},
              "date_to": {"type": "string", "format": "date"},
              "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
              "offset": {"type": "integer", "minimum": 0, "maximum": 10000, "default": 0}}
    descriptions = {
        "list_invoices": "Read sales invoices for the assigned company. Defaults to the last 90 days; at most 100 results per page. No writes.",
        "get_invoice": "Read one sales invoice and its line items for the assigned company. No writes.",
        "list_bank_transactions": "Read imported bank transactions for company-owned bank accounts. No bank credentials, account identifiers or HR data. No writes or payments.",
    }
    return [{"name": name.replace("_", "-"), "description": text, "integration_type": "REST", "request_type": "GET",
        "url": origin + "/api/method/edgez_control.ai." + name,
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string", "maxLength": 140}} if name == "get_invoice" else window,
                        "required": ["name"] if name == "get_invoice" else [], "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        "auth_type": "authheaders", "auth_headers": [{"key": "X-Auth-Token", "value": secret}],
        "visibility": "private"} for name, text in descriptions.items()]
