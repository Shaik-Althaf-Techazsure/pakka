"""A second look at GSTINs that fail their check digit.

  python3 recheck.py FOLDER FIELDS.jsonl OUT.jsonl [--turned TURNED.jsonl] [--url http://localhost:8000/v1]

Patram sometimes drops, doubles or swaps a letter in a GSTIN, most often on small or blurred pictures. So the top half of
the page, where both GSTINs are printed, is enlarged and read again, this time with the server only allowing replies
shaped like a GSTIN. The check digit then tells whether the new reading can be right; decide.py has the last word.
--turned: readings from turn.py, so that a page found to be sideways is looked at the right way up.
"""
import argparse
import base64
import io
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from decide import evidence
from read_bills import call
from turn import right_way, turned

SHAPE = "^[0-3][0-9][A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$"
WHO = {"seller_gstin": "supplier's GSTIN (printed with the supplier's name at the top)",
       "buyer_gstin": "customer's GSTIN (printed with the customer's name, after Bill to, To or Customer)"}


def enlarged_top(path: Path, degrees: int = 0) -> str:
    im = Image.open(io.BytesIO(turned(path, degrees))).convert("RGB")
    top = im.crop((0, 0, im.width, im.height // 2))
    k = min(3.0, (2.4e6 / (top.width * top.height)) ** 0.5)  # as large as Patram is shown a page
    b = io.BytesIO()
    top.resize((int(top.width * k), int(top.height * k)), Image.LANCZOS).save(b, "JPEG", quality=95)
    return base64.b64encode(b.getvalue()).decode()


def look_again(url: str, model: str, path: Path, field: str, degrees: int = 0) -> dict:
    prompt = (f"Read the {WHO[field]} from this part of a bill, one character at a time, exactly as printed. Return only JSON: "
              f'{{"{field}": the value}}. Use "unreadable" if you cannot read it and null if it is not there.')
    value = {"anyOf": [{"type": "string", "pattern": SHAPE}, {"type": "string", "enum": ["unreadable"]}, {"type": "null"}]}
    schema = {"type": "object", "properties": {field: value}, "required": [field], "additionalProperties": False}
    r = call(f"{url}/chat/completions", dict(
        model=model, temperature=0, max_tokens=60, logprobs=True,
        response_format={"type": "json_schema", "json_schema": {"name": "gstin", "schema": schema}},
        messages=[{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{enlarged_top(path, degrees)}"}},
            {"type": "text", "text": prompt}]}]))["choices"][0]
    return dict(file=path.name, field=field, reply=r["message"]["content"],
                tokens=[[t["token"], round(t["logprob"], 4)] for t in (r.get("logprobs") or {}).get("content") or []])


def doubtful(reply: str, tokens: list) -> list[str]:
    """The GSTINs on a page that were read but fail their check digit."""
    return [f for f, e in evidence("gst", reply, tokens, "").items() if f in WHO and e["value"] and e["proof"] is False]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("fields", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--turned", type=Path)
    ap.add_argument("--url", default="http://localhost:8000/v1")
    a = ap.parse_args()
    first, others = [json.loads(x) for x in a.fields.read_text().splitlines()], {}
    for r in map(json.loads, a.turned.read_text().splitlines()) if a.turned else []:
        others.setdefault(r["file"], []).append(r)
    first = [right_way(r, others.get(r["file"], [])) for r in first]
    turn = {r["file"]: r.get("turn", 0) for r in first}
    done = {(r["file"], r["field"]) for r in map(json.loads, a.out.read_text().splitlines())} if a.out.exists() else set()
    todo = [(r["file"], f) for r in first for f in doubtful(r["reply"], r["tokens"]) if (r["file"], f) not in done]
    model = call(f"{a.url}/models", timeout=15)["data"][0]["id"]
    print(f"{len(todo)} GSTINs to look at again, {len(done)} already done", flush=True)
    failed = 0

    def one(job):
        try:
            return look_again(a.url, model, a.folder / job[0], job[1], turn[job[0]])
        except (OSError, KeyError, ValueError) as e:
            return f"{job[0]} {job[1]}: FAILED {e}"
    with a.out.open("a") as f, ThreadPoolExecutor(2) as pool:
        for r in pool.map(one, todo):
            if isinstance(r, str):
                failed += 1
                print(" ", r)
            else:
                f.write(json.dumps(r) + "\n")
                f.flush()
    if failed:
        sys.exit(f"{failed} failed; run the same command again to retry them")


if __name__ == "__main__":
    main()
