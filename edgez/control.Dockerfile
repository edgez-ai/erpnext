# Small control-only update over the accepted native ARM64 ERP/HR/CRM runtime.
# Full dependency/frontend rebuilds continue to use edgez/Dockerfile.
FROM docker.io/jasonhao123/erpnext:sha-cc8674f8954d499381e9cb0ccae951e155416b03@sha256:9f723784384f0ded841e100b54f22b60b65afdfa338ed81a8307daf09004bd0b
ARG VCS_REF
LABEL org.opencontainers.image.source="https://github.com/edgez-ai/erpnext" \
      org.opencontainers.image.revision="${VCS_REF}" \
      ai.edgez.erpnext.revision="${VCS_REF}"
COPY --chown=frappe:0 . apps/erpnext/
COPY --chown=frappe:0 edgez/control/ apps/edgez_control/
RUN printf '%s\n' "$VCS_REF" > apps/erpnext/edgez/image-revision
