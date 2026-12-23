"""Printable documents between the company and a distributor: invoice at the distributor's price, invoice for the price difference, statement."""
from html import escape as e

from exports import _head, _signed, money


def _party(a):
    return "<br>".join(x for x in (e(a.get("business_name") or a["name"]), e(a.get("address") or ""), e(" ".join(filter(None, [a.get("city"), a.get("postcode")])))) if x)


def _top(left, title, right):
    return "<div style='display:flex;justify-content:space-between;gap:20px'><div>%s</div><div class='right'><b style='font-size:18px'>%s</b><br>%s</div></div>" % (left, title, right)


def distributor_invoice(inv, dist, st):
    """The company's invoice to the distributor for one sale, at the distributor's price. The VAT invoice of the sale stays the customer's one."""
    code = "D" + inv["code"]
    out = [_head(code, st), _top("<b>Distributor</b><br>" + _party(dist), "DISTRIBUTOR INVOICE " + e(code), "Date: %s<br>Customer invoice: <b>%s</b><br>Status: <b>%s</b>" % (
        e(inv["issue_date"]), e(inv["code"]), "waiting for the customer's payment" if inv["due_p"] else "settled")),
        "<table style='margin-top:18px'><tr><th>Description</th><th class='num'>Qty</th><th class='num'>Distributor price</th><th class='num'>Net</th></tr>"]
    total = sales = profit = 0
    for i in inv["items"]:
        left = i["qty"] - i["credited_qty"]
        net = left * (i["dist_unit_p"] or 0)
        total, sales, profit = total + net, sales + i["line_net_p"] - i["credited_net_p"], profit + i["dist_profit_p"] - i["credited_dist_p"]
        out.append("<tr><td>%s%s</td><td class='num'>%d</td><td class='num'>%s</td><td class='num'>%s</td></tr>" % (
            e(i["description"]), "<br><small>%d returned</small>" % i["credited_qty"] if i["credited_qty"] else "", left, money(i["dist_unit_p"]), money(net)))
    out.append("</table><table class='tot' style='width:360px;margin-left:auto'><tr class='grand'><td>Total at distributor price</td><td class='num'>%s</td></tr><tr><td>Sold to the customer for (net)</td><td class='num'>%s</td></tr>"
               "<tr><td><b>Distributor profit</b></td><td class='num'><b>%s</b></td></tr></table>" % (money(total), money(sales), money(profit)))
    out.append("<p class='muted'>All amounts exclude VAT. This document settles the account between %s and the distributor. It is not a VAT invoice: VAT on this sale is charged once, on customer invoice %s.</p></div></body></html>" % (
        e(st.get("company_name", "")), e(inv["code"])))
    return "".join(out)


def profit_invoice(p, st):
    """The distributor's invoice to the company for the price difference."""
    out = [_head(p["code"], st)]
    if p["status"] == "void":
        out.append("<div style='background:#b3261e;color:#fff;padding:8px 14px;border-radius:8px;font-weight:700;margin-bottom:14px'>CANCELLED</div>")
    out.append(_top("<b>From (distributor)</b><br>%s<br><br><b>To</b><br>%s<br>%s" % (_party(p["distributor"]), e(st.get("company_name", "")), e(st.get("company_address", ""))),
                    "PROFIT INVOICE " + e(p["code"]), "Date: %s<br>Status: <b>%s</b>" % (e(p["issue_date"]), e(p["state"].replace("_", " ")))))
    out.append("<p>Difference between the distributor price and the price charged to the customer:</p><table><tr><th>Customer invoice</th><th>Date</th><th>Customer</th><th class='num'>Sold for</th><th class='num'>At distributor price</th><th class='num'>Difference</th></tr>")
    for i in p["items"]:
        out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td class='num'>%s</td><td class='num'>%s</td><td class='num'>%s</td></tr>" % (
            e(i["code"]), e(i["issue_date"]), e(i["customer"]), money(i["sales_p"]), money(i["dist_value_p"]), _signed(i["amount_p"])))
    out.append("</table><table class='tot' style='width:320px;margin-left:auto'><tr class='grand'><td>Total</td><td class='num'>%s</td></tr><tr><td>Paid</td><td class='num'>%s</td></tr><tr><td>Still to pay</td><td class='num'>%s</td></tr></table>" % (
        money(p["total_p"]), money(p["paid_p"]), money(0 if p["status"] == "void" else p["total_p"] - p["paid_p"])))
    out.append("<p class='muted'>Amounts exclude VAT and no VAT is charged here. A VAT-registered distributor may have to add VAT and a VAT number: check with your accountant before using this document for VAT.</p></div></body></html>")
    return "".join(out)


def statement(s, st):
    d, t, n = s["distributor"], s["totals"], s["now"]
    row = lambda k, v, b="": "<tr%s><td>%s</td><td class='num'>%s</td></tr>" % (b, k, v)
    out = [_head("Distributor statement " + d["code"], st), _top("<b>Statement for</b><br>" + e(d["name"]), "DISTRIBUTOR STATEMENT", "Account: %s<br>Period: %s to %s" % (e(d["code"]), e(s["date_from"] or "start"), e(s["date_to"])))]
    out.append("<div style='display:flex;gap:30px;align-items:flex-start;margin-top:14px'><table class='tot'>%s</table><table class='tot'>%s</table></div>" % (
        "".join((row("Sales before discount", money(t["gross_p"])), row("Discounts", "-" + money(t["discount_p"])), row("Returns", "-" + money(t["returns_p"])) if t["returns_p"] else "",
                 row("Sales to customers", money(t["sales_p"]), " class='grand'"), row("Value at distributor price", money(t["dist_value_p"])), row("<b>Distributor profit</b>", "<b>%s</b>" % _signed(t["profit_p"])))),
        "".join((row("Profit payable now", _signed(n["due_p"])), row("Waiting for customer payment", _signed(n["waiting_p"])), row("Profit settled so far", money(n["settled_p"])),
                 row("Profit remaining", _signed(n["remaining_p"]), " class='grand'"), row("Paid invoices in period", str(t["paid_invoices"])), row("Unpaid invoices in period", "%d (%s)" % (t["open_invoices"], money(t["open_p"])))))))
    out.append("<h2>Profit account</h2><table><tr><th>Date</th><th>Reference</th><th>Type</th><th>Invoice / reference</th><th class='num'>Profit</th><th class='num'>Paid / returned</th><th class='num'>Balance</th></tr>"
               "<tr><td colspan='6'><b>Opening balance</b></td><td class='num'>%s</td></tr>" % _signed(s["opening_p"]))
    for l in s["lines"]:
        out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td class='num'>%s</td><td class='num'>%s</td><td class='num'>%s</td></tr>" % (
            e(l["date"]), e(l["ref"]), e(l["type"].replace("_", " ")), e(l["invoice"] or ""), money(l["in_p"]) if l["in_p"] else "", money(l["out_p"]) if l["out_p"] else "", _signed(l["balance_p"])))
    out.append("<tr><td colspan='6'><b>Closing balance</b></td><td class='num'><b>%s</b></td></tr></table><h2>Invoices</h2><table><tr><th>Invoice</th><th>Date</th><th>Customer</th><th class='num'>Sales</th><th class='num'>Profit</th>"
               "<th class='num'>Customer owes</th><th>Status</th></tr>" % _signed(s["closing_p"]))
    for i in s["invoices"]:
        out.append("<tr><td>%s</td><td>%s</td><td>%s</td><td class='num'>%s</td><td class='num'>%s</td><td class='num'>%s</td><td>%s</td></tr>" % (
            e(i["code"]), e(i["issue_date"]), e(i["customer_business"] or i["customer_name"]), money(i["goods_p"]), _signed(i["profit_p"]), money(i["due_p"]) if i["due_p"] else "", "unpaid" if i["due_p"] else "paid"))
    out.append("</table><div class='foot'>Amounts exclude VAT, except what customers owe. %s</div></div></body></html>" % e(st.get("company_name", "")))
    return "".join(out)
