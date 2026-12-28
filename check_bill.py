"""Read one or more bills with Patram and say which values can be used as they are.

  python3 check_bill.py BILL.jpg [MORE.jpg ...] [--url http://localhost:8000/v1] [--kind gst|receipt|receipt_idr] [--turn] [--json]

--kind gst is for Indian GST bills, receipt for other shop receipts, receipt_idr for rupiah receipts (no cents).
--turn is for phone photos of GST bills that may be sideways or upside down (see turn.py).
"""
import argparse
import io
import json
import sys
import tempfile
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageOps

from decide import POLICY, decide, evidence
from read_bills import ask, call
from recheck import doubtful, look_again
from turn import SURE, WAYS, certainty, read_turned, right_way

PROMPTS = Path(__file__).with_name("prompts")
NAMES = {"seller_gstin": "Supplier GSTIN", "buyer_gstin": "Customer GSTIN", "invoice_no": "Bill number", "date": "Date", "taxable": "Taxable value",
         "tax": "Total GST", "total": "Total", "company": "Shop", "subtotal": "Subtotal", "discount": "Discount", "service": "Service charge",
         "cash": "Cash given", "change": "Change"}


def upright(path: Path) -> bytes:
    """The picture as an upright JPEG of a sensible size, whatever kind of picture file it was."""
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    im.thumbnail((2200, 2200), Image.LANCZOS)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=92)
    return b.getvalue()


def report(kind: str, first: dict, text: dict | None = None, again: dict | None = None) -> list[dict]:
    """[{field, name, value, decision, reason}] from Patram's replies: its first reading, the whole page, second looks."""
    policy, text, out = POLICY["gst" if kind == "gst" else "receipt"], text or {"reply": "", "finish": "length"}, []
    for f, e in evidence(kind, first["reply"], first["tokens"], text["reply"], again, text["finish"] == "length").items():
        decision, reason = decide(e, policy)
        out.append(dict(field=f, name="Tax" if f == "tax" and kind != "gst" else NAMES[f], value=e["value"], decision=decision, reason=reason))
    return out


def check(path: Path, url: str, model: str, kind: str = "gst", turn: bool = False) -> tuple[list[dict], int]:
    """(the report for one bill, how far the picture had to be turned to read it). Patram reads the values
    and looks again at a GSTIN that fails its check digit. It writes out the whole page where that is needed. turn: if
    Patram was not sure of the page, it is also read the other ways up."""
    with tempfile.TemporaryDirectory() as d:
        page = Path(d) / "page.jpg"
        page.write_bytes(upright(path))
        first = ask(url, model, page, (PROMPTS / ("gst.txt" if kind == "gst" else "receipt.txt")).read_text().strip(), 400)
        if kind == "gst":
            if turn and certainty(first) < SURE:
                with ThreadPoolExecutor(len(WAYS)) as pool:
                    first = right_way(first, list(pool.map(lambda way: read_turned(url, model, page, way), WAYS)))
            again = {f: look_again(url, model, page, f, first.get("turn", 0)) for f in doubtful(first["reply"], first["tokens"])}
            text = ask(url, model, page, (PROMPTS / "transcribe.txt").read_text().strip(), 1800) if POLICY["gst"]["page_text"] else None
        else:  # the whole page shows whether a registered company is named elsewhere on it
            again, text = None, ask(url, model, page, (PROMPTS / "transcribe.txt").read_text().strip(), 1800)
    return report(kind, first, text, again), first.get("turn", 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bills", type=Path, nargs="+")
    ap.add_argument("--url", default="http://localhost:8000/v1")
    ap.add_argument("--kind", choices=["gst", "receipt", "receipt_idr"], default="gst")
    ap.add_argument("--turn", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        model = call(f"{a.url}/models", timeout=15)["data"][0]["id"]
    except (urllib.error.URLError, OSError) as e:
        sys.exit(f"no model server at {a.url}: {e}")
    results = {}
    for path in a.bills:
        try:
            results[path.name], turn = check(path, a.url, model, a.kind, a.turn)
        except (OSError, KeyError, ValueError, Image.DecompressionBombError) as e:
            results[path.name] = []
            print(f"{path.name}: could not be read: {e}", file=sys.stderr)
        if not a.json and results[path.name]:
            print(f"\n{path.name}" + (f" (turned {turn} degrees to read it)" if turn else ""))
            for r in results[path.name]:
                mark = {"accept": "ACCEPT ", "review": "REVIEW ", "abstain": "ABSTAIN"}[r["decision"]]
                print(f"  {mark}  {r['name']:<16}{r['value'] or '-':<24}{r['reason']}")
    if a.json:
        print(json.dumps(results, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
