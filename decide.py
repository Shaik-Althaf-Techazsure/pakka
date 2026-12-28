"""Accept, send for review, or abstain: the decision for every value Patram reads from a bill.

Patram only reads. This file decides, with ordinary code, from evidence that does not depend on the model being honest
about its own mistakes:
  doubt    Patram marked the value itself (its <illegible_...> tags, "unreadable", "conflict")
  proof    the value can be proved from the page: a GSTIN's check digit, or amounts that add up
  in text  the value also appears when Patram separately writes out the whole page (None if that reading was cut off,
           which happens when Patram gets stuck repeating itself: it then says nothing for or against the value).
           On the practice pages this caught nothing that the others missed, so policy.json leaves it out
  prob     the least certain token inside the value, from the model's token probabilities
  reread   a GSTIN that failed its check digit was read again from an enlarged picture (recheck.py) and now passes
"""
import json
import math
import re
from pathlib import Path

from gst import valid_gstin
from values import COMPANY, DOUBT, GST, KIND, NO_VALUE, RECEIPT, amount, in_text, norm, parse, plain

POLICY = json.loads((Path(__file__).parent / "policy.json").read_text()) if (Path(__file__).parent / "policy.json").exists() else {}
CODE = re.compile(r"[0-9A-Z][0-9A-Z/\-]{0,15}")  # GST law: at most 16 letters, digits, dashes and slashes, so no spaces


def flat(reply: str) -> dict[str, tuple[str | None, str]]:
    """field -> (value or None, what Patram said about it). Accepts {"f": "v"} and {"f": {"value": "v", "status": ...}}."""
    out = {}
    for f, v in parse(reply).items():
        said = ""
        if isinstance(v, dict):
            said = next((str(v[k]) for k, bad in (("status", ("unreadable", "absent", "conflict")), ("confidence", ("low",)))
                         if str(v.get(k, "")).lower() in bad), "")
            v = v.get("value")
        v = None if v is None or isinstance(v, (dict, list)) else str(v)
        if v is not None and DOUBT.search(v):
            v, said = DOUBT.sub("", v).strip(), "partly illegible"
        if v is not None and v.strip().lower() in NO_VALUE:
            said, v = v.strip().lower() or said, None
        out[f] = (v, said)
    return out


def token_prob(reply: str, tokens: list, field: str, value: str) -> float | None:
    """Probability of the least certain token inside a value, or None if the value cannot be located in the tokens."""
    text = "".join(t for t, _ in tokens)
    m = re.search(rf'"{field}"\s*:', text)
    start = text.find(value, m.end()) if m else -1
    if start < 0:
        return None
    pos, low = 0, 0.0
    for t, logprob in tokens:
        if pos < start + len(value) and pos + len(t) > start:
            low = min(low, logprob)
        pos += len(t)
    return math.exp(low)


def add(*values) -> str | None:
    got = [amount(x or "") for x in values]
    return f"{sum(got):.2f}" if None not in got else None


def gst_total(v: dict) -> tuple[str | None, list[str]]:
    """(total GST, the fields it came from). Bills print it as one amount, as IGST, or only as its two halves, and Patram
    sometimes files it under the wrong name, so the printed amount that makes the bill add up is preferred."""
    ways = [(v.get(f), [f]) for f in ("total_gst", "tax", "igst")] + [(add(v.get("cgst"), v.get("sgst")), ["cgst", "sgst"])]
    ways = [w for w in ways if w[0]]
    for value, source in ways + [(v[f], [f]) for f in ("cgst", "sgst") if v.get(f)]:
        if adds_up({**v, "tax": value}):
            return value, source
    return ways[0] if ways else (None, [])


def adds_up(v: dict) -> bool | None:
    """Is taxable value + GST the total? None if one of them is missing."""
    taxable, tax, total = (amount(v.get(f) or "") for f in ("taxable", "tax", "total"))
    if None in (taxable, tax, total):
        return None
    gap, off = total - taxable - tax, amount(v.get("round_off") or "") or 0
    whole_rupees = total == int(total) and abs(gap) <= 0.5  # rounded without saying so
    return abs(gap) < 0.055 or whole_rupees or (off < 10 and abs(abs(gap) - off) < 0.055)


def prove_gst(v: dict) -> dict[str, tuple[bool, str]]:
    """field -> (proved or disproved, why), for a GST bill. Fields that cannot be tested are left out."""
    out = {}
    for f, who in (("seller_gstin", "supplier"), ("buyer_gstin", "customer")):
        if v.get(f):
            ok = valid_gstin(norm(f, v[f]) or "")
            out[f] = (ok, f"the {who}'s GSTIN {'passes' if ok else 'fails'} its check digit")
    if v.get("seller_gstin") and norm("seller_gstin", v["seller_gstin"]) == norm("buyer_gstin", v.get("buyer_gstin")):
        out["seller_gstin"] = out["buyer_gstin"] = (False, "the same GSTIN was read for both sides")
    ok = adds_up(v)
    if ok is not None:
        why = "taxable value + GST = total" if ok else f"taxable value + GST is {add(v['taxable'], v['tax'])}, not {amount(v['total']):.2f}"
        out.update({f: (ok, why) for f in ("taxable", "tax", "total")})
    return out


def prove_receipt(v: dict, rupiah: bool = False) -> dict[str, tuple[bool, str]]:
    """The same for a shop receipt. Only a sum with something in it proves anything: total = cash with no change does not.
    A sum of several additions cannot tell which is the tax and which is the service, so it proves only the two ends."""
    a = {f: amount(v.get(f) or "", rupiah) for f in ("subtotal", "discount", "service", "tax", "rounding", "total", "cash", "change")}
    out, total = {}, a["total"]
    if total is None:
        return out
    slack = 0.055 if not rupiah else 0.5
    if a["rounding"] and a["rounding"] > max(0.02 * total, 0 if rupiah else 0.05):
        out.update({f: (False, "the rounding read is too large to be one, so the lines may be mixed up") for f in a if f != "rounding" and a[f]})
    if a["cash"] and a["change"]:
        ok = min(abs(a["cash"] - a["change"] - total - s * (a["rounding"] or 0)) for s in (-1, 0, 1)) < slack
        out.update({f: (ok, "cash - change = total" if ok else "cash - change is not the total") for f in ("cash", "change", "total")})
    parts = [f for f in ("discount", "service", "tax") if a[f]]
    if a["subtotal"] is not None and parts:
        gap = a["subtotal"] - (a["discount"] or 0) + (a["service"] or 0) + (a["tax"] or 0) - total
        if min(abs(gap + s * (a["rounding"] or 0)) for s in (-1, 0, 1)) < slack:  # tax is often already inside: a miss proves nothing
            for f in ("subtotal", "total", *(parts if len(parts) == 1 else ())):
                out.setdefault(f, (True, "subtotal and its additions give the total"))  # never overrules what cash - change says
    return out


def edits(a: str, b: str) -> int:
    """How many letters must be added, dropped or changed to turn a into b."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


def look_twice(out: dict, again: dict[str, dict]):
    """Replace a GSTIN that failed its check digit by its second reading, if that one can be trusted."""
    for f, other in (("seller_gstin", "buyer_gstin"), ("buyer_gstin", "seller_gstin")):
        e, r = out.get(f), again.get(f)
        if not (e and r and e["value"] and e["proof"] is False):
            continue
        new = norm(f, flat(r["reply"]).get(f, (None, ""))[0])
        if new and valid_gstin(new) and new != norm(f, out[other]["value"]) and edits(new, norm(f, e["value"]) or "") <= 3:
            e.update(first=e["value"], value=new, proof=True, reread=True, doubt="", wrong_form=False,
                     prob=token_prob(r["reply"], r["tokens"], f, new) or 0.0,
                     why=f"read again from an enlarged picture (first {e['value']}); it now passes its check digit")


def evidence(kind: str, fields_reply: str, tokens: list, text_reply: str, again: dict | None = None, cut_off: bool = False) -> dict[str, dict]:
    """Everything known about each value on one page. kind: 'gst', 'receipt' or 'receipt_idr' (no cents).
    again: second readings of doubtful GSTINs, field -> {"reply", "tokens"}. cut_off: text_reply is not the whole page."""
    rupiah = kind == "receipt_idr"
    said = flat(fields_reply)
    v = {f: x for f, (x, _) in said.items()}
    text = plain(text_reply)
    parts = {f: [f] for f in (GST if kind == "gst" else RECEIPT)}
    if kind == "gst":
        v["tax"], parts["tax"] = gst_total(v)
    proof = prove_gst(v) if kind == "gst" else prove_receipt(v, rupiah)
    if v.get("company") and not COMPANY.search(v["company"]):
        other = next((x.strip() for x in text.splitlines() if COMPANY.search(x)), None)
        if other:
            proof["company"] = (False, f"the page also names a registered company: {other[:60]}")
    out = {}
    for f, sources in parts.items():
        value = v.get(f)
        probs = [token_prob(fields_reply, tokens, s, said[s][0]) for s in sources if s in said and said[s][0]]
        doubt = next((said[s][1] for s in sources if s in said and said[s][1]), "")
        wrong_form = value is not None and (norm(f, value, rupiah) is None or KIND.get(f) == "code" and not CODE.fullmatch(value.strip().upper()))
        ok, why = proof.get(f, (None, ""))
        found = value is not None and all(in_text(s, said[s][0], text, rupiah) for s in sources if s in said and said[s][0])
        out[f] = dict(value=value, doubt=doubt, wrong_form=wrong_form, proof=ok, why=why,
                      in_text=None if cut_off and not found else found,
                      prob=min(probs) if probs and None not in probs else 0.0, reread=False)
    if again:
        look_twice(out, again)
    return out


def decide(e: dict, policy: dict | None = None) -> tuple[str, str]:
    """(accept | review | abstain, the reason in plain words) for one value's evidence."""
    p = policy or POLICY["gst"]
    if e["value"] is None:
        return "abstain", {"unreadable": "it cannot be read", "conflict": "the bill gives two different values"}.get(e["doubt"], "not found on the page")
    if e["doubt"]:
        return "review", f"Patram marked it as {e['doubt']}"
    if e["wrong_form"]:
        return "review", "it does not look like this kind of value"
    if e["proof"] is False:
        sure = e["in_text"] is not False and e["prob"] >= 0.9
        return "review", e["why"] + (" (Patram was sure of every character, so it may be printed that way)" if sure else "")
    if e["reread"]:  # the page text repeats the first misreading, so it cannot confirm this one
        return ("accept", e["why"]) if e["prob"] >= p["reread"] else ("review", e["why"] + f", but Patram was unsure ({e['prob']:.0%})")
    if p["page_text"] and e["in_text"] is False:
        return "review", "it is different when the whole page is written out"
    if e["prob"] < p["proved" if e["proof"] else "unproved"]:
        return "review", f"Patram was unsure of part of it ({e['prob']:.0%})"
    return "accept", e["why"] or ("both readings agree and " if e["in_text"] else "") + "Patram was sure of every character"
