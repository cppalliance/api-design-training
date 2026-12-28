#!/usr/bin/env python3
"""Extract JavaScript module seeds from a pinned manifest."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", "dist", "coverage", "cache"}
MAX_SURFACE_BYTES = 14000
MAX_IMPL_BYTES = 28000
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


def strip_js_public_surface(source: str) -> str:
    """Preserve JSDoc comments, exports, class headers, and function/method signatures
    while replacing implementation bodies with `{ /* ... */ }`.
    """
    lines = source.splitlines()
    out: list[str] = []
    in_block_comment = False
    brace_depth = 0
    skip_depth = -1

    for line in lines:
        stripped = line.strip()

        if in_block_comment:
            if skip_depth < 0:
                out.append(line)
            if "*/" in line:
                in_block_comment = False
            continue

        if stripped.startswith("/*"):
            if skip_depth < 0:
                out.append(line)
            if "*/" not in stripped:
                in_block_comment = True
            continue

        code = re.sub(r"//.*", "", line)
        code = re.sub(r'"(?:\\.|[^"\\])*"', '""', code)
        code = re.sub(r"'(?:\\.|[^'\\])*'", "''", code)
        opens = code.count("{")
        closes = code.count("}")
        prev_depth = brace_depth
        brace_depth += opens - closes

        if skip_depth >= 0:
            if brace_depth <= skip_depth:
                skip_depth = -1
            continue

        # Keep imports, exports, class headers, comments, and simple assignments
        is_class = bool(re.match(r"^(export\s+(default\s+)?)?class\s+", stripped))
        is_func_like = bool(
            re.match(r"^(export\s+(default\s+)?)?(async\s+)?function\b", stripped)
            or re.match(r"^(static\s+|async\s+|get\s+|set\s+)*[A-Za-z_$][A-Za-z0-9_$]*\s*\([^)]*\)\s*\{", stripped)
            or re.match(r"^[A-Za-z_$][A-Za-z0-9_$.]*\s*=\s*(async\s+)?function\b", stripped)
            or re.match(r"^[A-Za-z_$][A-Za-z0-9_$.]*\s*=\s*(async\s+)?\([^)]*\)\s*=>\s*\{", stripped)
        )
        if is_func_like and not is_class and "{" in line:
            sig = line[: line.index("{")].rstrip()
            out.append(f"{sig} {{ /* ... */ }}")
            if opens > closes:
                skip_depth = prev_depth
            continue

        out.append(line)

    cleaned = "\n".join(out).strip() + "\n"
    if len(cleaned.encode("utf-8")) > MAX_SURFACE_BYTES:
        cleaned = cleaned[:MAX_SURFACE_BYTES] + "\n// [surface truncated]\n"
    return cleaned


def find_js_callers(repo_dir: Path, file_rel: str, max_callers: int = 4) -> str:
    stem = Path(file_rel).stem
    pat = re.compile(r"\b" + re.escape(stem) + r"\b")
    matches: list[tuple[int, str, int, list[str]]] = []

    for sub in ("examples", "example", "tests", "test"):
        base = repo_dir / sub
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for fn in sorted(filenames):
                if not fn.endswith((".js", ".mjs", ".cjs")):
                    continue
                p = Path(dirpath) / fn
                text = p.read_text(encoding="utf-8", errors="replace")
                if not pat.search(text):
                    continue
                lines = text.splitlines()
                first = -1
                hits = 0
                for idx, ln in enumerate(lines):
                    s = ln.strip()
                    if s.startswith(("import ", "const ", "//")):
                        continue
                    if pat.search(ln):
                        if first < 0:
                            first = idx
                        hits += 1
                if first < 0:
                    continue
                start = max(0, first - 2)
                end = min(len(lines), first + 10)
                rel = p.relative_to(repo_dir).as_posix()
                score = hits * (3 if sub.startswith("example") else 1)
                matches.append((score, rel, start + 1, lines[start:end]))

    matches.sort(key=lambda item: (-item[0], item[1]))
    if not matches:
        return "(no example/test call sites found in this repository)"
    chunks = [f"// {rel}:{ln}\n" + "\n".join(snip) for _, rel, ln, snip in matches[:max_callers]]
    joined = "\n\n".join(chunks)
    if len(joined.encode("utf-8")) > MAX_CALLERS_BYTES:
        joined = joined[:MAX_CALLERS_BYTES] + "\n// [callers truncated]\n"
    return joined


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract JavaScript module seeds from a pinned manifest.")
    parser.add_argument("--manifest", required=True, help="Path to manifests/*.json.")
    parser.add_argument("--cache", default="cache/repos", help="Directory for shallow repo checkouts.")
    parser.add_argument("--out", required=True, help="Output directory for seed JSON files.")
    args = parser.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    cache_root = Path(args.cache).resolve()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    repos_meta = manifest["repos"]
    for name, info in repos_meta.items():
        ensure_repo(cache_root / name, info["url"], info["commit"])

    rows = []
    counts = Counter()
    for entry in manifest["seeds"]:
        sid = entry["seed_id"]
        repo_name = entry["repo"]
        info = repos_meta[repo_name]
        repo_dir = cache_root / repo_name
        file_path = entry["file_path"]
        source = (repo_dir / file_path).read_text(encoding="utf-8", errors="replace")

        public_surface = strip_js_public_surface(source)
        impl = source
        if len(impl.encode("utf-8")) > MAX_IMPL_BYTES:
            impl = impl[:MAX_IMPL_BYTES] + "\n// [implementation truncated]\n"
        callers = find_js_callers(repo_dir, file_path)

        seed = {
            "seed_id": sid,
            "repo": repo_name,
            "repo_url": info["url"],
            "commit": info["commit"],
            "license": info["license"],
            "crate": repo_name,
            "file_path": file_path,
            "language": "javascript",
            "module_format": info.get("module_format", "cjs"),
            "public_surface": public_surface,
            "private_impl": impl,
            "callers_summary": callers,
        }
        (out_dir / f"{sid}.json").write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")
        counts[repo_name] += 1
        rows.append(
            {
                "seed_id": sid,
                "repo": repo_name,
                "file_path": file_path,
                "module_format": info.get("module_format", "cjs"),
                "surface_bytes": len(public_surface.encode("utf-8")),
                "impl_bytes": len(source.encode("utf-8")),
                "license": info["license"],
                "commit": info["commit"],
            }
        )

    out_manifest = {
        "name": manifest["name"],
        "language": "javascript",
        "count": len(rows),
        "by_repo": dict(counts),
        "repos": repos_meta,
        "seeds": rows,
    }
    (out_dir / "manifest.json").write_text(json.dumps(out_manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(rows)} JS seeds to {out_dir} ({dict(counts)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
