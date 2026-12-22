"""Barcodes: check digits, GS1-128 / GS1 AI parsing and SVG drawing (EAN-13, EAN-8, UPC-A, ITF-14, Code 128).
Pure Python, no dependencies. Reading is done by the scanner (it types the code like a keyboard); this module
validates, understands and draws codes."""
import calendar
import re


# --------------------------------------------------------------------------- check digits
def check_digit(body):
    """GS1 mod-10 check digit for a digit string without its check digit (GTIN-8/12/13/14, SSCC)."""
    s = 0
    for i, ch in enumerate(reversed(body)):
        s += int(ch) * (3 if i % 2 == 0 else 1)
    return str((10 - s % 10) % 10)


def is_gs1_number(code):
    return bool(code) and code.isdigit() and len(code) in (8, 12, 13, 14, 18) and code[-1] == check_digit(code[:-1])


def must_check(code):
    """True when the code looks like a retail/trade number whose check digit has to be right."""
    return code.isdigit() and len(code) in (8, 12, 13, 14)


def with_check(body):
    return body + check_digit(body)


AIM = re.compile(r"^\][A-Za-z][0-9A-Za-z]")
STORE_RE = re.compile(r"^[0-9A-Za-z\-]{4,40}$")


def normalize(raw):
    """Strip scanner noise (CR/LF, AIM symbology prefix such as ]C1 or ]E0). Returns (code, aim_prefix)."""
    s = (raw or "").replace("\r", "").replace("\n", "").replace("\x00", "").strip()
    aim = ""
    if AIM.match(s):
        aim, s = s[:3], s[3:]
    return s, aim


def validate_for_storage(code):
    """None when fine, else an error key: invalid_barcode | invalid_check_digit."""
    if not STORE_RE.match(code):
        return "invalid_barcode"
    if must_check(code) and not is_gs1_number(code):
        return "invalid_check_digit"
    return None


def symbology(code):
    """Best symbology for drawing: ean13 | upca | ean8 | itf14 | code128, or None when it cannot be drawn."""
    if not code or any(ord(ch) < 32 or ord(ch) > 126 for ch in code):
        return None
    if code.isdigit() and is_gs1_number(code):
        return {13: "ean13", 12: "upca", 8: "ean8", 14: "itf14"}.get(len(code), "code128")
    return "code128"


def gtin_keys(code):
    """Every spelling of one trade number (a GTIN-14 is the 13/12/8-digit number padded with zeros)."""
    if not (code.isdigit() and len(code) <= 14):
        return [code]
    d = code.zfill(14)
    out = [code, d]
    for n in (13, 12, 8):
        if d[:14 - n] == "0" * (14 - n):
            out.append(d[14 - n:])
    uniq = []
    for k in out:
        if k not in uniq:
            uniq.append(k)
    return uniq


# --------------------------------------------------------------------------- GS1 application identifiers
GS = "\x1d"
_FIXED = {"00": 18, "01": 14, "02": 14, "11": 6, "12": 6, "13": 6, "15": 6, "16": 6, "17": 6, "20": 2}
_FIXED3 = {"402": 17, "410": 13, "411": 13, "412": 13, "413": 13, "414": 13, "415": 13, "416": 13, "417": 13}
_VAR2 = {"10": 20, "21": 20, "22": 20, "30": 8, "37": 8, "90": 30}
_VAR3 = {"240": 30, "241": 30, "242": 6, "243": 20, "250": 30, "251": 30, "253": 30, "254": 20, "400": 30, "401": 30,
         "403": 30, "420": 20, "421": 15, "422": 3, "423": 15, "424": 3, "425": 15, "426": 3}
NAMES = {"00": "SSCC", "01": "GTIN", "02": "GTIN of contents", "10": "Batch/lot", "11": "Production date", "12": "Due date",
         "13": "Packaging date", "15": "Best before", "16": "Sell by", "17": "Expiry", "21": "Serial", "30": "Count",
         "37": "Count of units", "400": "Order number"}


def _spec(s, i):
    """(ai, fixed_length|None, max_length) for the AI that starts at s[i], or None."""
    for n in (4, 3, 2):
        ai = s[i:i + n]
        if len(ai) < n or not ai.isdigit():
            continue
        if n == 2 and ai in _FIXED:
            return ai, _FIXED[ai], _FIXED[ai]
        if n == 2 and ai in _VAR2:
            return ai, None, _VAR2[ai]
        if n == 2 and 91 <= int(ai) <= 99:
            return ai, None, 90
        if n == 3 and ai in _FIXED3:
            return ai, _FIXED3[ai], _FIXED3[ai]
        if n == 3 and ai in _VAR3:
            return ai, None, _VAR3[ai]
        if n == 4 and ai[:2] in ("31", "32", "33", "34", "35", "36"):
            return ai, 6, 6
    return None


def _date(v):
    """GS1 YYMMDD (DD=00 means the last day of the month) -> ISO date or None."""
    if len(v) != 6 or not v.isdigit():
        return None
    yy, mm, dd = 2000 + int(v[:2]), int(v[2:4]), int(v[4:])
    if not 1 <= mm <= 12:
        return None
    last = calendar.monthrange(yy, mm)[1]
    if dd == 0:
        dd = last
    if dd > last:
        return None
    return "%04d-%02d-%02d" % (yy, mm, dd)


def parse_gs1(code, aim=""):
    """Parse GS1-128 / GS1 DataMatrix data or the '(01)...(17)...' text form. None when it is not GS1 data, else
    {"ai": {...}, "gtin", "sscc", "batch", "expiry", "count", "serial"}."""
    s = code or ""
    if "(" in s:
        pairs = re.findall(r"\((\d{2,4})\)([^(]*)", s)
        if not pairs or "".join("(%s)%s" % p for p in pairs) != s:
            return None
        ai = {}
        for k, v in pairs:
            sp = _spec(k + v, 0)
            if not sp or sp[0] != k or not v or len(v) > sp[2] or (sp[1] and len(v) != sp[1]):
                return None
            ai[k] = v
    else:
        strong = aim.upper() in ("]C1", "]E0", "]E1", "]E2", "]D2", "]Q3") or GS in s
        if not strong and not (s.isdigit() and s[:2] in ("00", "01", "02") and len(s) > 14):
            return None
        ai, i = {}, 0
        while i < len(s):
            if s[i] == GS:
                i += 1
                continue
            sp = _spec(s, i)
            if not sp:
                return None
            k, fixed, mx = sp
            i += len(k)
            if fixed:
                v = s[i:i + fixed]
                if len(v) != fixed:
                    return None
                i += fixed
            else:
                j = s.find(GS, i)
                j = len(s) if j < 0 else j
                v = s[i:j]
                if not v or len(v) > mx:
                    return None
                i = j
            ai[k] = v
        if not ai:
            return None
    for k in ("00", "01", "02"):
        if k in ai and not is_gs1_number(ai[k]):
            return None
    if not (set(ai) & {"00", "01", "02", "10", "17", "15", "21"}):
        return None
    out = {"ai": ai, "gtin": ai.get("01") or ai.get("02"), "sscc": ai.get("00"), "batch": ai.get("10"), "serial": ai.get("21"),
           "expiry": None}
    for k in ("17", "15", "16"):
        if k in ai:
            out["expiry"] = _date(ai[k])
            break
    cnt = ai.get("37") or ai.get("30")
    out["count"] = int(cnt) if cnt and cnt.isdigit() and int(cnt) > 0 else None
    return out


# --------------------------------------------------------------------------- drawing
_C128 = ('11011001100', '11001101100', '11001100110', '10010011000', '10010001100', '10001001100', '10011001000', '10011000100', '10001100100', '11001001000', '11001000100', '11000100100', '10110011100', '10011011100', '10011001110', '10111001100', '10011101100', '10011100110', '11001110010', '11001011100', '11001001110', '11011100100', '11001110100', '11101101110', '11101001100', '11100101100', '11100100110', '11101100100', '11100110100', '11100110010', '11011011000', '11011000110', '11000110110', '10100011000', '10001011000', '10001000110', '10110001000', '10001101000', '10001100010', '11010001000', '11000101000', '11000100010', '10110111000', '10110001110', '10001101110', '10111011000', '10111000110', '10001110110', '11101110110', '11010001110', '11000101110', '11011101000', '11011100010', '11011101110', '11101011000', '11101000110', '11100010110', '11101101000', '11101100010', '11100011010', '11101111010', '11001000010', '11110001010', '10100110000', '10100001100', '10010110000', '10010000110', '10000101100', '10000100110', '10110010000', '10110000100', '10011010000', '10011000010', '10000110100', '10000110010', '11000010010', '11001010000', '11110111010', '11000010100', '10001111010', '10100111100', '10010111100', '10010011110', '10111100100', '10011110100', '10011110010', '11110100100', '11110010100', '11110010010', '11011011110', '11011110110', '11110110110', '10101111000', '10100011110', '10001011110', '10111101000', '10111100010', '11110101000', '11110100010', '10111011110', '10111101110', '11101011110', '11110101110', '11010000100', '11010010000', '11010011100')
_A = ("0001101", "0011001", "0010011", "0111101", "0100011", "0110001", "0101111", "0111011", "0110111", "0001011")
_B = ("0100111", "0110011", "0011011", "0100001", "0011101", "0111001", "0000101", "0010001", "0001001", "0010111")
_C = ("1110010", "1100110", "1101100", "1000010", "1011100", "1001110", "1010000", "1000100", "1001000", "1110100")
_PARITY = ("AAAAAA", "AABABB", "AABBAB", "AABBBA", "ABAABB", "ABBAAB", "ABBBAA", "ABABAB", "ABABBA", "ABBABA")
_ITF = ("NNWWN", "WNNNW", "NWNNW", "WWNNN", "NNWNW", "WNWNN", "NWWNN", "NNNWW", "WNNWN", "NWNWN")


def _c128_values(s):
    n = len(s)

    def run(i):
        j = i
        while j < n and s[j].isdigit():
            j += 1
        return j - i

    r = run(0)
    mode = "C" if (r >= 4 or (r == n and n >= 2)) else "B"
    vals = [105 if mode == "C" else 104]
    i = 0
    while i < n:
        if mode == "C":
            if run(i) >= 2:
                vals.append(int(s[i:i + 2]))
                i += 2
            else:
                vals.append(100)
                mode = "B"
        else:
            r = run(i)
            if r >= 6 or (r >= 4 and i + r == n):
                if r % 2:
                    vals.append(ord(s[i]) - 32)
                    i += 1
                vals.append(99)
                mode = "C"
            else:
                vals.append(ord(s[i]) - 32)
                i += 1
    return vals


def _code128_bits(s):
    vals = _c128_values(s)
    vals.append((vals[0] + sum(v * i for i, v in enumerate(vals[1:], 1))) % 103)
    return "".join(_C128[v] for v in vals) + "1100011101011"      # stop pattern + termination bar


def _ean_bits(code):
    if len(code) == 13:
        par = _PARITY[int(code[0])]
        left = "".join((_A if par[i] == "A" else _B)[int(d)] for i, d in enumerate(code[1:7]))
        return "101" + left + "01010" + "".join(_C[int(d)] for d in code[7:]) + "101"
    return "101" + "".join(_A[int(d)] for d in code[:4]) + "01010" + "".join(_C[int(d)] for d in code[4:]) + "101"


def _itf_bits(code):
    bits = "1010"
    for a, b in zip(code[0::2], code[1::2]):
        for x, y in zip(_ITF[int(a)], _ITF[int(b)]):
            bits += "1" * (3 if x == "W" else 1) + "0" * (3 if y == "W" else 1)
    return bits + "11101"


def _runs(bits):
    out, i = [], 0
    while i < len(bits):
        j = i
        while j < len(bits) and bits[j] == bits[i]:
            j += 1
        if bits[i] == "1":
            out.append((i, j - i))
        i = j
    return out


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def svg(code, kind=None, module=2, height=60, text=True):
    """SVG for the code. kind: ean13 | upca | ean8 | itf14 | code128 (default: best fit, never a wrong check digit)."""
    best = symbology(code)
    if best is None:
        raise ValueError("This code cannot be drawn as a barcode")
    kind = kind if kind in ("ean13", "upca", "ean8", "itf14", "code128") else best
    if kind != "code128" and kind != best:
        kind = "code128"
    quiet = 16 if kind == "itf14" else 10
    guards, texts, extra = set(), [], 0          # texts: (x in modules, char); extra: guard bars longer by 5 modules
    if kind in ("ean13", "upca"):
        full = code if kind == "ean13" else "0" + code
        bits = _ean_bits(full)
        guards = set(range(0, 3)) | set(range(45, 50)) | set(range(92, 95))
        extra = 5
        if kind == "ean13":
            texts = [(-5, code[0])] + [(3 + 7 * k + 3.5, d) for k, d in enumerate(code[1:7])] + [(50 + 7 * k + 3.5, d) for k, d in enumerate(code[7:])]
        else:
            texts = [(-5, code[0])] + [(10 + 7 * k + 3.5, d) for k, d in enumerate(code[1:6])] + \
                    [(50 + 7 * k + 3.5, d) for k, d in enumerate(code[6:11])] + [(95 + 5, code[11])]
    elif kind == "ean8":
        bits = _ean_bits(code)
        guards = set(range(0, 3)) | set(range(31, 36)) | set(range(64, 67))
        extra = 5
        texts = [(3 + 7 * k + 3.5, d) for k, d in enumerate(code[:4])] + [(36 + 7 * k + 3.5, d) for k, d in enumerate(code[4:])]
    elif kind == "itf14":
        bits = _itf_bits(code)
    else:
        bits = _code128_bits(code)
    font = 11
    W = (len(bits) + 2 * quiet) * module
    bars_h = height + (extra * module)
    text_h = (font + 8) if text else 0
    H = bars_h + text_h
    path = []
    y0 = 3 * module if kind == "itf14" else 0
    for start, w in _runs(bits):
        h = bars_h if start in guards else (height - 6 * module if kind == "itf14" else height)
        path.append("M%d %dh%dv%dh-%dz" % ((start + quiet) * module, y0, w * module, h, w * module))
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" class="bc" role="img" aria-label="%s" '
           'preserveAspectRatio="xMidYMid meet">' % (W, H, W, H, _esc(code)),
           '<rect width="%d" height="%d" fill="#fff"/>' % (W, H), '<path d="%s" fill="#000" shape-rendering="crispEdges"/>' % "".join(path)]
    if kind == "itf14":
        out.append('<rect x="%d" y="%d" width="%d" height="%d" fill="none" stroke="#000" stroke-width="%d" shape-rendering="crispEdges"/>' % (
            module * 4, module, W - module * 8, height - module * 2, module * 2))
    ty = bars_h + font + 2
    if texts:
        for xm, ch in texts:
            out.append('<text x="%.1f" y="%d" font-family="Roboto,Arial,sans-serif" font-size="%d" text-anchor="middle" fill="#000">%s</text>' % (
                (xm + quiet) * module, ty, font, _esc(ch)))
    elif text:
        out.append('<text x="%d" y="%d" font-family="Roboto,Arial,sans-serif" font-size="%d" text-anchor="middle" fill="#000" letter-spacing="1">%s</text>' % (
            W // 2, ty, font, _esc(code)))
    out.append("</svg>")
    return "".join(out)
