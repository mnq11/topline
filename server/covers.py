"""Divider ("advert") pages of the catalogue: one full page before each category. Every category has a ready design; an administrator can
change its words, colour and picture."""
import re

from db import ApiError, log_event, now_iso, one, rows, tx

MAX_IMAGE = 1_400_000
# slug: (colour, English line, Arabic line)
DESIGN = {
    "energy-drinks": ("#0b3d91", "Power for the whole day", "طاقة ليوم كامل"), "fruit-juice": ("#c2570c", "Real fruit, fresh taste", "طعم الفاكهة المنعش"),
    "soft-drinks": ("#9f1239", "Ice cold and full of fizz", "باردة ومنعشة"), "ghee": ("#92600a", "The taste of home cooking", "طعم الطبخ البيتي"),
    "tea": ("#7c2d12", "A cup worth sharing", "كوب يجمع الأحباب"), "beans": ("#78350f", "Breakfast starts here", "الفطور يبدأ من هنا"),
    "biscuits": ("#854d0e", "Sweet moments, every day", "لحظات حلوة كل يوم"), "cheese-spread": ("#1d4ed8", "Smooth, creamy, ready", "قوام ناعم وجاهز"),
    "sauces-pickles": ("#b91c1c", "Bold flavour in every spoon", "نكهة قوية في كل ملعقة"), "spices": ("#9a3412", "The secret of every dish", "سر كل طبخة"),
    "dates": ("#5b3413", "Nature's finest sweet", "أطيب حلاوة طبيعية"), "cooking-oil": ("#4d7c0f", "Good food, good oil", "زيت جيد لطبخ أطيب"),
    "snacks": ("#c2410c", "Crunch time", "قرمشة لا تقاوم"), "rice": ("#166534", "Long grain, light and fluffy", "حبة طويلة ومفلفلة"),
    "haradh": ("#44403c", "Stoneware from Yemen", "أوانٍ حجرية يمنية"), "handicraft": ("#7c3f00", "Made by hand", "صناعة يدوية"),
    "air-freshener": ("#0f766e", "Fresh in every room", "انتعاش في كل غرفة"), "incense": ("#6b21a8", "Warm scents of Arabia", "روائح عربية دافئة"),
    "perfumed-water": ("#0e7490", "Light, fresh, elegant", "خفيف وأنيق"), "perfume": ("#312e81", "Scents to remember", "عطور لا تُنسى"),
    "solid-perfume": ("#831843", "Fragrance in your pocket", "عطر في جيبك"), "hair-oil": ("#3f6212", "Care from root to tip", "عناية من الجذور"),
    "massage-rub": ("#115e59", "Everyday relief", "راحة كل يوم"),
}
FIELDS = {"title_en": 60, "title_ar": 60, "tagline_en": 120, "tagline_ar": 120}


def listing(conn):
    """Every category with what its divider page will show (own words, or the ready design)."""
    out = []
    for c in rows(conn.execute("""SELECT c.id, c.slug, c.name_en, c.name_ar, v.title_en, v.title_ar, v.tagline_en, v.tagline_ar, v.color, v.layout, v.image IS NOT NULL AS has_image, v.updated_at,
                                         (SELECT COUNT(*) FROM products p WHERE p.category_id=c.id AND p.active=1 AND p.root_id IS NULL) AS products
                                  FROM categories c LEFT JOIN category_covers v ON v.category_id=c.id ORDER BY c.sort""")):
        col, en, ar = DESIGN.get(c["slug"], ("#024522", "", ""))
        c["custom"] = c["updated_at"] is not None
        c["title_en"], c["title_ar"] = c["title_en"] or c["name_en"], c["title_ar"] or c["name_ar"] or ""
        c["tagline_en"], c["tagline_ar"] = (en if c["tagline_en"] is None else c["tagline_en"]), (ar if c["tagline_ar"] is None else c["tagline_ar"])
        c["color"], c["layout"] = c["color"] or col, c["layout"] or "products"
        c["image_url"] = "/api/v1/catalogs/covers/%s/image?v=%s" % (c["slug"], re.sub(r"\D", "", c["updated_at"])) if c["has_image"] else None
        if c["layout"] == "photo" and not c["has_image"]:
            c["layout"] = "products"
        out.append(c)
    return out


def _cat(conn, slug):
    c = one(conn.execute("SELECT * FROM categories WHERE slug=?", (slug,)))
    if not c:
        raise ApiError(404, "category_not_found", "Category not found")
    return c


def save(conn, actor, slug, d):
    from expenses import _file
    vals = {k: str(d.get(k) or "").strip()[:n] for k, n in FIELDS.items()}
    color = str(d.get("color") or "")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ApiError(400, "invalid_color", "Choose a colour")
    layout = d.get("layout") or "products"
    if layout not in ("products", "photo"):
        raise ApiError(400, "invalid_layout", "Unknown layout")
    f = _file(d)
    if f and f[0] == "application/pdf":
        raise ApiError(400, "bad_file", "Attach a JPEG or PNG photo")
    with tx(conn):
        c = _cat(conn, slug)
        conn.execute("""INSERT INTO category_covers(category_id,title_en,title_ar,tagline_en,tagline_ar,color,layout,updated_at) VALUES(?,?,?,?,?,?,?,?)
                        ON CONFLICT(category_id) DO UPDATE SET title_en=excluded.title_en, title_ar=excluded.title_ar, tagline_en=excluded.tagline_en,
                        tagline_ar=excluded.tagline_ar, color=excluded.color, layout=excluded.layout, updated_at=excluded.updated_at""",
                     (c["id"], vals["title_en"] or None, vals["title_ar"] or None, vals["tagline_en"], vals["tagline_ar"], color.lower(), layout, now_iso()))
        if f:
            conn.execute("UPDATE category_covers SET image_mime=?, image=? WHERE category_id=?", (f[0], f[2], c["id"]))
        elif d.get("remove_image"):
            conn.execute("UPDATE category_covers SET image_mime=NULL, image=NULL WHERE category_id=?", (c["id"],))
        log_event(conn, actor["id"], "cover.save", "category", c["id"])
    return next(x for x in listing(conn) if x["slug"] == slug)


def reset(conn, actor, slug):
    with tx(conn):
        c = _cat(conn, slug)
        conn.execute("DELETE FROM category_covers WHERE category_id=?", (c["id"],))
        log_event(conn, actor["id"], "cover.reset", "category", c["id"])
    return next(x for x in listing(conn) if x["slug"] == slug)


def image(conn, slug):
    r = conn.execute("SELECT v.image_mime, v.image FROM category_covers v JOIN categories c ON c.id=v.category_id WHERE c.slug=? AND v.image IS NOT NULL", (slug,)).fetchone()
    if not r:
        raise ApiError(404, "not_found", "No picture")
    return r[0], bytes(r[1])
