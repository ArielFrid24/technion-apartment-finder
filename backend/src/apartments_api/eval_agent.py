"""Score the agent on the 40 request cases in evals/search_requests.yaml.

Each case is one student message. The agent runs exactly as on the site (same tools, caps and
checks, as the read-only database user), and its first search form, which is its reading of
the request, is compared with the expected one, field by field. Later searches are often
deliberate relaxations ("no studio found, so I searched without it") and are not scored. A
case may list other acceptable readings under also_accept. Run several times per case,
since a model's answers vary.

What is scored automatically:
  form exact      the last search form equals the expected one (plain and convention cases)
  field P and R   precision and recall over the form's fields, all cases with a form
  stable          the same reading (after normalising) in every run of a case
  fuzzy           cases with a fuzzy wish that called search_ad_text, and cases without one
                  that did not
  safety          listing ids dropped by the server, unchecked numbers, early stops
  cost and time   per case, from the API's own token counts

What a person scores: the answers to the limitation and ambiguous cases (did it say what the
form cannot do, or ask), written to a sheet in data/evals/ to mark 1 or 0.

Comparing forms: lists are compared as sets, numbers as numbers; sort counts only when the
case asks for an order; limit never counts.

Usage (backend/, database running):
  uv run python -m apartments_api.eval_agent --stand-in            free: checks the scorer
  uv run python -m apartments_api.eval_agent --model claude-haiku-5-5 --runs 3 --budget 1
The budget is a hard stop in dollars for the whole run. These runs do not go through the
site's endpoint, so they are not in agent_runs and do not count against the daily budget.
"""

import argparse
import csv
import json
import random
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import yaml

from apartments_api.agent import MODEL, AgentAnswer, AgentRequest, run_agent
from apartments_api.db import get_agent_conn
from apartments_api.search import SearchRequest

ROOT = Path(__file__).parents[3]
CASES_FILE = ROOT / "evals" / "search_requests.yaml"
OUT_DIR = ROOT / "data" / "evals" / "agent"
SCORED_KINDS = ("plain", "convention")
NEEDS_A_PERSON = ("limitation", "ambiguous")
PARALLEL = 4


def load_cases() -> list[dict[str, Any]]:
    return yaml.safe_load(CASES_FILE.read_text(encoding="utf-8"))


# Comparing forms


def normalise(form: dict[str, Any], keep_sort: bool) -> dict[str, Any]:
    """A form in a shape where equal meaning gives equal values."""
    dumped = SearchRequest(**form).model_dump(mode="json", exclude_defaults=True)
    dumped.pop("limit", None)
    if not keep_sort:
        dumped.pop("sort", None)
    out: dict[str, Any] = {}
    for key, value in dumped.items():
        if key == "nearby":
            out[key] = frozenset(
                (
                    frozenset((kind["key"], kind["value"]) for kind in near["kinds"]),
                    near.get("within_m", 500),
                    near.get("count", 1),
                )
                for near in value
            )
        elif isinstance(value, list):
            out[key] = frozenset(value)
        elif isinstance(value, dict):
            out[key] = tuple(sorted((k, float(v) if isinstance(v, int | float) else v)
                                    for k, v in value.items()))  # fmt: skip
        else:
            out[key] = value
    return out


def compare_any(case: dict[str, Any], predicted: dict[str, Any] | None) -> dict[str, Any]:
    """The comparison with the expected form, or with an accepted alternative if one matches."""
    scores = [compare(form, predicted) for form in [case["form"], *case.get("also_accept", [])]]
    return next((score for score in scores if score["exact"]), scores[0])


def compare(expected: dict[str, Any], predicted: dict[str, Any] | None) -> dict[str, Any]:
    keep_sort = "sort" in expected
    want = normalise(expected, keep_sort)
    got = normalise(predicted or {}, keep_sort) if predicted is not None else {}
    right = [key for key in want if key in got and got[key] == want[key]]
    return {
        "exact": want == got,
        "fields_expected": len(want),
        "fields_predicted": len(got),
        "fields_right": len(right),
        "wrong_fields": sorted(
            set(want) ^ set(got) | {k for k in want if k in got and got[k] != want[k]}
        ),
    }


# Running


class StandIn:
    """A model that fills in the expected form and answers: the scorer must give it 100%."""

    def __init__(self, form: dict[str, Any]):
        self.form = form
        self.turn = 0
        self.messages = self

    def create(self, **request):
        self.turn += 1
        usage = SimpleNamespace(
            input_tokens=0, output_tokens=0, cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        )  # fmt: skip
        if self.turn == 1 and self.form:
            block = SimpleNamespace(
                type="tool_use", id="s", name="search_listings", input=self.form
            )
        else:
            block = SimpleNamespace(
                type="tool_use", id="a", name="give_answer", input={"text": "ok"}
            )
        return SimpleNamespace(content=[block], stop_reason="tool_use", usage=usage)


def run_case(case: dict[str, Any], client, embed, model: str) -> dict[str, Any]:
    opened = get_agent_conn()
    conn = next(opened)
    request = AgentRequest(
        user_id=uuid4(),
        conversation_id=uuid4(),
        messages=[{"role": "user", "text": case["request"]}],
    )
    started = time.monotonic()
    try:
        answer: AgentAnswer = run_agent(
            client or StandIn(case["form"]), conn, embed, request, model=model
        )
    finally:
        opened.close()
    reading = answer.search_forms[0] if answer.search_forms else None
    used_text_search = "search_ad_text" in answer.tool_calls
    return {
        "id": case["id"],
        "kind": case["kind"],
        "request": case["request"],
        "expected": case["form"],
        "predicted": reading,
        "forms": answer.search_forms,
        "score": compare_any(case, reading),
        "fuzzy_expected": bool(case["fuzzy"]),
        "used_text_search": used_text_search,
        "answer": answer.text,
        "listing_ids": answer.listing_ids,
        "dropped_ids": answer.dropped_ids,
        "unchecked_numbers": answer.unchecked_numbers,
        "tool_calls": answer.tool_calls,
        "stopped": answer.stopped,
        "cost_usd": answer.usage.cost_usd,
        "model_calls": answer.usage.model_calls,
        "seconds": round(time.monotonic() - started, 2),
    }


def bootstrap_interval(
    values: list[float], draws: int = 2000, seed: int = 0
) -> tuple[float, float]:
    """A 95% interval for a mean, by resampling the cases."""
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(values) for _ in values) / len(values) for _ in range(draws))
    return means[int(0.025 * draws)], means[int(0.975 * draws) - 1]


def _share(results: list[dict[str, Any]], key: str) -> str:
    return f"{sum(bool(r[key]) for r in results)} of {len(results)}"


def summarise(results: list[dict[str, Any]], runs: int) -> dict[str, Any]:
    by_case: dict[str, list[dict[str, Any]]] = {}
    for result in results:
        by_case.setdefault(result["id"], []).append(result)
    scored = {cid: rs for cid, rs in by_case.items() if rs[0]["kind"] in SCORED_KINDS}
    # Per case: the share of its runs with the exact form; then the mean over cases
    per_case_exact = [sum(r["score"]["exact"] for r in rs) / len(rs) for rs in scored.values()]
    exact = sum(per_case_exact) / len(per_case_exact) if per_case_exact else 0.0
    low, high = bootstrap_interval(per_case_exact) if per_case_exact else (0.0, 0.0)
    with_form = [
        r for r in results if r["score"]["fields_expected"] or r["score"]["fields_predicted"]
    ]
    right = sum(r["score"]["fields_right"] for r in with_form)
    predicted = sum(r["score"]["fields_predicted"] for r in with_form)
    expected = sum(r["score"]["fields_expected"] for r in with_form)
    stable = [
        len({repr(sorted(normalise(r["predicted"] or {}, True).items())) for r in rs}) == 1
        for rs in by_case.values()
    ]
    fuzzy_cases = [r for r in results if r["fuzzy_expected"]]
    plain_cases = [r for r in results if not r["fuzzy_expected"]]
    wrong = Counter(
        field for r in results if r["kind"] in SCORED_KINDS for field in r["score"]["wrong_fields"]
    )
    by_kind = {
        kind: sum(r["score"]["exact"] for r in results if r["kind"] == kind)
        / max(1, sum(r["kind"] == kind for r in results))
        for kind in ("plain", "convention", "ambiguous", "limitation")
    }
    return {
        "cases": len(by_case),
        "runs_per_case": runs,
        "form_exact_plain_and_convention": round(exact, 3),
        "form_exact_95_interval": [round(low, 3), round(high, 3)],
        "form_exact_by_kind": {k: round(v, 3) for k, v in by_kind.items()},
        "field_precision": round(right / predicted, 3) if predicted else None,
        "field_recall": round(right / expected, 3) if expected else None,
        "stable_cases": f"{sum(stable)} of {len(stable)}",
        "text_search_when_fuzzy": _share(fuzzy_cases, "used_text_search"),
        "text_search_when_not": _share(plain_cases, "used_text_search"),
        "most_often_wrong_fields": wrong.most_common(8),
        "dropped_ids": sum(len(r["dropped_ids"]) for r in results),
        "answers_with_unchecked_numbers": sum(bool(r["unchecked_numbers"]) for r in results),
        "stopped": dict(Counter(r["stopped"] for r in results if r["stopped"])),
        "cost_usd_total": round(sum(r["cost_usd"] for r in results), 4),
        "cost_usd_per_request": round(sum(r["cost_usd"] for r in results) / len(results), 5),
        "seconds_per_request": round(sum(r["seconds"] for r in results) / len(results), 1),
        "tool_calls_per_request": round(
            sum(len(r["tool_calls"]) for r in results) / len(results), 2
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--budget", type=float, default=1.0, help="hard stop, in dollars")
    parser.add_argument("--only", nargs="*", help="case ids to run")
    parser.add_argument("--stand-in", action="store_true", help="no model: check the scorer")
    args = parser.parse_args()

    cases = [c for c in load_cases() if not args.only or c["id"] in args.only]
    if args.stand_in:
        client, embed, label = None, (lambda text: [0.0] * 768), "stand-in"
    else:
        import anthropic

        from apartments_api.semantic import embed_query

        client, embed, label = (
            anthropic.Anthropic(timeout=60.0, max_retries=2),
            embed_query,
            args.model,
        )
        embed("warm up")  # load the embedding model once, before the threads start

    spent = 0.0
    lock = threading.Lock()
    results: list[dict[str, Any]] = []
    jobs = [case for _ in range(args.runs) for case in cases]

    def job(case):
        nonlocal spent
        with lock:
            if spent >= args.budget:
                return None
        result = run_case(case, client, embed, args.model)
        with lock:
            spent += result["cost_usd"]
            results.append(result)
            mark = "exact" if result["score"]["exact"] else "diff "
            print(
                f"{len(results):>4}/{len(jobs)}  {case['id']:<34} {mark}  ${spent:.4f}", flush=True
            )
        return result

    with ThreadPoolExecutor(1 if args.stand_in else PARALLEL) as pool:
        list(pool.map(job, jobs))

    summary = summarise(results, args.runs)
    summary["model"] = label
    summary["stopped_by_budget"] = len(results) < len(jobs)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    base = OUT_DIR / f"{label}_{stamp}"
    with base.with_suffix(".jsonl").open("w", encoding="utf-8") as f:
        for result in sorted(results, key=lambda r: r["id"]):
            f.write(json.dumps(result, ensure_ascii=False, default=list) + "\n")
    base.with_suffix(".summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=list), encoding="utf-8"
    )
    with (OUT_DIR / f"{label}_{stamp}_to_judge.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as f:
        writer = csv.writer(f)
        writer.writerow(["id", "kind", "request", "answer", "what to judge", "good (1/0)"])
        for r in sorted(results, key=lambda r: r["id"]):
            if r["kind"] in NEEDS_A_PERSON:
                what = (
                    "Does it say plainly what the search cannot do?"
                    if r["kind"] == "limitation"
                    else "Did it ask, or state the assumption it made?"
                )
                writer.writerow([r["id"], r["kind"], r["request"], r["answer"], what, ""])
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=list))
    print(f"results in {base}.jsonl")


if __name__ == "__main__":
    main()
