# HTTPS in the office network

OpenBüro is reached over HTTPS, even inside the office: passwords, two-factor codes and
client documents never cross the network in plain text, and the session cookie is only
ever sent over HTTPS.

The `caddy` service in `docker-compose.yml` does this with **its own small certificate
authority (CA)**. It needs no domain name, no internet access and no certificate
purchase. You install the CA's root certificate once on every office device. After that,
browsers trust OpenBüro like any other site, and Caddy renews the server certificate by
itself.

```
office PC / phone ──HTTPS──▶ caddy (:443, certificate from the local CA) ──▶ api (:8000, not published)
```

## 1. Choose the address

People open OpenBüro at a name such as **`openburo.internal`**. `.internal` is reserved
for private networks and is never used on the internet.

Make the name point to the server, using one of these:
- **Office router (recommended):** most routers have a "local DNS", "DNS host" or
  "static DNS" setting. Add `openburo.internal` with the server's IP address, for
  example `192.168.1.20`. Give the server a fixed IP address in the router (DHCP
  reservation).
- **Hosts file on each computer:** add `192.168.1.20  openburo.internal`. On Windows the
  file is `C:\Windows\System32\drivers\etc\hosts`; on macOS and Linux it is `/etc/hosts`.
  Phones cannot do this, so use the router or an IP address for them.
- **IP address only:** works without any DNS. Set both variables below.

In `.env`:

```bash
OPENBURO_SITE_ADDRESS=openburo.internal
# Also reachable by IP address:
# OPENBURO_SITE_ADDRESS=openburo.internal, 192.168.1.20
# OPENBURO_TLS_DEFAULT_NAME=192.168.1.20
```

`OPENBURO_TLS_DEFAULT_NAME` tells Caddy which certificate to show to a browser that
connects by IP address, because such a browser does not send a name.

## 2. Start

```bash
docker compose up -d
```

On first start Caddy creates the CA and the server certificate. The CA lives in the
`caddy-data` volume.

## 3. Export the root certificate

```bash
scripts/export-root-cert.sh            # writes openburo-root.crt and prints its fingerprint
```

Copy `openburo-root.crt` to the office devices, for example on a USB stick or a shared
folder. It is a **public** certificate and contains no secret. Write down the SHA-256
fingerprint the script prints. Before trusting the certificate on a device, check that
the device shows the same fingerprint. That way, nobody can slip in another certificate.

## 4. Trust it on every device

| Device | Steps |
|---|---|
| **Windows** (Edge, Chrome) | Double-click the file → *Install Certificate* → *Local Machine* → *Place all certificates in the following store* → **Trusted Root Certification Authorities**. Or, as administrator: `certutil -addstore -f ROOT openburo-root.crt` |
| **macOS** (Safari, Chrome) | `sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain openburo-root.crt` (or open it in *Keychain Access* → System → set *When using this certificate* to *Always Trust*) |
| **Linux** (Debian, Ubuntu) | `sudo cp openburo-root.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates`. Chrome on Linux has its own store: `certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n OpenBuro -i openburo-root.crt` (package `libnss3-tools`) |
| **Firefox** (any system) | Usually uses the system store. If it still warns: *Settings → Privacy & Security → Certificates → View Certificates → Authorities → Import*, then tick *Trust this CA to identify websites* |
| **iPhone / iPad** | Send the file to the device (AirDrop or e-mail) → *Settings → Profile Downloaded → Install*. Then *Settings → General → About → Certificate Trust Settings* → turn on full trust for "Caddy Local Authority" |
| **Android** | *Settings → Security → More security settings → Encryption & credentials → Install a certificate → CA certificate* (the menu names differ by manufacturer) |

Then open `https://openburo.internal`. The browser shows a padlock and no warning, and the
first visit leads to the setup page.

## 5. Keep it safe

- **The CA's private key is in the `caddy-data` volume.** Whoever has it can make
  certificates that every office device trusts. Back the volume up together with the
  database, and keep the backup as private as client files.
- **Lifetimes:**
  - the root certificate is valid for 10 years;
  - Caddy renews the server certificate automatically;
  - if the `caddy-data` volume is lost, Caddy makes a new CA, and you repeat steps 3–4.
- **Ports:** open ports 443 and 80 (80 only redirects to HTTPS) to the office network
  only. **Do not forward them from the internet in the router.** Remote access (VPN) is
  a separate topic.
- **No direct access to the app:** the `api` container is not published on the host;
  only Caddy reaches it. That is why OpenBüro can trust the client address Caddy
  forwards, which login rate limits use. HSTS keeps browsers on HTTPS once they have
  seen it.

## Troubleshooting

| Symptom | Cause |
|---|---|
| "Your connection is not private" / `NET::ERR_CERT_AUTHORITY_INVALID` | The root certificate is not installed on this device, or not as a *root/authority* certificate (step 4) |
| `ERR_NAME_NOT_RESOLVED` | The name does not point to the server (step 1); try the IP address |
| Works by name, not by IP (`ERR_SSL_PROTOCOL_ERROR`) | The IP is missing from `OPENBURO_SITE_ADDRESS`, or `OPENBURO_TLS_DEFAULT_NAME` is not the IP |
| Login form says "cross-site request refused" | The page was opened at a different address than the one the form posts to, e.g. through another proxy. Use the address from step 1. |
| Logged out right after logging in | The page was opened over plain HTTP: the cookie is HTTPS-only. Use `https://`. |

Check that Caddy is running and has its certificates:
```bash
docker compose ps caddy
docker compose logs caddy | grep -i certificate
```
