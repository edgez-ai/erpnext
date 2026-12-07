"""Bounded server-side integrations; credentials never leave the ERP backend."""
import ipaddress
import json
import os
import re
import ssl
import tempfile
import time
from urllib.parse import urlsplit

import frappe
import requests

SETTINGS = "EdgeZ Control Settings"


def check_app_permission():
    return frappe.session.user != "Guest" and "System Manager" in frappe.get_roles()


def require_admin():
    if not check_app_permission():
        frappe.throw("System Manager access is required", frappe.PermissionError)


def settings():
    require_admin()
    return frappe.get_single(SETTINGS)


def device_origin():
    value = os.environ.get("EDGEZ_DEVICE_ORIGIN", "")
    u = urlsplit(value)
    try:
        address = ipaddress.ip_address(u.hostname)
    except (ValueError, TypeError):
        frappe.throw("Configure the assigned device's HTTPS address in the deployment")
    if u.scheme != "https" or not address.is_private or address.is_loopback or u.port != 9081 or u.username or u.password or u.path not in ("", "/") or u.query or u.fragment:
        frappe.throw("Invalid assigned device endpoint")
    return value.rstrip("/")


def request_json(origin, route, token=None, body=None, certificate=None):
    # Origin and route come only from the fixed integration contract, never a
    # browser-supplied URL. No redirects, ambient proxies, cookies or ERP secrets.
    headers = {"Accept": "application/json"}
    if token:
        if not isinstance(token, str) or re.search(r"\s", token) or len(token) > 4096:
            frappe.throw("Invalid integration credential")
        headers["Authorization"] = "Bearer " + token
    with tempfile.TemporaryDirectory(prefix="edgez-trust-") as temporary:
        verify = True
        if certificate:
            if not isinstance(certificate, str) or len(certificate) > 16384 or "PRIVATE KEY" in certificate:
                frappe.throw("Device trust certificate is too large")
            path = temporary + "/device.pem"
            with open(path, "w") as out:
                out.write(certificate)
            ssl.create_default_context(cafile=path)
            verify = path
        try:
            with requests.Session() as session:
                session.trust_env = False
                with session.request("GET" if body is None else "POST", origin + route,
                                     json=body, headers=headers, verify=verify, allow_redirects=False,
                                     stream=True, timeout=(5, 15)) as response:
                    if response.status_code not in (200, 201):
                        frappe.throw(f"Integration request failed (HTTP {response.status_code})")
                    data = response.raw.read(262145, decode_content=True)
                    if len(data) > 262144:
                        frappe.throw("Integration response is too large")
                    return json.loads(data)
        except (requests.RequestException, ValueError, ssl.SSLError):
            frappe.throw("Connection failed; check the paired device trust or gateway configuration")


@frappe.whitelist(methods=["GET"])
def configuration():
    doc = settings()
    return {"gateway_enabled": bool(doc.gateway_enabled), "gateway_configured": bool(doc.get_password("gateway_token", raise_exception=False)),
            "device_paired": bool(doc.get_password("device_credential", raise_exception=False)),
            "device_certificate": doc.device_certificate or "", "device_origin": os.environ.get("EDGEZ_DEVICE_ORIGIN", ""),
            "gateway_origin": "http://contextforge:4444"}


@frappe.whitelist(methods=["POST"])
def save_gateway(enabled=0, token=None):
    doc = settings()
    doc.gateway_enabled = 1 if str(enabled) in ("1", "true", "True") else 0
    if token:
        if not isinstance(token, str) or len(token) < 24 or len(token) > 4096 or re.search(r"\s", token):
            frappe.throw("Invalid gateway credential")
        doc.gateway_token = token
    doc.save()
    return {"saved": True}


@frappe.whitelist(methods=["GET"])
def gateway_status():
    doc = settings()
    token = doc.get_password("gateway_token", raise_exception=False)
    if not doc.gateway_enabled or not token:
        return {"connected": False, "state": "not_configured"}
    health = request_json("http://contextforge:4444", "/health", token)
    result = request_json("http://contextforge:4444", "/tools", token)
    tools = result if isinstance(result, list) else result.get("tools", [])
    # Never relay auth configurations, headers, upstream URLs or raw responses.
    return {"connected": True, "version": str(health.get("version", ""))[:64],
            "tools": [{"name": str(t.get("name", ""))[:128], "enabled": bool(t.get("enabled", True))} for t in tools[:200]]}


@frappe.whitelist(methods=["POST"])
def pair_device(code, certificate):
    doc = settings()
    if not isinstance(code, str) or not re.fullmatch(r"[a-f0-9]{64}", code):
        frappe.throw("Enter a fresh device pairing code")
    result = request_json(device_origin(), "/api/integrations/redeem", body={"code": code}, certificate=certificate)
    expected = urlsplit(frappe.conf.host_name or "").hostname
    if not expected or expected not in result.get("domains", []) or not re.fullmatch(r"[a-f0-9]{64}", result.get("token", "")):
        frappe.throw("Device pairing does not belong to this deployment")
    doc.device_certificate = certificate
    doc.device_credential = result["token"]
    doc.save()
    return {"paired": True}


def device_request(route):
    doc = settings()
    token = doc.get_password("device_credential", raise_exception=False)
    if not token or not doc.device_certificate:
        frappe.throw("Pair this ERP with the assigned device first")
    return request_json(device_origin(), route, token, certificate=doc.device_certificate)


@frappe.whitelist(methods=["GET"])
def device_status():
    return device_request("/api/integration/status")


@frappe.whitelist(methods=["GET"])
def device_bindings():
    return device_request("/api/integration/bindings")


@frappe.whitelist(methods=["POST"])
def decide_binding(binding_id, approve, revision):
    doc = settings()
    if not re.fullmatch(r"binding_[a-f0-9]{48}", binding_id):
        frappe.throw("Invalid domain request")
    return request_json(device_origin(), "/api/integration/decision", doc.get_password("device_credential"),
                        body={"id": binding_id, "approve": str(approve) in ("1", "True", "true"), "revision": int(revision)},
                        certificate=doc.device_certificate)


@frappe.whitelist(methods=["GET"])
def authorize_contextforge():
    """Nginx auth subrequest: every native UI/API request requires ERP admin access."""
    require_admin()
    return {"authorized": True}


@frappe.whitelist(methods=["POST"])
def launch_contextforge():
    """Use encrypted managed credentials; expose only an opaque BFF session."""
    doc = settings()
    password = doc.get_password("gateway_admin_password", raise_exception=False)
    if not password or not doc.gateway_admin_email:
        frappe.throw("A device owner must provision the managed gateway administrator first")
    origin = (frappe.conf.host_name or "").rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme != "https" or not parsed.hostname or parsed.path or parsed.username or parsed.password:
        frappe.throw("Configure the deployment HTTPS origin first")
    headers = {"Host":parsed.netloc,"Origin":origin,"X-Forwarded-Proto":"https"}
    try:
        with requests.Session() as session:
            session.trust_env = False
            result = session.post("http://contextforge-ui:3000/auth/login", headers=headers,
                                  json={"email":doc.gateway_admin_email,"password":password},
                                  allow_redirects=False, timeout=(5,15))
            if result.status_code != 200:
                raise ValueError("Gateway UI login rejected")
            body = result.json()
            if body.get("user", {}).get("email") != doc.gateway_admin_email or not body.get("user", {}).get("is_admin"):
                raise ValueError("Managed gateway account is not an administrator")
            cookies = {key:result.cookies.get(key) for key in ("bff_sid","bff_csrf")}
            if not all(cookies.values()) or "access_token" in body:
                raise ValueError("Invalid gateway UI session response")
            session_cookie = next(c for c in result.cookies if c.name == "bff_sid")
            ttl = int(session_cookie.expires - time.time()) if session_cookie.expires else 1200
            frappe.local.edgez_gateway_cookie_ttl = max(1,min(3600,ttl))
            frappe.local.edgez_gateway_cookies = cookies
    except (requests.RequestException, ValueError):
        frappe.throw("Gateway UI login failed; ask a device owner to check the managed credentials")
    frappe.logger("edgez_control").info("ContextForge administrator session opened by ERP user %s", frappe.session.user)
    return {"url":"/contextforge/app/"}


def set_gateway_cookies(response, request=None):
    cookies = getattr(frappe.local, "edgez_gateway_cookies", {})
    if not cookies:
        return
    response.headers["Cache-Control"] = "no-store"
    # The successor BFF keeps the gateway API JWT server-side in its own Redis.
    # Both browser cookies are HttpOnly; the SPA obtains a derived CSRF token
    # through the BFF session endpoint, never the secret cookie itself.
    for key, value in cookies.items():
        response.set_cookie(key, value, max_age=frappe.local.edgez_gateway_cookie_ttl, secure=True, httponly=True,
                            samesite="Strict" if key == "bff_csrf" else "Lax", path="/contextforge/")
    # Remove only legacy gateway cookies issued by our previous native UI.
    for path in ("/contextforge", "/"):
        for key in ("jwt_token", "mcpgateway_csrf_token"):
            response.delete_cookie(key, path=path, secure=True, httponly=True)
