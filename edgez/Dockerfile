# syntax=docker/dockerfile:1
# Native ARM64 base verified against Docker Hub. The fork source below replaces
# the ERPNext application; the upstream image supplies the matching Frappe/runtime.
FROM frappe/erpnext:v16.62.0@sha256:d906cbcefffbff20fed95ad461cd6b26d04efcf2b3e0c9d5c52e3d31e0e2505d
ARG TARGETARCH
ARG VCS_REF
ARG ERPNEXT_REVISION=76df2a3f07707d8741862b28f2dfa18078763580
ARG SOURCE_URL=https://github.com/edgez-ai/erpnext
LABEL org.opencontainers.image.source="${SOURCE_URL}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      ai.edgez.erpnext.revision="${ERPNEXT_REVISION}" \
      org.opencontainers.image.version="16.62.0-edgez-sweden-0.1.0"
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
p.write_text(s.replace(old, 'proxy_set_header Origin $http_origin;'))
PYCODE
USER frappe
WORKDIR /home/frappe/frappe-bench
RUN test "$TARGETARCH" = arm64
COPY --chown=frappe:0 . apps/erpnext/
COPY --chown=frappe:0 edgez/sweden/ apps/edgez_sweden/
RUN env/bin/pip install --no-deps -e apps/erpnext -e apps/edgez_sweden \
    && cd apps/erpnext && yarn install --frozen-lockfile \
    && cd ../.. \
    && test ! -d sites/assets \
    && ln -s ../assets sites/assets \
    && bench build --app erpnext \
    && printf 'frappe\nerpnext\nedgez_sweden\n' > sites/apps.txt \
    && chmod -R g=u apps/edgez_sweden
