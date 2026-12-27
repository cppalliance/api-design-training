#!/usr/bin/env python3
"""Resumable batch runner for the api-design-training pilot."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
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
    # Sibling checkout fallback (relative to this repository root)
    repo_root = Path(__file__).resolve().parent.parent
    for rel in (
        "../runvil-agent/target/release/runvil.exe",
        "../runvil-agent/target/release/runvil",
    ):
        cand = (repo_root / rel).resolve()
        if cand.is_file():
            return str(cand)
    raise SystemExit("Could not locate `runvil` binary. Pass --runvil /path/to/runvil or set RUNVIL_BIN.")


def build_mcp_config(
    sandbox_script: Path,
    seeds_dir: Path,
    repo_root: Path,
    docker_image: str,
    cache_volume: str,
) -> dict[str, object]:
    child_env: dict[str, str] = {
        "ADT_SEEDS_DIR": str(seeds_dir.resolve()),
        "ADT_REPO_ROOT": str(repo_root.resolve()),
        "ADT_DOCKER_IMAGE": docker_image,
        "ADT_CARGO_CACHE_VOLUME": cache_volume,
    }
    for key in ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "DOCKER_HOST", "DOCKER_CONFIG"):
        val = os.environ.get(key)
        if val:
            child_env[key] = val

    return {
        "mcpServers": {
            "adt-sandbox": {
                "command": sys.executable,
                "args": ["-u", str(sandbox_script.resolve())],
                "env": child_env,
                "startupTimeout": 60,
                "callTimeout": 600,
                "maxConcurrentCalls": 1,
                "queueCapacity": 8,
            }
        }
    }


def _clean_text(text: object, max_chars: int = 0) -> str:
    s = str(text or "").strip()
    if max_chars > 0 and len(s) > max_chars:
        return s[:max_chars].rstrip() + "..."
    return s


def _table_cell(text: object, max_chars: int = 180) -> str:
    s = " ".join(_clean_text(text, max_chars).split())
    return s.replace("|", "\\|")


def render_review_card(episode: dict[str, object], seed: dict[str, object]) -> str:
    verdict = episode.get("verdict") or {}
    comparison = episode.get("comparison") or {}
    task = episode.get("task") or {}
    drafts = episode.get("drafts") or []
    predictions = episode.get("predictions") or []

    decision = verdict.get("decision", "unknown")
    quality = verdict.get("quality_score", "?")
    chosen_id = verdict.get("chosen_strategy_id", "")
    rejected_id = verdict.get("rejected_strategy_id", "")
    lang = str(episode.get("language", "rust"))

    lines: list[str] = [
        f"# `{episode.get('seed_id')}`",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Decision | **{decision}** (quality {quality}) |",
        f"| Winner vs. Rejected | `{chosen_id}` vs. `{rejected_id}` |",
        f"| Source | `{episode.get('crate')}` / `{episode.get('file_path')}` (`{episode.get('license')}`, `{str(episode.get('commit', ''))[:10]}`) |",
        f"| Defect found | `{comparison.get('defect_found')}` (severity: `{comparison.get('severity')}`) |",
        "",
        "## Grade",
        "",
        "- [ ] **Accept** — right call, clean contrast, worth training on",
        "- [ ] **Reject** — style/lint noise or needless abstraction",
        "- [ ] **Reject** — weak, inaccurate, or broken verification",
        "- [ ] **Reject** — wrong tradeoff or silent behavior shift",
        "- **Notes:**",
        "",
        "## Task",
        "",
        "| Part | Description |",
        "|---|---|",
        f"| Routine | {_table_cell(task.get('routine_task', ''), 400)} |",
        f"| Failure | {_table_cell(task.get('failure_scenario', ''), 400)} |",
        f"| Change | {_table_cell(task.get('policy_change', ''), 400)} |",
        "",
        "## Key Findings",
        "",
    ]

    surprises = comparison.get("surprises") or []
    if surprises:
        lines += [
            "| Type | Axis | Location | Caller Impact |",
            "|---|---|---|---|",
        ]
        for s in surprises:
            lines.append(
                f"| `{s.get('kind', '')}` | `{s.get('defect_axis', '')}` "
                f"| `{_table_cell(s.get('source_location', ''), 60)}` "
                f"| {_table_cell(s.get('caller_consequence', ''), 200)} |"
            )
    else:
        lines.append("No consequential surprises recorded.")

    if drafts and any((d.get("receipt") or {}).get("ok") is not None for d in drafts):
        lines += [
            "",
            "## Compiler Checks",
            "",
            "| Strategy | Gate | Reason | Original Fail | Lines Changed |",
            "|---|---|---|---|---|",
        ]
        for d in drafts:
            r = d.get("receipt") or {}
            lines.append(
                f"| `{d.get('strategy_id')}` | `{r.get('gate_passed')}` "
                f"| `{r.get('gate_reason', '-')}` | `{r.get('original_failure_kind', '-')}` "
                f"| {r.get('lines_changed', '-')} |"
            )

    lines += [
        "",
        f"## Winner (`{chosen_id}`)",
        "",
        _clean_text(verdict.get("chosen_response", "")),
        "",
        f"## Rejected (`{rejected_id}`)",
        "",
        f"**Why rejected:** {_clean_text(verdict.get('rejected_reason', ''))}",
        "",
        "<details>",
        "<summary>Full rejected response</summary>",
        "",
        _clean_text(verdict.get("dpo_rejected", "(none emitted)")),
        "",
        "</details>",
        "",
        "<details>",
        "<summary>Judge notes and working analysis (Steps 1-3)</summary>",
        "",
        "### Judge notes",
        "",
        _clean_text(verdict.get("judge_notes", "")),
        "",
        "### Working analysis",
        "",
        _clean_text(verdict.get("chosen_thinking", "")),
        "",
        "</details>",
        "",
        "<details>",
        "<summary>Blind reader predictions</summary>",
        "",
    ]

    for i, pred in enumerate(predictions, start=1):
        lines.append(f"### Reader {i} (friction: {pred.get('friction_score', '?')}/5)")
        lines.append(f"- **Lens:** {_clean_text(pred.get('lens', ''))}")
        lines.append(f"- **Responsibility:** {_clean_text(pred.get('responsibility_one_line', ''))}")
        for h in (pred.get("hesitations") or [])[:4]:
            lines.append(f"- **Hesitation:** {_clean_text(h.get('question', ''))} -> *{_clean_text(h.get('first_answer', ''))}*")
        lines.append("")

    lines += [
        "</details>",
        "",
        "<details>",
        "<summary>Public surface shown to blind readers</summary>",
        "",
        f"```{lang}",
        str(seed.get("public_surface", "")).rstrip(),
        "```",
        "",
        "</details>",
        "",
    ]
    return "\n".join(lines)


def rebuild_jsonl(out_dir: Path, seeds_dir: Path) -> Counter[str]:
    raw_dir = out_dir / "raw"
    reviews_dir = out_dir / "reviews"
    reviews_dir.mkdir(parents=True, exist_ok=True)
    sft_rows: list[str] = []
    dpo_rows: list[str] = []
    stats: Counter[str] = Counter()

    for raw_file in sorted(raw_dir.glob("*.json")):
        episode = json.loads(raw_file.read_text(encoding="utf-8"))
        seed_id = str(episode.get("seed_id", raw_file.stem))
        seed_file = seeds_dir / f"{seed_id}.json"
        seed = json.loads(seed_file.read_text(encoding="utf-8")) if seed_file.is_file() else {}
        (reviews_dir / f"{seed_id}.md").write_text(render_review_card(episode, seed), encoding="utf-8")

        verdict = episode.get("verdict") or {}
        decision = str(verdict.get("decision", "drop"))
        stats[decision] += 1

        if decision in ("accept_fix", "accept_keep_design"):
            meta = {
                "seed_id": seed_id,
                "repo": episode.get("repo"),
                "repo_url": episode.get("repo_url"),
                "commit": episode.get("commit"),
                "license": episode.get("license"),
                "crate": episode.get("crate"),
                "file_path": episode.get("file_path"),
                "language": episode.get("language"),
                "decision": decision,
                "quality_score": verdict.get("quality_score"),
            }
            sft_rows.append(
                json.dumps(
                    {
                        "prompt": verdict.get("training_prompt", ""),
                        "thinking": verdict.get("chosen_thinking", ""),
                        "response": verdict.get("chosen_response", ""),
                        "metadata": meta,
                    }
                )
            )
            rejected = str(verdict.get("dpo_rejected", "")).strip()
            if rejected:
                dpo_rows.append(
                    json.dumps(
                        {
                            "prompt": verdict.get("training_prompt", ""),
                            "chosen": verdict.get("chosen_response", ""),
                            "rejected": rejected,
                            "rejected_reason": verdict.get("rejected_reason", ""),
                            "metadata": meta,
                        }
                    )
                )

    (out_dir / "sft.jsonl").write_text("\n".join(sft_rows) + ("\n" if sft_rows else ""), encoding="utf-8")
    (out_dir / "dpo.jsonl").write_text("\n".join(dpo_rows) + ("\n" if dpo_rows else ""), encoding="utf-8")
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the api-design-training pilot through Runvil.")
    parser.add_argument("--seeds", required=True, help="Directory produced by extract_seeds.py.")
    parser.add_argument("--repo", default="", help="Source repository root (defaults to sibling ../<repo>).")
    parser.add_argument("--out", required=True, help="Output directory for JSONL, raw episodes, journals, and review cards.")
    parser.add_argument("--prompts", default="prompts", help="Runvil workspace directory.")
    parser.add_argument("--prompt-name", default="episode.md", help="Prompt filename inside workspace (e.g. episode.md or cpp-review.md).")
    parser.add_argument("--runvil", default="", help="Explicit path to runvil executable.")
    parser.add_argument("--docker-image", default="adt-rust-sandbox:latest")
    parser.add_argument("--cache-volume", default="adt-cargo-cache")
    parser.add_argument("--limit", type=int, default=0, help="Process at most N pending seeds (0 = all).")
    parser.add_argument("--jobs", type=int, default=2, help="Number of episodes to run concurrently (default: 2).")
    parser.add_argument("--timeout", type=int, default=1200, help="Per-episode wall-clock timeout in seconds.")
    parser.add_argument("--force", action="store_true", help="Re-run seeds that already have raw output.")
    args = parser.parse_args()

    repo_root_self = Path(__file__).resolve().parent.parent
    seeds_dir = Path(args.seeds).resolve()
    manifest_file = seeds_dir / "manifest.json"
    if not manifest_file.is_file():
        raise SystemExit(f"Missing manifest.json in {seeds_dir}")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))

    prompts_dir = Path(args.prompts).resolve()
    sandbox_script = (repo_root_self / "scripts" / "sandbox_mcp.py").resolve()
    runvil_bin = resolve_runvil(args.runvil)

    out_dir = Path(args.out).resolve()
    raw_dir = out_dir / "raw"
    journals_dir = out_dir / "journals"
    raw_dir.mkdir(parents=True, exist_ok=True)
    journals_dir.mkdir(parents=True, exist_ok=True)

    manifest_seeds = manifest.get("seeds")
    if isinstance(manifest_seeds, list) and manifest_seeds:
        seed_files = [seeds_dir / f"{row['seed_id']}.json" for row in manifest_seeds]
        missing = [p for p in seed_files if not p.is_file()]
        if missing:
            raise SystemExit(f"Manifest lists missing seed files: {[p.name for p in missing]}")
    else:
        seed_files = sorted(p for p in seeds_dir.glob("*.json") if p.name != "manifest.json")
    pending = [p for p in seed_files if args.force or not (raw_dir / p.name).is_file()]
    if args.limit > 0:
        pending = pending[: args.limit]

    needs_mcp = args.prompt_name == "episode.md"
    if args.repo:
        source_repo = Path(args.repo).resolve()
    elif "repo" in manifest:
        source_repo = (repo_root_self.parent / str(manifest["repo"])).resolve()
    else:
        source_repo = repo_root_self
    if needs_mcp and not source_repo.is_dir():
        raise SystemExit(f"Source repository not found at {source_repo}. Pass --repo explicitly.")

    mcp_config = build_mcp_config(
        sandbox_script=sandbox_script,
        seeds_dir=seeds_dir,
        repo_root=source_repo,
        docker_image=args.docker_image,
        cache_volume=args.cache_volume,
    )

    with tempfile.TemporaryDirectory(prefix="adt-mcp-cfg-") as tmp:
        env = os.environ.copy()
        cfg_path = Path(tmp) / "mcp.json"
        cfg_path.write_text(json.dumps(mcp_config, indent=2), encoding="utf-8")
        env["RUNVIL_MCP_CONFIG"] = str(cfg_path)

        print_lock = threading.Lock()
        errors = 0
        total = len(pending)

        def run_one(idx: int, seed_file: Path) -> bool:
            sid = seed_file.stem
            raw_out = raw_dir / f"{sid}.json"
            journal = journals_dir / f"{sid}.sqlite"
            started = time.monotonic()
            with print_lock:
                print(f"[{idx}/{total}] Starting {sid}...", flush=True)
            cmd = [
                runvil_bin,
                "run",
                "--workspace",
                str(prompts_dir),
                args.prompt_name,
                "--input-file",
                str(seed_file),
                "--output",
                str(raw_out),
                "--journal",
                str(journal),
                "--timeout",
                str(args.timeout),
            ]
            proc = subprocess.run(cmd, env=env, capture_output=True, text=True, errors="replace")
            elapsed = time.monotonic() - started
            if proc.returncode != 0:
                err_log = out_dir / f"{sid}.error.log"
                err_log.write_text((proc.stdout + "\n" + proc.stderr).strip() + "\n", encoding="utf-8")
                with print_lock:
                    print(f"[{idx}/{total}] ERROR {sid} ({elapsed:.1f}s, exit {proc.returncode}); see {err_log.name}", flush=True)
                return False
            try:
                episode = json.loads(raw_out.read_text(encoding="utf-8"))
                decision = (episode.get("verdict") or {}).get("decision", "unknown")
                with print_lock:
                    print(f"[{idx}/{total}] OK {sid} -> {decision} ({elapsed:.1f}s)", flush=True)
                return True
            except (json.JSONDecodeError, OSError) as exc:
                with print_lock:
                    print(f"[{idx}/{total}] INVALID JSON {sid} ({elapsed:.1f}s): {exc}", flush=True)
                return False

        workers = max(1, min(args.jobs, total or 1))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(run_one, idx, seed_file) for idx, seed_file in enumerate(pending, start=1)]
            for fut in as_completed(futures):
                if not fut.result():
                    errors += 1

    stats = rebuild_jsonl(out_dir, seeds_dir)
    print(f"Summary: {dict(stats)} | errors={errors}")
    print(f"Review cards: {out_dir / 'reviews'}")
    print(f"SFT: {out_dir / 'sft.jsonl'} | DPO: {out_dir / 'dpo.jsonl'}")
    return 1 if errors and not stats else 0


if __name__ == "__main__":
    raise SystemExit(main())
