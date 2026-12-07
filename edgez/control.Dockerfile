# Small control-only update over the accepted native ARM64 ERP/HR/CRM runtime.
# Full dependency/frontend rebuilds continue to use edgez/Dockerfile.
FROM ghcr.io/edgez-ai/erpnext:sha-b87d6cdf1a7feebb66c281294bc5be8f43e623f0@sha256:af3933ebfa1e9e1505692eabbbecba65a15bdfbf68b43eb84079c51a4d5e4fcd
ARG VCS_REF
USER root
COPY edgez/contextforge-nginx.py /tmp/contextforge-nginx.py
RUN python3 /tmp/contextforge-nginx.py && rm /tmp/contextforge-nginx.py
USER frappe
LABEL org.opencontainers.image.source="https://github.com/edgez-ai/erpnext" \
      org.opencontainers.image.revision="${VCS_REF}" \
      ai.edgez.erpnext.revision="${VCS_REF}"
COPY --chown=frappe:0 . apps/erpnext/
COPY --chown=frappe:0 edgez/control/ apps/edgez_control/
COPY --chown=frappe:0 edgez/contextforge-app/ apps/edgez_contextforge/
RUN env/bin/pip install --no-deps -e apps/edgez_contextforge \
    && ln -s /home/frappe/frappe-bench/apps/edgez_contextforge/edgez_contextforge/public assets/edgez_contextforge \
    && printf '%s\n' "$VCS_REF" > apps/erpnext/edgez/image-revision
