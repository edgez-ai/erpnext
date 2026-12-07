# EdgeZ Control (prototype)

A Frappe app baked into the reviewed ERP image, installed by the image-owned
migration job. It adds an administrator-only app/page for a separate ContextForge
gateway and the assigned device. It is not an iframe of the privileged agent UI.

System Managers can configure the server-held gateway credential and check its
connection/tool list. ContextForge must be deployed and authenticated separately;
the prototype does not claim that a gateway or ChatGPT plugin already exists.
The internal gateway origin is fixed; browser-provided arbitrary URLs cannot turn
this app into a generic network proxy. Credentials use Frappe Password fields and
are never returned to the browser. Version tracking of secret settings is off.

For device access, the local owner unlocks the existing agent UI once, creates a
five-minute project-bound pairing code, and explicitly chooses whether to allow
that ERP to approve/revoke its own domains. Paste the code and the device's public
TLS trust certificate into this page over HTTPS. The backend verifies the device
certificate/hostname and checks the paired domains include its own ERP hostname.
The long-lived credential is stored encrypted by Frappe; it expires in 90 days and
can be revoked by the device owner. It cannot change global host/cloud grants,
issue additional credentials or read/control other projects. Everyday access uses
the existing ERP account; no duplicate agent password database is created.

`EDGEZ_DEVICE_ORIGIN` is a deployment-owned private HTTPS address on port 9081.
The device owns the shared LAN HTTPS listener and certificate renewal. Neither
that listener nor its private key is put into an ERP project container.
