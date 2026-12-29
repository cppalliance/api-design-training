#!/usr/bin/env python3
"""Mine thousands of pinned, focused pre-fix bug/API-cleanup seeds from strictly permissive repos.

Zero model calls: each seed stores both the unmodified parent file (`private_impl`)
and the deterministic `git diff -U12` slice (`focused_code`) plus ground-truth
`fix_commit` and `fix_diff`. Outputs live under gitignored `seeds/scale-v1/`.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

MAX_IMPL_BYTES = 64000
MAX_DIFF_LINES = 80
MIN_DIFF_LINES = 2
GOOD_MSG = re.compile(
    r"\b(fix|bug|crash|panic|leak|null|nil|bounds|overflow|underflow|race|deadlock|"
    r"validate|check|error|handle|close|free|cleanup|safety|guard|sanitize|escape|corrupt|"
    r"prevent|avoid|correct|undefined|dangling|stale|hang|timeout)\b",
    re.I,
)
BAD_MSG = re.compile(
    r"\b(bump|version|release|readme|docs?|typo|comment|format|lint|ci|workflow|"
    r"dependabot|merge|revert|cherry picked|wip|changelog|license|style)\b",
    re.I,
)
SKIP_PATH = re.compile(
    r"(^|/)(tests?|testing|e2e|examples?|benches|docs?|fuzz|scripts?|fixtures?|build|single_include|bundled)(/|$)|"
    r"amalgamated|_test\.go$|\.test\.|\.spec\.|test_.*\.py$|(?:^|/)(setup|conftest|__init__|version)\.py$",
    re.I,
)


def ensure_repo(repo_dir: Path, url: str, depth: int) -> None:
    if not (repo_dir / ".git").exists():
        repo_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", "--depth", str(depth), "--no-tags", url, str(repo_dir)],
            check=True,
            capture_output=True,
        )


def focus_from_diff(diff_txt: str) -> str:
    out: list[str] = []
    for ln in diff_txt.splitlines():
        if ln.startswith(("diff ", "index ", "---", "+++")):
            continue
        if ln.startswith("@@"):
            if out:
                out.append("... (omitted lines) ...")
            continue
        if ln.startswith("+"):
            continue
        out.append(ln[1:] if ln.startswith(("-", " ")) else ln)
    return "\n".join(out).strip() + "\n"


def mine_repo(
    info: dict[str, object],
    cache_dir: Path,
    out_dir: Path,
    per_repo: int,
    depth: int,
    max_impl_bytes: int = MAX_IMPL_BYTES,
) -> list[dict[str, object]]:
    rid = str(info["id"])
    lang = str(info["language"])
    url = str(info["url"])
    lic = str(info["license"])
    exts = tuple(str(e) for e in info["exts"])
    repo_dir = cache_dir / f"scale-{rid}"

    print(f"Mining {rid} ({lang}, {url})...", flush=True)
    try:
        ensure_repo(repo_dir, url, depth=depth)
    except subprocess.CalledProcessError as exc:
        print(f"  SKIP {rid}: clone failed: {exc.stderr.decode(errors='replace')[:120]}", flush=True)
        return []

    log = subprocess.run(
        ["git", "-C", str(repo_dir), "log", "--no-merges", f"-n{depth}", "--format=%H\t%s"],
        capture_output=True, text=True, errors="replace",
    )
    if log.returncode != 0:
        return []

    rows: list[dict[str, object]] = []
    for line in log.stdout.splitlines():
        if len(rows) >= per_repo:
            break
        parts = line.split("\t", 1)
        if len(parts) != 2:
            continue
        sha, subj = parts[0].strip(), parts[1].strip()
        if len(subj.split()) < 3 or not GOOD_MSG.search(subj) or BAD_MSG.search(subj):
            continue
        par_p = subprocess.run(["git", "-C", str(repo_dir), "rev-parse", "--verify", f"{sha}^"], capture_output=True, text=True)
        if par_p.returncode != 0:
            continue
        parent = par_p.stdout.strip()
        files_p = subprocess.run(["git", "-C", str(repo_dir), "diff-tree", "--no-commit-id", "--name-only", "-r", sha], capture_output=True, text=True)
        prod = [f.strip() for f in files_p.stdout.splitlines() if f.strip().endswith(exts) and not SKIP_PATH.search(f.strip())]
        if len(prod) != 1:
            continue
        target = prod[0]
        diff_p = subprocess.run(["git", "-C", str(repo_dir), "diff", "-U12", parent, sha, "--", target], capture_output=True, text=True, errors="replace")
        diff_txt = diff_p.stdout
        dlines = sum(1 for ln in diff_txt.splitlines() if ln.startswith(("+", "-")) and not ln.startswith(("+++", "---")))
        if dlines < MIN_DIFF_LINES or dlines > MAX_DIFF_LINES:
            continue
        before_p = subprocess.run(["git", "-C", str(repo_dir), "show", f"{parent}:{target}"], capture_output=True, text=True, errors="replace")
        if before_p.returncode != 0 or not before_p.stdout.strip():
            continue
        # Never truncate private_impl: sandbox verifiers overwrite file_path with the drafted file.
        if len(before_p.stdout.encode("utf-8", errors="replace")) > max_impl_bytes:
            continue
        focused = focus_from_diff(diff_txt)
        if len(focused.splitlines()) < 6:
            continue
        sid = f"scale-{rid}-{sha[:8]}"
        seed = {
            "seed_id": sid,
            "polarity": "bad",
            "source_kind": "prefix_commit",
            "source_id": rid,
            "repo": f"scale-{rid}",
            "repo_url": url,
            "commit": parent,
            "fix_commit": sha,
            "fix_subject": subj,
            "diff_lines": dlines,
            "fix_diff": diff_txt,
            "license": lic,
            "crate": rid,
            "file_path": target,
            "language": lang,
            "public_surface": focused,
            "private_impl": before_p.stdout,
            "focused_code": focused,
            "callers_summary": f"// Pre-fix parent commit {parent[:10]} in {rid} ({target})",
        }
        (out_dir / f"{sid}.json").write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")
        rows.append({"seed_id": sid, "language": lang, "source_id": rid, "license": lic, "commit": parent, "fix_commit": sha, "diff_lines": dlines})
    print(f"  mined {len(rows)} focused pre-fix seeds from {rid}", flush=True)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", default="manifests/scale-repos.json")
    parser.add_argument("--cache", default="cache/repos")
    parser.add_argument("--out", default="seeds/scale-v1")
    parser.add_argument("--per-repo", type=int, default=200)
    parser.add_argument("--depth", type=int, default=1200)
    parser.add_argument("--max-impl-bytes", type=int, default=MAX_IMPL_BYTES)
    args = parser.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    cache_dir = Path(args.cache)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    all_rows: list[dict[str, object]] = []
    for repo_info in manifest["prefix_repos"]:
        all_rows.extend(mine_repo(repo_info, cache_dir, out_dir, args.per_repo, args.depth, args.max_impl_bytes))

    (out_dir / "manifest.json").write_text(
        json.dumps({"name": "scale-v1", "count": len(all_rows), "seeds": all_rows}, indent=2) + "\n",
        encoding="utf-8",
    )
    by_lang = Counter(str(r["language"]) for r in all_rows)
    print(f"\nTOTAL SCALE SEEDS MINED: {len(all_rows)} | {dict(sorted(by_lang.items()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
