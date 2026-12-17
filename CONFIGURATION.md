# Environment configuration

Backend settings are read in `backend/config.py`. Copy `backend/.env.example` to
`backend/.env` for local development. The backend loads that file at startup;
process environment variables take precedence. The frontend uses Vite's native
`.env` support: copy `frontend/.env.example` to `frontend/.env`. Neither real
`.env` file belongs in Git. Keep production secrets in the hosting provider's
secret store, not in a deployed file or a `VITE_` variable.

Restart the backend after changing its settings. Rebuild and redeploy the
frontend after changing a `VITE_` setting because those values are embedded in
the public JavaScript bundle. Use separate values for local, staging, and
production deployments.

| Backend variable | Local default | Staging and production |
| --- | --- | --- |
| `CYBERPLATFORM_ENV` | `development` | Set to `staging` or `production`. |
| `CYBERPLATFORM_CORS_ORIGINS` | `http://localhost:5173` | Comma-separated frontend HTTP(S) origins. Required explicitly in production. No localhost origins in production. |
| `CYBERPLATFORM_JWT_SECRET` | Random secret for this process | At least 32 characters, required in staging and production. Use the same secret on all workers. Store and rotate it through the secret manager; rotation signs out existing users. |
| `CYBERPLATFORM_DATABASE_PATH` | `backend/app.db` | Absolute SQLite file path on persistent storage, required outside the checkout in production. Provision its parent directory. |
| `CYBERPLATFORM_LOG_DIR` | `backend/logs/sessions` | Absolute directory for terminal logs, required outside the checkout in production. Protect it as user data and back it up or set retention. |
| `CYBERPLATFORM_RUNTIME_LOCK_FILE` | Next to the SQLite database | Optional absolute lock-file path on storage shared by backend processes on one host. |
| `WEB_CONCURRENCY` | Unset | If your process manager sets it, it must be `1`. |
| `UVICORN_WORKERS` | Unset | If set, it must be `1`. |
| `CYBERPLATFORM_SMTP_HOST` | Unset | Optional SMTP host for contact reports. |
| `CYBERPLATFORM_SMTP_PORT` | `587` for STARTTLS, `465` for SSL | Optional integer port from 1 to 65535. |
| `CYBERPLATFORM_SMTP_SECURITY` | `starttls` | `starttls` or `ssl`. |
| `CYBERPLATFORM_SMTP_USERNAME` | Unset | Optional login; set together with the password. |
| `CYBERPLATFORM_SMTP_PASSWORD` | Unset | Optional secret; set together with the username. |
| `CYBERPLATFORM_CONTACT_FROM` | Unset | Required with host and recipient to enable the contact form. |
| `CYBERPLATFORM_CONTACT_TO` | Unset | Required with host and sender to enable the contact form. |

| Frontend variable | Local default | Hosted build |
| --- | --- | --- |
| `VITE_BACKEND_URL` | `http://localhost:8000` | Required HTTP(S) API origin. Use HTTPS so WebSocket connections use WSS. |
| `VITE_ADS_ENABLED` | `false` | `true` or `false`. |
| `VITE_ADSENSE_CLIENT` | Unset | Public publisher ID when ads are enabled. |
| `VITE_ADSENSE_SLOT` | Unset | Public display ad slot when ads are enabled. |

The backend rejects invalid settings during import, before serving requests.
In production it also rejects missing durable database and log paths, missing or
short signing secrets, and missing or local CORS origins. SMTP can remain
unconfigured; the contact endpoint then returns a temporary-unavailable error.
The frontend validates its public settings when it starts in the browser.

Session and game rules are stored with each scenario or session. Sandbox display
preferences are stored per user in browser storage. These values are separate
from the process-wide environment settings listed here.

Database schema migration and storage checks are handled by CYB-102 and CYB-116;
secret provisioning and rotation are tracked in CYB-46. The deployment workflow
is tracked in CYB-115 and CYB-117.
