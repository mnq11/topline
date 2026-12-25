"""The printable A4 catalogue: cover, a divider page before each category, and grids of product cards with one customer's prices."""
import os
from html import escape as e

import catalog
from db import today
from exports import CSS, money

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "media", "cutouts")
STYLE = """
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
.sq .ph{width:100%;background:#fff;display:flex;align-items:center;justify-content:center;flex:none;padding:3mm}
.c3 .sq .ph{height:50mm}.c4 .sq .ph{height:35mm}
.sq .ph img{width:100%;height:100%;object-fit:contain}
.sq .tx{flex:1;border-top:1px solid #e3e8e5;background:#f6faf7;padding:1.2mm 3mm;display:flex;flex-direction:column;justify-content:center;gap:.5mm;min-height:0}
.sq .nm{font-weight:700;font-size:12.5px;line-height:1.2;max-height:2.4em;overflow:hidden}.c4 .sq .nm{font-size:10.5px}
.sq .pk{font-size:10.5px;line-height:1.25;color:#5b6660;white-space:nowrap;overflow:hidden}.c4 .sq .pk{font-size:9px}
.sq .ex{font-size:10px;line-height:1.2;font-weight:700;color:#8a5a00;white-space:nowrap}.c4 .sq .ex{font-size:8.5px}
.sq:has(.ex) .nm{font-size:11.5px}.c4 .sq:has(.ex) .nm{font-size:9.5px}.sq:has(.ex) .pr{font-size:16px}.c4 .sq:has(.ex) .pr{font-size:13px}
.sq .al{font-size:10px;line-height:1.2;color:#37453d;white-space:nowrap;overflow:hidden}.c4 .sq .al{font-size:8.5px}.sq:has(.al) .pr{font-size:15px}.c4 .sq:has(.al) .pr{font-size:12.5px}.sq:has(.al) .nm{font-size:11.5px;max-height:1.2em}.c4 .sq:has(.al) .nm{font-size:9.5px}
.sq .pr{font-weight:900;font-size:19px;color:#0c773f;line-height:1.1;white-space:nowrap}.c4 .sq .pr{font-size:15px}
.sq .pr small{font-size:10px;font-weight:500;color:#5b6660}.sq .pr s{font-size:11px;font-weight:500;color:#5b6660;margin-left:4px}
.cv{display:flex;flex-direction:column;justify-content:center;gap:10mm;padding:0 22mm}
.cv img{width:95mm}.cv .cover{margin:0}.cv .cover .t1,.cv .cover .t2{font-size:64px}.cv p{font-size:15px;margin:0}
.dv{color:#fff;padding:0}
.dv .dl{position:absolute;top:14mm;left:14mm;background:#fff;border-radius:4mm;padding:3mm 5mm}.dv .dl img{height:11mm;display:block}
.dv .dt{position:absolute;left:14mm;right:14mm;top:44mm;text-align:center}.dv .da{font-size:74px;font-weight:900;line-height:1.3}.dv .de{font-size:40px;font-weight:800;line-height:1.15;margin-top:2mm}
.dv .dg{font-size:22px;font-weight:500;margin-top:3mm;line-height:1.35}
.dv .c1,.dv .c2{position:absolute;border-radius:50%;background:rgba(255,255,255,.1)}.dv .c1{width:250mm;height:250mm;left:-20mm;top:150mm}.dv .c2{width:110mm;height:110mm;right:-35mm;top:-30mm}
.dv .dr{position:absolute;left:8mm;right:8mm;bottom:16mm;height:125mm;display:flex;align-items:flex-end;justify-content:center;gap:4mm}
.dv .dr div{display:flex;align-items:flex-end;justify-content:center}.dv .dr .m{height:122mm;width:74mm}.dv .dr .s{height:84mm;width:36mm}.dv .dr.few .s{width:52mm}.dv .dr.one .m{width:130mm}
.dv .dr img{width:100%;height:100%;object-fit:contain;object-position:bottom}
.dv.wp .dp{position:absolute;left:0;right:0;top:0;height:207mm;background-size:cover;background-position:center}.dv.wp .db{position:absolute;left:0;right:0;bottom:0;height:92mm}
.dv.wp .dt{top:216mm}.dv.wp .da{font-size:56px}.dv.wp .de{font-size:32px}.dv.wp .dg{font-size:19px;margin-top:1.5mm}
@media print{body{background:#fff}.sheet{margin:0;box-shadow:none}}
"""


def _date(iso):
    y, m, d = iso.split("-")
    return "%d %s %s" % (int(d), "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[int(m) - 1], y)


def _cutout(p):
    """Transparent product picture when there is one, else the normal photo."""
    sku = p["sku"]
    return "/media/cutouts/%s.webp" % sku if os.path.basename(sku) == sku and os.path.isfile(os.path.join(ROOT, sku + ".webp")) else p.get("image")


def divider(c, items, mark):
    """One full page that introduces a category: its own photo, or the category's products on its colour."""
    line = lambda cls, v, ar: "<div class='%s'%s>%s</div>" % (cls, " dir='rtl' lang='ar'" if ar else "", e(v)) if v else ""
    words = "<div class='dt'>%s%s%s%s</div>" % (line("da", c["title_ar"], True), line("de", c["title_en"], False), line("dg", c["tagline_ar"], True), line("dg", c["tagline_en"], False))
    logo = "<div class='dl'>%s</div>" % mark
    if c["layout"] == "photo" and c["image_url"]:
        return "<section class='sheet dv wp'><div class='dp' style=\"background-image:url('%s')\"></div><div class='db' style='background:%s'></div>%s%s</section>" % (e(c["image_url"]), e(c["color"]), logo, words)
    pics = [x for x in (_cutout(p) for p in items) if x][:5]
    order = [k for k in (3, 1, 0, 2, 4) if k < len(pics)]                    # the first product stands in the middle, larger
    return "<section class='sheet dv' style='background-color:%s'><div class='c1'></div><div class='c2'></div>%s%s<div class='dr%s'>%s</div></section>" % (
        e(c["color"]), logo, words, " one" if len(order) == 1 else " few" if len(order) < 4 else "", "".join("<div class='%s'><img src='%s' alt=''></div>" % ("s" if k else "m", e(pics[k])) for k in order))


def paginate(products, categories, cols, breaks, dividers):
    """A page is a list of (category, rows of products), or a tuple (divider row, products)."""
    card_h, gap, sec_h, room = (57 if cols == 4 else 76), 5, 14, 259          # room = 297 - 24 top - 14 bottom
    by_cat = {}
    for p in products:
        by_cat.setdefault(p["category"], []).append(p)
    pages, left = [], 0
    for c in categories:
        items = by_cat.get(c["slug"]) or []
        if items and dividers and c["slug"] in dividers:
            pages.append((dividers[c["slug"]], items))
            left = 0
        fresh = True
        for row in (items[i:i + cols] for i in range(0, len(items), cols)):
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
    return pages


def catalog_html(products, categories, st, target, cols=3, breaks=True, dividers=None, standard=None):
    """breaks=True starts every category on a new page; False lets short categories share a page. dividers: {slug: covers.listing row}.
    standard: {product id: standard price}, printed crossed out where this customer pays less. Pages are laid out here in millimetres
    (not left to the browser), so a card or a heading is never cut by a page edge."""
    cols = 4 if cols == 4 else 3
    shown, also = {p["id"] for p in products}, {}
    for p in products:
        if p.get("root_id") in shown:
            also.setdefault(p["root_id"], []).append(p)
    products = [p for p in products if p.get("root_id") not in shown]
    unit = lambda p: catalog.SALE_UNITS.get(p["sale_unit"], (p["sale_unit"],))[0]
    pages = paginate(products, categories, cols, breaks or bool(dividers), dividers)
    mark = "<img src='/media/brand/logo.png' alt='Topline'>"               # a link, not embedded: it stands on every page
    vat = "Prices in GBP, excluding VAT" if st.get("vat_registered") == "1" else "Prices in GBP"
    who = target.get("business_name") or target["name"]
    out = ["<!doctype html><html><head><meta charset='utf-8'><title>Topline catalogue - %s</title><link rel='icon' href='/media/brand/favicon.png'><style>%s%s</style></head><body>"
           "<button class='btn' id='printbtn'>Print</button><script src='/js/print.js'></script>" % (e(who), CSS, STYLE)]
    out.append("<section class='sheet cv'>%s<div class='cover'><div class='t1'>Product</div><div class='t2'>Catalogue</div></div>"
               "<p>Prepared for <b>%s</b><br>%s</p><p class='muted'>%s. Availability upon request.<br><b>%s</b><br>%s<br>%s</p></section>" % (
                   mark, e(who), today(), vat, e(st.get("company_name", "")), e(st.get("company_address", "")), e(st.get("company_phone", ""))))
    for n, blocks in enumerate(pages, 2):
        if isinstance(blocks, tuple):
            out.append(divider(blocks[0], blocks[1], mark))
            continue
        out.append("<section class='sheet'><div class='hd'>%s<div class='n'>%s</div></div>" % (mark, e(blocks[0][0]["name_en"]) if len(blocks) == 1 else "Product catalogue"))
        for c, rows_ in blocks:
            out.append("<div class='sec'>%s<span dir='rtl' lang='ar'>%s</span></div><div class='pg c%d'>" % (e(c["name_en"]), e(c["name_ar"] or ""), cols))
            for p in (x for r in rows_ for x in r):
                img = "<img src='%s' alt=''>" % e(p["image"]) if p.get("image") else ""
                std = (standard or {}).get(p["id"])
                pack = p.get("pack_desc") or ("%d pcs" % p["units_per_carton"] if p.get("units_per_carton") else "")
                out.append("<div class='sq'><div class='ph'>%s</div><div class='tx'><div class='nm'>%s</div><div class='pk'>%s</div>%s<div class='pr'>%s <small>/ %s</small>%s</div>%s</div></div>" % (
                    img, e(p["name"]), e(pack), "<div class='ex'>Expiry: %s</div>" % _date(p["expiry_date"]) if p.get("expiry_date") else "", money(p["unit_price_p"]), e(unit(p)), "<s>%s</s>" % money(std) if std and std > p["unit_price_p"] else "",
                    "<div class='al'>%s</div>" % " &middot; ".join("<b>%s</b> / %s" % (money(x["unit_price_p"]), e(unit(x))) for x in also[p["id"]]) if p["id"] in also else ""))
            out.append("</div>")
        out.append("<div class='ft'><span>%s</span><span>%s</span><span>%d / %d</span></div></section>" % (e(st.get("company_phone", "")), vat, n, len(pages) + 1))
    out.append("</body></html>")
    return "".join(out)
