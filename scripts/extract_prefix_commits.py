#!/usr/bin/env python3
"""Mine real pre-fix bug and API-cleanup commits (parent = bad, commit diff = ground-truth fix) from permissive repos."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

MAX_IMPL_BYTES = 28000
MAX_DIFF_LINES = 80
MIN_DIFF_LINES = 2
GOOD_MSG = re.compile(
    r"\b(fix|bug|crash|panic|leak|null|nil|bounds|overflow|underflow|race|deadlock|"
    r"validate|check|error|handle|close|free|cleanup|safety|guard|sanitize|escape|corrupt)\b",
    re.I,
)
BAD_MSG = re.compile(
    r"\b(bump|version|release|readme|docs?|typo|comment|format|lint|ci|workflow|"
    r"dependabot|merge|revert|cherry picked|wip|changelog|license)\b",
    re.I,
)
TEST_PATH = re.compile(
    r"(^|/)(tests?|testing|e2e|examples?|benches|docs?|fuzz|scripts?)(/|$)|"
    r"_test\.go$|\.test\.|\.spec\.|test_.*\.py$|(?:^|/)(setup|conftest|__init__|version)\.py$",
    re.I,
)


def ensure_history(repo_dir: Path, url: str, depth: int = 300) -> str:
    if not (repo_dir / ".git").exists():
        repo_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", "--depth", str(depth), "--no-tags", url, str(repo_dir)],
            check=True,
            capture_output=True,
        )
    head = subprocess.run(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    return head.stdout.strip()


def clip_bytes(text: str, limit: int) -> str:
    data = text.encode("utf-8", errors="replace")
    if len(data) <= limit:
        return text
    return data[:limit].decode("utf-8", errors="ignore") + "\n/* ... truncated for seed budget ... */\n"


def mine_source(src: dict[str, object], cache_dir: Path, out_dir: Path, limit: int, depth: int) -> list[dict[str, object]]:
    sid_prefix = str(src["id"])
    lang = str(src["language"])
    repo_name = str(src["repo"])
    url = str(src["url"])
    lic = str(src["license"])
    exts = tuple(str(e) for e in (src.get("exts") or []))

    repo_dir = cache_dir / repo_name
    print(f"Mining {sid_prefix} ({url}, depth={depth})...", flush=True)
    ensure_history(repo_dir, url, depth=depth)

    log = subprocess.run(
        ["git", "-C", str(repo_dir), "log", "--no-merges", f"-n{depth}", "--format=%H\t%s"],
        check=True,
        capture_output=True,
        text=True,
        errors="replace",
    )

    rows: list[dict[str, object]] = []
    seen_files: set[str] = set()
    for line in log.stdout.splitlines():
        if len(rows) >= limit:
            break
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        sha, subj = parts[0].strip(), parts[1].strip()
        if len(subj.split()) < 3 or not GOOD_MSG.search(subj) or BAD_MSG.search(subj):
            continue

        # Must have a parent commit in our shallow clone
        par_p = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--verify", f"{sha}^"],
            capture_output=True,
            text=True,
        )
        if par_p.returncode != 0:
            continue
        parent = par_p.stdout.strip()

        files_p = subprocess.run(
            ["git", "-C", str(repo_dir), "diff-tree", "--no-commit-id", "--name-only", "-r", sha],
            capture_output=True,
            text=True,
        )
        changed_files = [f.strip() for f in files_p.stdout.splitlines() if f.strip()]
        prod_files = [f for f in changed_files if f.endswith(exts) and not TEST_PATH.search(f)]
        if len(prod_files) != 1:
            continue
        target_file = prod_files[0]
        # Prefer diversity across files when possible
        if target_file in seen_files and len(rows) < limit - 2:
            continue

        diff_p = subprocess.run(
            ["git", "-C", str(repo_dir), "diff", "--unified=3", parent, sha, "--", target_file],
            capture_output=True,
            text=True,
            errors="replace",
        )
        diff_txt = diff_p.stdout
        dlines = sum(1 for ln in diff_txt.splitlines() if ln.startswith(("+", "-")) and not ln.startswith(("+++", "---")))
        if dlines < MIN_DIFF_LINES or dlines > MAX_DIFF_LINES:
            continue

        before_p = subprocess.run(
            ["git", "-C", str(repo_dir), "show", f"{parent}:{target_file}"],
            capture_output=True,
            text=True,
            errors="replace",
        )
        if before_p.returncode != 0 or not before_p.stdout.strip():
            continue
        before = clip_bytes(before_p.stdout, MAX_IMPL_BYTES)
        seed_id = f"{sid_prefix}-{sha[:8]}"
        seed = {
            "seed_id": seed_id,
            "polarity": "bad",
            "source_kind": "prefix_commit",
            "source_id": sid_prefix,
            "repo": repo_name,
            "repo_url": url,
            "commit": parent,
            "fix_commit": sha,
            "fix_subject": subj,
            "diff_lines": dlines,
            "fix_diff": diff_txt,
            "license": lic,
            "crate": repo_name,
            "file_path": target_file,
            "language": lang,
            "public_surface": before,
            "private_impl": before,
            "callers_summary": f"// Pre-fix parent commit {parent[:10]} of fix {sha[:10]} ({subj})",
        }
        (out_dir / f"{seed_id}.json").write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")
        rows.append({
            "seed_id": seed_id,
            "language": lang,
            "polarity": "bad",
            "source_id": sid_prefix,
            "file_path": target_file,
            "commit": parent,
            "fix_commit": sha,
            "diff_lines": dlines,
            "fix_subject": subj,
        })
        seen_files.add(target_file)
    print(f"  mined {len(rows)} pre-fix commits for {sid_prefix}", flush=True)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", default="manifests/corpus-sources.json")
    parser.add_argument("--cache", default="cache/repos")
    parser.add_argument("--out", default="seeds/corpus-bad-prefix")
    parser.add_argument("--per-source", type=int, default=10)
    parser.add_argument("--depth", type=int, default=300)
    args = parser.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    cache_dir = Path(args.cache)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    all_rows: list[dict[str, object]] = []
    for src in manifest["prefix_sources"]:
        all_rows.extend(mine_source(src, cache_dir, out_dir, args.per_source, args.depth))

    (out_dir / "manifest.json").write_text(
        json.dumps({"name": "corpus-bad-prefix", "polarity": "bad", "count": len(all_rows), "seeds": all_rows}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Total pre-fix bad commits mined: {len(all_rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
