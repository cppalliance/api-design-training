#!/usr/bin/env python3
"""Extract C11 header/source seeds from pinned git manifests for api-design-training."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

MAX_IMPL_BYTES = 30000
MAX_SURFACE_BYTES = 14000
MAX_CALLERS_BYTES = 6000


def ensure_repo(repo_dir: Path, url: str, commit: str) -> None:
    if not (repo_dir / ".git").exists():
        repo_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", str(repo_dir)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo_dir), "remote", "add", "origin", url], check=True, capture_output=True)
    head = subprocess.run(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], capture_output=True, text=True)
    if head.returncode != 0 or head.stdout.strip() != commit:
        subprocess.run(["git", "-C", str(repo_dir), "fetch", "--depth", "1", "origin", commit], check=True)
        subprocess.run(["git", "-C", str(repo_dir), "checkout", "--detach", commit], check=True, capture_output=True)


def clip_bytes(text: str, limit: int) -> str:
    data = text.encode("utf-8", errors="replace")
    if len(data) <= limit:
        return text
    return data[:limit].decode("utf-8", errors="ignore") + "\n/* ... truncated for seed budget ... */\n"


def gather_callers(repo_dir: Path, file_path: str) -> str:
    stem = Path(file_path).name
    hits: list[str] = []
    for p in sorted(repo_dir.rglob("*.c")):
        if ".git" in p.parts or p.name == Path(file_path).with_suffix(".c").name:
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        if stem in txt:
            rel = p.relative_to(repo_dir).as_posix()
            lines = txt.splitlines()
            for i, line in enumerate(lines):
                if stem in line:
                    snippet = "\n".join(lines[max(0, i - 1) : min(len(lines), i + 12)])
                    hits.append(f"// {rel}:{i + 1}\n{snippet}")
                    break
        if len("\n\n".join(hits).encode("utf-8")) > MAX_CALLERS_BYTES:
            break
    return clip_bytes("\n\n".join(hits) or "// (no external .c caller found in snapshot)", MAX_CALLERS_BYTES)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", default="manifests/c-pilot-01.json")
    parser.add_argument("--cache", default="cache/repos")
    parser.add_argument("--out", default="seeds/pilot-c")
    args = parser.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    cache_dir = Path(args.cache)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    for name, info in manifest["repos"].items():
        ensure_repo(cache_dir / name, info["url"], info["commit"])

    out_seeds = []
    for row in manifest["seeds"]:
        repo_name = row["repo"]
        info = manifest["repos"][repo_name]
        repo_dir = cache_dir / repo_name
        file_path = row["file_path"]
        hdr_text = (repo_dir / file_path).read_text(encoding="utf-8", errors="replace")
        src_parts = [hdr_text]
        for s in row.get("sources") or []:
            sp = repo_dir / s
            if sp.is_file():
                src_parts.append(f"\n/* ===== {s} ===== */\n" + sp.read_text(encoding="utf-8", errors="replace"))
        seed = {
            "seed_id": row["seed_id"],
            "repo": repo_name,
            "repo_url": info["url"],
            "commit": info["commit"],
            "license": info["license"],
            "crate": repo_name,
            "file_path": file_path,
            "language": "c",
            "sources": row.get("sources") or [],
            "companions": row.get("companions") or [],
            "public_surface": clip_bytes(hdr_text, MAX_SURFACE_BYTES),
            "private_impl": clip_bytes("\n".join(src_parts), MAX_IMPL_BYTES),
            "callers_summary": gather_callers(repo_dir, file_path),
        }
        (out_dir / f"{row['seed_id']}.json").write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")
        out_seeds.append({"seed_id": row["seed_id"], "repo": repo_name, "file_path": file_path})
        print(f"wrote {row['seed_id']} (surface={len(seed['public_surface'])}B impl={len(seed['private_impl'])}B)")

    (out_dir / "manifest.json").write_text(
        json.dumps({"name": manifest["name"], "language": "c", "count": len(out_seeds), "seeds": out_seeds}, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
