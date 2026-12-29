#!/usr/bin/env python3
"""Gate finished review cards with 3 strict blind card-following trials per card."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

GATE_PROMPT = r"""---
name: follow-card
title: Strict Blind Card-Following Check
description: Reads one rendered review card and follows its exact Your verdict form.
runvil: 0
max_tool_iterations: 4
args:
  type: object
  properties:
    card_markdown:
      type: string
  required: [card_markdown]
  additionalProperties: false
---
# Review Card Check

Follow the directions inside the card below (**How to review** and **Your
verdict**). Choose exactly ONE checkbox and write concise **Notes:** quoting
exact lines for any flaw you spot.

```markdown
{{args.card_markdown}}
```

Call `submit_verdict_form` once.

```lua
messages:system(
  "Act as a strict senior engineer. Follow the card directions literally. "
  .. "Quote exact lines for any factual contradiction, leak, or bad tradeoff."
)
messages:user(prose)
local out = nil
tools.offer(tools.adhoc({
  name = "submit_verdict_form",
  description = "Fill out the card's Your verdict checkboxes and Notes.",
  parameters = {
    type = "object",
    properties = {
      checkbox = {
        type = "string",
        enum = { "yes_keep", "no_wrong_or_broken", "no_bad_tradeoff", "no_bad_task" },
      },
      notes = { type = "string" },
    },
    required = { "checkbox", "notes" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  out = a
  return "ok"
end))
local ok = pcall(models.loop, models.get("creative", { max_tokens = 12288 }))
if not ok or not out then return "" end
return json.encode(out)
```
"""


_INLINE_SIG_RE = re.compile(r"[A-Za-z_][\w.]*\([^)\n]*,[^)\n]*,[^)\n]*\)")
_UNSTYLED_CALL_RE = re.compile(r"(?<![`\w])[A-Za-z_][\w.]*\.[A-Za-z_]\w*\([^)\n]*\)|(?<![`\w])[A-Za-z_]\w+\(\)")
_SLUG_LEAK_RE = re.compile(
    r"\b(minimal_fix|keep_and_document|over_abstract_contrast|"
    r"gate_passed|gate_reason|original_test_already_passed|"
    r"original_compile_error_only|patched_compile_or_test_failed)\b"
)


def lint_card_formatting(md: str) -> list[str]:
    """Check visible card prose (before Your verdict / outside fences) against hard formatting rules."""
    body = md.split("<details>")[0].split("## Your verdict")[0]
    body_no_links = re.sub(r"\[[^\]]*\]\([^)]*\)", "", body)
    body_no_fences = re.sub(r"```.*?```", "", body_no_links, flags=re.S)
    issues: list[str] = []
    # Check multi-arg signatures anywhere outside fenced blocks (even inside inline backticks).
    for m in _INLINE_SIG_RE.finditer(body_no_fences):
        issues.append(f"inline_signature: {m.group(0)[:80]}")
    # Check unstyled calls/methods outside inline backticks too.
    body_no_inline = re.sub(r"`[^`]*`", "", body_no_fences)
    for m in _UNSTYLED_CALL_RE.finditer(body_no_inline):
        issues.append(f"unstyled_code: {m.group(0)[:60]}")
    for m in _SLUG_LEAK_RE.finditer(body_no_fences):
        issues.append(f"slug_leak: {m.group(0)}")
    return issues


def resolve_runvil(explicit: str) -> str:
    if explicit:
        return explicit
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
    raise SystemExit("Could not locate `runvil` binary. Pass --runvil or set RUNVIL_BIN.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Gate rendered review cards with N strict blind card-following trials.")
    parser.add_argument("--cards", nargs="+", required=True, help="Review card .md files or directories.")
    parser.add_argument("--out", required=True, help="Output directory for gate_summary.json and GATE_REPORT.md.")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--runvil", default="")
    args = parser.parse_args()

    card_paths: list[Path] = []
    for raw in args.cards:
        p = Path(raw).resolve()
        if p.is_dir():
            card_paths.extend(sorted(p.glob("*.md")))
        elif p.is_file():
            card_paths.append(p)
        else:
            raise SystemExit(f"Card path not found: {raw}")
    if not card_paths:
        raise SystemExit("No review cards found.")

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ws_dir = out_dir / "_ws"
    ws_dir.mkdir(parents=True, exist_ok=True)
    (ws_dir / "follow-card.md").write_text(GATE_PROMPT, encoding="utf-8")
    (ws_dir / "runvil.toml").write_text("", encoding="utf-8")

    runvil_bin = resolve_runvil(args.runvil)
    jobs = [(p, t) for p in card_paths for t in range(1, args.trials + 1)]
    lock = threading.Lock()
    done = 0

    def run_one(item: tuple[Path, int]) -> dict[str, object]:
        nonlocal done
        card_path, trial = item
        sid = card_path.stem
        md = card_path.read_text(encoding="utf-8")
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            json.dump({"card_markdown": md}, tmp)
            tp = Path(tmp.name)
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                [runvil_bin, "run", "--workspace", str(ws_dir), "follow-card.md", "--input-file", str(tp), "--timeout", str(args.timeout)],
                capture_output=True, text=True, errors="replace",
            )
        finally:
            tp.unlink(missing_ok=True)
        dt = round(time.monotonic() - t0, 1)
        if proc.returncode != 0 or not proc.stdout.strip():
            res = {"seed_id": sid, "trial": trial, "checkbox": "err", "notes": (proc.stderr or proc.stdout).strip()[:200], "elapsed_s": dt}
        else:
            try:
                d = json.loads(proc.stdout.strip())
                res = {"seed_id": sid, "trial": trial, "checkbox": str(d.get("checkbox", "err")), "notes": str(d.get("notes", "")), "elapsed_s": dt}
            except json.JSONDecodeError:
                res = {"seed_id": sid, "trial": trial, "checkbox": "err", "notes": proc.stdout.strip()[:200], "elapsed_s": dt}
        with lock:
            done += 1
            print(f"[{done}/{len(jobs)}] {sid} t{trial} -> {res['checkbox']} ({dt}s)", flush=True)
        return res

    rows: list[dict[str, object]] = []
    with ThreadPoolExecutor(max_workers=max(1, min(args.jobs, len(jobs)))) as pool:
        futs = [pool.submit(run_one, j) for j in jobs]
        for fut in as_completed(futs):
            rows.append(fut.result())

    by_card: dict[str, list[dict[str, object]]] = defaultdict(list)
    for r in rows:
        by_card[str(r["seed_id"])].append(r)

    passed = 0
    flagged = 0
    cards_summary: dict[str, object] = {}
    lines = ["# Blind Card Gate Report", "", f"Trials per card: **{args.trials}** (PASS requires majority = `yes_keep`; dissenting notes stay visible)", ""]
    for sid in sorted(by_card):
        sub = sorted(by_card[sid], key=lambda x: int(x["trial"]))
        cnt = Counter(str(x["checkbox"]) for x in sub)
        card_file = next(p for p in card_paths if p.stem == sid)
        lint_issues = lint_card_formatting(card_file.read_text(encoding="utf-8"))
        ok = (cnt["yes_keep"] * 2 > args.trials) and not lint_issues
        status = "PASS" if ok else "FLAGGED"
        if ok:
            passed += 1
        else:
            flagged += 1
        cards_summary[sid] = {"status": status, "votes": dict(cnt), "lint_issues": lint_issues, "trials": sub}
        lint_tag = f" | lint={len(lint_issues)}" if lint_issues else ""
        lines.append(f"## `{sid}` - **{status}** (`{dict(cnt)}`{lint_tag})")
        lines.append("")
        for li in lint_issues[:6]:
            lines.append(f"- LINT FAIL: `{li}`")
        for t in sub:
            note = " ".join(str(t["notes"]).split())
            lines.append(f"- t{t['trial']}: `{t['checkbox']}` ({t['elapsed_s']}s) - {note}")
        lines.append("")

    summary = {"passed": passed, "flagged": flagged, "total": len(by_card), "trials": args.trials, "cards": cards_summary}
    (out_dir / "gate_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    report = out_dir / "GATE_REPORT.md"
    report.write_text("\n".join(lines), encoding="utf-8")
    print(f"Gate complete: PASS={passed}/{len(by_card)} FLAGGED={flagged} | Report: {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
