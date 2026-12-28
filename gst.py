"""GST checks that need no model. Taken from the author's GST Saathi project (Apache 2.0)."""
import re
from datetime import date

STATES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura",
    "17": "Meghalaya", "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh",
    "23": "Madhya Pradesh", "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra",
    "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh",
    "97": "Other Territory"}
SLABS = (0.0, 0.25, 1.5, 3.0, 5.0, 12.0, 18.0, 28.0, 40.0)
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_ALNUM = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_checksum(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        v = _ALNUM.index(ch) * (2 if i % 2 else 1)
        total += v // 36 + v % 36
    return _ALNUM[(36 - total % 36) % 36]


def valid_gstin(g: str) -> bool:
    return bool(GSTIN_RE.match(g)) and g[:2] in STATES and gstin_checksum(g[:14]) == g[14]


def clean_gstin(x) -> str | None:
    return re.sub(r"[^0-9A-Z]", "", str(x).upper()) or None if x else None


def num(x) -> float | None:
    """'1,23,456.00', '₹ 450', '18%', 450 -> float; anything else -> None."""
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = re.sub(r"[₹,\s%]|Rs\.?|INR", "", str(x), flags=re.I)
    return float(s) if re.match(r"^-?\d+(?:\.\d+)?$", s) else None


def nearest_slab(r: float | None, tol: float = 0.35) -> float | None:
    if r is None:
        return None
    best = min(SLABS, key=lambda s: abs(s - r))
    return best if abs(best - r) <= tol else None


def iso_date(x) -> str | None:
    """YYYY-MM-DD from '2026-12-07', '07-12-2026', '07/12/26', '7 Dec 2026'."""
    s = str(x or "").strip()
    try:
        return date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        pass
    months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
    m = re.match(r"^(\d{1,2})[-/. ](\d{1,2})[-/. ](\d{2,4})$", s)
    if m:
        d, mo, y = (int(g) for g in m.groups())
    else:
        m = re.match(r"^(\d{1,2})[-\s]*([A-Za-z]{3})[A-Za-z]*\.?,?[-\s]*(\d{4})$", s)
        if not m or m.group(2).lower() not in months:
            return None
        d, mo, y = int(m.group(1)), months.index(m.group(2).lower()) + 1, int(m.group(3))
    try:
        return date(y + 2000 if y < 100 else y, mo, d).isoformat()
    except ValueError:
        return None
