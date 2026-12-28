#!/usr/bin/env python3
"""Score every rendered non-dropped review card in a pilot with 12 fresh blind trials (4 models x 3 repeats)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

PANEL_PROMPT = r"""---
name: panel-trial
title: Blind Review Panel Trial
description: Runs one fresh isolated blind review of a single rendered review card on one specified model role.
runvil: 0
max_tool_iterations: 6
args:
  type: object
  properties:
    role:
      type: string
      enum: [default, fast, creative, strong]
    trial:
      type: integer
    card_markdown:
      type: string
  required: [role, trial, card_markdown]
  additionalProperties: false
---

# Blind Review Card Trial

## Review

```lua
assert(type(args.card_markdown) == "string" and #args.card_markdown > 200, "card_markdown missing or truncated")
messages:system(prompt.section("System"))
messages:user(
  "You are a busy senior engineer reviewing ONE API design training card blindly (no raw logs, no repo access).\n"
  .. "Inspect the card strictly as written, try to complete its **Your verdict** form, and flag every concrete defect you can quote directly from the card.\n\n"
  .. "===== REVIEW CARD START =====\n"
  .. args.card_markdown .. "\n"
  .. "===== REVIEW CARD END =====\n\n"
  .. "Call `submit_review` once."
)

local submit = tools.adhoc({
  name = "submit_review",
  description = "Submit one blind review matching the card's Your verdict form.",
  parameters = {
    type = "object",
    properties = {
      verdict = { type = "string", enum = { "yes_keep", "no_wrong_or_broken", "no_bad_tradeoff", "no_bad_task" } },
      one_minute_readable = { type = "boolean" },
      code_formatting_ok = { type = "boolean", description = "True iff only 1-2 symbols appear inline in backticks, no code is unstyled, and full signatures or multi-token call chains sit in language-tagged fenced code blocks with grammatical prose." },
      defects = {
        type = "array",
        items = {
          type = "object",
          properties = {
            severity = { type = "string", enum = { "low", "medium", "high" } },
            category = {
              type = "string",
              enum = {
                "task_asks_new_api",
                "task_contradiction",
                "unquoted_claim",
                "wrong_or_broken_code",
                "bad_tradeoff",
                "weak_contrast",
                "dumped_full_file",
                "bad_patch_size",
                "missing_diff",
                "formatting",
                "artifact_leak",
                "other",
              },
            },
            quote_or_location = { type = "string" },
            issue = { type = "string" },
          },
          required = { "severity", "category", "quote_or_location", "issue" },
        },
      },
      notes = { type = "string", description = "Short plain-English verdict note matching the card's Notes field." },
    },
    required = { "verdict", "one_minute_readable", "code_formatting_ok", "defects", "notes" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  a.role = args.role
  a.trial = args.trial
  var.review = a
  return "ok"
end)

tools.offer(submit)
local first_max = (args.role == "default") and 16384 or 8192
local retry_max = (args.role == "default") and 20480 or 12288
local retries_used = 0
for attempt = 0, 2 do
  local cap = (attempt == 0) and first_max or retry_max
  local ok, res = pcall(models.loop, models.get(args.role, { max_tokens = cap }))
  if ok then
    break
  end
  local code = (type(res) == "table" and res.code) or ""
  local reason = (type(res) == "table" and res.finish_reason) or ""
  if not (code == "empty_reply" or code == "malformed_response") or attempt >= 2 then
    error(res)
  end
  retries_used = retries_used + 1
  if code == "empty_reply" and reason == "length" then
    messages:user("Your previous response spent the entire token budget inside internal reasoning without emitting a tool call. Stop thinking after 3 short bullets and call submit_review immediately.")
  elseif code == "malformed_response" then
    messages:user("Your previous tool call was truncated before the JSON closed. Shorten every field and call submit_review once.")
  else
    messages:user("Your previous response returned no tool call. Call submit_review immediately.")
  end
end

if not var.review then error("submit_review produced no result") end
var.review.retries_used = retries_used
return json.encode(var.review)
```

### System

You review API design training cards blindly as a senior engineer. Two conventions are intentional and must NOT be flagged as defects: (1) the trailing `Audit log (...): ../raw/<seed>.json` footer is reviewer provenance metadata, and (2) `Hypothetical next change (for callers)` is the evolution prompt given to blind callers, not a requirement that Winner implement that change. Never invent hidden repo facts; quote the exact line or section for every defect you flag. Think briefly (at most 3 short bullets) and call `submit_review` immediately.
"""


def resolve_runvil() -> str:
    env_bin = os.environ.get("RUNVIL_BIN", "").strip()
    if env_bin:
        return env_bin
    on_path = shutil.which("runvil")
    if on_path:
        return on_path
    repo_root = Path(__file__).resolve().parent.parent
    for rel in (
        "../runvil-agent/target/release/runvil.exe",
        "../runvil-agent/target/release/runvil",
    ):
        cand = (repo_root / rel).resolve()
        if cand.is_file():
            return str(cand)
    raise SystemExit("Could not locate runvil binary.")


def prepare_ws(prompts_dir: Path, panel_dir: Path) -> Path:
    ws = panel_dir / "_ws"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "panel-trial.md").write_text(PANEL_PROMPT, encoding="utf-8")
    toml_text = (prompts_dir / "runvil.toml").read_text(encoding="utf-8")
    kept, in_models = [], False
    for line in toml_text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            in_models = (s == "[models]")
            if in_models:
                kept.append(line)
            continue
        if in_models:
            kept.append(line)
    (ws / "runvil.toml").write_text("\n".join(kept).strip() + "\n", encoding="utf-8")
    return ws


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pilot", required=True, help="Pilot output directory containing raw/ and reviews/.")
    parser.add_argument("--out", required=True, help="Panel output directory.")
    parser.add_argument("--prompts", default="prompts")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--jobs", type=int, default=20)
    parser.add_argument("--include-dropped", action="store_true")
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()

    pilot_dir = Path(args.pilot).resolve()
    panel_dir = Path(args.out).resolve()
    raw_out = panel_dir / "raw"
    journals_dir = panel_dir / "journals"
    raw_out.mkdir(parents=True, exist_ok=True)
    journals_dir.mkdir(parents=True, exist_ok=True)

    ws = prepare_ws(Path(args.prompts).resolve(), panel_dir)
    runvil_bin = resolve_runvil()

    cards: list[tuple[str, str, str]] = []
    for raw_file in sorted((pilot_dir / "raw").glob("*.json")):
        ep = json.loads(raw_file.read_text(encoding="utf-8"))
        decision = str((ep.get("verdict") or {}).get("decision", "drop"))
        if decision == "drop" and not args.include_dropped:
            continue
        sid = str(ep.get("seed_id", raw_file.stem))
        card_file = pilot_dir / "reviews" / f"{sid}.md"
        if not card_file.is_file():
            continue
        cards.append((sid, decision, card_file.read_text(encoding="utf-8")))

    roles = ("default", "fast", "creative", "strong")
    jobs = [(sid, dec, md, role, t) for sid, dec, md in cards for role in roles for t in range(1, args.repeats + 1)]
    print(f"Scoring {len(cards)} cards x {len(roles)} models x {args.repeats} repeats = {len(jobs)} trials (jobs={args.jobs})", flush=True)

    lock = threading.Lock()
    done = 0

    def run_one(item: tuple[str, str, str, str, int]) -> dict[str, object]:
        nonlocal done
        sid, dec, md, role, trial = item
        tag = f"{sid}__{role}-t{trial}"
        out_json = raw_out / f"{tag}.json"
        if out_json.is_file():
            data = json.loads(out_json.read_text(encoding="utf-8"))
            if data.get("ok"):
                with lock:
                    done += 1
                return data
        journal = journals_dir / f"{tag}.sqlite"
        t0 = time.monotonic()
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            json.dump({"role": role, "trial": trial, "card_markdown": md}, tmp)
            tmp_path = Path(tmp.name)
        try:
            proc = subprocess.run(
                [runvil_bin, "run", "--workspace", str(ws), "panel-trial.md", "--input-file", str(tmp_path), "--output", str(out_json), "--journal", str(journal), "--timeout", str(args.timeout)],
                capture_output=True, text=True, errors="replace",
            )
        finally:
            tmp_path.unlink(missing_ok=True)
        dt = time.monotonic() - t0
        if proc.returncode != 0:
            err_file = panel_dir / f"{tag}.error.log"
            err_file.write_text(proc.stdout + "\n" + proc.stderr, encoding="utf-8")
            res = {"tag": tag, "seed_id": sid, "decision": dec, "role": role, "trial": trial, "ok": False, "elapsed_s": round(dt, 1), "err": (proc.stderr or proc.stdout).strip()[:180]}
        else:
            data = json.loads(out_json.read_text(encoding="utf-8"))
            comp = reas = 0
            model = "?"
            try:
                con = sqlite3.connect(str(journal))
                for (ans,) in con.execute("SELECT answer FROM records WHERE kind='answer' AND answer LIKE '%completion_tokens%'"):
                    ao = json.loads(ans)
                    model = (ao.get("attribution") or {}).get("requested_model", model)
                    u = ((ao.get("Ok") or {}).get("metrics") or {}).get("usage") or {}
                    comp += int(u.get("completion_tokens", 0))
                    reas += int(u.get("reasoning_tokens", 0))
                con.close()
            except Exception:
                pass
            data.update({"tag": tag, "seed_id": sid, "decision": dec, "ok": True, "elapsed_s": round(dt, 1), "model": model, "completion_tokens": comp, "reasoning_tokens": reas})
            out_json.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            res = data
        with lock:
            done += 1
            if done % 12 == 0 or done == len(jobs) or not res["ok"]:
                st = res["verdict"] if res["ok"] else "ERR"
                print(f"[{done}/{len(jobs)}] {tag} -> {st} ({res['elapsed_s']}s)", flush=True)
        return res

    t_all = time.monotonic()
    results: list[dict[str, object]] = []
    with ThreadPoolExecutor(max_workers=max(1, min(args.jobs, len(jobs) or 1))) as pool:
        futs = [pool.submit(run_one, j) for j in jobs]
        for fut in as_completed(futs):
            results.append(fut.result())

    ok_rows = [r for r in results if r.get("ok")]
    total_trials = len(jobs)
    ok_n = len(ok_rows)
    verdicts = Counter(str(r["verdict"]) for r in ok_rows)
    read_1m = sum(1 for r in ok_rows if r.get("one_minute_readable"))
    fmt_ok = sum(1 for r in ok_rows if r.get("code_formatting_ok"))
    retries = sum(int(r.get("retries_used", 0)) for r in ok_rows)
    cats = Counter()
    cats_high = Counter()
    by_card: dict[str, list[dict[str, object]]] = defaultdict(list)
    by_role: dict[str, Counter[str]] = defaultdict(Counter)
    for r in ok_rows:
        by_card[str(r["seed_id"])].append(r)
        by_role[str(r["role"])][str(r["verdict"])] += 1
        for d in r.get("defects") or []:
            c = str(d.get("category", "other"))
            cats[c] += 1
            if d.get("severity") == "high":
                cats_high[c] += 1

    card_scores = {}
    maj_yes = 0
    for sid, rows in sorted(by_card.items()):
        yk = sum(1 for r in rows if r["verdict"] == "yes_keep")
        if yk * 2 > len(rows):
            maj_yes += 1
        card_scores[sid] = {
            "decision": rows[0]["decision"],
            "yes_keep": yk,
            "total": len(rows),
            "verdicts": dict(Counter(str(r["verdict"]) for r in rows)),
            "top_cats": dict(Counter(str(d.get("category", "other")) for r in rows for d in (r.get("defects") or [])).most_common(4)),
            "sample_notes": [str(r.get("notes", ""))[:220] for r in rows if r["verdict"] != "yes_keep"][:3],
        }

    summary = {
        "cards": len(cards),
        "trials_planned": total_trials,
        "trials_ok": ok_n,
        "trials_err": total_trials - ok_n,
        "elapsed_s": round(time.monotonic() - t_all, 1),
        "retries": retries,
        "verdicts": dict(verdicts),
        "yes_keep_rate": round(verdicts["yes_keep"] / ok_n, 4) if ok_n else 0.0,
        "cards_majority_yes": maj_yes,
        "one_minute_readable": read_1m,
        "code_formatting_ok": fmt_ok,
        "by_role": {k: dict(v) for k, v in sorted(by_role.items())},
        "defect_categories": dict(cats.most_common()),
        "defect_categories_high": dict(cats_high.most_common()),
        "cards_detail": card_scores,
    }
    (panel_dir / "panel_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# 12-Trial Blind Panel Report",
        "",
        f"- Cards scored: **{len(cards)}** | Trials: **{ok_n}/{total_trials}** (`err={total_trials-ok_n}`, `retries={retries}`, `{summary['elapsed_s']}s`)",
        f"- `yes_keep`: **{verdicts['yes_keep']}/{ok_n}** (**{summary['yes_keep_rate']*100:.1f}%**) | Majority `yes_keep` cards: **{maj_yes}/{len(cards)}**",
        f"- 1-minute readable: **{read_1m}/{ok_n}** | Code formatting OK: **{fmt_ok}/{ok_n}**",
        f"- Verdicts: `{dict(verdicts)}`",
        "",
        "## Per model",
        "",
    ]
    for role, cnts in sorted(by_role.items()):
        lines.append(f"- `{role}`: `{dict(cnts)}`")
    lines += ["", "## Defect categories (all / high)", ""]
    for c, n in cats.most_common():
        lines.append(f"- `{c}`: {n} (high={cats_high[c]})")
    lines += ["", "## Per card", ""]
    for sid, info in sorted(card_scores.items(), key=lambda kv: kv[1]["yes_keep"]):
        lines.append(f"- `{sid}` ({info['decision']}): **{info['yes_keep']}/{info['total']}** `yes_keep` | {info['verdicts']} | top={info['top_cats']}")
        for note in info["sample_notes"]:
            lines.append(f"  - note: {note}")
    report = panel_dir / "PANEL_REPORT.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nSUMMARY: yes_keep={verdicts['yes_keep']}/{ok_n} ({summary['yes_keep_rate']*100:.1f}%) | maj_yes={maj_yes}/{len(cards)} | 1m={read_1m}/{ok_n} | fmt={fmt_ok}/{ok_n} | err={total_trials-ok_n} | retries={retries}")
    print(f"Report: {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
