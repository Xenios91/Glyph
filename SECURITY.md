# Security Policy

## Supported Versions

We actively monitor and provide security patches for the following versions of **Glyph**. If you are running an unsupported version, we highly recommend upgrading to the latest release to ensure your environment remains secure.

| Version | Supported          |
| ------- | ------------------ |
| **0.5.0** | :white_check_mark: |
| **0.4.1** | :white_check_mark: |
| **0.4.0** | :white_check_mark: |
| **0.3.x** | :white_check_mark: |
| < 0.1.0   | :x:                |

---

## Reporting a Vulnerability

We take the security of our tools seriously. If you believe you have found a security vulnerability in **Glyph**, please follow the steps below to report it responsibly.

### How to Report
**Do not open a public GitHub issue** for security vulnerabilities. Instead, please report them via one of the following methods:

* **GitHub Private Reporting:** Use the [Private Vulnerability Reporting](https://github.com/xenios91/glyph/security/advisories/new) feature on this repository.
* **Email:** Send a detailed report to the maintainer via the contact information on the **xenios91** profile.

### What to Include
To help us triage the issue quickly, please include:
* A detailed description of the vulnerability.
* Steps to reproduce the issue (proof-of-concept code or scripts are highly encouraged).
* An assessment of the potential impact.

### Our Process
* **Acknowledgement:** You can expect an initial response within **72 hours** of your report.
* **Updates:** We will provide progress updates at least once a week while the issue is being investigated.
* **Public Disclosure:** Once a fix is verified and released, we will coordinate a public disclosure/security advisory. We kindly ask that you refrain from disclosing the vulnerability publicly until a patch has been made available.

---

## SSRF Protection for the LLM Analysis Endpoint

The LLM-assisted analysis feature (`POST /api/v1/dangerous-functions/llm-analysis`) sends scan findings to a user-configured, OpenAI-compatible chat completions endpoint. Because that endpoint is user-controlled, a naive implementation would be an SSRF oracle: an attacker could point it at internal services or the cloud metadata endpoint and read (or at least probe) responses through the error surface.

Glyph therefore validates the configured endpoint against a shared SSRF guard ([`app/utils/ssrf_guard.py`](app/utils/ssrf_guard.py)) **before** any request is made. The guard resolves the host and rejects any address that is not a public, routable address. A rejected endpoint is reported as a proper `503` with error code `LLM_ENDPOINT_BLOCKED` *before* the streaming response is created (no mid-stream failure, no partial response).

### Local LLM carve-out

Local LLM runtimes (the default `base_url` is `http://localhost:11434` for Ollama) must remain usable, so the LLM path opts into a **local carve-out** (`allow_local=True`) on the guard. The carve-out is opt-in and scoped to the LLM path only; every other caller of the shared guard remains strictly public-only.

**Permitted for the LLM endpoint:**

- Loopback: `127.0.0.0/8` and `::1`
- The hostname `localhost` (any port)
- RFC1918 private LAN: `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`

**Still blocked (returns `503` `LLM_ENDPOINT_BLOCKED`):**

- Link-local `169.254.0.0/16` — including the cloud metadata endpoint `169.254.169.254` (kept blocked to prevent SSRF-to-metadata)
- All other non-public / reserved / unspecified addresses (e.g. `0.0.0.0`, `::`)
- Anything that would otherwise trip the guard

The carve-out deliberately does **not** cover link-local, CGNAT (`100.64.0.0/10`), or unspecified addresses, so the metadata endpoint and other sensitive local ranges remain inaccessible even from the LLM path.

---

## Production Startup Guards

When `GLYPH_ENV=production`, Glyph validates security-critical settings at startup ([`app/config/settings.py`](app/config/settings.py), `_validate_production_settings`) and **refuses to start** (`RuntimeError`) if any of the following hold:

- `jwt_secret_key` is the default value or shorter than 32 characters
- `secret_cipher_key` is the default value
- `auth_enabled` is `false`

### `use_https=false` — documented, non-fatal warning

`use_https=false` in production is an **intentionally non-fatal** guard: the app logs a **CRITICAL** message and continues to start. This is a deliberate, acknowledged risk accepted by the maintainers (v0.5.0 review, item 7).

**Impact:** session/JWT cookies are sent without the `Secure` flag and the `Strict-Transport-Security` header is absent, so credentials can be exposed on unencrypted connections.

**Why not fail-fast:** some production deployments (e.g. behind a non-TLS internal proxy or for local-network lab use) cannot set `use_https=true`, and a hard startup failure would block those legitimate setups.

**Operator action:** set `GLYPH_USE_HTTPS=true` (or `use_https: true` in `config.yml`) whenever the deployment is reachable over TLS, including behind a TLS-terminating reverse proxy. Monitor for the CRITICAL log line `use_https is False in production!` in production logs and treat its presence as a configuration review item.

---

## Accepted Risks

### `style-src-attr 'unsafe-inline'` in the app CSP

The app's Content-Security-Policy ([`app/core/middleware.py`](app/core/middleware.py), `CSP_HEADER`) keeps `style-src-attr 'self' 'unsafe-inline'`. Inline *styles* cannot execute code, so this is a much smaller risk than inline scripts — but in the presence of any other XSS it could enable CSS-based exfiltration or UI-overlay attacks.

**Accepted by maintainer 2026-12-17 (v0.5.0 review, item 17):** the carve-out is retained because a handful of UI code paths still inject inline `style=""` attributes via `innerHTML` (similarity-dashboard table rows, markdown table alignment, the status-bar tooltip, and the call-graph tooltip). Removing `'unsafe-inline'` requires migrating those sites to CSS classes / DOM `style` writes and a UI regression pass; it is tracked as follow-up work rather than a release blocker.

**Planned remediation:** migrate the remaining inline-attribute styles to CSS classes or `element.style` property writes (which are not governed by `style-src-attr`) and then change the directive to `style-src-attr 'self'`.
