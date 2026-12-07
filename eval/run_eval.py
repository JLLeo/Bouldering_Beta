"""Offline eval for the indoor pipeline.

Gold labels are the holds a person approved in the app: on the "Check the holds" step, fix the holds and
press "Export labels", then save the file in eval/gold/. Each label names its photo; the script looks for
it in eval/images/ and then in static/samples/.

For each label and each of k runs it measures:
- hold detection: precision and recall, where a predicted hold matches a gold hold within RADIUS
  (0-1000 units of the photo's longest side), and whether the start and top holds were found;
- with --beta: beta written for the gold holds: whether the critic approved it, how many drafts it took,
  and how many drafts the rule checks and the critic rejected;
- tokens, estimated cost and time per run.

Usage:
    uv run python eval/run_eval.py              # detection only, 1 run per label
    uv run python eval/run_eval.py --k 3 --beta # 3 runs per label, plus beta
Results print as a table and are saved to eval/runs/<timestamp>.json.
"""

import argparse
import asyncio
import json
import math
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import indoor  # noqa: E402
from holds import prepare_image  # noqa: E402
from schemas import Climber, Hold  # noqa: E402
from tracing import Trace  # noqa: E402

GOLD = ROOT / "eval" / "gold"
IMAGES = [ROOT / "eval" / "images", ROOT / "static" / "samples"]
RUNS = ROOT / "eval" / "runs"
RADIUS = 30  # a predicted hold within 3% of the photo's longest side of a gold hold counts as found


def find_image(name: str) -> Path:
    for folder in IMAGES:
        if (folder / name).exists():
            return folder / name
    raise FileNotFoundError(f"{name} not found in eval/images/ or static/samples/")


def distance(a: dict, b: dict, width: int, height: int) -> float:
    """Distance in 0-1000 units of the longest side, so x and y count the same on a non-square photo."""
    side = max(width, height)
    return math.hypot((a["x"] - b["x"]) * width / side, (a["y"] - b["y"]) * height / side)


def match(pred: list[dict], gold: list[dict], width: int, height: int) -> list[tuple[dict, dict]]:
    """Greedy one-to-one matching, closest pairs first."""
    pairs = sorted(
        ((distance(p, g, width, height), i, j) for i, p in enumerate(pred) for j, g in enumerate(gold)),
        key=lambda t: t[0],
    )
    used_p, used_g, out = set(), set(), []
    for d, i, j in pairs:
        if d > RADIUS:
            break
        if i not in used_p and j not in used_g:
            used_p.add(i)
            used_g.add(j)
            out.append((pred[i], gold[j]))
    return out


def role_found(role: str, pairs: list[tuple[dict, dict]], gold: list[dict]) -> bool | None:
    if not any(g["role"] == role for g in gold):
        return None
    return any(g["role"] == role and p["role"] == role for p, g in pairs)


async def one_run(label: dict, jpeg: bytes, with_beta: bool) -> dict:
    trace = Trace()
    started = time.monotonic()
    found = await indoor.spot_holds(jpeg, label["color"], label.get("taped", False), trace)
    pred, gold = found["holds"], label["holds"]
    pairs = match(pred, gold, label["width"], label["height"])
    row = {
        "precision": len(pairs) / len(pred) if pred else 0.0,
        "recall": len(pairs) / len(gold) if gold else 0.0,
        "predicted": len(pred),
        "gold": len(gold),
        "start_found": role_found("start", pairs, gold),
        "top_found": role_found("top", pairs, gold),
        "detect_seconds": round(time.monotonic() - started, 1),
    }
    if with_beta:
        result = await indoor.write_beta(jpeg, [Hold(**h) for h in gold], Climber(), label["color"],
                                         label.get("wall_angle", "vertical"), trace)
        verdicts = [e for e in trace.events if e["kind"] == "verdict"]
        row |= {
            "beta_approved": result["approved"],
            "drafts": result["drafts"],
            "rule_rejections": sum(1 for v in verdicts if v["by"] == "rules" and not v["approved"]),
            "critic_rejections": sum(1 for v in verdicts if v["by"] == "critic" and not v["approved"]),
            "steps": len(result["beta"]["steps"]),
        }
    totals = trace.totals()
    row |= {"tokens_in": totals["input_tokens"], "tokens_out": totals["output_tokens"],
            "cost_usd": totals["cost_usd"], "seconds": totals["seconds"]}
    return row


def mean(rows: list[dict], key: str) -> float | None:
    vals = [r[key] for r in rows if r.get(key) is not None]
    return round(statistics.mean(float(v) for v in vals), 3) if vals else None


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--k", type=int, default=1, help="runs per label")
    parser.add_argument("--beta", action="store_true", help="also write beta for the gold holds")
    args = parser.parse_args()

    labels = sorted(GOLD.glob("*.json"))
    if not labels:
        sys.exit("No labels in eval/gold/. Export some from the app's 'Check the holds' step first.")

    report = {"when": datetime.now().isoformat(timespec="seconds"), "k": args.k, "radius": RADIUS, "labels": {}}
    print(f"{'label':32} {'prec':>6} {'recall':>6} {'start':>6} {'top':>6} {'approved':>8} {'drafts':>6} {'$':>7} {'s':>6}")
    for path in labels:
        label = json.loads(path.read_text(encoding="utf-8"))
        jpeg, _, _ = prepare_image(find_image(label["image"]).read_bytes())
        rows = [await one_run(label, jpeg, args.beta) for _ in range(args.k)]
        report["labels"][path.name] = rows
        print(f"{path.stem[:32]:32} {mean(rows, 'precision'):>6} {mean(rows, 'recall'):>6} "
              f"{str(mean(rows, 'start_found')):>6} {str(mean(rows, 'top_found')):>6} "
              f"{str(mean(rows, 'beta_approved')):>8} {str(mean(rows, 'drafts')):>6} "
              f"{mean(rows, 'cost_usd'):>7} {mean(rows, 'seconds'):>6}")

    every = [r for rows in report["labels"].values() for r in rows]
    report["summary"] = {k: mean(every, k) for k in
                         ("precision", "recall", "start_found", "top_found", "beta_approved", "drafts",
                          "rule_rejections", "critic_rejections", "tokens_in", "tokens_out", "cost_usd", "seconds")}
    print("\nAll runs:", json.dumps(report["summary"]))
    RUNS.mkdir(parents=True, exist_ok=True)
    out = RUNS / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"Saved {out.relative_to(ROOT)}")


if __name__ == "__main__":
    asyncio.run(main())
