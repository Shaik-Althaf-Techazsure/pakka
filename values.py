"""Turning what the model wrote into values that can be compared, and finding them again in the page's text."""
import html
import json
import re
from datetime import date

from gst import clean_gstin

GST = ["seller_gstin", "buyer_gstin", "invoice_no", "date", "taxable", "tax", "total"]
RECEIPT = ["company", "date", "subtotal", "discount", "service", "tax", "total", "cash", "change"]
KIND = {"seller_gstin": "gstin", "buyer_gstin": "gstin", "invoice_no": "code", "date": "date", "company": "name"}  # rest: amounts

# Patram marks text it cannot read properly with its own tags, e.g. <illegible_partial>33BFKWK81</illegible_partial>.
TAG = r"(?:illegible|slight_blur|heavy_blur|unclear)\w*"
DOUBT = re.compile(rf"</?{TAG}[^>]*>", re.I)
DOUBT_SPAN = re.compile(rf"<({TAG})[^>]*>.*?</\1>", re.I | re.S)
REGISTRATION = re.compile(r"\(?\b\d{4,12}\s?-\s?[A-Z]\b\)?")  # a Malaysian company number, e.g. (519537-X): not part of the name
COMPANY = re.compile(r"\b(?:SDN\.?\s*BHD|BHD|S/B|PVT\.?\s*LTD|PRIVATE\s+LIMITED|LIMITED|LTD|LLP|PLT)\b", re.I)  # marks a registered company
NO_VALUE = {"", "null", "none", "n/a", "na", "-", "unreadable", "illegible", "absent", "conflict", "not visible", "not printed"}
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_DATES = [(re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)"), "ymd"),
          (re.compile(r"(?<!\d)(\d{1,2})\s?[-/. ]\s?(\d{1,2})\s?[-/. ]\s?(\d{4}|\d{2})(?!\d)"), "dmy"),
          (re.compile(rf"(?<!\d)(\d{{1,2}})[-/.\s]*{_MON}[-/.,'\s]*(\d{{4}}|\d{{2}})(?!\d)", re.I), "dmy"),
          (re.compile(rf"{_MON}[-/.\s]*(\d{{1,2}})[-/.,\s]+(\d{{4}}|\d{{2}})(?!\d)", re.I), "mdy")]


def parse(text: str) -> dict:
    """The JSON object in a reply with every number kept exactly as written; pairs are salvaged if the JSON is broken."""
    i = (text or "").find("{")
    if i < 0:
        return {}
    try:
        d = json.JSONDecoder(parse_float=str, parse_int=str).raw_decode(text[i:])[0]
        return d if isinstance(d, dict) else {}
    except ValueError:
        pairs = re.findall(r'"(\w+)"\s*:\s*(?:"((?:[^"\\\n]|\\.)*)"|(-?\d[\d.]*))', text[i:])
        return {k: a or b for k, a, b in pairs}


def dates(s: str) -> list[str]:
    """Every date in a string as YYYY-MM-DD. Day first, as in India and Malaysia, unless that is impossible."""
    out = []
    for rx, order in _DATES:
        for m in rx.finditer(s):
            a, b, c = ((MONTHS.index(g[:3].lower()) + 1 if g[:1].isalpha() else int(g)) for g in m.groups())
            y, mo, d = {"ymd": (a, b, c), "dmy": (c, b, a), "mdy": (c, a, b)}[order]
            if mo > 12 >= d:
                mo, d = d, mo
            try:
                out.append(date(y + 2000 if y < 100 else y, mo, d).isoformat())
            except ValueError:
                pass
    return out


def amount(x, rupiah: bool = False) -> float | None:
    """'₹1,23,456.00', 'RM 4.90', '(5.00)', '1,299/-' -> float. Rupiah has no cents, so '28.000' there is 28000."""
    s = re.sub(r"/-?$", "", str(x).strip())
    s = re.sub(r"(?i)^\W*(?:rs|inr|rp|idr|rm|myr|sgd)?[.:\s]*|[₹$%\s()+*]", "", s).lstrip("-").rstrip(".,-")
    if not re.fullmatch(r"\d[\d.,]*", s):
        return None
    if rupiah:
        return float(re.sub(r"[.,]", "", re.sub(r"[.,]\d{2}$", "", s)))
    s = s.replace(",", "")
    return round(float(s), 2) if s.count(".") <= 1 else None


def norm(field: str, x, rupiah: bool = False):
    """A form in which two readings of the same thing are equal, or None if it is not a value of that kind."""
    if x is None:
        return None
    kind = KIND.get(field, "amount")
    if kind == "gstin":
        return clean_gstin(x)
    if kind == "code":
        return re.sub(r"\s", "", str(x)).upper() or None
    if kind == "date":
        return next(iter(dates(str(x))), None)
    if kind == "name":
        return re.sub(r"[^0-9A-Z]", "", REGISTRATION.sub("", str(x).upper())) or None
    return amount(x, rupiah)


def same(field: str, a, b, rupiah: bool = False) -> bool:
    x = norm(field, a, rupiah)
    return x is not None and x == norm(field, b, rupiah)


def plain(text: str) -> str:
    """A transcription without its markup, and without anything the model itself marked as doubtful."""
    return html.unescape(re.sub(r"<[^>]+>", " ", DOUBT_SPAN.sub(" ", text or "")))


def in_text(field: str, value, text: str, rupiah: bool = False) -> bool:
    """Is this value also in the model's separate transcription of the whole page?"""
    want, kind = norm(field, value, rupiah), KIND.get(field, "amount")
    if want is None:
        return False
    if kind in ("gstin", "code"):
        return bool(re.search(r"(?<![0-9A-Z])" + r"\s*".join(map(re.escape, want)) + r"(?![0-9A-Z])", text.upper()))
    if kind == "date":
        return want in dates(text)
    if kind == "name":
        return want in re.sub(r"[^0-9A-Z]", "", text.upper())  # one run of letters, so a name split over two lines is found
    return any(amount(t, rupiah) == want for t in re.findall(r"(?<![\w.,])(?:Rs|Rp|RM|INR)?\.?\s?\d[\d.,]*", text, re.I))
