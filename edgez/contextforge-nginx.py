"""Install the same-origin, ERP-session-gated native gateway UI route."""
from pathlib import Path

p = Path('/templates/nginx/frappe.conf.template')
s = p.read_text()
assert 'location ^~ /contextforge/' not in s
maps = '''# Only gateway cookies reach the gateway; ERP/Appwrite cookies stay outside.
map $http_upgrade $edgez_contextforge_connection { default upgrade; "" close; }
map $cookie_sid $edgez_erp_cookie { default "sid=$cookie_sid"; "" ""; }
map $http_cookie $edgez_gateway_cookie {
    default "bff_sid=$cookie_bff_sid; bff_csrf=$cookie_bff_csrf";
}
'''
locations = '''
    # Docker DNS is resolved at request time: gateway downtime cannot stop ERP nginx.
    resolver 127.0.0.11 valid=30s ipv6=off;
    location = /contextforge { return 302 /desk/contextforge; }
    location = /contextforge/admin { return 302 /desk/contextforge; }
    location = /contextforge/admin/ { return 302 /desk/contextforge; }
    location ^~ /contextforge/ {
        auth_request /_edgez_contextforge_authorize;
        set $edgez_contextforge_backend contextforge-ui:3000;
        rewrite ^/contextforge(/.*)$ $1 break;
        proxy_pass http://$edgez_contextforge_backend;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Proto $proxy_x_forwarded_proto;
        proxy_set_header X-Forwarded-Prefix /contextforge;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header Cookie $edgez_gateway_cookie;
        proxy_set_header Authorization "";
        proxy_set_header X-Authenticated-User "";
        proxy_set_header X-Forwarded-User "";
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $edgez_contextforge_connection;
        proxy_buffering off;
        proxy_read_timeout 120s;
        proxy_cookie_path ~^/(.*)$ /contextforge/$1;
        proxy_redirect ~^(/.*)$ /contextforge$1;
        add_header X-Frame-Options SAMEORIGIN always;
        add_header Content-Security-Policy "frame-ancestors 'self'; object-src 'none'; base-uri 'self'" always;
    }
    location = /_edgez_contextforge_authorize {
        internal;
        proxy_pass http://backend-server/api/method/edgez_control.api.authorize_contextforge;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header Cookie $edgez_erp_cookie;
        proxy_set_header Authorization "";
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $proxy_x_forwarded_proto;
        proxy_set_header X-Frappe-Site-Name ${FRAPPE_SITE_NAME_HEADER};
    }
'''
anchor='\tlocation /assets {'
assert s.count(anchor)==1,'Review upstream nginx template before routing gateway UI'
s=s.replace(anchor,locations+'\n'+anchor)
p.write_text(maps+s)
