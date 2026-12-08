# syntax=docker/dockerfile:1
# Native ARM64 base verified against Docker Hub. The fork source below replaces
# the ERPNext application; the upstream image supplies the matching Frappe/runtime.
FROM frappe/erpnext:v16.62.0@sha256:d906cbcefffbff20fed95ad461cd6b26d04efcf2b3e0c9d5c52e3d31e0e2505d
ARG TARGETARCH
ARG VCS_REF
USER root
COPY edgez/contextforge-nginx.py /tmp/contextforge-nginx.py
RUN python3 /tmp/contextforge-nginx.py && rm /tmp/contextforge-nginx.py
USER frappe
ARG ERPNEXT_REVISION=76df2a3f07707d8741862b28f2dfa18078763580
ARG SOURCE_URL=https://github.com/edgez-ai/erpnext
LABEL org.opencontainers.image.source="${SOURCE_URL}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      ai.edgez.erpnext.revision="${ERPNEXT_REVISION}" \
      org.opencontainers.image.version="16.62.0-edgez-sweden-hr-crm-0.2.0"
# Keep real browser Origin for socket.io: the upstream fixed site header
# (frontend) otherwise rewrites Origin to https://frontend, failing Frappe's
# origin-vs-host validation on a custom public domain.
USER root
RUN mkdir -p /run/erpnext-secrets && chown 1000:0 /run/erpnext-secrets && chmod 700 /run/erpnext-secrets
RUN python3 - <<'PYCODE'
from pathlib import Path
p = Path('/templates/nginx/frappe.conf.template')
s = p.read_text()
old = 'proxy_set_header Origin $proxy_x_forwarded_proto://${FRAPPE_SITE_NAME_HEADER};'
assert s.count(old) == 1, 'Upstream nginx template changed; review socket.io handling'
s = s.replace(old, 'proxy_set_header Origin $edgez_socket_origin;')
# Browser polling GETs may omit Origin; use only the verified application host
# in that case, preserving a supplied foreign Origin so it remains rejected.
s = 'map $http_origin $edgez_socket_origin {\n    default $http_origin;\n    "" $proxy_x_forwarded_proto://$http_host;\n}\n' + s
p.write_text(s)
PYCODE
USER frappe
WORKDIR /home/frappe/frappe-bench
RUN test "$TARGETARCH" = arm64
COPY --chown=frappe:0 . apps/erpnext/
COPY --chown=frappe:0 edgez/sweden/ apps/edgez_sweden/
COPY --chown=frappe:0 edgez/control/ apps/edgez_control/
COPY --chown=frappe:0 edgez/contextforge-app/ apps/edgez_contextforge/
COPY --chown=frappe:0 edgez/enable-banking/ apps/enable_banking/
RUN python apps/erpnext/edgez/fetch_apps.py \
    && test -s apps/edgez_control/edgez_control/finance-widget.html \
    && printf '%s\n' "$VCS_REF" > apps/erpnext/edgez/image-revision \
    && env/bin/pip install --no-deps -e apps/erpnext -e apps/edgez_sweden -e apps/edgez_control -e apps/edgez_contextforge \
    && env/bin/pip install -e apps/hrms -e apps/crm -e apps/enable_banking \
    && cd apps/erpnext && yarn install --frozen-lockfile \
    && cd ../hrms && yarn install --frozen-lockfile --ignore-scripts \
    && cd frontend && yarn install --frozen-lockfile \
    && cd ../roster && yarn install --frozen-lockfile \
    && cd ../../crm && yarn install --frozen-lockfile --ignore-scripts \
    && cd frontend && yarn install --frozen-lockfile \
    && cd ../../.. \
    && test ! -d sites/assets \
    && ln -s ../assets sites/assets \
    && ln -s /home/frappe/frappe-bench/apps/hrms/hrms/public assets/hrms \
    && ln -s /home/frappe/frappe-bench/apps/crm/crm/public assets/crm \
    && ln -s /home/frappe/frappe-bench/apps/edgez_control/edgez_control/public assets/edgez_control \
    && ln -s /home/frappe/frappe-bench/apps/edgez_contextforge/edgez_contextforge/public assets/edgez_contextforge \
    && ln -s /home/frappe/frappe-bench/apps/enable_banking/enable_banking/public assets/enable_banking \
    && bench build --app erpnext \
    && bench build --app hrms \
    && bench build --app crm \
    && printf 'frappe\nerpnext\nedgez_sweden\nhrms\ncrm\nedgez_control\nedgez_contextforge\nenable_banking\n' > sites/apps.txt \
    && chmod -R g=u apps/edgez_sweden
