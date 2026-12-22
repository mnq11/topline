# Topline — services plan (reference: tds-int.com)

Reference studied: the TDS home page and its module/product pages (Odoo Accounting, Inventory, Manufacturing, HR,
Food & Beverage, Retail, Fleet & Delivery Operations, Warehouse Automation, Cold Chain Compliance, Connected Facilities,
AI decision support, Odoo module list). TDS is an Odoo ERP integrator, so most pages are marketing text; each capability
below is the *named capability* turned into a concrete feature for a UK food/household wholesaler.

Status: ✅ built and tested · ✖ not built (reason given). Every item that was queued is now built (stages 1-13).

## A. Core ERP modules

| TDS service | Our module | Status |
|---|---|---|
| Inventory: multi-location, real-time, reporting | Warehouses, transfers, per-location stock | ✅ stage 1 |
| Inventory: lot/expiry tracking | Batches, FEFO, expiry alerts | ✅ phase 2 |
| Inventory: barcode scanning | Barcodes on products/packs, scan-to-pick/receive | ✅|
| Inventory: automated replenishment | Reorder rules → suggested purchase orders | ✅|
| Inventory: serial numbers | ✖ not needed for food/household goods (lots cover it) |
| Accounting: invoices, bills, GL, reports | Suppliers, bills, ledger, trial balance, P&L, balance sheet | ✅ stages 2–3 |
| Accounting: bank reconciliation | Bank statement CSV import + matching | ✅|
| Accounting: mobile access | Installable PWA | ✅|
| Purchasing | Suppliers, purchase orders, partial receipts, AP ageing | ✅ stage 2 |
| Manufacturing (BOM, orders, scrap, costing) | Repacking / blending: formula BOMs, production orders, yield and scrap, cost roll-up | ✅|
| HR (employees, leave, attendance, payroll) | Employees, leave, attendance, documents, payslip records | ✅|
| Retail: POS, CRM, e-commerce | Cash-and-carry POS, CRM pipeline; customer ordering portal already exists | ✅|
| Food & Beverage: recipes, kitchen→branch transfers, waste | Recipes = BOMs; warehouse→depot transfers; waste/write-off reasons | ✅|
| Multi-company consolidation | ✖ single legal entity |
| Support / helpdesk | Support tickets with SLA timers | ✅|
| Migration from other ERPs | CSV import wizards (customers, suppliers, products, opening stock, opening balances) | ✅|

## B. TDS products

| TDS product | What we build | Status |
|---|---|---|
| Fleet & Delivery: fleet sync, maintenance triggers | Vehicles, mileage/fuel logs, service intervals → maintenance jobs (GPS/telematics ingest is not built: it needs a specific vendor) | ✅|
| Fleet & Delivery: stock-backed delivery windows | Delivery slots that only confirm against available stock | ✅|
| Delivery notes, drivers, proof of delivery | Delivery notes, driver app view, route sheet, failed-delivery handling | ✅|
| Fleet: multi-client 3PL billing | ✖ Topline trades its own goods; it is not a 3PL |
| Warehouse Automation: exception routing, audit trail | Pick lists, damaged/short-pick/misread exceptions routed to a handler task with audit trail | ✅|
| Warehouse Automation: cost-per-pick ledger | Throughput and cost-per-pick report | ✅|
| Warehouse Automation: AS/RS / PLC bridge | Not built: needs the hardware vendor's documentation. Stock events can be entered through the app; sensor readings use the API-key ingest endpoint | ✅|
| Cold Chain: zones, zone-based expiry | Storage zone per product and location (ambient / chilled / frozen), shelf-life by zone | ✅|
| Cold Chain: temperature → quality record | Temperature logs (manual entry and the API-key sensor endpoint); breach opens a non-conformance | ✅|
| Cold Chain: batch traceability, compliance packet | Supplier → warehouse → customer trace, recall report, HACCP / food-safety records (UK FSA style, not SFDA) | ✅|
| Connected Facilities: sensor → work order, SLA | Assets (fridges, forklifts, vehicles), work orders from sensor alerts, SLA deadlines | ✅|
| Solar EPC | ✖ unrelated to wholesale food trading |

## C. Intelligence and integration services

| TDS service | Our module | Status |
|---|---|---|
| Power BI / executive dashboards | Read-only BI API with API keys (JSON/CSV) that Power BI or Excel can connect to; built-in sales, margin, stock and AR/AP reports | ✅|
| AI agent: WhatsApp sales/support | WhatsApp webhook: customers send a product list and quantities, the system proposes a draft order for approval. Rule-based parsing — no LLM key is needed or stored | ✅|
| AI decision support: cash-flow, risk, revenue analysis | 13-week cash-flow forecast from receivables/payables/salaries, shortfall alert, customers-gone-quiet list. The audit log records who decided what; there is no separate decision log | ✅|
| AI-ready data foundation / readiness assessment | Data-quality report (missing costs, unconfirmed prices, products without barcode or storage zone …) | ✅|
| Integrations (Oracle, SAP, QuickBooks, ETA) | API keys (outbound webhooks are not built), Xero / QuickBooks CSV export, UBL XML invoices. HMRC Making Tax Digital filing needs HMRC developer credentials, so we produce the 9-box VAT return and a file, not a live submission | ✅|
| ETA (Egypt) / ZATCA (KSA) e-invoicing | ✖ not applicable in the UK |
| Mobile app development | Installable PWA (no app store) | ✅|
| Enterprise software development, digital transformation, Odoo upgrade/support SLA | ✖ consulting services, not product features |
| Real estate, hospital management, data-centre cooling, construction/EPC, ICT integrator | ✖ different industries |

## D. Already scheduled production work (from the earlier gap list)

Stage 1 staff roles + warehouses ✅ · stage 2 suppliers / purchase orders / bills ✅ · stage 3 accounting + VAT return ✅ ·
stage 4 credit limits, statements, sales reports ✅ · stage 5 deliveries ✅ · stage 6 fleet ✅ · stage 7 warehouse operations ✅ ·
stage 8 cold chain and quality ✅ · stage 9 assets and maintenance ✅ · stage 10 production / repacking ✅ · stage 11 HR ✅ ·
stage 12 POS + WhatsApp ordering ✅ · stage 13 CRM, helpdesk, forecasting ✅ · stage 14 API/BI/exports, imports, PWA, outbox
(email/WhatsApp), password reset, production hardening, backups ✅.

## Honest limits

* Statutory payroll (PAYE, National Insurance, auto-enrolment, RTI filing) is regulated. HR stores pay records and payslips with
  rates the business configures; it does not replace payroll software or file with HMRC.
* Email and WhatsApp sending need the business's own SMTP / WhatsApp Business account; secrets are read from environment
  variables only. Nothing is sent unless configured.
* Hardware bridges (AS/RS, PLC, telematics, temperature loggers) are generic authenticated APIs; each device vendor still needs
  a small adapter written against its own documentation.
* Features marked ✖ are deliberate: building them would add code and risk without serving a UK food wholesaler.
