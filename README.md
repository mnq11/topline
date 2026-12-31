# Topline — wholesale ordering and operations platform (development build)

Topline Wholesale Group Ltd (Birmingham, UK). Python 3 standard library only + SQLite (WAL) + a vanilla JavaScript front-end. No installs, no build step.
GBP, UK VAT, Arabic (RTL, default) and English, responsive, installable as an app (PWA).

## Run

```
python server/app.py          # or run.bat (Windows) / ./run.sh (macOS, Linux)
```

Open the address the server prints (http://localhost:8080, or the nearest free port above it if 8080 is busy or blocked, e.g. WinError 10013 on Windows). `/` is the public front page of the company; the ordering system itself is at `/app` (its login button is on the front page). The first start creates `data/topline.db`, loads the catalogue (157 products with photos) and demo data.

| Role | Email | Password |
|---|---|---|
| Admin | admin@topline.test | Admin123! |
| Distributor | dist1@topline.test / dist2@topline.test | Dist123! |
| Customer | cust1@topline.test … cust4@topline.test | Cust123! (cust3 is pending approval) |
| Warehouse keeper | wh1@topline.test | Wh123! |
| Accountant | acc1@topline.test | Acc123! |
| Driver | drv1@topline.test | Drv123! |

These are demo logins for a development run only. Reset demo data: Settings → Development tools (admin), or `python server/seed.py --reset`.
Tests: `python -m unittest discover -s tests` (280 tests).

Environment variables are listed in **docs/DEPLOY.md** (production mode, HTTPS, backups, SMTP, WhatsApp, health checks, Docker/Caddy).
Do not expose a development run to the internet.

## What is built

**Sales and stock**
- Catalogue with per-account prices (base < role rule < account rule, quantity tiers, validity dates), hidden products, printable catalogue, CSV export, Excel price template and import.
- Orders = hard stock **reservation** for 7 days; a shortfall becomes a **backorder** served first-in-first-out. Convert to an invoice before expiry.
- Batches and expiry (FEFO), expiry alerts, write-off, multiple warehouses and transfers, minimum levels, full movement ledger.
- Invoices, partial payments, credit notes (returns, VAT reversed, restock), customer statements, credit limits, receivables ageing, sales reports.
- Cash-and-carry **POS**: shifts with counted cash, barcode scan, cash/card/mixed, receipt, same invoice and ledger path as other sales.
- **WhatsApp orders**: webhook stores customer messages and reads product lines with plain rules (no AI service); staff confirm each one.
- **CRM** (leads, tasks, customers gone quiet) and **support tickets** with SLA timers.

**Purchasing, costs, accounting**
- Suppliers, purchase orders, partial receipts, supplier bills and payments, payables ageing.
- Container landed cost (freight, duty, clearance spread by value or quantity) and margins.
- Double-entry ledger posted automatically, trial balance, P&L, balance sheet, UK **VAT return** (9 boxes), bank statement import and matching, period lock, manual journals.
- **13-week cash-flow forecast** from receivables, payables, salaries and planned items.

**Operations**
- Deliveries, drivers, route sheets, proof of delivery; **fleet** (mileage, fuel, service dates) and **maintenance** work orders for assets.
- Warehouse operations: barcodes, pick lists, exceptions, stocktakes, replenishment suggestions.
- **Quality and cold chain**: storage zones, temperature logs with automatic non-conformances, batch trace, recall, HACCP records.
- **Repacking / production** with recipes (BOM), yield and cost roll-up; **HR** (employees, leave, attendance, payroll records).

**Platform**
- Roles: admin, distributor, customer, warehouse, accountant, driver. Staff see only their own modules.
- Notifications (in app, email, WhatsApp) through an outbox; password reset; audit log; backups; `/healthz` and `/readyz`.
- **Connections**: API keys, read-only BI datasets for Power BI / Excel, sensor ingest, Xero / QuickBooks CSV and UBL XML exports, data-quality check, CSV import wizards (customers, suppliers, opening stock).

## Layout

```
server/      app.py (HTTP + REST /api/v1) · db.py · auth.py · one module per domain (orders, inventory, billing, accounting, ...)
server/migrations/       001 … 015 (applied automatically, in order)
seed/        products.csv · categories.json · (photos: web/media/products)
web/         landing.html (public front page, served at /) · index.html (the system, served at /app) · manifest · sw.js · css/ (app, landing) · js/ (app, ui, api, i18n, zoompic, landing, pages/*) · media/ (products, cutouts, brand)
tools/       make_cutouts.py (builds web/media/cutouts/*.webp from the product photos; needs Pillow + numpy, not needed to run the system)
templates/   topline-price-template.xlsx
tests/       python -m unittest discover -s tests
docs/        DEPLOY.md · SERVICES_PLAN.md (what was built from the reference list, and what was deliberately not)
```

## Limits you should know about

- **Prices are demo values** until you import the filled price sheet; the Data check page lists products still on placeholder prices.
- **VAT rates** per product are proposals. Confirm them with an accountant. Enter the company VAT number in Settings.
- **Payroll** records are entered by hand. PAYE, National Insurance and RTI filing are not done here, and NI numbers and bank details are deliberately not stored.
- **HMRC Making Tax Digital**: the 9-box return and a file are produced; filing needs HMRC credentials and is not live.
- Email and WhatsApp need the business's own SMTP and WhatsApp Business accounts (environment variables only). WhatsApp messages outside the 24-hour window need an approved template.
- Hardware (GPS trackers, temperature loggers) connects through generic authenticated APIs; each vendor still needs a small adapter. Temperature readings can also be entered by hand.
- Fleet and maintenance costs are not posted to the ledger automatically. Production labour is recorded for reporting only.
- The POS records card payments by hand (no card-terminal link). A failure part-way through a till sale can leave an issued, partly paid invoice that shows in receivables.
- A backup stored on the same disk is lost with the disk: copy backups off-site.
- The Docker image has not been built in the development environment; test it on the target server.
- Not built on purpose: multi-company, serial numbers, 3PL billing, ETA/ZATCA e-invoicing, outbound webhooks (use the BI API to pull data instead).

## Brand identity

The logo and colours come from the company catalogue (`Topline cat (JUNE)`):
logo green `#0c773f`, deep green `#024522`, bright green `#03944b`, black text, Roboto type.
Assets live in `web/media/brand/` (`logo.png`, `logo-white.png`, `mark.png`, favicons, `shapes.svg`) and
`web/media/icon-*.png` (PWA icons); the font is `web/fonts/roboto-latin.woff2` (SIL OFL licence next to it).
Colour tokens are the `--g*` variables at the top of `web/css/app.css`; printed documents share one header and
stylesheet in `server/exports.py` (`CSS`, `_head`), which embeds the logo so saved PDFs keep it.

## UX / accessibility audit

`tests/ux/` holds an optional Playwright audit (see `tests/ux/README.md`): every page for every role in Arabic and English at
phone, tablet and desktop widths, plus ~95 journey and accessibility checks (keyboard focus, dialogs, contrast, ordering,
printed documents, PWA, offline). Last run: 504 page loads, 0 errors; 97 of 97 journey checks pass.

## Product pictures
Every place a product appears shows its photo (`/media/products/<SKU>.webp`, falling back to 📦): catalogue (click to enlarge), new order, orders list and detail, backorders, inventory and batches, warehouse ops (pick, count, exceptions, labels, scan lookup), transfers, purchasing, production, deliveries and driver stops, till (POS), costing, pricing, quality traceability, WhatsApp orders, dashboards (offers / order again / running low strips), and the login screen. Product pickers show a live preview of the chosen item.
Shared helpers live in `web/js/ui.js` (`pthumb`, `prodCell`, `pstack`, `withPreview`). **Invoices, credit notes, statements and the thermal POS receipt deliberately carry no product pictures**; the delivery note does.

## Barcodes
- **Reading:** any scanner that types like a keyboard (USB / Bluetooth). Works in the till, picking, stocktake counts, receiving goods and the *Barcodes & scan* lookup. The scanner reads the symbol; the server understands what it typed.
- **Two codes per product:** *unit* (the piece, e.g. EAN-13) and *carton* (e.g. ITF-14 / GTIN-14). SKU also works. Either code finds the product; stock and prices stay per sale unit (carton).
- **Check digits:** EAN-8, UPC-A, EAN-13 and 14-digit codes are refused when the last digit is wrong (the error says what it should be). Free-text codes (4-40 letters/digits/dashes) are accepted as they are. A stored code that is already wrong is flagged, not blocked.
- **GS1-128 / GS1 DataMatrix text:** `(01)GTIN(17)YYMMDD(10)BATCH(37)COUNT`, with or without the `]C1` prefix and group-separator characters. Receiving goods fills product, batch, expiry date and quantity from one scan; scanning the same label again adds to the same line. Day `00` means end of month. Plain EAN scans are never mistaken for GS1 data.
- **Rack locations:** scanning a rack code (e.g. `A1-03`) in the lookup lists its products.
- **Labels (print):** select products in *Warehouse ops -> Barcodes & scan -> Print labels*: unit, carton or rack labels on an A4 sheet (3 x 7), a 62 x 29 mm roll (Brother) or a 100 x 50 mm roll (Zebra). The browser print dialog sends them to your label printer. Drawn symbols: EAN-13, EAN-8, UPC-A, ITF-14 (with bearer frame), Code 128; tests decode them with an independent reader.
- **Not included:** QR / DataMatrix *drawing*, camera scanning, pallet (SSCC) records, per-batch labels, piece-level selling (quantities are in cartons/sacks/boxes).

## Public front page (`/`)

A bilingual (Arabic RTL default / English), responsive, accessible company page: hero with a cover-flow of cut-out products, numbers, about, a range explorer (a category's products with hover zoom), why-us, how ordering works, contact (call and WhatsApp links built from the phone numbers in Settings, address, VAT number if set) and a sign-in button that becomes "Open my dashboard" for a signed-in visitor.
- Arabic text is in `web/landing.html`; English is the table at the top of `web/js/landing.js`. The language choice is shared with the system (`topline.lang`).
- Data comes from `GET /api/v1/public/landing` (no login): company details from Settings, counts, one lead product per category and the showcase list (`SHOWCASE` in `server/app.py`). It carries no prices, stock or customer data.
- Old links such as `/#/dashboard` are forwarded to `/app#/dashboard`. The PWA starts at `/app`.
- Needs no WebGL (plain images and CSS), honours "reduce motion", has no inline scripts and loads nothing from other hosts (CSP `script-src 'self'`).

## Product pictures (cut-outs and zoom)

The product photos are cut out of their white background into transparent WebP files (`web/media/cutouts/<SKU>.webp`, made by `python tools/make_cutouts.py`; run it again after adding or replacing a photo). The front page shows them as floating products with soft shadows: a cover-flow carousel in the hero (arrows, swipe, auto-advance that pauses on hover and stops with "reduce motion") and a category explorer (the category's products as a thumbnail row, move the pointer over the picture to zoom, tap on touch screens). In the catalogue, opening a product shows the photo with the same hover/tap zoom.

A 3D turntable was tried and dropped: a single front photo cannot give a true back or sides, and photos of each product from other angles are not available (and third-party photos need licences). If the business later has real multi-angle photos or GLB files per SKU, they can be added as a gallery.


## Hosting

* **Server with a disk (recommended for real use):** `Dockerfile` / `docker-compose.yml`.
* **Vercel (preview / demo only, data is not persistent):** see `docs/VERCEL.md`.

## Expenses, discounts, container currency (migration 016)
- **Expenses** (`#/expenses`, admin + accountant): photograph a receipt, the text is read in the browser (Tesseract, files in `web/vendor`, English print), a person checks the fields, the administrator approves. Only approved expenses reach the ledger, container costs and the numbered CSV/Excel export.
- **Orders**: discount per line (% or amount) and shipping / other charges; editable until invoiced. A distributor cannot go below the distributor's own price.
- **Distributor**: edits product descriptions and sets prices for own customers. Base price, VAT and cost stay with the administrator.
- **Containers**: goods and costs in their original currency, one saved rate per currency (daily rate from open.er-api.com, or typed), approved expenses added automatically until received, selling price and net profit per product.
- **Settings > Invoice**: bank details, payment terms and footer printed on invoices.

## Basket, distributor profits, offers, WhatsApp agent, camera scan (migration 017)

- **Basket** — quantity stepper on every catalogue card, count in the top bar, `#/cart`. Kept per user on the device. Staff continue to the order (reserve, or *order and invoice now*); a customer sends an **order request** that the distributor (or the office, for direct customers) turns into an order. Nothing is reserved until then.
- **Distributor profit** (`server/profits.py`) — customer price after discount, before VAT, minus the distributor's registered price. Both prices are frozen on the invoice line (`dist_unit_p`, `dist_profit_p`). It belongs to the distributor who owns the customer, is never negative, excludes delivery charges, and a credit note takes its share back. Payable once the invoice is settled; payouts are recorded by admin/accountant. Ledger: 5950 / 2350. Invoices issued before migration 017 have no recorded profit.
- **Internal invoice** — `GET /invoices/<id>/print?copy=internal` (admin, accountant): cost, distributor price and profit, company profit. The customer copy never carries these figures, and the API leaves them out for other roles.
- **Offers** (`server/offers.py`) — dated, with their own catalogue and a public link `/o/<token>`. The offer price is used only when it beats the customer's normal price. A distributor's offer reaches only that distributor's customers and cannot go below the distributor's own price. Sending: ready-made WhatsApp / email links (no set-up), or queued through the outbox when SMTP / WhatsApp are configured. Bulk WhatsApp needs a Meta-approved template. Customers can opt out.
- **WhatsApp enquiry agent** (`server/wa_agent.py`) — rule-based, Arabic and English. States availability, never stock figures; prices only for a recognised customer. Unsure answers stay in the inbox. Goes live with the `TOPLINE_WHATSAPP_*` variables in `docs/DEPLOY.md`; until then use *Try it* on the WhatsApp page.
- **Camera scan** (`web/js/scanner.js`) — catalogue, basket, new order and till. Browser reader where available, otherwise self-hosted `zxing-wasm` 3.1.9 (MIT). Needs https or localhost. Admin and warehouse can link an unknown barcode to a product.

## Costing, distributor documents, statements, catalogue pages (migration 018)

- **Price floor** — the administrator sets a price per distributor (catalogue → *Prices*). A distributor may sell at that price or above, never below, by special price or by discount. Only a running company offer may go under it.
- **Costing** — shipping is entered and shared apart from the other costs. Each line shows its shares, landed cost per unit and per piece, added %, markup, margin and profit after a planned discount. *Set the price* works from a markup, a margin or a competitor's price. Approved expenses can be linked to an open container; one expense belongs to one container, and in the ledger the cost moves account instead of being entered again.
- **Distributor documents** (`server/dist_docs.py`) — `GET /invoices/<id>/print?copy=distributor` is the company's invoice at the distributor price (not a VAT invoice; VAT is charged once, on the customer invoice). Profit invoices (`PF-…`) bill the price difference; they post nothing, and the same profit cannot be invoiced twice. **Have an accountant confirm the VAT treatment before real use.**
- **Statements** — distributor (`/profits/<id>/statement`) and customer, for any period, with print, PDF and CSV.
- **Catalogue** (`server/catalogue_html.py`, `server/covers.py`) — one customer's prices, chosen categories, an advert page before each category. Administrators change the words, colour and picture of those pages in `#/covers`.
- **PDF files** (`web/js/print.js`) — every printable document can be saved or shared as a PDF. Pages are drawn on the device with self-hosted `html2canvas-pro` 2.6.9 (MIT), so the text in the file is a picture; the browser's own print keeps selectable text.

## Refunds, stock value, whole-system check (migration 019)

- **Refunds** — `POST /invoices/<id>/refunds` hands back what a customer is owed after a return on a paid invoice, or puts it on another open invoice of the same customer. Refunds are payment rows below zero; method `credit` is a move between two invoices and posts nothing.
- **Stock outside batches** keeps its own cost (`inventory_balances.loose_cost_p`), so a changing average cost no longer separates the stock account from the stock. Typing a new cost revalues that stock in the ledger.
- **`tests/test_phase7.py`** trades at random (orders, invoices, payments, returns, refunds, purchases, containers, expenses, payouts, counts) and then requires ledger, statements, ageing, VAT, stock and distributor profit to agree to the penny.

## Roles and operations test

`tests/test_all_roles.py` starts the real server and checks, over HTTP: every route for every role and signed out; malformed input; that customers and distributors reach only their own records and never see cost or profit figures; one trading story in which every write operation is done by the role that owns it, after which the books must agree; and simultaneous orders, invoicing, payments and browsing.

## Sale units, barcodes and expiry on the product (migration 020)

- **Sale units** — `catalog.SALE_UNITS` (and `UNITS` in `web/js/ui.js`): carton, sack, box, piece, kg, pack, dozen, bundle, tray, bottle, jar, tin, litre, pallet. Quantities are whole numbers of the unit.
- **Barcodes** — piece and carton barcode are on the product form and saved together with the product; check digit and duplicates are refused.
- **Expiry** — `products.expiry_date` is typed on the form; the catalogue shows the nearest date among it and the received batches (`inventory.expiry_map`). Staff and distributors always see it, customers only with the setting `show_expiry_customers`.
- **Reminders** — administrators and the store are told once when an item enters the alert window (`expiry_alert_days`) and once when it expires; more than three at a time come as one message.
- **Name** — Topline Wholesale Group Ltd. The logo files carry the new line; the earlier ones are in `docs/brand-original/`.

## Several sale units per product (migration 021)

- **Model** — each further unit (piece, kilo, half kilo ...) is a product row with `root_id` (the main product), `root_qty` (how many in the main unit), `source_id` and `source_qty` (the next larger unit it is opened from). It has its own price, distributor price, rules, barcode and stock; name, category, picture, VAT and visibility follow the main product (`catalog.save_units`, `catalog.sync_units`). The main unit must be the largest. A unit removed from the form is switched off, not deleted.
- **Opening stock** — `inventory.ensure` opens only as many cartons as an order, a till sale or a waiting order needs (`stock_movements.type = 'unpack'`). Opened batches keep batch number, expiry date and warehouse, and their cost adds up to the carton's cost exactly, so the ledger does not move. Pieces are not packed back into cartons.
- **Fractions** — quantities stay whole numbers: 2.5 kg is 2 × kg and 1 × half kg (`half_kg`, `quarter_kg`, `g100`).
- **Cost of a line** — `invoice_items.cost_total_p` and `credit_note_items.cost_total_p` hold the exact cost of a line picked from batches of different cost.
- **Recalls** and quarantine cover the pieces opened from the batch. Replenishment counts pieces sold as part of the carton.

## Two sign-in pages

`/app` is for customers and distributors, `/staff` for employees (administrator, accountant, store, driver). The public pages do not link to or mention `/staff`, and it is marked noindex. This keeps the page tidy, it is not a lock: access depends on the password and the role, and either form accepts any valid account.

## Container drafts (migration 022)

A container can be saved at any stage. Complete lines are calculated and stored as before; when something is missing, what was typed is kept in `containers.form` and the draft is marked incomplete. Receiving, and copying prices to the catalogue, need every line complete. The page lists what is missing, keeps unsaved typing in the browser (`localStorage`), and reads Arabic digits and thousands separators (`num` in `web/js/ui.js`).
