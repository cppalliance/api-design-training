#!/usr/bin/env python3
"""Extract Go seeds from pinned git manifests for api-design-training."""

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
    return data[:limit].decode("utf-8", errors="ignore") + "\n// ... truncated for seed budget ...\n"


def extract_go_public_surface(src: str) -> str:
    """Keep package line, exported type/func/const/var declarations, and attached doc comments."""
    lines = src.splitlines()
    out: list[str] = []
    comments: list[str] = []
    in_exported_type = False
    depth = 0
    for line in lines:
        s = line.strip()
        if s.startswith("package "):
            out.append(line)
            out.append("")
            continue
        if in_exported_type:
            out.append(line)
            depth += line.count("{") - line.count("}")
            if depth <= 0:
                in_exported_type = False
                out.append("")
            continue
        if s.startswith("//"):
            comments.append(line)
            continue
        if re.match(r"^func\s+(\([^)]+\)\s+)?[A-Z]", s):
            out.extend(comments)
            sig = re.sub(r"\s*\{\s*$", "", line)
            out.append(sig)
            out.append("")
            comments = []
            continue
        if re.match(r"^type\s+[A-Z]", s):
            out.extend(comments)
            out.append(line)
            comments = []
            if "{" in line and "}" not in line:
                in_exported_type = True
                depth = line.count("{") - line.count("}")
            else:
                out.append("")
            continue
        if re.match(r"^(var|const)\s+[A-Z]", s):
            out.extend(comments)
            out.append(line)
            out.append("")
            comments = []
            continue
        comments = []
    return clip_bytes("\n".join(out).strip() + "\n", MAX_SURFACE_BYTES)


def gather_callers(repo_dir: Path, src: str, file_path: str) -> str:
    syms = sorted(set(re.findall(r"^func\s+(?:\([^)]+\)\s+)?([A-Z][A-Za-z0-9_]*)", src, re.M)))[:6]
    hits: list[str] = []
    for p in sorted(repo_dir.glob("*_test.go")):
        txt = p.read_text(encoding="utf-8", errors="replace")
        for sym in syms:
            if f"{sym}(" in txt:
                lines = txt.splitlines()
                for i, line in enumerate(lines):
                    if f"{sym}(" in line:
                        snippet = "\n".join(lines[max(0, i - 2) : min(len(lines), i + 10)])
                        hits.append(f"// {p.name}:{i + 1}\n{snippet}")
                        break
                break
        if len("\n\n".join(hits).encode("utf-8")) > MAX_CALLERS_BYTES:
            break
    return clip_bytes("\n\n".join(hits) or "// (no matching *_test.go caller found)", MAX_CALLERS_BYTES)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", default="manifests/go-pilot-01.json")
    parser.add_argument("--cache", default="cache/repos")
    parser.add_argument("--out", default="seeds/pilot-go")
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
        src = (repo_dir / file_path).read_text(encoding="utf-8", errors="replace")
        seed = {
            "seed_id": row["seed_id"],
            "repo": repo_name,
            "repo_url": info["url"],
            "commit": info["commit"],
            "license": info["license"],
            "crate": repo_name,
            "file_path": file_path,
            "language": "go",
            "public_surface": extract_go_public_surface(src),
            "private_impl": clip_bytes(src, MAX_IMPL_BYTES),
            "callers_summary": gather_callers(repo_dir, src, file_path),
        }
        (out_dir / f"{row['seed_id']}.json").write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")
        out_seeds.append({"seed_id": row["seed_id"], "repo": repo_name, "file_path": file_path})
        print(f"wrote {row['seed_id']} (surface={len(seed['public_surface'])}B impl={len(seed['private_impl'])}B)")

    (out_dir / "manifest.json").write_text(
        json.dumps({"name": manifest["name"], "language": "go", "count": len(out_seeds), "seeds": out_seeds}, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
