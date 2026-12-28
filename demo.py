"""The demo: a page that shows which values on a bill can be used, which need a person, and which cannot be read.

  python3 demo.py [--port 8600] [--url http://localhost:8000/v1]

Then open http://localhost:8600. The sample bills use Patram's saved replies, so they need no GPU. Your own bill needs a
running Patram server (serve_l4.sh) at --url. Decisions are made while you wait, by the same code the evaluation uses.

It can be put on the internet behind a web server that adds HTTPS (compose.yaml does this). Uploads are limited per visitor
and per day, pictures are never kept, and visitors are not shown internal addresses: the details go to the log.
"""
import argparse
import io
import json
import os
import re
import signal
import sys
import tempfile
import threading
import time
import urllib.error
from collections import deque
from functools import lru_cache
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
LARGEST, PIXELS = 15_000_000, 60_000_000  # bytes and pixels in one uploaded picture
AT_ONCE, WAITING = 2, 8  # bills Patram reads at a time, and uploads the server holds at a time
PER_VISITOR, WINDOW, PER_DAY = 20, 600, 300  # bills one visitor may send in WINDOW seconds, and all visitors in 24 hours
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
UNREADABLE = "This picture could not be opened. Save the bill as a JPG or PNG and try again."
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


@lru_cache
def picture(path: str, turn: int, small: bool) -> bytes:
    """A sample bill the right way up, or a small copy for the list."""
    page = turned(Path(path), turn)
    if not small:
        return page
    im, b = Image.open(io.BytesIO(page)).convert("RGB"), io.BytesIO()
    im.thumbnail((140, 400))
    im.save(b, "JPEG", quality=85)
    return b.getvalue()


class Limits:
    """How many bills visitors may send. One GPU reads them all, so nobody may keep it to themselves."""

    def __init__(self):
        self.lock, self.seen, self.day = threading.Lock(), {}, deque()

    def refuse(self, who: str) -> str | None:
        """Counts one bill from this visitor, or says why it cannot be taken."""
        now = time.monotonic()
        with self.lock:
            while self.day and now - self.day[0] > 86_400:
                self.day.popleft()
            self.seen = {w: t for w, t in self.seen.items() if now - t[-1] < WINDOW}
            mine = [t for t in self.seen.get(who, []) if now - t < WINDOW]
            if len(mine) >= PER_VISITOR:
                return f"You have sent {PER_VISITOR} bills in a short time. Please wait {int(WINDOW - now + mine[0]) // 60 + 1} minutes, or open a sample bill."
            if len(self.day) >= PER_DAY:
                return "This demo has read all the bills it can for today. Please come back tomorrow, or open a sample bill."
            self.seen[who] = [*mine, now]
            self.day.append(now)


class Page(BaseHTTPRequestHandler):
    url, bills, model, proxy, start = "", {}, None, False, {}
    limits, reading, room = Limits(), threading.Semaphore(AT_ONCE), threading.Semaphore(WAITING)
    timeout, server_version, sys_version = 30, "Pakka", ""  # seconds a silent connection is kept

    def answer(self, body: bytes | dict, kind: str = "application/json", status: int = 200, keep: str = "no-store"):
        body = json.dumps(body, ensure_ascii=False).encode() if isinstance(body, dict) else body
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", keep)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        bill = re.fullmatch(r"/(bill|small)/(\w+)\.jpg", path)
        if path == "/":
            self.answer((ROOT / "demo/index.html").read_bytes(), TYPES[".html"])
        elif path == "/api/start":
            self.answer(dict(self.start, patram=bool(self.model)))
        elif path == "/api/patram":
            self.answer(dict(patram=bool(self.model)))
        elif path == "/healthz":
            self.answer(dict(ok=True, samples=len(self.bills), patram=bool(self.model)))
        elif bill and bill[2] in self.bills:
            s = self.bills[bill[2]]
            self.answer(picture(s["path"], s["turn"], bill[1] == "small"), TYPES[".jpg"], keep="public, max-age=86400")
        else:
            self.answer(dict(error="There is nothing at this address."), status=404)

    do_HEAD = do_GET

    def do_POST(self):
        self.close_connection, start = True, time.monotonic()
        at = urlsplit(self.path)
        asked = parse_qs(at.query)
        kind = asked.get("kind", ["gst"])[0]
        if at.path != "/api/check" or kind not in ("gst", "receipt", "receipt_idr"):
            return self.answer(dict(error="There is nothing at this address."), status=404)
        if not self.room.acquire(blocking=False):
            return self.answer(dict(error="Many people are using this demo right now. Please try again in a minute, or open a sample bill."), status=503)
        try:
            body, status = self.read_bill(kind, "turn" in asked)
        finally:
            self.room.release()
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} bill {kind} {status} {time.monotonic() - start:.1f} s", flush=True)
        self.answer(body, status=status)

    def read_bill(self, kind: str, turn: bool) -> tuple[dict, int]:
        """(what to tell the visitor, HTTP status) for one uploaded bill."""
        # A web page elsewhere can only send this type after asking permission, which this server never gives.
        if not self.headers.get("Content-Type", "").startswith("image/"):
            return dict(error="That is not a picture. Save the bill as a JPG or PNG and try again."), 415
        size = self.headers.get("Content-Length") or ""
        if not size.isdecimal() or not int(size):
            return dict(error="No picture arrived. Please choose it again."), 411
        if int(size) > LARGEST:
            return dict(error=f"That picture is too large. The limit is {LARGEST // 1_000_000} MB."), 413
        data, until = bytearray(), time.monotonic() + 90
        while len(data) < int(size):
            part = self.rfile.read1(min(65_536, int(size) - len(data)))
            if not part or time.monotonic() > until:
                return dict(error="The picture did not arrive completely. Please try again."), 408
            data += part
        try:
            im = Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP"))
            if im.width * im.height > PIXELS:
                return dict(error=f"That picture has too many pixels. The limit is {PIXELS // 1_000_000} megapixels."), 413
            im.verify()
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            return dict(error=UNREADABLE), 415
        if not self.model:
            return dict(error="Patram is switched off right now. Please tell us 10 minutes before you start, and it will be ready. The sample bills work at any time."), 503
        who = self.headers.get("X-Forwarded-For", "").split(",")[-1].strip() if self.proxy else ""
        if no := self.limits.refuse(who or self.client_address[0]):
            return dict(error=no), 429
        try:
            with self.reading, tempfile.NamedTemporaryFile(suffix=".img") as f:  # deleted when this block ends
                f.write(data)
                f.flush()
                rows, turned_by = check(Path(f.name), self.url, self.model, kind, turn)
            return dict(rows=rows, turn=turned_by), 200
        except Exception as e:  # whatever went wrong, the visitor gets a sentence and the log gets the reason
            print(f"could not read a bill: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            if isinstance(e, OSError) and not isinstance(e, (urllib.error.URLError, ConnectionError, TimeoutError)):
                return dict(error=UNREADABLE), 415  # a damaged picture file
            return dict(error="Patram could not read this bill just now. Please try again in a minute, or open a sample bill."), 502

    def log_message(self, *_):
        pass


class Server(ThreadingHTTPServer):
    request_queue_size = 64

    def handle_error(self, request, address):
        """A visitor who closes the page early is not worth a page of log."""
        e = sys.exc_info()[1]
        if not isinstance(e, (ConnectionError, TimeoutError)):
            print(f"request failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)


def watch():
    """Looks every 15 seconds whether Patram is running, so that no visitor has to wait for the answer."""
    while True:
        try:
            Page.model = call(f"{Page.url}/models", timeout=5)["data"][0]["id"]
        except (OSError, KeyError, ValueError, IndexError, TypeError):
            Page.model = None
        time.sleep(15)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8600)
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 lets other machines connect; put a web server with HTTPS in front")
    ap.add_argument("--url", default=os.environ.get("PATRAM_URL") or "http://localhost:8000/v1", help="the Patram server (or set PATRAM_URL)")
    ap.add_argument("--contact", default=os.environ.get("CONTACT", ""), help="how visitors ask for the GPU to be switched on: an email address, or a WhatsApp number such as +91 98765 43210 (or set CONTACT)")
    ap.add_argument("--proxy", action="store_true", help="a web server in front passes on each visitor's address in X-Forwarded-For")
    a = ap.parse_args()
    Page.url, Page.bills, Page.proxy = a.url.rstrip("/"), samples(), a.proxy
    Page.start = dict(samples=[{k: v for k, v in s.items() if k != "path"} for s in Page.bills.values()], scores=scores(), contact=a.contact.strip())
    threading.Thread(target=watch, daemon=True).start()
    signal.signal(signal.SIGTERM, signal.default_int_handler)  # docker stop
    server = Server((a.host, a.port), Page)
    print(f"open http://localhost:{a.port}  (Ctrl+C stops it)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
