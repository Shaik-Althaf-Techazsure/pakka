"""Send every bill in a folder to a running Patram server and save each reply as it arrives.

  python3 read_bills.py FOLDER OUT.jsonl [--url http://localhost:8000/v1] [--prompt prompts/gst.txt]

Uses the OpenAI-style API that vLLM serves. A bill that already has a reply in OUT.jsonl is skipped, so a run that
was cut off can simply be started again. Token log-probabilities are kept: they are one of the signals we compare.
"""
import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def call(url, body=None, timeout=float(os.environ.get("PATRAM_TIMEOUT") or 600)):
    """One request to the Patram server. Set PATRAM_KEY if the server was started with an API key."""
    key = os.environ.get("PATRAM_KEY")
    req = urllib.request.Request(url, json.dumps(body).encode() if body else None,
                                 {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def ask(url, model, image: Path, prompt: str, max_tokens: int) -> dict:
    data = base64.b64encode(image.read_bytes()).decode()
    start = time.time()
    r = call(f"{url}/chat/completions", dict(
        model=model, temperature=0, max_tokens=max_tokens, logprobs=True,
        messages=[{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}},
            {"type": "text", "text": prompt}]}]))
    c = r["choices"][0]
    return dict(file=image.name, reply=c["message"]["content"], finish=c.get("finish_reason"), seconds=round(time.time() - start, 2),
                usage=r.get("usage"), tokens=[[t["token"], round(t["logprob"], 4)] for t in (c.get("logprobs") or {}).get("content") or []])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--url", default="http://localhost:8000/v1")
    ap.add_argument("--prompt", type=Path, default=Path(__file__).with_name("prompts") / "gst.txt")
    ap.add_argument("--max-tokens", type=int, default=1200)
    ap.add_argument("--workers", type=int, default=4, help="requests at a time; serve_l4.sh allows 4")
    a = ap.parse_args()
    images = sorted(a.folder.glob("*.jpg"))
    if not images:
        sys.exit(f"no .jpg files in {a.folder}")
    try:
        model = call(f"{a.url}/models", timeout=15)["data"][0]["id"]
    except (urllib.error.URLError, OSError) as e:
        sys.exit(f"no model server at {a.url}: {e}")
    done = {json.loads(x)["file"] for x in a.out.read_text().splitlines()} if a.out.exists() else set()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    prompt, failed = a.prompt.read_text().strip(), 0
    print(f"{model}: {len(images)} bills, {len(done & {i.name for i in images})} already done")

    def one(im):
        try:
            return im.name, ask(a.url, model, im, prompt, a.max_tokens), ""
        except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
            return im.name, None, f"{e} " + (e.read().decode(errors="replace")[:300] if isinstance(e, urllib.error.HTTPError) else "")

    with a.out.open("a") as f, ThreadPoolExecutor(a.workers) as pool:
        for name, row, error in pool.map(one, [i for i in images if i.name not in done]):
            if row is None:
                failed += 1
                print(f"  {name}: FAILED {error}")
                continue
            f.write(json.dumps({**row, "model": model, "prompt": a.prompt.name}, ensure_ascii=False) + "\n")
            f.flush()
            print(f"  {name}: {row['seconds']} s" + (" (cut off: raise --max-tokens)" if row["finish"] == "length" else ""))
    if failed:
        sys.exit(f"{failed} bills failed; run the same command again to retry them")


if __name__ == "__main__":
    main()
