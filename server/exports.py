"""Printable HTML documents (browser 'Print → Save as PDF'). Generated on request, never stored,
so prices and visibility are always current."""
import csv
import io
from html import escape as e

from db import today

CSS = """
@font-face{font-family:'Roboto';font-weight:100 900;font-display:swap;src:url(/fonts/roboto-latin.woff2) format('woff2')}
*{box-sizing:border-box;-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{font:13px/1.45 'Roboto','Segoe UI',Arial,sans-serif;color:#111;margin:0;background:#eef1ef}
.page{max-width:900px;margin:18px auto;background:#fff;padding:34px 40px 70px;box-shadow:0 2px 12px #0002;position:relative;overflow:hidden}
.page::after{content:'';position:absolute;left:0;right:0;bottom:0;height:34px;background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 715 60' preserveAspectRatio='none'%3E%3Cpolygon points='0,0 70,50 0,60' fill='%23024522'/%3E%3Cpolygon points='0,60 0,20 26,50 435,34 640,60' fill='%2303944b'/%3E%3Cpolygon points='435,34 640,60 520,60' fill='%23024522'/%3E%3C/svg%3E") bottom/100% 100% no-repeat}
.cover{margin:4px 0 14px;line-height:.95;font-weight:900;text-transform:uppercase}.cover .t1{font-size:44px;color:#000}.cover .t2{font-size:44px;color:#0c773f}.cover .ed{font-size:12px;font-weight:500;letter-spacing:1px;margin-top:8px;color:#333}
.logo{height:54px;width:auto;display:block}
h1{margin:0;font-size:26px;font-weight:900;letter-spacing:.5px}h1 span{color:#0c773f}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:24px;border-bottom:3px solid #0c773f;padding-bottom:14px;margin-bottom:18px}
.top .muted{margin-top:6px}
.muted{color:#5b6660}.right{text-align:right}table{width:100%;border-collapse:collapse;margin:8px 0 18px}
th{background:#024522;color:#fff;text-align:left;padding:6px 8px;font-size:12px;font-weight:600}td{padding:6px 8px;border-bottom:1px solid #e3e8e5;vertical-align:top}
h2{margin:22px 0 4px;color:#024522;font-size:16px;font-weight:800;border-left:5px solid #03944b;padding-left:8px}
h3{margin:12px 0 0;font-size:13px;text-transform:uppercase;letter-spacing:.6px}.tier{display:inline-block;background:#e6f4ec;
border-radius:10px;padding:1px 7px;margin:1px 3px 1px 0;font-size:11px}.num{text-align:right;white-space:nowrap}
.tot td{border:0;padding:3px 8px}.tot .grand td{font-weight:700;font-size:15px;border-top:2px solid #0c773f;color:#024522}
.foot{margin-top:26px;font-size:11px;color:#5b6660;border-top:1px solid #d6ddd9;padding-top:8px}
.btn{position:fixed;top:10px;right:14px;background:#0c773f;color:#fff;border:0;border-radius:6px;padding:8px 14px;cursor:pointer;font-family:inherit}
@media print{body{background:#fff}.page{box-shadow:none;margin:0;padding:0 0 50px;max-width:none}.btn{display:none}}
"""


def _logo_uri():
    """Brand logo as a data URI so saved/printed documents never lose it."""
    global _LOGO
    if _LOGO is None:
        import base64
        import os
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "media", "brand", "logo.png")
        try:
            with open(p, "rb") as f:
                _LOGO = "data:image/png;base64," + base64.b64encode(f.read()).decode()
        except OSError:
            _LOGO = ""
    return _LOGO


_LOGO = None


def money(p):
    return "£{:,.2f}".format((p or 0) / 100.0)


def _head(title, st):
    logo = _logo_uri()
    mark = ("<img class='logo' src='%s' alt='Topline Trading &amp; Distribution'>" % logo) if logo else "<h1><span>TOP</span>LINE</h1>"
    return ("<!doctype html><html><head><meta charset='utf-8'><title>%s</title><link rel='icon' href='/media/brand/favicon.png'><style>%s</style></head><body>"
            "<button class='btn' id='printbtn'>Print / Save PDF</button><script src='/js/print.js'></script><div class='page'>"
            "<div class='top'><div>%s<div class='muted'>%s</div></div>"
            "<div class='right muted'>%s<br>%s</div></div>") % (
        e(title), CSS, mark, e(st.get("company_name", "")), e(st.get("company_address", "")), e(st.get("company_phone", "")))


def catalog_html(products, categories, st, target):
    by_cat = {}
    for p in products:
        by_cat.setdefault(p["category"], []).append(p)
    out = [_head("Topline catalogue", st)]
    out.append("<div class='cover'><div class='t1'>Topline</div><div class='t2'>Catalogue</div></div>")
    out.append("<p><b>Product catalogue</b> — prepared for <b>%s</b> · %s<br><span class='muted'>"
               "Prices in GBP per sale unit, %s. Minimum order: 1 carton. Availability upon request.</span></p>" % (
                   e(target.get("business_name") or target["name"]), today(),
                   "prices exclude VAT, added on the invoice at the applicable rate" if st.get("vat_registered") == "1" else "VAT not included where applicable"))
    group = None
    labels = {"beverages": "Beverages", "food": "Food goods", "household": "Household", "personal": "Personal care"}
    for c in categories:
        items = by_cat.get(c["slug"])
        if not items:
            continue
        if c["group_slug"] != group:
            group = c["group_slug"]
            out.append("<h2>%s</h2>" % e(labels.get(group, group)))
        out.append("<h3>%s</h3><table><tr><th style='width:64px'></th><th style='width:70px'>SKU</th><th>Product</th><th>Pack</th><th class='num'>Price (ex VAT)</th><th>VAT</th><th>Quantity prices</th></tr>" % e(c["name_en"]))
        for p in items:
            tiers = "".join("<span class='tier'>%d+ → %s</span>" % (t["min_qty"], money(t["unit_price_p"])) for t in p["tiers"])
            img = "<img src='%s' alt='' style='width:48px;height:48px;object-fit:contain'>" % e(p["image"]) if p.get("image") else ""
            vat = ("%d%%" % p["vat_rate"]) if st.get("vat_registered") == "1" else ""
            out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class='num'><b>%s</b> / %s</td><td>%s</td><td>%s</td></tr>" % (
                img, e(p["sku"]), e(p["name"]), e(p["pack_desc"] or ""), money(p["unit_price_p"]), e(p["sale_unit"]), vat, tiers))
        out.append("</table>")
    out.append("<div class='foot'>%s · Prepared %s. Prices and availability may change without notice.</div></div></body></html>"
               % (e(st.get("company_name", "")), today()))
    return "".join(out)


def catalog_csv(products):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["sku", "name", "category", "pack", "unit", "price_gbp", "vat_rate"])
    for p in products:
        w.writerow([p["sku"], p["name"], p["category_en"], p["pack_desc"] or "", p["sale_unit"],
                    "%.2f" % (p["unit_price_p"] / 100.0), p["vat_rate"]])
    return buf.getvalue()


def invoice_html(inv, st):
    vat_on = st.get("vat_registered") == "1"
    out = [_head("Invoice " + inv["code"], st)]
    cust = "<br>".join(e(x) for x in [inv["customer_business"] or inv["customer_name"], inv["customer_address"],
                                     " ".join(filter(None, [inv["customer_city"], inv["customer_postcode"]]))] if x)
    out.append("<div style='display:flex;justify-content:space-between;gap:20px'><div><b>Invoice to</b><br>%s</div>"
               "<div class='right'><b style='font-size:18px'>INVOICE %s</b><br>Issued: %s<br>Due: %s<br>Status: <b>%s</b>%s</div></div>" % (
                   cust, e(inv["code"]), e(inv["issue_date"]), e(inv["due_date"]), e(inv["status"].replace("_", " ")),
                   ("<br>VAT no: " + e(st["company_vat_no"])) if vat_on and st.get("company_vat_no") else ""))
    out.append("<table style='margin-top:18px'><tr><th>Description</th><th class='num'>Qty</th><th class='num'>Unit price</th>%s<th class='num'>Net</th></tr>" %
               ("<th class='num'>VAT</th>" if vat_on else ""))
    for it in inv["items"]:
        out.append("<tr><td>%s</td><td class='num'>%d</td><td class='num'>%s</td>%s<td class='num'>%s</td></tr>" % (
            e(it["description"]), it["qty"], money(it["unit_price_p"]),
            ("<td class='num'>%s%%</td>" % it["vat_rate"]) if vat_on else "", money(it["line_net_p"])))
    out.append("</table><table class='tot' style='width:300px;margin-left:auto'>")
    out.append("<tr><td>Subtotal</td><td class='num'>%s</td></tr>" % money(inv["subtotal_p"]))
    if vat_on:
        out.append("<tr><td>VAT</td><td class='num'>%s</td></tr>" % money(inv["vat_p"]))
    out.append("<tr class='grand'><td>Total</td><td class='num'>%s</td></tr>" % money(inv["total_p"]))
    if inv.get("credited_p"):
        out.append("<tr><td>Credit notes</td><td class='num'>-%s</td></tr>" % money(inv["credited_p"]))
    out.append("<tr><td>Paid</td><td class='num'>%s</td></tr><tr class='grand'><td>Balance due</td><td class='num'>%s</td></tr></table>" % (
        money(inv["paid_p"]), money(inv["due_p"])))
    if inv.get("refund_due_p"):
        out.append("<p><b>Refund due to customer: %s</b></p>" % money(inv["refund_due_p"]))
    if inv["payments"]:
        out.append("<h3>Payments</h3><table><tr><th>Date</th><th>Method</th><th>Reference</th><th class='num'>Amount</th></tr>")
        for p in inv["payments"]:
            out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td class='num'>%s</td></tr>" % (
                e(p["received_at"][:10]), e(p["method"].replace("_", " ")), e(p["reference"] or ""), money(p["amount_p"])))
        out.append("</table>")
    out.append("<div class='foot'>Thank you for your business. %s</div></div></body></html>" % e(st.get("company_name", "")))
    return "".join(out)


REASON_EN = {"returned": "Goods returned", "damaged": "Damaged goods", "wrong_item": "Wrong item supplied",
             "expired": "Short-dated / expired goods", "other": "Other"}


def credit_note_html(cn, st):
    vat_on = st.get("vat_registered") == "1"
    out = [_head("Credit note " + cn["code"], st)]
    cust = "<br>".join(e(x) for x in [cn["customer_business"] or cn["customer_name"], cn["customer_address"],
                                     " ".join(filter(None, [cn["customer_city"], cn["customer_postcode"]]))] if x)
    out.append("<div style='display:flex;justify-content:space-between;gap:20px'><div><b>Credit to</b><br>%s</div>"
               "<div class='right'><b style='font-size:18px'>CREDIT NOTE %s</b><br>Date: %s<br>Against invoice: %s<br>Reason: %s%s</div></div>" % (
                   cust, e(cn["code"]), e(cn["issue_date"]), e(cn["invoice_code"]), e(REASON_EN.get(cn["reason"], cn["reason"])),
                   ("<br>VAT no: " + e(st["company_vat_no"])) if vat_on and st.get("company_vat_no") else ""))
    out.append("<table style='margin-top:18px'><tr><th>Description</th><th class='num'>Qty</th><th class='num'>Unit price</th>%s<th class='num'>Net</th></tr>" %
               ("<th class='num'>VAT</th>" if vat_on else ""))
    for it in cn["items"]:
        out.append("<tr><td>%s</td><td class='num'>%d</td><td class='num'>%s</td>%s<td class='num'>%s</td></tr>" % (
            e(it["description"]), it["qty"], money(it["unit_price_p"]),
            ("<td class='num'>%s%%</td>" % it["vat_rate"]) if vat_on else "", money(it["line_net_p"])))
    out.append("</table><table class='tot' style='width:300px;margin-left:auto'><tr><td>Subtotal</td><td class='num'>%s</td></tr>" % money(cn["subtotal_p"]))
    if vat_on:
        out.append("<tr><td>VAT</td><td class='num'>%s</td></tr>" % money(cn["vat_p"]))
    out.append("<tr class='grand'><td>Total credit</td><td class='num'>%s</td></tr></table>" % money(cn["total_p"]))
    if cn.get("note"):
        out.append("<p class='muted'>%s</p>" % e(cn["note"]))
    out.append("<div class='foot'>This credit note reduces the balance of invoice %s. %s</div></div></body></html>" % (
        e(cn["invoice_code"]), e(st.get("company_name", ""))))
    return "".join(out)


def statement_html(st, st_set):
    cu = st["customer"]
    addr = "<br>".join(x_ for x_ in [e(cu["name"]), e(cu["address"] or ""), e(" ".join(filter(None, [cu["city"], cu["postcode"]])))] if x_)
    out = [_head("Statement " + cu["code"], st_set)]
    out.append("<div style='display:flex;justify-content:space-between;gap:20px'><div><b>Statement for</b><br>%s</div><div class='right'><b style='font-size:18px'>STATEMENT OF ACCOUNT</b>"
               "<br>Account: %s<br>Period: %s to %s</div></div>" % (addr, e(cu["code"]), e(st["date_from"] or "start"), e(st["date_to"])))
    out.append("<table style='margin-top:18px'><tr><th>Date</th><th>Reference</th><th>Type</th><th class='num'>Charges</th><th class='num'>Payments / credits</th><th class='num'>Balance</th></tr>")
    out.append("<tr><td colspan='5'><b>Opening balance</b></td><td class='num'>%s</td></tr>" % money(st["opening_p"]))
    for l in st["lines"]:
        out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td class='num'>%s</td><td class='num'>%s</td><td class='num'>%s</td></tr>" % (
            e(l["date"]), e(l["ref"]), e(l["type"].replace("_", " ")), money(l["debit_p"]) if l["debit_p"] else "", money(l["credit_p"]) if l["credit_p"] else "", money(l["balance_p"])))
    out.append("</table><table class='tot' style='width:320px;margin-left:auto'><tr class='grand'><td>Balance due</td><td class='num'>%s</td></tr></table>" % money(st["closing_p"]))
    ag = st["ageing"]
    out.append("<h3>Ageing of open invoices</h3><table><tr><th>Not yet due</th><th>1-30 days</th><th>31-60 days</th><th>61-90 days</th><th>90+ days</th></tr><tr>%s</tr></table>" %
               "".join("<td class='num'>%s</td>" % money(ag[k]) for k in ("current", "d1_30", "d31_60", "d61_90", "d90_plus")))
    out.append("<div class='foot'>Please quote the invoice number with your payment. %s</div></div></body></html>" % e(st_set.get("company_name", "")))
    return "".join(out)


def delivery_note_html(d, st):
    out = [_head("Delivery note " + d["code"], st)]
    out.append("<div style='display:flex;justify-content:space-between;gap:20px'><div><b>Deliver to</b><br>%s%s</div><div class='right'><b style='font-size:18px'>DELIVERY NOTE %s</b>"
               "<br>Invoice: %s<br>Date: %s%s%s</div></div>" % (
                   e(d["customer_name"]), "<br>" + e(d["ship_to"]), e(d["code"]), e(d["invoice_code"]), e(d["scheduled_date"]),
                   ("<br>Window: %s-%s" % (e(d["window_from"] or ""), e(d["window_to"] or ""))) if d["window_from"] or d["window_to"] else "",
                   ("<br>Driver: " + e(d["driver_name"])) if d["driver_name"] else ""))
    out.append("<table style='margin-top:18px'><tr><th style='width:60px'></th><th>Description</th><th class='num'>Qty</th><th class='num'>Checked</th></tr>")
    for it in d["items"]:
        img = ("<img src='%s' alt='' style='width:48px;height:48px;object-fit:contain'>" % e(it["image"])) if it.get("image") else ""
        out.append("<tr><td>%s</td><td>%s</td><td class='num'>%d</td><td class='num'>&#9744;</td></tr>" % (img, e(it["description"]), it["qty"]))
    out.append("</table>")
    if d.get("note"):
        out.append("<p><b>Note:</b> %s</p>" % e(d["note"]))
    out.append("<table style='margin-top:30px'><tr><td style='width:50%%'>Received by (print name):<br><br>________________________</td><td>Signature / date:<br><br>________________________</td></tr></table>")
    out.append("<div class='foot'>Please check the goods on delivery and report shortages within 24 hours. %s</div></div></body></html>" % e(st.get("company_name", "")))
    return "".join(out)


def route_sheet_html(items, day, driver, st):
    out = [_head("Route sheet " + day, st)]
    out.append("<div style='display:flex;justify-content:space-between'><div><b style='font-size:18px'>ROUTE SHEET</b><br>Date: %s<br>Driver: %s</div><div class='right'>%d stops</div></div>" % (e(day), e(driver or "all drivers"), len(items)))
    out.append("<table style='margin-top:14px'><tr><th>#</th><th>Customer / address</th><th>Phone</th><th>Window</th><th>Invoice</th><th>Notes</th><th>Done</th></tr>")
    for i, d in enumerate(items, 1):
        out.append("<tr><td>%d</td><td><b>%s</b><br>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>&#9744;</td></tr>" % (
            i, e(d["customer_name"]), e(d["ship_to"]), e(d["contact_phone"] or ""), e((d["window_from"] or "") + ("-" + d["window_to"] if d["window_to"] else "")),
            e(d["invoice_code"]), e(d["note"] or "")))
    out.append("</table></div></body></html>")
    return "".join(out)


# --------------------------------------------------------------------------- barcode labels
_LABEL_LAYOUTS = {   # layout -> (page css, label w, label h in mm, barcode height mm)
    "sheet": ("@page{size:A4;margin:0}body{padding:13mm 7mm}.grid{display:grid;grid-template-columns:repeat(3,63.5mm);grid-auto-rows:38.1mm;gap:0 2.5mm}.lb{width:63.5mm;height:38.1mm;padding:2mm 2.5mm}", 63.5, 38.1, 15),
    "small": ("@page{size:62mm 29mm;margin:0}body{padding:0}.lb{width:62mm;height:29mm;padding:1.5mm 2mm;page-break-after:always}", 62, 29, 11),
    "large": ("@page{size:100mm 50mm;margin:0}body{padding:0}.lb{width:100mm;height:50mm;padding:3mm 4mm;page-break-after:always}", 100, 50, 22),
}


def labels_html(items, kind, layout, copies, st):
    """Printable barcode labels: kind unit | carton | location; layout sheet (A4 3x7) | small (62x29mm) | large (100x50mm)."""
    import barcodes
    kind = kind if kind in ("unit", "carton", "location") else "unit"
    css, _w, _h, bh = _LABEL_LAYOUTS.get(layout, _LABEL_LAYOUTS["sheet"])
    labels, skipped, seen = [], [], set()
    for it in items:
        code = {"unit": it.get("barcode"), "carton": it.get("carton_barcode"), "location": it.get("pick_location")}[kind]
        if not code or (kind == "location" and code in seen):
            if not code:
                skipped.append(it["sku"])
            continue
        seen.add(code)
        try:
            bar = barcodes.svg(code, None, module=2, height=60, text=True)
        except ValueError:
            skipped.append(it["sku"])
            continue
        if kind == "location":
            head = "<div class='loc'>%s</div>" % e(code)
            sub = "<div class='mt'>%s</div>" % e(st.get("company_name", ""))
        else:
            tag = " &middot; %s pcs/carton" % it["units_per_carton"] if kind == "carton" and it.get("units_per_carton") else ""
            head = "<div class='nm'>%s</div>%s" % (e(it["name"]), ("<div class='ar' dir='rtl'>%s</div>" % e(it["name_ar"])) if it.get("name_ar") else "")
            sub = "<div class='mt'>%s%s%s%s</div>" % (e(it["sku"]), (" &middot; " + e(it["pack_desc"])) if it.get("pack_desc") else "", tag,
                                                      (" &middot; " + e(it["pick_location"])) if it.get("pick_location") else "")
        labels.extend(["<div class='lb'>%s%s%s</div>" % (head, bar, sub)] * copies)
    note = ("<div class='skip'>Skipped (no %s barcode): %s</div>" % (kind, e(", ".join(skipped)))) if skipped and kind != "location" else \
           ("<div class='skip'>Skipped (no rack location): %s</div>" % e(", ".join(skipped)) if skipped else "")
    style = ("body{margin:0;font-family:Roboto,Arial,sans-serif;color:#000;background:#fff}.lb{box-sizing:border-box;overflow:hidden;border:1px dashed #bbb;display:flex;flex-direction:column;justify-content:space-between}"
             ".nm{font-weight:700;font-size:9pt;line-height:1.15;max-height:2.4em;overflow:hidden}.ar{font-size:8.5pt;line-height:1.15;max-height:1.2em;overflow:hidden}"
             ".mt{font-size:7pt;color:#222}.loc{font-weight:800;font-size:20pt;text-align:center}.lb svg{width:100%%;height:%dmm}"
             ".btn{position:fixed;top:10px;right:14px;background:#0c773f;color:#fff;border:0;border-radius:6px;padding:8px 14px;cursor:pointer}"
             ".skip{font:12px Arial;color:#9a3412;background:#fff7ed;padding:6px 10px;margin:8px}.wrap{display:flex;flex-wrap:wrap;gap:6px;padding:8px}"
             "@media print{.btn,.skip{display:none}.lb{border:0}.wrap{display:block;padding:0}}" % bh)
    grid = "<div class='grid'>%s</div>" if layout == "sheet" else "<div class='wrap'>%s</div>"
    return ("<!doctype html><html><head><meta charset='utf-8'><title>Labels</title><style>%s%s</style></head><body>"
            "<button class='btn' id='printbtn'>Print labels</button><script src='/js/print.js'></script>%s%s</body></html>") % (
        style, css, note, grid % "".join(labels))
