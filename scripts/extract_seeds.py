#!/usr/bin/env python3
"""Extract permissive Rust module seeds for api-design-training."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

SKIP_FILE_SUFFIXES = ("-tests.rs", "_tests.rs", "_test.rs")
SKIP_FILENAMES = {"tests.rs", "test.rs", "test_support.rs", "build.rs", "main.rs", "mod.rs"}
SKIP_DIR_PARTS = {"tests", "benches", "examples", "target", ".git", "test_support"}
PERMISSIVE_LICENSES = {
    "MIT",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "BSL-1.0",
    "ISC",
    "Unlicense",
    "CC0-1.0",
    "MPL-2.0",
}

PUB_DECL_RE = re.compile(
    r"^\s*pub(?:\([^)]*\))?\s+(?:async\s+|const\s+|unsafe\s+)*"
    r"(fn|struct|enum|trait|type|const|static|mod|use)\s+([A-Za-z_][A-Za-z0-9_]*)"
)
IMPL_RE = re.compile(r"^\s*impl\b")
TEST_ATTR_RE = re.compile(r"^\s*#\s*\[\s*cfg\s*\(\s*test\s*\)\s*\]")


def run_git(repo: Path, *args: str) -> str:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        return proc.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return ""


def normalize_repo_url(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("git@github.com:"):
        slug = raw[len("git@github.com:") :]
        if slug.endswith(".git"):
            slug = slug[:-4]
        return f"https://github.com/{slug}"
    if raw.endswith(".git"):
        return raw[:-4]
    return raw


def detect_workspace_license(repo: Path) -> str:
    cargo = repo / "Cargo.toml"
    if cargo.is_file():
        text = cargo.read_text(encoding="utf-8", errors="replace")
        m = re.search(r'^\s*license\s*=\s*"([^"]+)"', text, flags=re.MULTILINE)
        if m:
            return m.group(1).strip()
    for name in ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENSE_1_0.txt"):
        p = repo / name
        if p.is_file():
            head = p.read_text(encoding="utf-8", errors="replace")[:400].lower()
            if "boost software license" in head:
                return "BSL-1.0"
            if "apache license" in head:
                return "Apache-2.0"
            if "mit license" in head:
                return "MIT"
    return "unknown"


def walk_rs_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIR_PARTS)
        dp = Path(dirpath)
        for name in sorted(filenames):
            if name.endswith(".rs"):
                files.append(dp / name)
    return files


def walk_cargo_tomls(root: Path) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIR_PARTS)
        if "Cargo.toml" in filenames:
            files.append(Path(dirpath) / "Cargo.toml")
    return files


def find_crates(repo: Path, filter_names: set[str] | None) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    for cargo in walk_cargo_tomls(repo):
        text = cargo.read_text(encoding="utf-8", errors="replace")
        m = re.search(r'^\s*name\s*=\s*"([^"]+)"', text, flags=re.MULTILINE)
        if not m:
            continue
        name = m.group(1)
        if filter_names is not None and name not in filter_names:
            continue
        if (cargo.parent / "src").is_dir():
            found.append((name, cargo.parent))
    return found


def strip_line_braces(line: str, state: dict[str, object]) -> int:
    """Return net brace delta on a Rust source line, skipping comments/strings."""
    in_block = bool(state["in_block"])
    in_str = bool(state["in_str"])
    raw_hashes = int(state["raw_hashes"])
    delta = 0
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        nxt = line[i + 1] if i + 1 < n else ""
        if in_block:
            if ch == "*" and nxt == "/":
                in_block = False
                i += 2
                continue
            i += 1
            continue
        if raw_hashes >= 0:
            if ch == '"' and line[i + 1 : i + 1 + raw_hashes] == "#" * raw_hashes:
                i += 1 + raw_hashes
                raw_hashes = -1
                continue
            i += 1
            continue
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == "/" and nxt == "/":
            break
        if ch == "/" and nxt == "*":
            in_block = True
            i += 2
            continue
        if ch == "r" and nxt in ('"', "#"):
            j = i + 1
            while j < n and line[j] == "#":
                j += 1
            if j < n and line[j] == '"':
                raw_hashes = j - (i + 1)
                i = j + 1
                continue
        if ch == '"':
            in_str = True
            i += 1
            continue
        if ch == "'" and i + 2 < n:
            # Skip char literal like '{' or '\''
            if line[i + 1] == "\\" and i + 3 < n and line[i + 3] == "'":
                i += 4
                continue
            if line[i + 2] == "'":
                i += 3
                continue
        if ch == "{":
            delta += 1
        elif ch == "}":
            delta -= 1
        i += 1
    state["in_block"] = in_block
    state["in_str"] = in_str
    state["raw_hashes"] = raw_hashes
    return delta


def extract_public_surface(source: str) -> tuple[str, list[str]]:
    """Extract doc comments, pub items, and pub methods from Rust source.

    Private function bodies and `#[cfg(test)]` blocks are stripped so the
    blind reader sees only what callers see.
    """
    lines = source.splitlines()
    out: list[str] = []
    public_symbols: list[str] = []
    pending_docs: list[str] = []
    state: dict[str, object] = {"in_block": False, "in_str": False, "raw_hashes": -1}

    depth = 0
    in_test_mod = False
    test_mod_depth = 0
    in_impl = False
    impl_depth = 0
    impl_header: list[str] = []
    impl_emitted_header = False
    skipping_body = False
    skip_target_depth = 0
    keeping_type = False
    keeping_type_depth = 0

    for line in lines:
        stripped = line.strip()
        prev_depth = depth
        delta = strip_line_braces(line, state)
        depth += delta

        # Skip #[cfg(test)] module/item completely
        if not in_test_mod and TEST_ATTR_RE.match(stripped):
            in_test_mod = True
            test_mod_depth = prev_depth
            pending_docs.clear()
            if ";" in stripped and delta == 0:
                in_test_mod = False
            continue
        if in_test_mod:
            if ";" in stripped and prev_depth == test_mod_depth and delta == 0:
                in_test_mod = False
            elif delta != 0 and depth <= test_mod_depth:
                in_test_mod = False
            continue

        # Module-level docs always stay visible
        if prev_depth == 0 and stripped.startswith("//!"):
            out.append(line)
            continue

        if skipping_body:
            if depth <= skip_target_depth:
                skipping_body = False
            continue

        if keeping_type:
            out.append(line)
            if depth <= keeping_type_depth:
                keeping_type = False
            continue

        # Inside an impl block: keep pub methods and their docs, strip bodies
        if in_impl:
            if not impl_emitted_header and delta <= 0 and stripped.startswith(("where", "for ")):
                impl_header.append(line)
                continue
            if stripped.startswith(("///", "#[")):
                pending_docs.append(line)
                continue
            if re.match(r"^\s*pub(?:\([^)]*\))?\s+(?:async\s+|const\s+|unsafe\s+)*fn\s+", line):
                if not impl_emitted_header:
                    if out and out[-1].strip() != "":
                        out.append("")
                    out.extend(impl_header)
                    impl_emitted_header = True
                out.extend(pending_docs)
                pending_docs.clear()
                m = PUB_DECL_RE.match(line)
                if m:
                    public_symbols.append(m.group(2))
                if "{" in line:
                    sig = line[: line.index("{")].rstrip()
                    out.append(f"{sig} {{ /* ... */ }}")
                    if depth > prev_depth:
                        skipping_body = True
                        skip_target_depth = prev_depth
                else:
                    out.append(line)
                    if depth == prev_depth and not stripped.endswith(";"):
                        # Multi-line signature: keep emitting until '{'
                        pass
            elif stripped.startswith("pub "):
                if not impl_emitted_header:
                    out.extend(impl_header)
                    impl_emitted_header = True
                out.extend(pending_docs)
                pending_docs.clear()
                out.append(line)
                if delta > 0:
                    skipping_body = True
                    skip_target_depth = prev_depth
            elif stripped == "}" and depth <= impl_depth:
                pending_docs.clear()
                if impl_emitted_header:
                    out.append("}")
                in_impl = False
                impl_header.clear()
                impl_emitted_header = False
            else:
                if stripped and not stripped.startswith("//"):
                    pending_docs.clear()
                if delta > 0:
                    skipping_body = True
                    skip_target_depth = prev_depth
            continue

        # Top-level items
        if stripped.startswith(("///", "#[")):
            pending_docs.append(line)
            continue

        if IMPL_RE.match(line):
            impl_header = pending_docs + [line]
            pending_docs.clear()
            impl_depth = prev_depth
            impl_emitted_header = False
            in_impl = True
            if delta == 0 and stripped.endswith(";"):
                in_impl = False
            continue

        m = PUB_DECL_RE.match(line)
        if m:
            kind, sym = m.group(1), m.group(2)
            if kind in ("fn", "struct", "enum", "trait", "type", "const", "static"):
                public_symbols.append(sym)
            if out and out[-1].strip() != "":
                out.append("")
            out.extend(pending_docs)
            pending_docs.clear()
            if kind == "fn" and "{" in line:
                sig = line[: line.index("{")].rstrip()
                out.append(f"{sig} {{ /* ... */ }}")
                if depth > prev_depth:
                    skipping_body = True
                    skip_target_depth = prev_depth
            elif kind in ("struct", "enum", "trait") and delta > 0:
                out.append(line)
                keeping_type = True
                keeping_type_depth = prev_depth
            else:
                out.append(line)
                if delta > 0 and kind not in ("struct", "enum", "trait"):
                    skipping_body = True
                    skip_target_depth = prev_depth
            continue

        if stripped and not stripped.startswith("//"):
            pending_docs.clear()
            if delta > 0:
                skipping_body = True
                skip_target_depth = prev_depth

    deduped = list(dict.fromkeys(public_symbols))
    return "\n".join(out).strip() + "\n", deduped


def load_repo_index(repo: Path) -> list[tuple[Path, Path, bool, str]]:
    index: list[tuple[Path, Path, bool, str]] = []
    for rs in walk_rs_files(repo):
        rel = rs.relative_to(repo)
        is_test = rs.name.endswith(SKIP_FILE_SUFFIXES) or rs.name in {"tests.rs", "test.rs"}
        try:
            text = rs.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        index.append((rs, rel, is_test, text))
    return index


def find_callers(
    repo_index: list[tuple[Path, Path, bool, str]],
    target_file: Path,
    crate_name: str,
    symbols: list[str],
    max_callers: int = 5,
) -> str:
    """Find up to max_callers real call-site snippets across the repo."""
    crate_ident = crate_name.replace("-", "_")
    interesting = [s for s in symbols if len(s) >= 4 and s not in {"new", "from", "into", "default", "fmt", "clone", "eq", "len", "get", "set", "run", "read", "write"}]
    if not interesting:
        interesting = [s for s in symbols if len(s) >= 3]
    if not interesting:
        return "(no distinct public symbol references found)"

    pattern = re.compile(r"\b(" + "|".join(re.escape(s) for s in interesting[:12]) + r")\b")
    matches: list[tuple[int, Path, int, list[str]]] = []

    for rs, rel, is_test, text in repo_index:
        if rs == target_file:
            continue
        if crate_ident not in text and not pattern.search(text):
            continue
        lines = text.splitlines()
        hit_count = 0
        first_line = -1
        for idx, line in enumerate(lines):
            if pattern.search(line):
                if first_line < 0:
                    first_line = idx
                hit_count += 1
        if first_line < 0:
            continue
        start = max(0, first_line - 2)
        end = min(len(lines), first_line + 8)
        score = hit_count * (1 if is_test else 3)
        matches.append((score, rel, start + 1, lines[start:end]))

    matches.sort(key=lambda item: (-item[0], str(item[1])))
    if not matches:
        return "(no external call sites found in this repository)"

    chunks: list[str] = []
    for _, rel, start_ln, snippet in matches[:max_callers]:
        header = f"// {rel.as_posix()}:{start_ln}"
        chunks.append(header + "\n" + "\n".join(snippet))
    return "\n\n".join(chunks)


def make_seed_id(crate_name: str, rel_under_crate: Path) -> str:
    slug = f"{crate_name}-{rel_under_crate.as_posix()}"
    slug = re.sub(r"[^A-Za-z0-9]+", "-", slug).strip("-").lower()
    return slug[:80]


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract Rust module seeds for api-design-training.")
    parser.add_argument("--repo", required=True, help="Path to local Rust repository.")
    parser.add_argument("--crates", default="", help="Comma-separated crate names to scan.")
    parser.add_argument("--out", required=True, help="Output directory for seed JSON files.")
    parser.add_argument("--count", type=int, default=10, help="Maximum number of seeds to emit.")
    parser.add_argument("--max-file-bytes", type=int, default=28000, help="Skip files larger than this.")
    parser.add_argument("--min-public-items", type=int, default=2, help="Minimum public symbols required.")
    parser.add_argument("--allow-any-license", action="store_true", help="Skip permissive license check.")
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        raise SystemExit(f"Repository path does not exist: {repo}")

    license_id = detect_workspace_license(repo)
    if not args.allow_any_license and license_id not in PERMISSIVE_LICENSES:
        raise SystemExit(
            f"Refusing repo with license '{license_id}' (expected one of {sorted(PERMISSIVE_LICENSES)}). "
            "Pass --allow-any-license only for local private experiments."
        )

    commit = run_git(repo, "rev-parse", "HEAD") or "unknown"
    repo_url = normalize_repo_url(run_git(repo, "remote", "get-url", "origin")) or repo.name
    filter_names = {c.strip() for c in args.crates.split(",") if c.strip()} or None

    crates = find_crates(repo, filter_names)
    if not crates:
        raise SystemExit("No matching Cargo crates found.")

    repo_index = load_repo_index(repo)
    candidates: list[tuple[int, dict[str, object]]] = []
    for crate_name, crate_dir in crates:
        src_dir = crate_dir / "src"
        for rs in walk_rs_files(src_dir):
            rel_repo = rs.relative_to(repo)
            rel_crate = rs.relative_to(crate_dir)
            if any(part in SKIP_DIR_PARTS for part in rel_crate.parts):
                continue
            if rs.name in SKIP_FILENAMES or rs.name.endswith(SKIP_FILE_SUFFIXES):
                continue
            size = rs.stat().st_size
            if size < 800 or size > args.max_file_bytes:
                continue
            source = rs.read_text(encoding="utf-8", errors="replace")
            surface, symbols = extract_public_surface(source)
            if len(symbols) < args.min_public_items or len(surface.strip()) < 120:
                continue
            callers = find_callers(repo_index, rs, crate_name, symbols)
            # Favor mid-sized modules with rich public surface and real callers
            caller_bonus = 20 if "no external call sites" not in callers and "no distinct public" not in callers else 0
            size_score = 15 if 2000 <= size <= 16000 else 5
            score = caller_bonus + size_score + min(len(symbols), 15)
            seed = {
                "seed_id": make_seed_id(crate_name, rel_crate),
                "repo": repo.name,
                "repo_url": repo_url,
                "commit": commit,
                "license": license_id,
                "crate": crate_name,
                "file_path": rel_repo.as_posix(),
                "language": "rust",
                "public_surface": surface,
                "private_impl": source,
                "callers_summary": callers,
            }
            candidates.append((score, seed))

    candidates.sort(key=lambda item: (-item[0], str(item[1]["seed_id"])))
    selected = [seed for _, seed in candidates[: args.count]]
    if not selected:
        raise SystemExit("No qualifying Rust modules found with current filters.")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_rows = []
    counts = Counter()
    for seed in selected:
        sid = str(seed["seed_id"])
        dest = out_dir / f"{sid}.json"
        dest.write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")
        counts[str(seed["crate"])] += 1
        manifest_rows.append(
            {
                "seed_id": sid,
                "crate": seed["crate"],
                "file_path": seed["file_path"],
                "bytes": len(str(seed["private_impl"]).encode("utf-8")),
                "license": seed["license"],
                "commit": seed["commit"],
            }
        )

    manifest = {
        "repo": repo.name,
        "repo_url": repo_url,
        "commit": commit,
        "license": license_id,
        "count": len(selected),
        "by_crate": dict(counts),
        "seeds": manifest_rows,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(selected)} seeds to {out_dir} ({dict(counts)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
