#!/usr/bin/env python3
"""Sparse-clone permissive linter/static-analyzer fixture directories and extract 10 stripped bad-code samples per source."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

MAX_BYTES = 16000
MIN_LINES = 15
MAX_LINES = 260

# Strip test-harness annotations so models cannot cheat off expected-error comments.
STRIP_PATTERNS = [
    re.compile(r"^\s*//~\s*(?:ERROR|HELP|NOTE|SUGGESTION|WARN).*$"),
    re.compile(r"^\s*//@.*$"),
    re.compile(r"^\s*//\s*RUN:.*$"),
    re.compile(r"^\s*//\s*CHECK-[A-Z\-]+:.*$"),
    re.compile(r"^\s*//\s*FIXME.*$"),
    re.compile(r"^\s*#\s*noqa.*$", re.I),
    re.compile(r"^\s*#\s*(?:ERROR|WARN|RUN):.*$"),
    re.compile(r"^\s*//\s*want\s+\".*\".*$"),
    re.compile(r"^\s*//\s*///\s*.*$"),
    re.compile(r"^\s*//\s*should (?:not )?generate.*$", re.I),
    re.compile(r"\s*//~\s*(?:ERROR|HELP|NOTE|SUGGESTION|WARN).*$"),
    re.compile(r"\s*//\s*CHECK-[A-Z\-]+:.*$"),
    re.compile(r"\s*#\s*noqa.*$", re.I),
]


def strip_markers(text: str) -> str:
    out: list[str] = []
    for line in text.splitlines():
        skip = False
        cur = line
        for pat in STRIP_PATTERNS[:10]:
            if pat.match(cur):
                skip = True
                break
        if skip:
            continue
        for pat in STRIP_PATTERNS[10:]:
            cur = pat.sub("", cur)
        out.append(cur.rstrip())
    return "\n".join(out).strip() + "\n"


def sparse_checkout(repo_dir: Path, url: str, commit: str, sparse_path: str) -> None:
    if not (repo_dir / ".git").exists():
        repo_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "clone", "--filter=blob:none", "--no-checkout", "--depth", "1", url, str(repo_dir)],
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "-C", str(repo_dir), "sparse-checkout", "init", "--cone"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_dir), "sparse-checkout", "set", sparse_path], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_dir), "checkout", "--detach", commit], check=True, capture_output=True)
    elif not (repo_dir / sparse_path).exists():
        subprocess.run(["git", "-C", str(repo_dir), "sparse-checkout", "set", sparse_path], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_dir), "checkout", "--detach", commit], check=True, capture_output=True)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48]


def extract_source(src: dict[str, object], cache_dir: Path, out_dir: Path, limit: int) -> list[dict[str, object]]:
    sid_prefix = str(src["id"])
    lang = str(src["language"])
    repo_name = str(src["repo"])
    url = str(src["url"])
    commit = str(src["commit"])
    lic = str(src["license"])
    sparse_path = str(src["sparse_path"])
    ext = str(src["ext"])
    prefer_fixed = bool(src.get("prefer_paired_fixed", False))

    repo_dir = cache_dir / repo_name
    print(f"Syncing {sid_prefix} ({sparse_path})...", flush=True)
    try:
        sparse_checkout(repo_dir, url, commit, sparse_path)
    except subprocess.CalledProcessError as exc:
        print(f"  FAILED sparse checkout {sid_prefix}: {exc.stderr.decode(errors='replace')[:200]}")
        return []

    target = repo_dir / sparse_path
    if not target.is_dir():
        print(f"  MISSING path {target}")
        return []

    candidates: list[Path] = []
    for p in sorted(target.rglob(f"*{ext}")):
        rel_l = p.relative_to(target).as_posix().lower()
        if any(
            tok in rel_l
            for tok in (
                ".fixed", "valid", ".stderr", ".stdout", "test_",
                "negative", "annotreach", "allow_attributes", "good",
                "clean", "unused", "ignore", "suppress",
            )
        ):
            continue
        if prefer_fixed and not p.with_name(p.stem + ".fixed").is_file() and not p.with_suffix(".fixed").is_file():
            continue
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        clean = strip_markers(raw)
        n_lines = len(clean.splitlines())
        if n_lines < MIN_LINES or n_lines > MAX_LINES or len(clean.encode("utf-8")) > MAX_BYTES:
            continue
        candidates.append(p)

    # Spread picks evenly across the sorted list for diversity.
    if len(candidates) > limit:
        step = len(candidates) / limit
        chosen = [candidates[int(i * step)] for i in range(limit)]
    else:
        chosen = candidates[:limit]

    rows: list[dict[str, object]] = []
    for p in chosen:
        rel = p.relative_to(repo_dir).as_posix()
        clean = strip_markers(p.read_text(encoding="utf-8", errors="replace"))
        fixed_path = p.with_name(p.name + ".fixed")
        if not fixed_path.is_file():
            fixed_path = p.with_suffix(".fixed")
        fixed_text = strip_markers(fixed_path.read_text(encoding="utf-8", errors="replace")) if fixed_path.is_file() else ""

        seed_id = f"{sid_prefix}-{slugify(p.relative_to(target).with_suffix('').as_posix())}"
        seed = {
            "seed_id": seed_id,
            "polarity": "bad",
            "source_kind": "linter_fixture",
            "source_id": sid_prefix,
            "repo": repo_name,
            "repo_url": url,
            "commit": commit,
            "license": lic,
            "crate": sid_prefix,
            "file_path": rel,
            "language": lang,
            "public_surface": clean,
            "private_impl": clean,
            "callers_summary": f"// Static-analyzer fixture from {sid_prefix} ({rel}); markers stripped.",
            "ground_truth_fixed": fixed_text,
        }
        (out_dir / f"{seed_id}.json").write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")
        rows.append({"seed_id": seed_id, "language": lang, "polarity": "bad", "source_id": sid_prefix, "file_path": rel, "has_fixed": bool(fixed_text)})
    print(f"  wrote {len(rows)}/{len(candidates)} candidates for {sid_prefix}", flush=True)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", default="manifests/corpus-sources.json")
    parser.add_argument("--cache", default="cache/repos")
    parser.add_argument("--out", default="seeds/corpus-bad-linters")
    parser.add_argument("--per-source", type=int, default=10)
    parser.add_argument("--only", action="append", default=[])
    args = parser.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    cache_dir = Path(args.cache)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    all_rows: list[dict[str, object]] = []
    for src in manifest["linter_sources"]:
        if args.only and src["id"] not in args.only:
            continue
        all_rows.extend(extract_source(src, cache_dir, out_dir, args.per_source))

    (out_dir / "manifest.json").write_text(
        json.dumps({"name": "corpus-bad-linters", "polarity": "bad", "count": len(all_rows), "seeds": all_rows}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Total linter bad fixtures written: {len(all_rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
