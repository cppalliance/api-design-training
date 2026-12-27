#!/usr/bin/env python3
"""Extract C++20 header seeds from pinned git manifests for api-design-training."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

SKIP_DIRS = {".git", "build", "target", "cache", "doc", "meta"}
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


def strip_cpp_public_surface(header: str) -> str:
    """Build a caller-facing surface by stripping private/protected sections,
    detail includes, and inline function bodies while keeping declarations and docs.
    """
    lines = header.splitlines()
    out: list[str] = []
    in_block_comment = False
    in_private = False
    class_depth = 0
    brace_depth = 0
    private_depth = -1
    skip_body_depth = -1

    for line in lines:
        stripped = line.strip()

        # Skip include-guard boilerplate comments only lightly; keep docs
        if not in_block_comment and "detail/" in stripped and stripped.startswith("#include"):
            continue
        if not in_block_comment and "namespace detail" in stripped:
            skip_body_depth = brace_depth
            if "{" in stripped:
                brace_depth += stripped.count("{") - stripped.count("}")
            continue

        # Count braces ignoring line comments and simple string literals
        code = re.sub(r"//.*", "", line)
        code = re.sub(r'"(?:\\.|[^"\\])*"', '""', code)
        if "/*" in code and "*/" not in code:
            in_block_comment = True
        elif in_block_comment:
            if "*/" in code:
                in_block_comment = False
            if not in_private and skip_body_depth < 0:
                out.append(line)
            continue

        if skip_body_depth >= 0:
            brace_depth += code.count("{") - code.count("}")
            if brace_depth <= skip_body_depth:
                skip_body_depth = -1
            continue

        # Track private:/protected:/public: access inside classes/structs
        if re.match(r"^(private|protected)\s*:", stripped):
            in_private = True
            private_depth = brace_depth
            out.append("  // [private implementation omitted]")
            continue
        if re.match(r"^public\s*:", stripped):
            if in_private and brace_depth == private_depth:
                in_private = False
            out.append(line)
            continue

        prev_depth = brace_depth
        opens = code.count("{")
        closes = code.count("}")
        brace_depth += opens - closes

        if in_private:
            if brace_depth < private_depth:
                in_private = False
                out.append(line)
            continue

        # Strip multi-line function bodies while preserving struct/class/namespace/enum openings
        is_container = bool(re.search(r"\b(class|struct|namespace|enum|union)\b", code))
        if opens > 0 and not is_container and "(" in code and ")" in code and not stripped.startswith(("using ", "return ")):
            sig = line[: line.index("{")].rstrip()
            if opens > closes:
                out.append(f"{sig}; // body omitted")
                skip_body_depth = prev_depth
            else:
                out.append(f"{sig}; // inline omitted")
            continue

        out.append(line)
        _ = class_depth

    cleaned = "\n".join(out).strip() + "\n"
    if len(cleaned.encode("utf-8")) > MAX_SURFACE_BYTES:
        cleaned = cleaned[:MAX_SURFACE_BYTES] + "\n// [surface truncated]\n"
    return cleaned


def find_cpp_callers(repo_dir: Path, header_rel: str, max_callers: int = 4) -> str:
    stem = Path(header_rel).stem
    include_pat = re.compile(re.escape(header_rel.replace("include/", "")))
    sym_pat = re.compile(r"\b" + re.escape(stem) + r"\b")
    matches: list[tuple[int, str, int, list[str]]] = []

    for sub in ("example", "examples", "test", "tests"):
        base = repo_dir / sub
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for fn in sorted(filenames):
                if not fn.endswith((".cpp", ".cc", ".cxx", ".hpp")):
                    continue
                p = Path(dirpath) / fn
                text = p.read_text(encoding="utf-8", errors="replace")
                if not include_pat.search(text) and not sym_pat.search(text):
                    continue
                lines = text.splitlines()
                first = -1
                hits = 0
                for idx, ln in enumerate(lines):
                    if sym_pat.search(ln) and not ln.strip().startswith("#include"):
                        if first < 0:
                            first = idx
                        hits += 1
                if first < 0:
                    continue
                start = max(0, first - 2)
                end = min(len(lines), first + 12)
                rel = p.relative_to(repo_dir).as_posix()
                score = hits * (3 if sub.startswith("example") else 1)
                matches.append((score, rel, start + 1, lines[start:end]))

    matches.sort(key=lambda item: (-item[0], item[1]))
    if not matches:
        return "(no example/test call sites found in this repository)"
    chunks = []
    for _, rel, start_ln, snip in matches[:max_callers]:
        chunks.append(f"// {rel}:{start_ln}\n" + "\n".join(snip))
    joined = "\n\n".join(chunks)
    if len(joined.encode("utf-8")) > MAX_CALLERS_BYTES:
        joined = joined[:MAX_CALLERS_BYTES] + "\n// [callers truncated]\n"
    return joined


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract C++20 header seeds from a pinned manifest.")
    parser.add_argument("--manifest", required=True, help="Path to manifests/*.json.")
    parser.add_argument("--cache", default="cache/repos", help="Directory for shallow repo checkouts.")
    parser.add_argument("--out", required=True, help="Output directory for seed JSON files.")
    args = parser.parse_args()

    manifest_path = Path(args.manifest).resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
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
        header_rel = entry["header"]
        header_path = repo_dir / header_rel
        header_text = header_path.read_text(encoding="utf-8", errors="replace")

        public_surface = strip_cpp_public_surface(header_text)
        impl_parts = [f"// === {header_rel} ===\n{header_text}"]
        for comp in entry.get("companions", []):
            cp = repo_dir / comp
            if cp.is_file():
                impl_parts.append(f"// === {comp} ===\n{cp.read_text(encoding='utf-8', errors='replace')}")
        private_impl = "\n\n".join(impl_parts)
        if len(private_impl.encode("utf-8")) > MAX_IMPL_BYTES:
            private_impl = private_impl[:MAX_IMPL_BYTES] + "\n// [implementation truncated]\n"

        callers = find_cpp_callers(repo_dir, header_rel)
        seed = {
            "seed_id": sid,
            "repo": repo_name,
            "repo_url": info["url"],
            "commit": info["commit"],
            "license": info["license"],
            "crate": f"boost::{repo_name}",
            "file_path": header_rel,
            "language": "cpp",
            "public_surface": public_surface,
            "private_impl": private_impl,
            "callers_summary": callers,
        }
        (out_dir / f"{sid}.json").write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")
        counts[repo_name] += 1
        rows.append(
            {
                "seed_id": sid,
                "repo": repo_name,
                "file_path": header_rel,
                "surface_bytes": len(public_surface.encode("utf-8")),
                "impl_bytes": len(private_impl.encode("utf-8")),
                "license": info["license"],
                "commit": info["commit"],
            }
        )

    out_manifest = {
        "name": manifest["name"],
        "language": "cpp",
        "count": len(rows),
        "by_repo": dict(counts),
        "repos": repos_meta,
        "seeds": rows,
    }
    (out_dir / "manifest.json").write_text(json.dumps(out_manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(rows)} C++ seeds to {out_dir} ({dict(counts)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
