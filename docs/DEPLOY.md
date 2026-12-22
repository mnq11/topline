# Deploying Topline

Topline is one Python process (standard library only) plus one SQLite file. That is enough for one warehouse's
ordering, invoicing and accounting load; see "When to move to PostgreSQL" below.

## Production mode

Set `TOPLINE_PRODUCTION=1`. The server then:

- refuses to start if `TOPLINE_DEMO=1`, `TOPLINE_DEV=1`, or the database holds `@topline.test` demo accounts;
- needs `TOPLINE_ADMIN_EMAIL` and `TOPLINE_ADMIN_PASSWORD` (12+ characters) on the first start to create the first admin;
- sends `Secure` session cookies, HSTS, a strict Content-Security-Policy, `X-Frame-Options: DENY`, `Referrer-Policy`;
- hides the demo-login buttons and every development endpoint;
- makes a database backup every 24 h (see below);
- limits each client to `TOPLINE_RATE_PER_MIN` API calls a minute (600).

| Variable | Meaning |
|---|---|
| `TOPLINE_PRODUCTION` | `1` = production mode |
| `TOPLINE_DB` | database file (put it on a persistent disk) |
| `HOST`, `PORT` | listen address (`0.0.0.0` inside a container) |
| `TOPLINE_BASE_URL` | public address, used in e-mailed links, e.g. `https://orders.example.co.uk` |
| `TOPLINE_TRUST_PROXY` | `1` only behind a reverse proxy that sets `X-Forwarded-For/Proto`; enables the http to https redirect and real client IPs |
| `TOPLINE_TLS_CERT`, `TOPLINE_TLS_KEY` | serve HTTPS directly (a reverse proxy such as Caddy or nginx is the easier route) |
| `TOPLINE_ADMIN_EMAIL`, `TOPLINE_ADMIN_PASSWORD` | first admin (first start only) |
| `TOPLINE_BACKUP_DIR`, `TOPLINE_BACKUP_KEEP`, `TOPLINE_BACKUP_HOURS` | backups: folder, how many to keep (14), interval (24; 0 = off) |
| `TOPLINE_SMTP_HOST/PORT/USER/PASSWORD/FROM/SECURITY` | outgoing e-mail (`SECURITY` = `starttls` (default), `ssl` or `none`) |
| `TOPLINE_WHATSAPP_TOKEN`, `_PHONE_ID`, `_TEMPLATE`, `_LANG` | WhatsApp Business Cloud API (sending notifications) |
| `TOPLINE_WHATSAPP_VERIFY_TOKEN`, `TOPLINE_WHATSAPP_APP_SECRET` | WhatsApp inbound orders: the webhook URL is `https://<domain>/api/v1/webhooks/whatsapp`; the app secret is used to verify Meta's signature. Without it, inbound messages are rejected outside dev mode |

Secrets live only in environment variables (or the `.env` file read by docker compose). Never commit them.

## Option A: Docker + Caddy (automatic HTTPS)

1. Point your domain's DNS at the server.
2. Create `.env` next to `docker-compose.yml`:
   `TOPLINE_DOMAIN=orders.example.co.uk`, `TOPLINE_ADMIN_EMAIL=...`, `TOPLINE_ADMIN_PASSWORD=...` (+ SMTP/WhatsApp if wanted).
3. `docker compose up -d --build`. Sign in, then change the admin password and fill in Settings (company name, address, VAT number).

The image has not been built in the environment where this project was written; run step 3 once and read the logs.

## Option B: plain server (systemd) + nginx or Caddy

```
[Service]
User=topline
WorkingDirectory=/opt/topline
EnvironmentFile=/etc/topline.env
ExecStart=/usr/bin/python3 server/app.py
Restart=always
```

Put `TOPLINE_PRODUCTION=1`, `TOPLINE_TRUST_PROXY=1`, `HOST=127.0.0.1` and the other variables in `/etc/topline.env`
(`chmod 600`). A Caddy reverse proxy is one line: `orders.example.co.uk { reverse_proxy 127.0.0.1:8080 }`.

## Health checks

`/healthz` answers while the process is up. `/readyz` also checks the database and returns 503 if it does not answer.

## Backups and restore

Backups are consistent copies made while the system runs (SQLite's online backup, integrity-checked, oldest pruned).
Admin -> System & security -> Backups shows them and can take one now. The same from a shell:

```
python server/backup.py              # make one
python server/backup.py --list
python server/backup.py --restore topline-20260101-020000.db   # stop the server first
```

A backup on the same disk does not protect against losing the disk. Copy the backup folder somewhere else every day
(`rclone`, `rsync`, your cloud provider's snapshots). Test a restore once before you need it.

## Audit log

Admin -> System & security -> Audit log lists who did what and when (invoices, payments, stock, accounts, logins that
reset passwords, backups...). Filter by action prefix or text, export to CSV. Entries are never edited by the application.

## When to move to PostgreSQL

SQLite with WAL handles many concurrent readers and one writer at a time. Typical wholesale volume (hundreds of orders
a day) is comfortable. Move to PostgreSQL when you need several application servers, or a database that other tools
write to. All SQL is in the service modules (`server/*.py`) behind `db.py`, with versioned migrations, so the move is a
contained piece of work, not a rewrite.

## Before going live

- [ ] Strong admin password; second admin as a spare
- [ ] HTTPS working and `Secure` cookie shown in the browser
- [ ] Company name, address, VAT number, VAT rates confirmed with your accountant
- [ ] Real prices imported; real opening stock received (with batches and expiry)
- [ ] SMTP tested (Outbox -> "Send test email to me")
- [ ] A backup copied off the server and a restore tested

## Integrations

- **API keys** (Connections → API keys): `Authorization: Bearer tpk_...`. Scope `bi` reads `/api/v1/bi/{sales_lines|invoices|payments|inventory|customers|bills}?since=YYYY-MM-DD&format=csv` (Power BI: Get data → Web → advanced → add the header; Excel: Data → From Web). Scope `ingest` accepts `POST /api/v1/ingest/temperature` with `{"zone":"Chiller","temp_c":3.4}` or `{"readings":[...]}` (up to 100). Keys are stored as SHA-256 only. Revoke unused keys.
- **Install as an app:** open the site over HTTPS (or localhost) and use the browser's "Install" / "Add to Home screen". The page code is cached for offline start-up; data is never cached.
- **Import wizards** (Connections → Import data): customers, suppliers and opening stock from CSV; every row is checked before anything is saved.

