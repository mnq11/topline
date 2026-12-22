# Deploying Topline on Vercel

**Read this first.** Vercel runs serverless functions. Their disk is read-only except `/tmp`, and `/tmp` is
wiped whenever Vercel recycles an instance (and each instance has its own copy). Topline stores everything in
SQLite, so on Vercel:

* data written by users (orders, invoices, customers, stock changes) **is lost** when the instance is recycled;
* two instances running at the same time do **not** share data;
* the background jobs (scheduled backups, notification outbox) do **not** run.

That makes this deployment right for a **preview / demo / design review**, and wrong for real orders.
For real use, host the same code with a persistent disk (see the `Dockerfile`: Railway, Fly.io, Render, a VPS),
or move the database to a hosted one (Postgres) first.

## What is in the repo for Vercel

| File | Purpose |
|------|---------|
| `api/index.py` | WSGI entry point; adapts the normal request handler to a serverless function and builds the database in `/tmp` on a cold start |
| `vercel.json` | sends every URL to that function (30 s limit, 1 GB memory) |
| `.vercelignore` | keeps tests, docs and tools out of the deployment |
| `.python-version` | Python 3.12 |

No `requirements.txt` is needed: the server uses only the Python standard library.

## Steps

1. In Vercel: **Add New -> Project**, import `mnq11/topline`. Framework preset: **Other** (the `Dockerfile` makes Vercel auto-select "Container", which fails; `vercel.json` sets `framework` to `null`). Leave build and output settings empty.
2. Under **Environment Variables** choose one of:

   **A. Demo / preview** (demo accounts with the passwords published in the README; anyone with the URL can log in):

   | Name | Value |
   |------|-------|
   | `TOPLINE_DEMO` | `1` |

   **B. Production mode** (secure cookies, no demo accounts, one admin created on each cold start):

   | Name | Value |
   |------|-------|
   | `TOPLINE_ADMIN_EMAIL` | the admin's email |
   | `TOPLINE_ADMIN_PASSWORD` | 12 or more characters |

   Optional: `TOPLINE_COMPANY_*`, SMTP / WhatsApp settings as in the README.
3. Deploy. Open `https://<project>.vercel.app/readyz`; it should answer `{"status":"ready",...}`.
   A `503` page with a message means a required variable is missing.
4. The public landing page is at `/` and the system at `/app`.

## Limits of the serverless setup

* Request bodies larger than 4.5 MB are refused by Vercel (price-list and catalogue imports must stay under that).
* Uploaded files, generated backups and exports are written to `/tmp` and disappear with it.
* The first request after idle takes about a second longer (database rebuild).
* Not verified on Vercel itself from this repository: the entry point was tested locally through a WSGI server in both
  modes (landing, static files, images, login, secure cookie, API errors).
