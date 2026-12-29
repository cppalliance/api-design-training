#!/usr/bin/env python3
"""Resumable batch runner for the api-design-training pilot."""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path


def _repo_commit(repo_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        return proc.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"


def _read_models_config(prompts_dir: Path) -> dict[str, str]:
    toml_path = prompts_dir / "runvil.toml"
    if not toml_path.is_file():
        return {}
    try:
        data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        models = data.get("models")
        return {str(k): str(v) for k, v in models.items()} if isinstance(models, dict) else {}
    except (tomllib.TOMLDecodeError, OSError):
        return {}


def _rel_label(path: Path, repo_root: Path) -> str:
    try:
        return path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return path.name


def write_run_meta(
    out_dir: Path,
    repo_root: Path,
    prompts_dir: Path,
    seeds_dir: Path,
    manifest: dict[str, object],
    prompt_name: str,
    jobs: int,
    limit: int,
    timeout: int,
    docker_image: str,
    stats: Counter[str],
    errors: int,
) -> Path:
    sft_path = out_dir / "sft.jsonl"
    dpo_path = out_dir / "dpo.jsonl"
    sft_rows = len(sft_path.read_text(encoding="utf-8").splitlines()) if sft_path.is_file() else 0
    dpo_rows = len(dpo_path.read_text(encoding="utf-8").splitlines()) if dpo_path.is_file() else 0
    meta = {
        "completed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repo_commit": _repo_commit(repo_root),
        "prompt_name": prompt_name,
        "seeds_dir": _rel_label(seeds_dir, repo_root),
        "manifest_name": manifest.get("name", ""),
        "language": manifest.get("language", ""),
        "seed_count": manifest.get("count", len(manifest.get("seeds") or [])),
        "models": _read_models_config(prompts_dir),
        "jobs": jobs,
        "limit": limit,
        "timeout_seconds": timeout,
        "docker_images": {
            "rust": docker_image,
            "python": "adt-python-sandbox:latest",
            "javascript": "adt-js-sandbox:latest",
            "cpp": "adt-cpp-sandbox:latest",
            "c": "adt-cpp-sandbox:latest",
            "go": "adt-go-sandbox:latest",
        },
        "yield": {
            "decisions": dict(stats),
            "sft_rows": sft_rows,
            "dpo_rows": dpo_rows,
            "errors": errors,
        },
    }
    meta_path = out_dir / "run_meta.json"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta_path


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
    cache_repos_dir: Path | None = None,
    python_docker_image: str = "adt-python-sandbox:latest",
    js_docker_image: str = "adt-js-sandbox:latest",
    cpp_docker_image: str = "adt-cpp-sandbox:latest",
) -> dict[str, object]:
    child_env: dict[str, str] = {
        "ADT_SEEDS_DIR": str(seeds_dir.resolve()),
        "ADT_REPO_ROOT": str(repo_root.resolve()),
        "ADT_DOCKER_IMAGE": docker_image,
        "ADT_CARGO_CACHE_VOLUME": cache_volume,
        "ADT_PYTHON_DOCKER_IMAGE": python_docker_image,
        "ADT_JS_DOCKER_IMAGE": js_docker_image,
        "ADT_CPP_DOCKER_IMAGE": cpp_docker_image,
        "ADT_GO_DOCKER_IMAGE": "adt-go-sandbox:latest",
    }
    if cache_repos_dir is not None:
        child_env["ADT_CACHE_REPOS_DIR"] = str(cache_repos_dir.resolve())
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


def _format_task_item(label: str, text: object) -> list[str]:
    """Render a Task bullet while preserving fenced code blocks and clean grammar."""
    s = _clean_text(text, 0)
    if "```" not in s:
        return [f"- **{label}:** {' '.join(s.split())}"]
    first, rest = s.split("\n", 1) if "\n" in s else (s, "")
    lines = [f"- **{label}:** {first.strip()}"]
    if rest.strip():
        lines.append("")
        for line in rest.lstrip("\r\n").splitlines():
            lines.append(("  " + line) if line.strip() else "")
    return lines


def _source_link(episode: dict[str, object]) -> str:
    repo_url = str(episode.get("repo_url", "")).rstrip("/")
    commit = str(episode.get("commit", ""))
    file_path = str(episode.get("file_path", "")).lstrip("/")
    if repo_url.startswith("https://github.com/") and commit and file_path:
        return f"[{file_path}]({repo_url}/blob/{commit}/{file_path})"
    return f"`{file_path}`"


def _format_quality(verdict: dict[str, object]) -> str:
    score = verdict.get("quality_score", "?")
    bd = verdict.get("quality_breakdown")
    if isinstance(bd, dict):
        axes = [
            ("evidence", bd.get("evidence_grounded")),
            ("caller-first", bd.get("caller_first")),
            ("minimal", bd.get("no_over_engineering")),
            ("verified", bd.get("verified_check")),
            ("contrast", bd.get("strong_contrast")),
        ]
        marks = " | ".join(f"{name} {'yes' if val else 'no'}" for name, val in axes)
        return f"**{score}/5** ({marks})"
    return f"**{score}/5** (legacy score, no breakdown)"


ARTIFACT_RE = re.compile(r"</?parameter\b|```,thinking:|<function_calls>|<invoke\b", re.IGNORECASE)


def has_prose_artifact(text: str) -> bool:
    return bool(ARTIFACT_RE.search(text or ""))


def _demote_h2(text: str) -> str:
    lines = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            lines.append(line)
            continue
        if not in_fence and line.startswith("## "):
            lines.append("### " + line[3:])
        else:
            lines.append(line)
    return "\n".join(lines)


def _trim_oversized_rejected(text: str, max_code_lines: int = 45) -> str:
    """Collapse giant pasted source blocks in Rejected so cards stay 1-minute readable."""
    out: list[str] = []
    buf: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            if not in_fence:
                in_fence = True
                buf = [line]
            else:
                in_fence = False
                buf.append(line)
                body_lines = buf[1:-1]
                if len(body_lines) > max_code_lines:
                    keep = max_code_lines // 2
                    omitted = len(body_lines) - keep - 10
                    out.append(buf[0])
                    out.extend(body_lines[:keep])
                    out.append(f"// ... ({omitted} lines omitted for 1-minute review card; see raw log) ...")
                    out.extend(body_lines[-10:])
                    out.append(buf[-1])
                else:
                    out.extend(buf)
                buf = []
            continue
        if in_fence:
            buf.append(line)
        else:
            out.append(line)
    if buf:
        out.extend(buf)
    return "\n".join(out)


def _clean_card_prose(text: object, *, is_rejected: bool = False) -> str:
    s = _clean_text(text, 0)
    # Strip trailing leaked tool-call XML or thinking markers for readability.
    for marker in ("</parameter>", "<parameter=", "```,thinking:"):
        idx = s.find(marker)
        if idx >= 0:
            s = s[:idx].rstrip() + "\n\n*(truncated leaked model artifact; see raw log)*"
            break
    if is_rejected:
        s = _trim_oversized_rejected(s)
    return _demote_h2(s)


def _unified_diff_block(old: str, new: str, file_path: str, max_lines: int = 140) -> str:
    diff = list(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile=f"a/{file_path}",
            tofile=f"b/{file_path}",
            lineterm="",
            n=2,
        )
    )
    if not diff:
        return ""
    truncated = len(diff) > max_lines
    shown = diff[:max_lines]
    block = "```diff\n" + "\n".join(shown) + ("\n... (diff truncated; see raw log)" if truncated else "") + "\n```"
    return block


def _build_training_prompt(episode: dict[str, object], seed: dict[str, object]) -> str:
    """Build a leak-free, self-contained SFT/DPO prompt containing the task and code."""
    task = episode.get("task") or {}
    lang = str(episode.get("language", ""))
    file_path = str(episode.get("file_path", ""))
    code = str(seed.get("focused_code") or seed.get("public_surface") or seed.get("private_impl") or "").strip()
    parts = [
        f"Review `{file_path}` ({lang}) for caller-first API design.",
        "",
        "## Caller task",
        "",
        f"- **Routine:** {' '.join(_clean_text(task.get('routine_task', '')).split())}",
        f"- **Failure:** {' '.join(_clean_text(task.get('failure_scenario', '')).split())}",
        f"- **Next change to plan for:** {' '.join(_clean_text(task.get('policy_change', '')).split())}",
    ]
    if code:
        parts += ["", "## Code", "", f"```{lang}", code, "```"]
    parts += [
        "",
        "Decide whether to keep the existing interface unchanged or propose the smallest caller-first fix. Cite exact lines for every claim.",
    ]
    return "\n".join(parts)


_JARGON_RE = re.compile(
    r"\b(gate_passed|gate_reason|not_a_patch|submit_verdict|record_fact|"
    r"minimal_fix|keep_and_document|over_abstract_contrast|keep_design|"
    r"verifier run|fix candidate|failed its gate|no patch|"
    r"original_compile_error_only|patched_compile_or_test_failed|"
    r"mcp_call_error|accept_fix|accept_keep_design)\b",
    re.I,
)


def _strip_jargon_lines(text: str) -> str:
    return "\n".join(ln for ln in text.splitlines() if not _JARGON_RE.search(ln)).strip()


def _build_thinking_trace(episode: dict[str, object]) -> str:
    """Assemble a clean Steps 1-3 reasoning trace without pipeline or tool-call jargon."""
    lang = str(episode.get("language", ""))
    sections: list[str] = []

    preds = episode.get("predictions") or []
    hes: list[str] = []
    for p in preds:
        for h in (p.get("hesitations") or [])[:2]:
            q = _strip_jargon_lines(str(h.get("question", "")).strip())
            a = _strip_jargon_lines(str(h.get("first_answer", "")).strip())
            if q:
                hes.append(f"- {q}" + (f" (first guess: {a})" if a else ""))
    if hes:
        sections.append("### Step 1: Blind caller hesitations\n\n" + "\n".join(hes[:4]))

    facts = episode.get("facts") or []
    fact_lines: list[str] = []
    for f in facts:
        sent = str(f.get("sentence", "")).strip()
        if not sent or _JARGON_RE.search(sent):
            continue
        quote = str(f.get("quote", "")).strip()
        fact_lines.append(f"- {sent}")
        if quote and not _JARGON_RE.search(quote) and not quote.lstrip().startswith("{"):
            fact_lines.append(f"\n  ```{lang}\n  " + quote.replace("\n", "\n  ") + "\n  ```\n")
    if fact_lines:
        sections.append("### Step 2: Check against the code\n\n" + "\n".join(fact_lines))

    # Fallback to clean verdict summary lines if no facts list exists (legacy episodes).
    if not sections:
        v = episode.get("verdict") or {}
        clean = _strip_jargon_lines(str(v.get("chosen_thinking", "")))
        if clean:
            sections.append(clean)

    return "\n\n".join(sections).strip()


def render_review_card(episode: dict[str, object], seed: dict[str, object]) -> str:
    verdict = episode.get("verdict") or {}
    task = episode.get("task") or {}
    drafts = episode.get("drafts") or []

    seed_id = str(episode.get("seed_id", ""))
    decision = verdict.get("decision", "unknown")
    is_keep = decision == "accept_keep_design"
    outcome = "Keep existing API" if is_keep else ("Recommend change" if decision == "accept_fix" else "Dropped")
    src_link = _source_link(episode)
    quality_line = _format_quality(verdict)

    lines: list[str] = [
        f"# {seed_id}",
        "",
        f"Source: {src_link} (`{episode.get('license')}`) | Outcome: **{outcome}** | Quality: {quality_line}",
        "",
        "> **How to review (about 1 minute):** Read **Task**, then compare **Winner** against **Rejected**. Scroll to **Your verdict** at the bottom, check one box, and leave a short note if you pick **No**.",
        "",
        "## Task",
        "",
        *_format_task_item("Routine", task.get("routine_task", "")),
        *_format_task_item("Failure", task.get("failure_scenario", "")),
        *_format_task_item("Hypothetical next change (for callers)", task.get("policy_change", "")),
        "",
    ]

    # Show compiler gate line only when the sandbox actually ran.
    chosen_id = verdict.get("chosen_strategy_id", "")
    chosen_draft = next((d for d in drafts if d.get("strategy_id") == chosen_id), None)
    receipt = (chosen_draft or {}).get("receipt") or {}
    if receipt.get("ok") is not None and receipt.get("gate_reason") != "not_a_patch":
        extras = []
        if receipt.get("caller_compile_s") is not None:
            extras.append(f"compile={receipt['caller_compile_s']}s")
        if receipt.get("preprocessed_kb") is not None:
            extras.append(f"tu={receipt['preprocessed_kb']}KB")
        if receipt.get("alloc_count") is not None:
            extras.append(f"allocs={receipt['alloc_count']} ({receipt.get('alloc_bytes', '?')}B)")
        extra_str = (", " + ", ".join(extras)) if extras else ""
        reason_map = {
            "fail_before_pass_after_no_regression": "failed before patch, passed after with no regression",
            "original_test_already_passed": "original test already passed",
            "original_compile_error_only": "original failed to compile only",
            "patched_compile_or_test_failed": "patched compile or test failed",
            "existing_tests_failed": "existing tests failed",
            "original_test_did_not_fail": "original test did not fail",
            "patched_did_not_compile": "patched code did not compile",
            "patched_test_failed": "patched test failed",
        }
        raw_reason = str(receipt.get("gate_reason") or "")
        reason_label = reason_map.get(raw_reason, raw_reason.replace("_", " "))
        status_word = "passed" if receipt.get("gate_passed") else "did not pass"
        lines += [
            f"**Automated check on Winner:** {status_word} ({reason_label}; lines changed: {receipt.get('lines_changed', '-')}{extra_str})",
            "",
        ]
    elif episode.get("compiled_verified") is False:
        lines += [
            "**Automated check:** Review-only (not compiled).",
            "",
        ]

    lines += [
        "## Winner (teach this)",
        "",
        _clean_card_prose(verdict.get("chosen_response", "")),
        "",
    ]
    chosen_mod = str(verdict.get("chosen_modified_content") or (chosen_draft or {}).get("modified_content") or "")
    orig_impl = str(seed.get("private_impl") or "")
    if decision == "accept_fix" and chosen_mod and orig_impl and chosen_mod != orig_impl:
        diff_block = _unified_diff_block(orig_impl, chosen_mod, str(episode.get("file_path", "")))
        if diff_block:
            lines += [
                "### Source diff",
                "",
                diff_block,
                "",
            ]

    lines += [
        "## Rejected (do not teach this)",
        "",
        f"**Why rejected:** {_clean_text(verdict.get('rejected_reason', ''))}",
        "",
        _clean_card_prose(verdict.get("dpo_rejected", "(none emitted)"), is_rejected=True),
        "",
    ]
    thinking_trace = _build_thinking_trace(episode)
    if thinking_trace:
        lines += [
            "<details>",
            "<summary>Thinking trace (SFT, optional to inspect)</summary>",
            "",
            thinking_trace,
            "",
            "</details>",
            "",
        ]
    lines += [
        "## Your verdict",
        "",
        "Check **one** box, add a quick note if you pick **No**, and close this issue when done:",
        "",
        "- [ ] **Yes, keep this pair** — Winner is accurate, simpler for callers, and clearly better than Rejected.",
        "- [ ] **No, wrong or broken** — a technical claim, code snippet, or test in Winner is inaccurate.",
        "- [ ] **No, bad tradeoff** — Winner over-engineers, nitpicks style, or makes the wrong call over Rejected.",
        "- [ ] **No, bad task** — the task itself is unfair, ambiguous, or unrelated to how the API is used.",
        "- **Notes:**",
        "",
        "---",
        "",
        f"Audit log (blind readers, source snapshot, working notes): `../raw/{seed_id}.json`",
        "",
    ]
    return "\n".join(lines)


def rebuild_jsonl(
    out_dir: Path,
    seeds_dir: Path,
    min_quality: int = 4,
    gate_summary_path: Path | None = None,
) -> Counter[str]:
    gate_allowed: set[str] | None = None
    if gate_summary_path is not None and gate_summary_path.is_file():
        gs = json.loads(gate_summary_path.read_text(encoding="utf-8"))
        gate_allowed = {
            sid for sid, info in (gs.get("cards") or {}).items()
            if isinstance(info, dict) and info.get("status") == "PASS"
        }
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
        q_raw = verdict.get("quality_score")
        quality = int(q_raw) if isinstance(q_raw, (int, float)) else 0
        stats[decision] += 1

        if decision in ("accept_fix", "accept_keep_design"):
            if gate_allowed is not None and seed_id not in gate_allowed:
                stats["gate_filtered"] += 1
                continue
            if quality < min_quality:
                stats["below_min_quality"] += 1
                continue
            chosen_resp = str(verdict.get("chosen_response", ""))
            rejected_raw = str(verdict.get("dpo_rejected", "")).strip()
            if has_prose_artifact(chosen_resp) or has_prose_artifact(rejected_raw):
                stats["hygiene_filtered"] += 1
                continue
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
                "quality_breakdown": verdict.get("quality_breakdown"),
            }
            clean_prompt = _build_training_prompt(episode, seed)
            clean_thinking = _build_thinking_trace(episode)
            sft_rows.append(
                json.dumps(
                    {
                        "prompt": clean_prompt,
                        "thinking": clean_thinking,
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
                            "prompt": clean_prompt,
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
    parser.add_argument("--jobs", type=int, default=11, help="Number of episodes to run concurrently (default: 11).")
    parser.add_argument("--min-quality", type=int, default=4, help="Minimum quality_score (0..5) required for sft.jsonl/dpo.jsonl export (default: 4).")
    parser.add_argument("--gate-summary", default="", help="Optional gate_summary.json from gate_cards.py; export only PASS cards when provided.")
    parser.add_argument("--retries", type=int, default=1, help="Automatic retries per failed episode (default: 1).")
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

    if args.repo:
        source_repo = Path(args.repo).resolve()
    elif "repo" in manifest:
        source_repo = (repo_root_self.parent / str(manifest["repo"])).resolve()
    else:
        source_repo = repo_root_self
    if args.prompt_name == "episode.md" and manifest.get("language") == "rust" and not source_repo.is_dir():
        raise SystemExit(f"Source repository not found at {source_repo}. Pass --repo explicitly.")

    mcp_config = build_mcp_config(
        sandbox_script=sandbox_script,
        seeds_dir=seeds_dir,
        repo_root=source_repo,
        docker_image=args.docker_image,
        cache_volume=args.cache_volume,
        cache_repos_dir=(repo_root_self / "cache" / "repos"),
    )

    cfg_path = out_dir / "mcp.json"
    cfg_path.write_text(json.dumps(mcp_config, indent=2), encoding="utf-8")
    env = os.environ.copy()
    env["RUNVIL_MCP_CONFIG"] = str(cfg_path)

    # Read declared args from prompt frontmatter so extra seed metadata (fix_commit, fix_diff, etc.)
    # stays preserved on disk without tripping additionalProperties: false.
    allowed_args: set[str] = set()
    prompt_path = prompts_dir / args.prompt_name
    if prompt_path.is_file():
        ptext = prompt_path.read_text(encoding="utf-8")
        if ptext.startswith("---"):
            fm = ptext.split("---", 2)[1]
            in_props = False
            for ln in fm.splitlines():
                if ln.startswith("  properties:"):
                    in_props = True
                    continue
                if in_props:
                    if ln.startswith("  ") and not ln.startswith("    ") and ln.strip():
                        break
                    m = re.match(r"^    ([A-Za-z_][A-Za-z0-9_]*):\s*$", ln)
                    if m:
                        allowed_args.add(m.group(1))
    inputs_dir = out_dir / "_inputs"

    print_lock = threading.Lock()
    errors = 0
    total = len(pending)

    def run_one(idx: int, seed_file: Path) -> bool:
        sid = seed_file.stem
        raw_out = raw_dir / f"{sid}.json"
        journal = journals_dir / f"{sid}.sqlite"
        input_path = seed_file
        if allowed_args:
            data = json.loads(seed_file.read_text(encoding="utf-8"))
            if any(k not in allowed_args for k in data):
                inputs_dir.mkdir(parents=True, exist_ok=True)
                input_path = inputs_dir / seed_file.name
                input_path.write_text(
                    json.dumps({k: v for k, v in data.items() if k in allowed_args}, indent=2) + "\n",
                    encoding="utf-8",
                )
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
            str(input_path),
            "--output",
            str(raw_out),
            "--journal",
            str(journal),
            "--timeout",
            str(args.timeout),
        ]
        proc = None
        elapsed = 0.0
        max_attempts = max(1, args.retries + 1)
        for attempt in range(1, max_attempts + 1):
            proc = subprocess.run(cmd, env=env, capture_output=True, text=True, errors="replace")
            elapsed = time.monotonic() - started
            if proc.returncode == 0:
                break
            if attempt < max_attempts:
                with print_lock:
                    print(f"[{idx}/{total}] RETRY {sid} after exit {proc.returncode} ({elapsed:.1f}s)", flush=True)
        assert proc is not None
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

    gate_path = Path(args.gate_summary).resolve() if args.gate_summary else None
    stats = rebuild_jsonl(out_dir, seeds_dir, min_quality=args.min_quality, gate_summary_path=gate_path)
    meta_path = write_run_meta(
        out_dir=out_dir,
        repo_root=repo_root_self,
        prompts_dir=prompts_dir,
        seeds_dir=seeds_dir,
        manifest=manifest,
        prompt_name=args.prompt_name,
        jobs=args.jobs,
        limit=args.limit,
        timeout=args.timeout,
        docker_image=args.docker_image,
        stats=stats,
        errors=errors,
    )
    print(f"Summary: {dict(stats)} | errors={errors}")
    print(f"Metadata: {meta_path}")
    print(f"Review cards: {out_dir / 'reviews'}")
    print(f"SFT: {out_dir / 'sft.jsonl'} | DPO: {out_dir / 'dpo.jsonl'}")
    return 1 if errors and not stats else 0


if __name__ == "__main__":
    raise SystemExit(main())
