"""WhatsApp enquiry agent: answers "do you have ...?" questions in Arabic or English from the live catalogue.

Plain rules, no AI service: words are matched against product names, categories and a small Arabic word list. It only ever states what the
system knows (in stock / limited / not in stock now), never an exact stock figure, and shows prices only to a customer it recognises by number.
When it is not sure it says so and leaves the message for a person."""
import re

from catalog import SALE_UNITS, list_products
from db import get_setting, one, rows, today

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_ASK = ("متوفر", "متوفره", "متاح", "متاحه", "يتوفر", "تتوفر", "توفر", "موجود", "موجوده", "يوجد", "عندك", "عندكم", "لديكم", "معكم", "معاكم", "هل", "بكم", "كم", "سعر", "سعره", "اسعار", "باقي", "استفسار",
        "available", "availability", "stock", "have", "got", "price", "prices", "cost", "much", "sell", "enquiry", "inquiry", "any")
_OFFER = ("عرض", "عروض", "تخفيض", "تخفيضات", "خصم", "خصومات", "offer", "offers", "discount", "discounts", "promotion", "promotions", "deals")
_HELLO = ("سلام", "عليكم", "مرحبا", "اهلا", "هلا", "صباح", "مساء", "خير", "نور", "hello", "hi", "hey", "salam", "good", "morning", "evening", "afternoon")
_NOISE = set(_ASK + _OFFER + _HELLO) | set("""في فيه من على عن الى او و يا لو سمحت سمحتم فضلك فضلكم ممكن اريد ابغى ابغا ابي اشتي نشتي نبغى محتاج محتاجين نحتاج شكرا رجاء هذا هذه ذا منتج منتجات صنف اصناف نوع انواع حق حقكم اخي استاذ الان اليوم ايش شو وش ماهي ما هو هي لي لنا كل
 كرتون كرتونه كراتين صندوق صناديق حبه حبات علبه علب كميه كيس اكياس بعد كمان ايضا
 the a an of in on for do you is are there still me my i we us our want need would like to can could please pls and or with what which how your this that it today now thanks thank carton cartons case cases box boxes
 ctn ctns pack packs piece pieces product products item items some let know if know tell sir dear ok okay team guys""".split())
_OFFER_ONLY = set(_OFFER)

# Arabic (normalised: no "ال", أإآ=ا, ة=ه, ى=ي) -> words used in the English product names. Several words = any of them.
AR = {
    "شارك": "shark", "كليكز": "clickz", "ستينج": "sting", "ستنج": "sting", "ستينغ": "sting", "طاقه": "energy", "مشروب": "drink drinks juice", "مشروبات": "drink drinks juice", "راني": "rani", "جوافه": "guava", "مانجو": "mango", "مانجا": "mango", "منجا": "mango", "منقا": "mango",
    "برتقال": "orange", "خوخ": "peach", "اناناس": "pineapple", "تفاح": "apple", "عصير": "juice fruit", "عصاير": "juice fruit", "عصائر": "juice fruit", "فلوت": "float", "مشكل": "mix mixed", "يمني": "yemeni yemen", "يمنيه": "yemeni yemen", "ديكو": "dico", "هنا": "hana", "شاني": "shani", "مرحبا": "marhaba",
    "ريتا": "rita", "ليمون": "lemon lemonade lime", "نعناع": "mint", "موهيتو": "mojito", "توت": "berry berries", "احمر": "red", "ازرق": "blue", "اخضر": "green", "اسود": "black", "كاندي": "candy", "باشن": "passion", "جيمي": "jimi", "كولا": "cola", "بيج": "big", "بيغ": "big", "بيق": "big", "بطيخ": "melon", "شمام": "melon", "يوسفي": "tangerine", "ميرندا": "mirinda", "غازي": "fizzy cola rita", "غازيه": "fizzy cola rita",
    "سمن": "ghee", "سمنه": "ghee", "كماريا": "kamaria", "جبل": "mountain", "بنت": "bint", "حلبه": "fenugreek", "زبده": "butter", "شاي": "tea", "كبوس": "kbous", "فاصوليا": "beans", "فول": "fava", "كاليفورنيا": "california", "حدايق": "garden", "بسكويت": "biscuits", "بسكوت": "biscuits", "ابوولد": "abuwalad", "معمول": "ma'amoul", "تمر": "date dates", "تمور": "dates",
    "بوك": "puck", "جبن": "cheese", "جبنه": "cheese", "ماوده": "mawada", "موده": "mawada", "عشار": "eshar", "اشار": "eshar", "مخلل": "pickle eshar", "مخللات": "pickle eshar", "صلصه": "sauce", "شطه": "hot", "حار": "hot chilli chili", "حاره": "hot chilli chili", "خل": "vinegar", "كمون": "cumin", "كركم": "turmeric", "هرد": "turmeric", "كاري": "curry", "فلفل": "pepper peppers", "بهارات": "spices powder",
    "لحم": "meat", "لبان": "luban", "حناء": "henna", "حنا": "henna", "سدر": "sidr", "حلقه": "halqa", "قشر": "qeshr", "نجاة": "najat", "نجاه": "najat", "بسباس": "chilli chili", "قرع": "pumpkin", "بذور": "seeds seed", "مجدول": "majdwl", "عجوه": "ajwa", "صفاوي": "safawi", "سكري": "sukari", "خضري": "khudri", "زيت": "oil olive", "زيتون": "olive", "عفرين": "afrin afron", "سناكس": "sticks puffis balls", "شيبس": "sticks puffis balls", "بفك": "puffis", "ملح": "salt", "طماطم": "tomatoes",
    "رز": "rice", "ارز": "rice", "بسمتي": "basmati", "هندي": "indian", "نادي": "nadi", "حرض": "haradh", "حرضي": "haradh", "مقلي": "haradh", "عزف": "azaf", "ترث": "tourth", "معطر": "freshener", "معطرات": "freshener", "رحاب": "rehab", "نبيل": "nabeel", "نسيم": "naseem", "عود": "oud", "بخور": "incense censer", "مبخره": "censer", "عطر": "perfume parfum perfumed", "عطور": "perfume parfum perfumed", "مخمريه": "mukhamaria", "لطافه": "lattafa",
    "فاتيكا": "vatika", "شعر": "hair", "لوز": "almond", "ارجان": "argan", "ارغان": "argan", "هند": "coconut", "حبه السوداء": "seed", "سوداء": "black", "مساج": "massage", "تدليك": "massage", "كبير": "big large", "صغير": "small", "وسط": "medium", "خضراء": "green", "حمراء": "red", "زرقاء": "blue", "ابيض": "white",
}


def norm(w):
    w = re.sub(r"[\u060C\u061B\u061F\u066A-\u066D]", " ", re.sub(r"[\u064B-\u0652\u0640]", "", w))
    w = w.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").replace("ى", "ي")
    return w


def words(text):
    out = []
    for w in re.sub(r"[^\w\u0600-\u06FF']+", " ", norm(text.lower().translate(_DIGITS))).split():
        for pre in ("وال", "بال", "ال", "لل"):
            if w.startswith(pre) and len(w) - len(pre) >= 2:
                w = w[len(pre):]
                break
        out.append(w)
    return out


def lang_of(text):
    return "ar" if re.search(r"[\u0600-\u06FF]", text or "") else "en"


def intent(text, parsed):
    """order | offers | enquiry | hello | other"""
    ws = words(text)
    asks = "?" in text or "؟" in text or any(w in _ASK for w in ws)
    ordered = [p for p in parsed if p["status"] == "ok"]
    if ordered and not asks:
        return "order"
    if any(w in _OFFER_ONLY for w in ws) and not [w for w in ws if w not in _NOISE]:
        return "offers"
    if asks:
        return "enquiry"
    if ws and all(w in _NOISE for w in ws) and any(w in _HELLO for w in ws):
        return "hello"
    return "other"


def _stem(w):
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def _hay(p):
    ws = words("%s %s %s %s %s" % (p["name"], p["name_ar"] or "", p["category_en"], p["category_ar"] or "", p["sku"]))
    return {_stem(w) for w in ws}


def search(products, text):
    """(matches, sure). sure=False: part of the question was not understood, so the matches are only 'similar'."""
    toks = [w for w in dict.fromkeys(words(text)) if w not in _NOISE and not re.fullmatch(r"\d{1,4}", w)]
    if "مرحبا" in words(text) and len(toks) == 0:
        return [], True
    if not toks:
        return [], True
    hays = [(p, _hay(p)) for p in products]
    skus = [p for p in products if p["sku"].lower() in text.lower()]
    if skus:
        return skus, True
    known, unknown = [], 0
    for w in toks:
        alts = {_stem(w)} | {_stem(x) for x in AR.get(w, "").split()}
        if w.startswith(("و", "ب", "ل")) and w[1:] in AR:
            alts |= {_stem(x) for x in AR[w[1:]].split()}
        if any(alts & hay for _, hay in hays):
            known.append(alts)
        else:
            unknown += 1
    if not known:
        return [], False
    full = [p for p, hay in hays if all(a & hay for a in known)]
    if full:
        return full, not unknown
    scored = sorted(((sum(1 for a in known if a & hay), -p["id"], p) for p, hay in hays), key=lambda x: x[:2], reverse=True)
    top = scored[0][0]
    return ([x[2] for x in scored if x[0] == top] if top * 2 >= len(known) and top else []), False


def asked_qty(text):
    m = re.search(r"(\d{1,4})\s*(?:x\s*)?(?:cartons?|ctns?|cases?|boxes|box|كرتون|كرتونه|كرتونة|كراتين|صندوق|صناديق)", norm(text.lower().translate(_DIGITS)))
    return int(m.group(1)) if m else None


def _viewer(conn, account_id):
    a = one(conn.execute("SELECT * FROM accounts WHERE id=? AND role='customer' AND status='active'", (account_id,))) if account_id else None
    return a or {"id": 0, "role": "customer", "created_by_id": None}, a


_STATE = {"in_stock": ("✅ متوفر", "✅ in stock"), "low": ("🟡 متوفر بكمية محدودة", "🟡 limited stock"), "on_request": ("⏳ غير متوفر حالياً، ويمكن طلبه", "⏳ not in stock now, can be ordered")}


def _line(p, ar, price, qty):
    i = 0 if ar else 1
    state = _STATE[p["availability"]][i]
    if qty and p["availability"] != "on_request":
        ok = p["available"] >= qty
        state = (("✅ الكمية %d متوفرة" if ok else "🟡 متوفر، لكن الكمية %d غير متوفرة كاملة الآن") if ar else ("✅ %d available" if ok else "🟡 in stock, but not all %d right now")) % qty
    unit = p["unit_price_p"]
    for tier in p["tiers"]:
        if (qty or 1) >= tier["min_qty"]:
            unit = tier["unit_price_p"]
    cost = "" if not price else (" — £%.2f %s" % (unit / 100, {"carton": "للكرتون", "sack": "للكيس", "box": "للعلبة"}.get(p["sale_unit"], "/ " + SALE_UNITS.get(p["sale_unit"], ("", ""))[1]) if ar else "per " + p["sale_unit"]))
    return "• %s\n  %s%s" % ((ar and p["name_ar"]) or p["name"], state, cost)


def answer(conn, text, account_id=None, parsed=None, base=None):
    """{"intent","reply","sure","products"}; reply None = leave it to a person without answering."""
    import outbox
    kind, ar = intent(text, parsed or []), lang_of(text) == "ar"
    viewer, known = _viewer(conn, account_id)
    prices = bool(known) and get_setting(conn, "wa_agent_prices", "1") == "1"
    company = get_setting(conn, "company_name") or "Topline"
    help_ = "اكتب اسم الصنف وسأخبرك إن كان متوفراً، مثال: هل عصير راني مانجو متوفر؟" if ar else "Send a product name and I will tell you if it is available, e.g. Do you have Rani mango juice?"
    out = {"intent": kind, "reply": None, "sure": True, "products": []}
    if kind == "hello":
        out["reply"] = ("أهلاً بك في %s 👋\n%s" if ar else "Welcome to %s 👋\n%s") % (company, help_)
    elif kind == "offers":
        offers = rows(conn.execute("""SELECT o.* FROM offers o JOIN accounts w ON w.id=o.owner_id WHERE o.status='active' AND o.valid_from<=? AND o.valid_to>=? AND w.status='active'
                                      AND (w.role='admin' OR w.id=?) ORDER BY o.id DESC LIMIT 3""", (today(), today(), viewer["created_by_id"] or 0)))
        lines = ["• %s (%s %s)\n%s/o/%s" % (o["title"], "حتى" if ar else "until", o["valid_to"], base or outbox.base_url(), o["token"]) for o in offers]
        out["reply"] = (("عروضنا الحالية:\n" if ar else "Our current offers:\n") + "\n".join(lines)) if lines else ("لا توجد عروض سارية الآن." if ar else "There are no running offers right now.")
    elif kind == "enquiry":
        found, sure = search(list_products(conn, viewer, show_stock=True), text)
        qty = asked_qty(text)
        out.update(sure=sure and bool(found), products=[p["sku"] for p in found[:6]])
        if not found and sure:
            out.update(reply=help_, sure=True)
        elif not found:
            out["reply"] = "لم أجد هذا الصنف في الكتالوج. سيرد عليك أحد الزملاء قريباً." if ar else "I could not find that product in our catalogue. A colleague will reply to you soon."
        else:
            found.sort(key=lambda p: ("in_stock", "low", "on_request").index(p["availability"]))
            head = (("هذه هي النتيجة:" if ar else "Here is what I found:") if sure else ("لم أجد طلبك بالضبط. أقرب الأصناف لدينا:" if ar else "I could not find exactly that. The closest products we have:"))
            body = [head] + [_line(p, ar, prices, qty) for p in found[:6]]
            if len(found) > 6:
                body.append(("و%d أصناف أخرى. اكتب الاسم بتفصيل أكثر لنتيجة أدق." if ar else "and %d more. Add more of the name for a closer match.") % (len(found) - 6))
            if prices:
                body.append("الأسعار قبل الضريبة." if ar else "Prices exclude VAT.")
            elif not known:
                body.append("لمعرفة سعرك يرجى التسجيل كعميل لدينا، وسيتواصل معك الفريق." if ar else "Prices are for registered customers. Our team can set up an account for you.")
            body.append("للطلب اكتب: اسم الصنف × الكمية" if ar else "To order, reply: product name x quantity")
            out["reply"] = "\n".join(body)
    return out
