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


CATALOG_CSS = """
@page{size:A4;margin:0}
body{background:#dfe5e1}
.sheet{width:210mm;height:297mm;margin:16px auto;background:#fff;box-shadow:0 2px 12px #0002;position:relative;overflow:hidden;padding:24mm 12mm 14mm;break-after:page;break-inside:avoid}
.sheet:last-of-type{break-after:auto}
.sheet .hd{position:absolute;top:0;left:0;right:0;height:18mm;padding:0 12mm;display:flex;align-items:center;justify-content:space-between;border-bottom:1.2mm solid #0c773f}
.sheet .hd img{height:9mm}.sheet .hd .n{font-size:11px;color:#5b6660}
.sheet .ft{position:absolute;bottom:0;left:0;right:0;height:10mm;padding:0 12mm;display:flex;align-items:center;justify-content:space-between;background:#024522;color:#fff;font-size:10px}
.sec{height:11mm;display:flex;align-items:center;justify-content:space-between;color:#024522;font-size:19px;font-weight:800;border-left:1.6mm solid #03944b;padding-left:3mm;margin-bottom:3mm}
.sec span{font-weight:600;font-size:16px;color:#0c773f}
.pg{display:grid;gap:5mm;margin-bottom:5mm}.pg.c3{grid-template-columns:repeat(3,58.6mm)}.pg.c4{grid-template-columns:repeat(4,42.7mm)}
.sq{border:1px solid #d6ddd9;border-radius:3mm;overflow:hidden;display:flex;flex-direction:column}
.c3 .sq{height:76mm}.c4 .sq{height:57mm}
.sq .ph{aspect-ratio:1/1;width:100%;background:#fff;display:flex;align-items:center;justify-content:center;flex:none;padding:3mm}
.c3 .sq .ph{height:55mm;width:auto}.c4 .sq .ph{height:39mm;width:auto}
.sq .ph img{width:100%;height:100%;object-fit:contain}
.sq .tx{flex:1;border-top:1px solid #e3e8e5;background:#f6faf7;padding:1.5mm 3mm;display:flex;flex-direction:column;justify-content:center;gap:.6mm;min-height:0}
.sq .nm{font-weight:700;font-size:12.5px;line-height:1.2;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.c4 .sq .nm{font-size:10.5px}
.sq .pr{font-weight:900;font-size:19px;color:#0c773f;line-height:1.1}.c4 .sq .pr{font-size:15px}
.cv{display:flex;flex-direction:column;justify-content:center;gap:10mm;padding:0 22mm}
.cv img{width:95mm}.cv .cover{margin:0}.cv .cover .t1,.cv .cover .t2{font-size:64px}.cv p{font-size:15px;margin:0}
@media print{body{background:#fff}.sheet{margin:0;box-shadow:none}}
"""


def catalog_html(products, categories, st, target, cols=3, breaks=True):
    """Printable A4 catalogue: a grid of square product pictures with the name and the price only.
    breaks=True starts every category on a new page; False lets short categories share a page. Pages are laid out here in
    millimetres (not left to the browser), so a card or a heading is never cut by a page edge."""
    cols = 4 if cols == 4 else 3
    card_h, gap, sec_h, room = (57, 5, 14, 259) if cols == 4 else (76, 5, 14, 259)          # room = 297 - 24 top - 14 bottom
    by_cat = {}
    for p in products:
        by_cat.setdefault(p["category"], []).append(p)
    pages, left = [], 0
    for c in categories:
        items = by_cat.get(c["slug"]) or []
        rows_ = [items[i:i + cols] for i in range(0, len(items), cols)]
        fresh = True
        for row in rows_:
            need = card_h + gap + (sec_h if fresh else 0)
            if not pages or left < need - gap or (fresh and breaks and pages[-1]):
                pages.append([])
                left, need = room, card_h + gap + sec_h                # the heading is repeated on a continuation page
                fresh = True
            if fresh:
                pages[-1].append((c, []))
            pages[-1][-1][1].append(row)
            left -= need
            fresh = False
    logo = _logo_uri()
    mark = "<img src='%s' alt='Topline'>" % logo if logo else "<b>TOPLINE</b>"
    vat = "Prices in GBP per sale unit, excluding VAT" if st.get("vat_registered") == "1" else "Prices in GBP per sale unit"
    out = ["<!doctype html><html><head><meta charset='utf-8'><title>Topline catalogue</title><link rel='icon' href='/media/brand/favicon.png'><style>%s%s</style></head><body>"
           "<button class='btn' id='printbtn'>Print / Save PDF</button><script src='/js/print.js'></script>" % (CSS, CATALOG_CSS)]
    out.append("<section class='sheet cv'>%s<div class='cover'><div class='t1'>Product</div><div class='t2'>Catalogue</div></div>"
               "<p>Prepared for <b>%s</b><br>%s</p><p class='muted'>%s. Availability upon request.<br>%s<br>%s</p></section>" % (
                   mark, e(target.get("business_name") or target["name"]), today(), vat, e(st.get("company_address", "")), e(st.get("company_phone", ""))))
    for n, blocks in enumerate(pages, 2):
        out.append("<section class='sheet'><div class='hd'>%s<div class='n'>%s</div></div>" % (mark, e(blocks[0][0]["name_en"]) if len(blocks) == 1 else "Product catalogue"))
        for c, rows_ in blocks:
            out.append("<div class='sec'>%s<span dir='rtl' lang='ar'>%s</span></div><div class='pg c%d'>" % (e(c["name_en"]), e(c["name_ar"] or ""), cols))
            for p in (x for r in rows_ for x in r):
                img = "<img src='%s' alt=''>" % e(p["image"]) if p.get("image") else ""
                out.append("<div class='sq'><div class='ph'>%s</div><div class='tx'><div class='nm'>%s</div><div class='pr'>%s</div></div></div>" % (img, e(p["name"]), money(p["unit_price_p"])))
            out.append("</div>")
        out.append("<div class='ft'><span>%s</span><span>%s</span><span>%d / %d</span></div></section>" % (e(st.get("company_phone", "")), vat, n, len(pages) + 1))
    out.append("</body></html>")
    return "".join(out)


def catalog_csv(products):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["sku", "name", "category", "pack", "unit", "price_gbp", "vat_rate"])
    for p in products:
        w.writerow([p["sku"], p["name"], p["category_en"], p["pack_desc"] or "", p["sale_unit"],
                    "%.2f" % (p["unit_price_p"] / 100.0), p["vat_rate"]])
    return buf.getvalue()


def _disc_label(it):
    """'10%' for a percentage, the money amount otherwise."""
    if not it.get("disc_p"):
        return ""
    pct = (" (%s%%)" % format(it["disc_value"] / 100, "g")) if it["disc_kind"] == "pct" else ""
    return "-%s%s" % (money(it["disc_p"]), pct)


def bank_html(st, reference=None):
    """'How to pay' block from Settings > Invoice; empty when switched off or not filled in."""
    if st.get("inv_show_bank", "1") != "1" or not (st.get("inv_account_no") or st.get("inv_iban")):
        return ""
    rows_ = [("Bank", st.get("inv_bank_name")), ("Account name", st.get("inv_account_name")), ("Sort code", st.get("inv_sort_code")),
             ("Account number", st.get("inv_account_no")), ("IBAN", st.get("inv_iban")), ("SWIFT / BIC", st.get("inv_swift")), ("Payment reference", reference)]
    return "<div style='break-inside:avoid;border:1px solid #cfe3d7;background:#f4faf6;border-radius:8px;padding:10px 14px;margin-top:14px'><b>Pay by bank transfer</b><table style='margin:6px 0 0'>%s</table></div>" % "".join(
        "<tr><td style='border:0;padding:2px 8px 2px 0;width:150px;color:#5b6660'>%s</td><td style='border:0;padding:2px 0'><b>%s</b></td></tr>" % (k, e(v)) for k, v in rows_ if v)


def _lines_html(text):
    return "<br>".join(e(x) for x in str(text or "").splitlines())


def invoice_html(inv, st):
    vat_on = st.get("vat_registered") == "1"
    out = [_head("Invoice " + inv["code"], st)]
    cust = "<br>".join(e(x) for x in [inv["customer_business"] or inv["customer_name"], inv["customer_address"],
                                     " ".join(filter(None, [inv["customer_city"], inv["customer_postcode"]]))] if x)
    out.append("<div style='display:flex;justify-content:space-between;gap:20px'><div><b>Invoice to</b><br>%s</div>"
               "<div class='right'><b style='font-size:18px'>INVOICE %s</b><br>Issued: %s<br>Due: %s<br>Status: <b>%s</b>%s</div></div>" % (
                   cust, e(inv["code"]), e(inv["issue_date"]), e(inv["due_date"]), e(inv["status"].replace("_", " ")),
                   ("<br>VAT no: " + e(st["company_vat_no"])) if vat_on and st.get("company_vat_no") else ""))
    disc = bool(inv.get("discount_p"))
    out.append("<table style='margin-top:18px'><tr><th>Description</th><th class='num'>Qty</th><th class='num'>Unit price</th>%s%s<th class='num'>Net</th></tr>" %
               ("<th class='num'>Discount</th>" if disc else "", "<th class='num'>VAT</th>" if vat_on else ""))
    for it in inv["items"]:
        out.append("<tr><td>%s</td><td class='num'>%d</td><td class='num'>%s</td>%s%s<td class='num'>%s</td></tr>" % (
            e(it["description"]), it["qty"], money(it["unit_price_p"]), ("<td class='num'>%s</td>" % _disc_label(it)) if disc else "",
            ("<td class='num'>%s%%</td>" % it["vat_rate"]) if vat_on else "", money(it["line_net_p"])))
    for ch in inv.get("charges") or []:
        out.append("<tr><td>%s</td><td class='num'></td><td class='num'></td>%s%s<td class='num'>%s</td></tr>" % (
            e(ch["description"]), "<td></td>" if disc else "", ("<td class='num'>%s%%</td>" % ch["vat_rate"]) if vat_on else "", money(ch["net_p"])))
    out.append("</table><table class='tot' style='width:300px;margin-left:auto'>")
    if disc:
        out.append("<tr><td>Discount given</td><td class='num'>-%s</td></tr>" % money(inv["discount_p"]))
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
    if inv.get("note"):
        out.append("<p><b>Note:</b> %s</p>" % _lines_html(inv["note"]))
    if inv["due_p"] > 0:
        out.append(bank_html(st, inv["code"]))
    if st.get("inv_terms"):
        out.append("<p class='muted' style='break-inside:avoid'><b>Terms</b><br>%s</p>" % _lines_html(st["inv_terms"]))
    out.append("<div class='foot'>%s %s</div></div></body></html>" % (_lines_html(st.get("inv_footer") or "Thank you for your business."), e(st.get("company_name", ""))))
    return "".join(out)


def invoice_internal_html(inv, st):
    """The company's own copy: cost, distributor price and who earned what. Never sent to a customer."""
    e_ = lambda v: "—" if v is None else money(v)
    dist = inv.get("distributor_name")
    out = [_head("INTERNAL " + inv["code"], st),
           "<div style='background:#b3261e;color:#fff;padding:8px 14px;border-radius:8px;font-weight:700;margin-bottom:14px'>INTERNAL COPY — NOT FOR THE CUSTOMER &nbsp;·&nbsp; <span dir='rtl' lang='ar'>نسخة داخلية للشركة — لا تُسلَّم للعميل</span></div>",
           "<div style='display:flex;justify-content:space-between;gap:20px'><div><b>Customer</b><br>%s<br><br><b>Distributor</b><br>%s</div><div class='right'><b style='font-size:18px'>INVOICE %s</b><br>Issued: %s<br>Due: %s<br>Status: <b>%s</b><br>Created by: %s%s</div></div>" % (
               e(inv["customer_business"] or inv["customer_name"]), e(dist or "Direct sale"), e(inv["code"]), e(inv["issue_date"]), e(inv["due_date"]), e(inv["status"].replace("_", " ")),
               e(inv.get("creator_name") or ""), ("<br>Order: " + e(inv["reservation_code"])) if inv.get("reservation_code") else ""),
           "<table style='margin-top:18px'><tr><th>Product</th><th class='num'>Qty</th><th class='num'>Unit cost</th>%s<th class='num'>Sold at</th><th class='num'>Net sale</th><th class='num'>Cost</th>%s<th class='num'>Company profit</th></tr>" % (
               ("<th class='num'>Distributor price</th>", "<th class='num'>Distributor profit</th>") if dist else ("", ""))]
    net = cost = dp = 0
    missing = False
    for it in inv["items"]:
        left = it["qty"] - it["credited_qty"]
        n, d = it["line_net_p"] - it["credited_net_p"], it["dist_profit_p"] - it["credited_dist_p"]
        c = None if it["unit_cost_p"] is None else it["cost_p"]
        missing = missing or c is None
        net, cost, dp = net + n, cost + (c or 0), dp + d
        out.append("<tr><td>%s%s</td><td class='num'>%d</td><td class='num'>%s</td>%s<td class='num'>%s</td><td class='num'>%s</td><td class='num'>%s</td>%s<td class='num'>%s</td></tr>" % (
            e(it["description"]), "<br><small>%d credited</small>" % it["credited_qty"] if it["credited_qty"] else "", left, e_(it["unit_cost_p"]), "<td class='num'>%s</td>" % e_(it["dist_unit_p"]) if dist else "",
            money(it["unit_price_p"]), money(n), e_(c), "<td class='num'>%s</td>" % money(d) if dist else "", "—" if c is None else _signed(n - c - d)))
    chg = sum(c["net_p"] - c["credited_net_p"] for c in inv["charges"])
    profit = net - cost - dp
    rows_ = [("Goods sold (net)", money(net)), ("Cost of goods", "-" + money(cost))] + ([("Distributor profit", "-" + money(dp))] if dist else [])
    out.append("</table><table class='tot' style='width:340px;margin-left:auto'>%s<tr class='grand'><td>Company profit on goods</td><td class='num'>%s</td></tr><tr><td>Margin</td><td class='num'>%s</td></tr>" % (
        "".join("<tr><td>%s</td><td class='num'>%s</td></tr>" % r for r in rows_), _signed(profit), "%.1f%%" % (profit * 100.0 / net) if net else "—"))
    if chg:
        out.append("<tr><td>Delivery and other charges billed</td><td class='num'>%s</td></tr>" % money(chg))
    out.append("<tr><td>VAT (not income)</td><td class='num'>%s</td></tr><tr><td>Invoice total</td><td class='num'>%s</td></tr><tr><td>Paid</td><td class='num'>%s</td></tr><tr><td>Balance due</td><td class='num'>%s</td></tr></table>" % (
        money(inv["vat_p"]), money(inv["total_p"]), money(inv["paid_p"]), money(inv["due_p"])))
    if missing:
        out.append("<p style='color:#b3261e'><b>Some lines have no recorded cost, so the profit above is overstated.</b></p>")
    out.append("<p class='muted'>Quantities and amounts are after credit notes. Profit is before rent, wages and other overheads.</p></div></body></html>")
    return "".join(out)


def _signed(p):
    return ("-" if p < 0 else "") + money(abs(p))


OFFER_CSS = """
*{box-sizing:border-box}body{margin:0;font-family:'Segoe UI',Tahoma,Arial,sans-serif;color:#17231c;background:#f4f7f5}
.w{max-width:1000px;margin:auto;padding:16px}.top{background:#fff;border-radius:14px;padding:16px 20px;border-top:5px solid #14532d;display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}
.top img{height:46px;max-width:60vw;object-fit:contain}.hero{background:#14532d;color:#fff;border-radius:14px;padding:22px 20px;margin:12px 0}.hero h1{margin:0 0 6px;font-size:28px;line-height:1.25;unicode-bidi:plaintext}.hero p{margin:0 0 10px;white-space:pre-line;unicode-bidi:plaintext}
.till{display:inline-block;background:#f5c518;color:#2a2200;border-radius:8px;padding:5px 12px;font-weight:700;font-size:14px}
.g{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}.c{background:#fff;border:1px solid #dde6e0;border-radius:12px;overflow:hidden;display:flex;flex-direction:column;position:relative;break-inside:avoid}
.c .p{aspect-ratio:1;padding:10px;display:grid;place-items:center}.c .p img{width:100%;height:100%;object-fit:contain}.c .t{padding:10px 12px 12px;border-top:1px solid #eef3f0;display:flex;flex-direction:column;gap:4px;flex:1}
.nm{font-weight:600;font-size:14px;line-height:1.3;flex:1}.pr b{font-size:20px;color:#14532d}.pr s{color:#5b6660;font-size:13px;margin-left:6px}.mq{font-size:12px;color:#5b6660}
.of{position:absolute;top:8px;left:8px;background:#b3261e;color:#fff;border-radius:7px;font-size:13px;font-weight:700;padding:3px 8px}
.b{display:inline-block;border:0;background:#14532d;color:#fff;border-radius:10px;padding:12px 18px;font:600 15px inherit;font-family:inherit;text-decoration:none;cursor:pointer}.b.l{background:#fff;color:#14532d;border:1px solid #14532d}
.act{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0}.f{color:#5b6660;font-size:13px;text-align:center;padding:14px}
@media(max-width:820px){.g{grid-template-columns:repeat(3,1fr)}}@media(max-width:560px){.g{grid-template-columns:repeat(2,1fr);gap:10px}.w{padding:10px}.hero h1{font-size:23px}.act .b{flex:1;text-align:center}}
@media print{@page{size:A4;margin:10mm}body{background:#fff}.w{max-width:none;padding:0}.act{display:none}.g{grid-template-columns:repeat(4,1fr);gap:8px}*{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""


def offer_html(d, st, public=True):
    """The offer's own catalogue: one page that reads well on a phone and prints on A4. Used by the public link and inside the system."""
    import re
    import urllib.parse
    o, logo = d["offer"], _logo_uri()
    out = ["<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><meta name='robots' content='noindex'><title>%s</title><link rel='icon' href='/media/brand/favicon.png'><style>%s</style></head><body><div class='w'>" % (e(o["title"]), OFFER_CSS),
           "<div class='top'>%s<div>%s</div></div>" % ("<img src='%s' alt='Topline'>" % logo if logo else "<b>TOPLINE</b>", ("<b>%s</b>" % e(d["seller"])) if d["seller"] else ""),
           "<div class='hero'><h1>%s</h1>%s<span class='till'>%s → %s</span></div><div class='g'>" % (e(o["title"]), "<p>%s</p>" % e(o["note"]) if o["note"] else "", e(o["valid_from"]), e(o["valid_to"]))]
    for i in d["items"]:
        out.append("<div class='c'>%s<div class='p'>%s</div><div class='t'><div class='nm'>%s%s</div><div class='pr'><b>%s</b>%s</div>%s</div></div>" % (
            "<span class='of'>-%d%%</span>" % i["off_pct"] if i["off_pct"] else "", "<img src='%s' alt=''>" % e(i["image"]) if i["image"] else "", e(i["name"]),
            "<div dir='rtl' lang='ar'>%s</div>" % e(i["name_ar"]) if i["name_ar"] else "", money(i["price_p"]), "<s>%s</s>" % money(i["normal_p"]) if i["off_pct"] else "",
            "<div class='mq'>From %d · <span lang='ar'>من %d</span></div>" % (i["min_qty"], i["min_qty"]) if i["min_qty"] > 1 else ""))
    num = re.sub(r"\D", "", (d["phone"] or "").split("/")[0])
    num = "44" + num[1:] if num.startswith("0") and len(num) == 11 else num
    wa = "<a class='b' href='https://wa.me/%s?text=%s' rel='noopener'>Order on WhatsApp · اطلب بالواتساب</a>" % (num, urllib.parse.quote("%s (%s)" % (o["title"], o["code"]))) if 10 <= len(num) <= 15 else ""
    out.append("</div><div class='act'>%s<a class='b l' href='/app#/offers'>Sign in to order · دخول</a><button class='b l' id='printbtn'>Print / PDF · طباعة</button></div>" % wa)
    out.append("<div class='f'>%s per sale unit%s. While stocks last.<br>%s · %s</div></div><script src='/js/print.js'></script></body></html>" % (
        "Prices in GBP", ", excluding VAT" if st.get("vat_registered") == "1" else "", e(st.get("company_name", "")), e(st.get("company_phone", ""))))
    return "".join(out)


OFFER_OVER = """<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><meta name='robots' content='noindex'><title>Topline</title></head>
<body style='font-family:Segoe UI,Tahoma,Arial,sans-serif;text-align:center;padding:60px 20px;color:#17231c'><h1 lang='ar' dir='rtl'>انتهى هذا العرض</h1><p>This offer has ended.</p><p><a href='/'>Topline</a></p></body></html>"""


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
    for ch in cn.get("charges") or []:
        out.append("<tr><td>%s</td><td></td><td></td>%s<td class='num'>%s</td></tr>" % (e(ch["description"]), ("<td class='num'>%s%%</td>" % ch["vat_rate"]) if vat_on else "", money(ch["net_p"])))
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
    if st["closing_p"] > 0:
        out.append(bank_html(st_set, cu["code"]))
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
