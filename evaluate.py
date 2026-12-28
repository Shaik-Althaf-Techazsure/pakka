"""The evaluation: how many values can be accepted without a person, and how many of those are wrong?

  python3 evaluate.py            score the final sets with the thresholds in policy.json; prints and writes results/
  python3 evaluate.py --choose   choose the thresholds on the practice sets and write policy.json
  python3 evaluate.py --choose-trained   the same for the Patram we trained (training/), into policy_trained.json
  python3 evaluate.py --turning  show how the practice bills chose the rule for photos taken sideways (turn.py)

Works from Patram's saved replies in runs/, so it needs no GPU. run_all.sh makes the replies again from scratch.

  accept    given to the user as it is. A wrong one is a silent error, the thing this project tries to remove.
  review    a value plus the reason it is doubted, sent to a person
  abstain   no value, because it is missing, unreadable or contradictory
"""
import argparse
import json
from collections import Counter
from math import comb, exp, log, log1p
from pathlib import Path

from decide import decide, evidence
from turn import WAYS as TURNS, right_way
from values import norm, same

ROOT = Path(__file__).parent
SETS = {"bills": ("gst", "Hard GST bills (ours)"), "gst_public": ("gst", "GST bills made by others (public)"),
        "cord": ("receipt_idr", "CORD receipts (public)"), "sroie": ("receipt", "SROIE receipts (public)"),
        "photos": ("gst", "Phone photos of printed GST bills (ours)")}
FINAL = {"bills": "bills_final", "gst_public": "gst_public", "cord": "cord_test", "sroie": "sroie_test", "photos": "bills_photo"}
GRID = (0.0, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 0.97, 0.98, 0.99)
KEEP = 0.98  # how many of the acceptable values a stricter threshold must still accept to be worth its safety


def lines(name: str) -> list[dict]:
    path = ROOT / "runs" / f"{name}.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def replies(name: str) -> dict[str, dict]:
    return {r["file"]: r for r in lines(name)}


def load(group: str, folder: str, model: str = "", turned: str = "turned", second: str = "zoom") -> list[dict]:
    """One row for every value in the answer key of a set, with the evidence for what Patram read. model: "" for Patram as
    released, ".trained" for the one we trained. turned, second: which saved readings of turned pages and which second looks to use."""
    kind = SETS[group][0]
    first, text, zoom, others = replies(f"{folder}{model}.fields"), replies(f"{folder}{model}.text"), {}, {}
    for r in lines(f"{folder}{model}.{second}"):
        zoom.setdefault(r["file"], {})[r["field"]] = r
    for r in lines(f"{folder}{model}.{turned}"):
        others.setdefault(r["file"], []).append(r)
    rows, key = [], ROOT / "data" / folder / "answers.json"
    for k in json.loads(key.read_text()) if key.exists() else []:
        name = k["file"]
        if name not in first:
            continue
        r, page = first[name], text.get(name, {"reply": "", "finish": "length"})  # the whole-page reading is optional
        cut_off = page["finish"] == "length"
        once = evidence(kind, r["reply"], r["tokens"], page["reply"], cut_off=cut_off)
        best = right_way(r, others[name]) if name in others else r
        up = evidence(kind, best["reply"], best["tokens"], page["reply"], cut_off=cut_off)
        twice = evidence(kind, best["reply"], best["tokens"], page["reply"], zoom.get(name), cut_off)
        for f, e in once.items():
            expected = k["expected"].get(f)
            if expected is None or expected == "read" and norm(f, k["values"][f], kind == "receipt_idr") is None:
                continue  # the public answer key has no usable value here, so nothing can be judged
            row = dict(group=group, file=name, case=k["case"], field=f, truth=k["values"][f], expected=expected)
            for x in (e, up[f], twice[f]):
                x["right"] = x["value"] is not None and same(f, x["value"], k["values"][f], kind == "receipt_idr")
            rows.append({**row, **e, "upright": {**row, **up[f]}, "final": {**row, **twice[f], "turn": best.get("turn", 0)}})
    return rows


def wrong(r: dict) -> bool:
    """Would accepting this value be a silent error? A hidden value that is right was worked out, not misread."""
    return not r["right"] or r["expected"] in ("absent", "conflict")


def interval(k: int, n: int) -> tuple[float, float]:
    """Exact 95% (Clopper-Pearson) interval for k in n."""
    if n == 0:
        return 0.0, 1.0

    def solve(target, tail):
        lo, hi = 0.0, 1.0
        for _ in range(50):
            p = (lo + hi) / 2
            lo, hi = (p, hi) if tail(p) < target else (lo, p)
        return lo

    def cdf(j, p):
        return sum(exp(log(comb(n, i)) + i * log(p) + (n - i) * log1p(-p)) for i in range(j + 1))
    low = 0.0 if k == 0 else solve(0.025, lambda p: 1 - cdf(k - 1, p))
    return low, 1.0 if k == n else solve(0.975, lambda p: 1 - cdf(k, p))


def summary(rows: list[dict], accept, final: bool = False) -> dict:
    a = [r["final"] if final else r for r in rows if accept(r)]
    k, n = sum(map(wrong, a)), len(a)
    lo, hi = interval(k, n)
    return dict(values=len(rows), accepted=n, wrong=k, error=k / n if n else 0.0, low=lo, high=hi, coverage=n / len(rows) if rows else 0.0)


def given(r):
    return r["value"] is not None and not r["doubt"]


def full(policy):
    """The whole method. It works on r["final"], where a misread GSTIN may have been replaced by its second reading."""
    return lambda r: decide(r["final"], policy)[0] == "accept"


WAYS = [  # each row adds one kind of evidence to Patram's own reading
    ("Patram alone", given),
    ("+ check digit and sums", lambda r: given(r) and r["proof"] is not False and not r["wrong_form"]),
    ("+ whole-page text agrees", lambda r: given(r) and r["in_text"]),
    ("+ token probability >= 0.9", lambda r: given(r) and r["prob"] >= 0.9),
]


def choose(rows: list[dict]) -> dict:
    """Fewest wrong values first. Then, of the policies that still accept 98% as many values as the best of those, the
    strictest, because the final pages will hold mistakes the practice pages did not."""
    tried = []
    for page_text in (False, True):
        for proved in GRID:
            for unproved in (g for g in GRID if g >= proved):
                for reread in (0.0, 0.3, 0.5, 0.7, 0.9) if any(r["final"]["reread"] for r in rows) else (0.9,):
                    p = {"page_text": page_text, "proved": proved, "unproved": unproved, "reread": reread}
                    tried.append((p, summary(rows, full(p), final=True)))
    fewest = min(s["wrong"] for _, s in tried)
    tried = [(p, s) for p, s in tried if s["wrong"] == fewest]
    best, top = max(tried, key=lambda t: (t[1]["accepted"], not t[0]["page_text"]))
    tried = [(p, s) for p, s in tried if p["page_text"] == best["page_text"] and s["accepted"] >= KEEP * top["accepted"]]
    p, s = max(tried, key=lambda t: (t[0]["unproved"], t[0]["proved"], t[0]["reread"]))
    return {**p, "practice": {k: round(v, 4) for k, v in s.items()}}


def line(name: str, s: dict) -> str:
    return (f"  {name:<30}{s['accepted']:>6}/{s['values']:<5}{100 * s['coverage']:>4.0f}%{s['wrong']:>7}"
            f"{100 * s['error']:>8.1f}%   ({100 * s['low']:.1f} to {100 * s['high']:.1f}%)")


def after_training(before: dict) -> dict:
    """The same GST bills read by the Patram we trained, with its own thresholds, chosen on the same practice bills."""
    out = {}
    path = ROOT / "policy_trained.json"
    for group in ("bills", "gst_public") if path.exists() else ():
        rows = load(group, FINAL[group], ".trained")
        if rows:
            policy = json.loads(path.read_text())["gst"]
            ways = {"trained Patram alone": summary(rows, given), "trained Patram + all checks": summary(rows, full(policy), final=True)}
            print(f"\nAfter training: {SETS[group][1]}, {len({r['file'] for r in rows})} pages, {len(rows)} values")
            print(line("Patram alone", before[group]["ways"]["Patram alone"]))
            print(line("+ all checks", before[group]["ways"]["ALL CHECKS (this project)"]))
            print("\n".join(line(n, s) for n, s in ways.items()))
            done = [r["final"] for r in rows]
            errors = [r for r in done if wrong(r) and decide(r, policy)[0] == "accept"]
            for r in errors[:12]:
                print(f"    silent error  {r['file']}  {r['field']}: gave {r['value']!r}, {'key says ' + repr(r['truth']) if r['expected'] == 'read' else 'should be ' + r['expected']}")
            out[group] = dict(ways=ways, decisions=dict(Counter(decide(r, policy)[0] for r in done)),
                              errors=[{k: r[k] for k in ("file", "case", "field", "value", "truth", "expected", "prob", "proof")} for r in errors],
                              curve=[(p, summary(rows, full({**policy, "unproved": p}), final=True)) for p in GRID])
    return out


def compare(folder: str, rows: list[dict]) -> list[tuple[str, dict]]:
    """Two popular ways of catching mistakes that only use the model again. Read for the GST bills only."""
    out = []
    kind = SETS[rows[0]["group"]][0]
    again = replies(f"{folder}.again")
    if again:
        def agrees(r):
            e = evidence(kind, again[r["file"]]["reply"], [], "")[r["field"]] if r["file"] in again else None
            return given(r) and e is not None and same(r["field"], r["value"], e["value"])
        out.append(("+ asking again agrees", summary(rows, agrees)))
    stated = replies(f"{folder}.confidence")
    if stated:
        mine = []
        for r in rows:
            if r["file"] in stated:
                e = evidence(kind, stated[r["file"]]["reply"], [], "")[r["field"]]
                mine.append({**r, **e, "right": e["value"] is not None and same(r["field"], e["value"], r["truth"])})
        out.append(("asked to state its confidence", summary(mine, given)))
    return out


def turning(group: str, rows: list[dict], policy: dict) -> list[tuple[str, dict]]:
    """What turn.py is worth on the phone photos, and that it does no harm on bills that were upright all along. It was
    added for the photos after the other sets were scored, so it is not part of their result."""
    if group == "photos":
        without = load(group, FINAL[group], turned="none", second="not_turned.zoom")
        return [("Patram alone, right way up", summary([r["upright"] for r in rows], given)),
                ("all checks, photos not turned", summary(without, full(policy), final=True))]
    if lines(f"{FINAL[group]}.turn_check"):
        checked = load(group, FINAL[group], turned="turn_check", second="turn_check.zoom")
        return [("all checks, turning allowed", summary(checked, full(policy), final=True))]
    return []


def practice_turning():
    """The practice bills as if they had been photographed every way up: values accepted and wrong, without and with turn.py."""
    policy, key = json.loads((ROOT / "policy.json").read_text())["gst"], {k["file"]: k for k in json.loads((ROOT / "data/bills_practice/answers.json").read_text())}
    ways, zoom = {f: {0: r} for f, r in replies("bills_practice.fields").items()}, {}
    for r in lines("bills_practice.all_ways"):
        ways[r["file"]][r["turn"]] = r
    for r in lines("bills_practice.zoom"):
        zoom.setdefault(r["file"], {})[r["field"]] = r

    def score(readings):
        n = bad = 0
        for r in readings:
            k = key[r["file"]]
            for f, e in evidence("gst", r["reply"], r["tokens"], "", None if r.get("turn") else zoom.get(r["file"]), True).items():
                if decide(e, policy)[0] == "accept":
                    n += 1
                    bad += wrong(dict(right=same(f, e["value"], k["values"][f]), expected=k["expected"][f]))
        return f"{n} accepted, {bad} wrong"
    for start in (0, *TURNS):
        first = [w[start] for w in ways.values()]
        kept = [right_way(w[start], [r for t, r in w.items() if t != start]) for w in ways.values()]
        print(f"photographed at {start:>3} degrees:  as taken {score(first)};  with turn.py {score(kept)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--choose", action="store_true")
    ap.add_argument("--choose-trained", action="store_true")
    ap.add_argument("--turning", action="store_true")
    a = ap.parse_args()
    if a.turning:
        return practice_turning()
    if a.choose_trained:
        rows = load("bills", "bills_practice", ".trained")
        if not rows:
            raise SystemExit("no practice replies of the trained model in runs/")
        policy = {"gst": choose(rows)}
        (ROOT / "policy_trained.json").write_text(json.dumps(policy, indent=1) + "\n")
        print(policy)
        return
    if a.choose:
        policy = {}
        for profile, groups in (("gst", ["bills"]), ("receipt", ["cord", "sroie"])):
            rows = [r for g in groups for r in load(g, FINAL[g].split("_")[0] + "_practice")]
            if not rows:
                raise SystemExit(f"no practice replies in runs/ for {groups}")
            policy[profile] = choose(rows)
            print(profile, policy[profile])
        (ROOT / "policy.json").write_text(json.dumps(policy, indent=1) + "\n")
        return
    results = {}
    for group, (kind, title) in SETS.items():
        rows = load(group, FINAL[group])
        if not rows:
            print(f"\n{title}: skipped, needs runs/{FINAL[group]}.*.jsonl and data/{FINAL[group]}/answers.json")
            continue
        policy = json.loads((ROOT / "policy.json").read_text())["gst" if kind == "gst" else "receipt"]
        has_text = bool(replies(f"{FINAL[group]}.text"))  # the public GST bills were not written out in full
        ways = [(n, summary(rows, f)) for n, f in WAYS if has_text or "whole-page" not in n] + compare(FINAL[group], rows) + turning(group, rows, policy) + [("ALL CHECKS (this project)", summary(rows, full(policy), final=True))]
        done = [r["final"] for r in rows]
        what = Counter(decide(r, policy)[0] for r in done)
        print(f"\n{title}: {len({r['file'] for r in rows})} pages, {len(rows)} values")
        print(f"  {'':<30}{'accepted':>11}{'':>6}{'wrong':>6}{'of accepted':>13}   (95% range)")
        print("\n".join(line(n, s) for n, s in ways))
        print(f"  decisions: accept {what['accept']}, review {what['review']}, abstain {what['abstain']}")
        errors = [r for r in done if wrong(r) and decide(r, policy)[0] == "accept"]
        for r in errors[:12]:
            print(f"    silent error  {r['file']}  {r['field']}: gave {r['value']!r}, {'key says ' + repr(r['truth']) if r['expected'] == 'read' else 'should be ' + r['expected']}")
        if len(errors) > 12:
            print(f"    ... and {len(errors) - 12} more in results/results.json")
        results[group] = dict(title=title, ways=dict(ways), decisions=dict(what), errors=[
            {k: r[k] for k in ("file", "case", "field", "value", "truth", "expected", "prob", "proof")} for r in errors],
            curves={"token probability only": [(p, summary(rows, lambda r: given(r) and r["prob"] >= p)) for p in GRID],
                    "all checks": [(p, summary(rows, full({**policy, "unproved": p}), final=True)) for p in GRID]})
        if kind == "gst":
            cases = {}
            for r in done:
                d = decide(r, policy)[0]
                cases.setdefault(r["case"], Counter())[d + ("_wrong" if d == "accept" and wrong(r) else "")] += 1
            print(f"  {'what is wrong with the bill':<30}{'accept':>8}{'wrong':>8}{'review':>8}{'abstain':>9}")
            for c, n in sorted(cases.items()):
                print(f"    {c:<28}{n['accept'] + n['accept_wrong']:>8}{n['accept_wrong']:>8}{n['review']:>8}{n['abstain']:>9}")
            results[group]["cases"] = {c: dict(n) for c, n in cases.items()}
    trained = after_training(results)
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results/results.json").write_text(json.dumps({**results, **({"trained": trained} if trained else {})}, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
