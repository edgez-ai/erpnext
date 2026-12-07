# EdgeZ ERPNext fork

Based on upstream `frappe/erpnext` v16.62.0, commit
`76df2a3f07707d8741862b28f2dfa18078763580`. Fork owner: `edgez-ai`.
The fork's source is copied into the ARM64 runtime image and rebuilt; Python
changes and frontend assets come from this checkout, not a floating upstream branch.
The matching official ERPNext image supplies the Frappe framework and runtime.
The base is pinned by ARM64 digest in `edgez/Dockerfile`.

## Build and publish

Run `.github/workflows/edgez-arm64.yml` against the reviewed branch/commit. It
uses GitHub's native `ubuntu-24.04-arm` runner, runs Sweden exporter tests,
builds/inspects the architecture, checks imports, and uploads a Docker image
archive plus SHA-256 checksum. `publish=false` by default. Explicitly select
`publish=true` to publish `docker.io/jasonhao123/erpnext:sha-<full commit SHA>`
using the organization's existing Docker Hub publisher. Use the resulting
registry digest for deployments. Organization GHCR visibility policy is unchanged. No `latest` tag is produced. No device is deployed.

For a local native ARM64 build from the fork root:

```sh
docker buildx build --platform linux/arm64 --load -f edgez/Dockerfile \
  --build-arg VCS_REF="$(git rev-parse HEAD)" -t edgez-local/erpnext:dev .
```

This is a standard Docker/Compose image pipeline. The CI also starts an
isolated MariaDB/Redis stack, installs ERPNext and this app, and checks the web
ping endpoint before publishing. The Invoice System template consumes this
image from a real `edge/erpnext` submodule and its declarative infra definition.
The updated EdgeZ `isolatedStackV1` contract preserves shared volumes, service
DNS and one-shot dependencies, while `managedDomainsV1` reconciles the frontend
route without bypassing local agent approval. See the template edge guide for
resource limits, source commit pinning, domain policy and runtime acceptance.

## Sweden app

The image includes `edgez/sweden` as the independent `edgez_sweden` Frappe app.
Install after ERPNext with `bench --site frontend install-app edgez_sweden`.
Installation adds fields and a print format; it never creates or rewrites a
company, accounts, tax rates, invoices or posted ledger entries.

Create a company using Sweden, SEK and the **upstream BAS 2024 chart with account
numbers** in ERPNext's setup wizard. The complete chart is maintained upstream
at `erpnext/accounts/doctype/account/chart_of_accounts/verified/se_kontoplan_BAS_2024_with_account_number.json`.
This is explicitly BAS 2024, not a claim that the 2026 BAS chart has been imported.
Compare the company's accounts with the current BAS chart before first posting.
Existing companies can retain their chart; setup checks real active numbered
accounts 2611, 2621, 2631 and 2641 rather than inventing accounts.

As an Accounts Manager call `edgez_sweden.setup.configure_company(company)`
(e.g. `bench --site frontend execute edgez_sweden.setup.configure_company
--kwargs '{"company":"Your Swedish Company"}'`). It creates company-scoped,
nondefault templates; reruns preserve existing templates. Review any existing
same-named templates. Tax account types must permit ERPNext tax rows.

- Sales: choose `SE Domestic VAT - <abbr>`. Assign `SE VAT 25%`, `SE VAT 12%` or
  `SE VAT 6%` Item Tax Template to **each line**. All three header VAT rows retain
  their matching statutory rates; ERPNext's item mappings calculate mixed-rate invoices against separate
  BAS VAT accounts. These templates assume prices excluding VAT.
- Purchases: nondefault input VAT templates 25%, 12%, 6% post to 2641. They apply
  only to fully deductible ordinary domestic input VAT; review deductibility and
  mixed-rate purchases explicitly. No deduction decisions are inferred.
- Set Company VAT ID, organization number, seller and customer addresses, and
  each invoice's supply date. Enable `Enable EdgeZ Sweden domestic invoice checks`
  on Company only after setup/review. Use `EdgeZ Swedish Invoice` Print Format.
  The hook rejects unsupported foreign-currency/cross-border/exempt/reverse-charge,
  POS and additional-invoice-discount cases rather than printing an incomplete
  domestic VAT invoice. Credit invoices must reference the original invoice.
  Ordinary item discounts use ERPNext net rates. The print shows invoice number,
  dates, seller/buyer identity/address, items/quantities, net prices, VAT bases and
  amounts per rate, total, and original reference for credit invoices.

Rates are explicit categories, never inferred from an item name or applied
retroactively. In particular food normally changed from 12% to 6% on 2026-04-01;
restaurant services remain 12%. The operator must assign the correct category
and date. There are no bank, Skatteverket, VAT-return filing, Peppol or e-invoice
integrations in this version. No claim of statutory certification is made.

## SIE 4i transaction export

Logged-in Accounts Managers with Company read and GL Entry read permission can
GET `/api/method/edgez_sweden.api.export_sie?company=<urlencoded company>&from_date=2026-01-01&to_date=2026-12-31`.
The endpoint produces a `.si` download from company-scoped GL entries in SEK.
It is **SIE 4i**, labelled `#SIETYP 4` as required, with vouchers only, not a
complete annual SIE 4E file (no annual/monthly/opening/closing balances).

It preserves debit-positive/credit-negative amounts and cancellation/reversal
rows; groups vouchers by posting date/type/reference, and refuses unbalanced
vouchers, missing/duplicate BAS numbers, more than two decimals, control text,
ambiguous backslashes and text not representable in CP437. It emits cost center
and project dimensions; sites with custom Accounting Dimensions and periods
containing opening entries are explicitly rejected. Voucher identifiers remain
in descriptions; importing software assigns series/numbers as allowed for 4i.
It exports the company's full ledger within the requested period; it does not
apply account-level user filters to create a misleading subset. Accounts Manager
is therefore a full-company-ledger export capability subject to Company access.

This is a **read-only repeatable export**, not a delivery ledger: reimporting the
same period can duplicate entries. Track the date range/hash and reconcile in the
receiving system. The file is unencrypted financial data. No data is sent to SIE
or a bank. Validate non-production fixtures with the SIE test service and the
actual recipient before using the exporter for bookkeeping transfer.

## Sources and validation boundary

- [Official ERPNext charts](https://docs.frappe.io/erpnext/regional-chart-of-accounts)
- [Current BAS charts](https://www.bas.se/kontoplaner/)
- [Skatteverket VAT rates](https://www.skatteverket.se/foretag/moms/saljavarorochtjanster/momssatserochundantagfranmoms.4.58d555751259e4d66168000409.html)
- [Skatteverket invoice requirements](https://www.skatteverket.se/foretag/moms/saljavarorochtjanster/momslagensregleromfakturering.4.58d555751259e4d66168000403.html)
- [SIE types and specification](https://sie.se/format/), English SIE 4C specification,
  2025-08-06, sections 5–6 and #VER/#TRANS. CP437, not UTF-8.

Sources checked 2026-12-06. Unit tests cover serializer failures and amounts;
the image workflow validates actual MariaDB/Frappe site bootstrap. Full
business integration (mixed-rate posting and credits), rendered invoice PDF,
recipient SIE acceptance and the actual Jetson route still require separate
verification. Passing serializer/domain tests do not claim those checks ran.

## HR and CRM in the image

The image also contains official HRMS 16.60.2 and Frappe CRM 16.7.0, compatible
with the pinned v16 runtime. `edgez/apps.lock.json` fixes each official source
commit and archive SHA-256; `fetch_apps.py` verifies them during Docker build.
Python dependencies, Desk assets and both apps' frontend bundles are built into
the ARM64 image. No app is fetched or compiled on the Jetson.

The template's create-site job invokes the image-owned `edgez/site_apps.py`.
Fresh sites install the baked apps. Existing initialized sites enter maintenance,
retain a database/files backup, install missing apps and migrate before starting
application workers. The image revision marker makes a repeat run a check;
failures retain maintenance and the backup. Retry the same reviewed image to
resume a failed upgrade; a different image is rejected until the prior upgrade
is finished or restored. Stop frontend, backend, websocket, workers and scheduler
before upgrading an existing deployment. Keep database and Redis volumes.

After upgrade, HR appears in the app launcher/People workspace; CRM is at `/crm`.
Existing Frappe permissions remain authoritative. No new staff account, payroll
transaction, Swedish payroll rules or bank/tax service connection is configured.
The disposable ARM64 CI upgrades a company with its full BAS chart and checks
HRMS/CRM doctypes, retained accounts, backup and a repeat run before publishing.
