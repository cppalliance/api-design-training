#!/usr/bin/env python3
"""Run prompts/audit-card.md blindly over rendered review cards and aggregate prompt fixes."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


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


def infer_language(card_path: Path) -> str:
    parent = card_path.parent.parent.name.lower()
    for prefix, lang in (
        ("python", "python"),
        ("js", "javascript"),
        ("rust", "rust"),
        ("cpp", "cpp"),
        ("c-", "c"),
        ("go", "go"),
    ):
        if parent.startswith(prefix):
            return lang
    return "unknown"


def write_report(out_dir: Path, results: list[dict[str, object]]) -> Path:
    verdicts = Counter()
    categories = Counter()
    targets = Counter()
    prompt_fixes: list[tuple[str, str]] = []
    lines = [
        "# Blind Card Audit Report",
        "",
        f"Cards audited: **{len(results)}**",
        "",
    ]

    for r in sorted(results, key=lambda x: str(x.get("seed_id", ""))):
        summary = r.get("summary") or {}
        v = str(summary.get("final_verdict", "unknown"))
        verdicts[v] += 1
        for d in summary.get("confirmed_defects") or []:
            categories[str(d.get("category", "other"))] += 1
            targets[str(d.get("fix_target", "none"))] += 1
        for fix in summary.get("prompt_fixes") or []:
            prompt_fixes.append((str(r.get("seed_id", "")), str(fix)))

    lines += [
        "## Verdicts",
        "",
    ]
    for k, v in verdicts.most_common():
        lines.append(f"- `{k}`: {v}")

    lines += [
        "",
        "## Defect categories",
        "",
    ]
    for k, v in categories.most_common():
        lines.append(f"- `{k}`: {v}")

    lines += [
        "",
        "## Fix targets",
        "",
    ]
    for k, v in targets.most_common():
        lines.append(f"- `{k}`: {v}")

    lines += [
        "",
        "## Per-card summary",
        "",
    ]
    for r in sorted(results, key=lambda x: str(x.get("seed_id", ""))):
        sid = r.get("seed_id", "")
        lang = r.get("language", "")
        summary = r.get("summary") or {}
        v = summary.get("final_verdict", "unknown")
        agr = summary.get("agreement", "?")
        blurb = " ".join(str(summary.get("filled_verdict_summary", "")).split())
        audits = r.get("audits") or []
        votes = ", ".join(
            f"{a.get('auditor_role', '?')}={a.get('verdict', 'err')}" for a in audits
        )
        lines.append(f"### `{sid}` ({lang}) - `{v}` ({agr})")
        lines.append("")
        lines.append(f"- Votes: {votes}")
        lines.append(f"- Summary: {blurb}")
        for d in summary.get("confirmed_defects") or []:
            lines.append(
                f"- [{d.get('severity', '?')}] `{d.get('category', '?')}` -> `{d.get('fix_target', '?')}`: {d.get('evidence', '')}"
            )
        lines.append("")

    if prompt_fixes:
        lines += [
            "## Proposed reusable prompt/renderer fixes",
            "",
        ]
        for sid, fix in prompt_fixes:
            lines.append(f"- (`{sid}`) {fix}")
        lines.append("")

    report_path = out_dir / "REPORT.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path


def prepare_no_mcp_workspace(prompts_dir: Path, out_dir: Path) -> Path:
    """Copy audit-card.md and [models] from runvil.toml into an isolated workspace without MCP servers."""
    ws = out_dir / "_workspace"
    ws.mkdir(parents=True, exist_ok=True)
    shutil.copy2(prompts_dir / "audit-card.md", ws / "audit-card.md")
    toml_text = (prompts_dir / "runvil.toml").read_text(encoding="utf-8")
    kept: list[str] = []
    in_models = False
    for line in toml_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_models = (stripped == "[models]")
            if in_models:
                kept.append(line)
            continue
        if in_models:
            kept.append(line)
    (ws / "runvil.toml").write_text("\n".join(kept).strip() + "\n", encoding="utf-8")
    return ws


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit rendered review cards blindly with 3 local models + synthesizer.")
    parser.add_argument("--cards", nargs="+", required=True, help="Review card .md files or directories containing them.")
    parser.add_argument("--out", required=True, help="Output directory for audit JSONs, journals, and REPORT.md.")
    parser.add_argument("--prompts", default="prompts", help="Runvil workspace directory.")
    parser.add_argument("--runvil", default="")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--force", action="store_true")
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
    raw_dir = out_dir / "raw"
    journals_dir = out_dir / "journals"
    raw_dir.mkdir(parents=True, exist_ok=True)
    journals_dir.mkdir(parents=True, exist_ok=True)

    runvil_bin = resolve_runvil(args.runvil)
    prompts_dir = prepare_no_mcp_workspace(Path(args.prompts).resolve(), out_dir)
    print_lock = threading.Lock()
    errors = 0

    def run_one(idx: int, card_path: Path) -> bool:
        sid = card_path.stem
        out_json = raw_dir / f"{sid}.json"
        if out_json.is_file() and not args.force:
            return True
        lang = infer_language(card_path)
        payload = {
            "seed_id": sid,
            "language": lang,
            "card_markdown": card_path.read_text(encoding="utf-8"),
        }
        started = time.monotonic()
        with print_lock:
            print(f"[{idx}/{len(card_paths)}] Auditing {sid} ({lang})...", flush=True)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            json.dump(payload, tmp)
            tmp_path = Path(tmp.name)
        try:
            cmd = [
                runvil_bin,
                "run",
                "--workspace",
                str(prompts_dir),
                "audit-card.md",
                "--input-file",
                str(tmp_path),
                "--output",
                str(out_json),
                "--journal",
                str(journals_dir / f"{sid}.sqlite"),
                "--timeout",
                str(args.timeout),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
        finally:
            tmp_path.unlink(missing_ok=True)
        elapsed = time.monotonic() - started
        if proc.returncode != 0:
            err_log = out_dir / f"{sid}.error.log"
            err_log.write_text((proc.stdout + "\n" + proc.stderr).strip() + "\n", encoding="utf-8")
            with print_lock:
                print(f"[{idx}/{len(card_paths)}] ERROR {sid} ({elapsed:.1f}s); see {err_log.name}", flush=True)
            return False
        data = json.loads(out_json.read_text(encoding="utf-8"))
        summary = data.get("summary") or {}
        with print_lock:
            print(
                f"[{idx}/{len(card_paths)}] OK {sid} -> {summary.get('final_verdict')} ({summary.get('agreement')}, {elapsed:.1f}s)",
                flush=True,
            )
        return True

    with ThreadPoolExecutor(max_workers=max(1, min(args.jobs, len(card_paths)))) as pool:
        futs = [pool.submit(run_one, i, p) for i, p in enumerate(card_paths, start=1)]
        for fut in as_completed(futs):
            if not fut.result():
                errors += 1

    results = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(raw_dir.glob("*.json"))]
    report_path = write_report(out_dir, results)
    print(f"Audited={len(results)} errors={errors} | Report: {report_path}")
    return 1 if errors and not results else 0


if __name__ == "__main__":
    raise SystemExit(main())
