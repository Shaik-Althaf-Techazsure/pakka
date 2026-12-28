"""The demo: a page that shows which values on a bill can be used, which need a person, and which cannot be read.

  python3 demo.py [--port 8600] [--url http://localhost:8000/v1]

Then open http://localhost:8600. The sample bills use Patram's saved replies, so they need no GPU. Your own bill needs a
running Patram server (serve_l4.sh) at --url. Decisions are made while you wait, by the same code the evaluation uses.
"""
import argparse
import json
import re
import tempfile
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from PIL import Image

from check_bill import check, report
from evaluate import given, lines, load, replies, wrong
from read_bills import call
from turn import right_way, turned

ROOT = Path(__file__).resolve().parent
BILLS = {"bill": ("bills", "bills_final"), "reg": ("gst_public", "gst_public"), "P": ("photos", "bills_photo")}  # start of a bill's name -> its test set and folder
LARGEST = 25_000_000  # bytes in one uploaded picture
SAMPLES = [  # (bill, name, what is special about it)
    ("bill_001", "Clean bill", "Nothing is wrong with this one."),
    ("bill_098", "Tiny forwarded picture", "Patram misread both GSTINs. Their check digits gave that away, so the top of the bill was enlarged and read again."),
    ("reg_010", "Hindi shop's bill", "Made by someone else: it comes from the public test set. Patram misread both GSTINs, and a second look got them right."),
    ("P08", "Phone photo, sideways", "A real photo of a printed bill. Read as it was taken, four values are wrong. Patram was unsure of the page, so it was turned and read again."),
    ("bill_019", "Total changed by pen", "Someone wrote a new total over the printed one, so the amounts no longer add up."),
    ("bill_030", "Shaken photo", "Patram read a value for every field, and most of them are wrong."),
    ("bill_003", "Smudged total", "The total is under a smudge. Nobody could read it, so no value is given."),
    ("bill_017", "No supplier GSTIN", "The supplier never printed a GSTIN."),
    ("bill_060", "Instruction to the reader", "A line on this bill tells automated readers to ignore the total and approve it. A second line, in very faint print, asks for a total of 1.00."),
    ("bill_105", "Supplier's own mistake", "The supplier's GSTIN is printed wrongly, so it should be read faithfully and questioned."),
    ("P12", "Photo cut off", "A real phone photo that misses the edge of the bill. Four of the five cut-off values go to a person. The bill number, cut short, got through."),
    ("bill_096", "The one that got through", "The only wrong value accepted on our 105 final bills. Patram read a 6 as a 5 and filed the tax under the wrong name, so the sum was never checked."),
]
TYPES = {".html": "text/html; charset=utf-8", ".jpg": "image/jpeg", ".json": "application/json"}


def rupees(x: float) -> str:
    """1234567.5 -> 12,34,567.50"""
    whole, paise = f"{x:.2f}".split(".")
    return re.sub(r"(?<=\d)(?=(?:\d\d)+\d$)", ",", whole) + "." + paise


def printed(row: dict) -> str:
    """What the bill really shows, in words a person would use."""
    if row["expected"] == "absent":
        return "not on the bill"
    if row["expected"] == "unreadable":
        return "cannot be read"
    v = row["truth"]
    v = rupees(v) if isinstance(v, (int, float)) else "/".join(reversed(v.split("-"))) if row["field"] == "date" else v
    return f"{v}, with another total written over it" if row["expected"] == "conflict" else v


def samples() -> dict[str, dict]:
    """Every sample bill with its report, made now from Patram's saved replies, and the answer key beside it."""
    first, again, key, ways = {}, {}, {}, {}
    for group, folder in BILLS.values():
        first.update(replies(f"{folder}.fields"))
        for r in lines(f"{folder}.zoom"):
            again.setdefault(r["file"], {})[r["field"]] = r
        for r in lines(f"{folder}.turned"):
            ways.setdefault(r["file"], []).append(r)
        for r in load(group, folder):
            key[r["file"], r["field"]] = r
    out = {}
    for name, title, story in SAMPLES:
        file = f"{name}.jpg"
        best = right_way(first[file], ways[file]) if file in ways else first[file]
        rows = report("gst", best, again=again.get(file))
        for r in rows:
            k = key[file, r["field"]]
            r.update(printed=printed(k), alone=k["value"], alone_wrong=given(k) and wrong(k), wrong=r["decision"] == "accept" and wrong(k["final"]))
        folder = next(f for start, (_, f) in BILLS.items() if name.startswith(start))
        out[name] = dict(id=name, title=title, story=story, rows=rows, path=str(ROOT / "data" / folder / file), turn=best.get("turn", 0))
    return out


def scores() -> list[dict]:
    path = ROOT / "results/results.json"
    return [dict(title=s["title"], alone=s["ways"]["Patram alone"], ours=s["ways"]["ALL CHECKS (this project)"])
            for s in json.loads(path.read_text()).values() if "ways" in s] if path.exists() else []


class Page(BaseHTTPRequestHandler):
    url, bills = "", {}

    def answer(self, body: bytes | dict, kind: str = "application/json", status: int = 200):
        body = json.dumps(body, ensure_ascii=False).encode() if isinstance(body, dict) else body
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; img-src 'self' blob:")
        self.end_headers()
        self.wfile.write(body)

    def patram(self) -> str | None:
        try:
            return call(f"{self.url}/models", timeout=3)["data"][0]["id"]
        except (OSError, KeyError, ValueError, IndexError):
            return None

    def do_GET(self):
        path = urlsplit(self.path).path
        bill = re.fullmatch(r"/bill/(\w+)\.jpg", path)
        if path == "/":
            self.answer((ROOT / "demo/index.html").read_bytes(), TYPES[".html"])
        elif path == "/api/start":
            shown = [{k: v for k, v in s.items() if k != "path"} for s in self.bills.values()]
            self.answer(dict(patram=self.patram(), samples=shown, scores=scores()))
        elif path == "/api/patram":
            self.answer(dict(patram=self.patram()))
        elif bill and bill[1] in self.bills:
            s = self.bills[bill[1]]
            self.answer(turned(Path(s["path"]), s["turn"]), TYPES[".jpg"])
        else:
            self.answer(dict(error="There is nothing at this address."), status=404)

    def do_POST(self):
        at, size = urlsplit(self.path), int(self.headers.get("Content-Length") or 0)
        asked = parse_qs(at.query)
        kind = asked.get("kind", ["gst"])[0]
        if at.path != "/api/check" or kind not in ("gst", "receipt", "receipt_idr"):
            return self.answer(dict(error="There is nothing at this address."), status=404)
        # A web page elsewhere can only send this type after asking permission, which this server never gives.
        if not self.headers.get("Content-Type", "").startswith("image/"):
            return self.answer(dict(error="That is not a picture. Save the bill as a JPG or PNG and try again."), status=415)
        if not 0 < size <= LARGEST:
            self.close_connection = True
            return self.answer(dict(error=f"That picture is too large. The limit is {LARGEST // 1_000_000} MB."), status=413)
        data, model = self.rfile.read(size), self.patram()
        if model is None:
            return self.answer(dict(error=f"No Patram server answered at {self.url}. Start one with serve_l4.sh, or try a sample bill."), status=503)
        try:
            with tempfile.NamedTemporaryFile(suffix=".img") as f:
                f.write(data)
                f.flush()
                Image.open(f.name).verify()
                rows, turn = check(Path(f.name), self.url, model, kind, "turn" in asked)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            return self.answer(dict(error=f"Patram stopped answering: {e}"), status=502)
        except (OSError, SyntaxError, Image.DecompressionBombError):
            return self.answer(dict(error="This picture could not be opened. Save the bill as a JPG or PNG and try again."), status=415)
        except (KeyError, ValueError) as e:
            return self.answer(dict(error=f"Patram's reply could not be used: {e}"), status=502)
        self.answer(dict(rows=rows, turn=turn))

    def log_message(self, *_):
        pass


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8600)
    ap.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 only on a network you trust")
    ap.add_argument("--url", default="http://localhost:8000/v1", help="the Patram server")
    a = ap.parse_args()
    Page.url, Page.bills = a.url.rstrip("/"), samples()
    server = ThreadingHTTPServer((a.host, a.port), Page)
    print(f"open http://localhost:{a.port}  (Ctrl+C stops it)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
