#!/usr/bin/env python3
"""Extract Python module seeds with AST-based public surfaces from a pinned manifest."""

from __future__ import annotations

import argparse
import ast
import copy
import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "build", "dist", "cache"}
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


def _docstring_node(body: list[ast.stmt]) -> ast.Expr | None:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        return copy.deepcopy(body[0])
    return None


def _stub_func(node: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.FunctionDef | ast.AsyncFunctionDef:
    fn = copy.deepcopy(node)
    doc = _docstring_node(fn.body)
    ellipsis = ast.Expr(value=ast.Constant(value=...))
    fn.body = [doc, ellipsis] if doc else [ellipsis]
    return fn


def extract_python_surface(source: str) -> tuple[str, list[str]]:
    """Return a syntactically valid public stub (docstrings + signatures + constants)."""
    tree = ast.parse(source)
    exported: set[str] | None = None
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for tgt in stmt.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "__all__" and isinstance(stmt.value, (ast.List, ast.Tuple)):
                    exported = {
                        elt.value
                        for elt in stmt.value.elts
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                    }

    def is_public(name: str) -> bool:
        if exported is not None:
            return name in exported
        return not name.startswith("_")

    new_body: list[ast.stmt] = []
    symbols: list[str] = []
    mod_doc = _docstring_node(tree.body)
    if mod_doc:
        new_body.append(mod_doc)

    for stmt in tree.body:
        if stmt is tree.body[0] and mod_doc is not None:
            continue
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if is_public(stmt.name):
                symbols.append(stmt.name)
                new_body.append(_stub_func(stmt))
        elif isinstance(stmt, ast.ClassDef):
            if is_public(stmt.name):
                symbols.append(stmt.name)
                cls = copy.deepcopy(stmt)
                cls_body: list[ast.stmt] = []
                cdoc = _docstring_node(cls.body)
                if cdoc:
                    cls_body.append(cdoc)
                for member in cls.body:
                    if member is cls.body[0] and cdoc is not None:
                        continue
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        # Keep public methods and dunder API methods (skip private helpers)
                        if not member.name.startswith("_") or (member.name.startswith("__") and member.name.endswith("__")):
                            cls_body.append(_stub_func(member))
                    elif isinstance(member, ast.AnnAssign) and isinstance(member.target, ast.Name) and not member.target.id.startswith("_"):
                        cls_body.append(copy.deepcopy(member))
                    elif isinstance(member, ast.Assign):
                        keep = all(isinstance(t, ast.Name) and not t.id.startswith("_") for t in member.targets)
                        if keep:
                            cls_body.append(copy.deepcopy(member))
                if not cls_body:
                    cls_body.append(ast.Expr(value=ast.Constant(value=...)))
                cls.body = cls_body
                new_body.append(cls)
        elif isinstance(stmt, ast.Assign):
            if any(isinstance(t, ast.Name) and (t.id == "__all__" or is_public(t.id)) for t in stmt.targets):
                new_body.append(copy.deepcopy(stmt))
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and is_public(stmt.target.id):
            new_body.append(copy.deepcopy(stmt))

    stub_mod = ast.Module(body=new_body, type_ignores=[])
    ast.fix_missing_locations(stub_mod)
    text = ast.unparse(stub_mod) + "\n"
    if len(text.encode("utf-8")) > MAX_SURFACE_BYTES:
        text = text[:MAX_SURFACE_BYTES] + "\n# [surface truncated]\n"
    return text, list(dict.fromkeys(symbols))


def find_python_callers(repo_dir: Path, target_rel: str, symbols: list[str], max_callers: int = 4) -> str:
    target = (repo_dir / target_rel).resolve()
    interesting = [s for s in symbols if len(s) >= 4]
    if not interesting:
        return "(no distinct public symbol references found)"
    pat = re.compile(r"\b(" + "|".join(re.escape(s) for s in interesting[:12]) + r")\b")
    matches: list[tuple[int, str, int, list[str]]] = []

    for dirpath, dirnames, filenames in os.walk(repo_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        dp = Path(dirpath)
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            p = dp / fn
            if p.resolve() == target:
                continue
            rel = p.relative_to(repo_dir).as_posix()
            is_test = rel.startswith(("test/", "tests/"))
            text = p.read_text(encoding="utf-8", errors="replace")
            if not pat.search(text):
                continue
            lines = text.splitlines()
            first = -1
            hits = 0
            for idx, ln in enumerate(lines):
                s = ln.strip()
                if s.startswith(("import ", "from ", "#")):
                    continue
                if pat.search(ln):
                    if first < 0:
                        first = idx
                    hits += 1
            if first < 0:
                continue
            start = max(0, first - 2)
            end = min(len(lines), first + 10)
            score = hits * (1 if is_test else 3)
            matches.append((score, rel, start + 1, lines[start:end]))

    matches.sort(key=lambda item: (-item[0], item[1]))
    if not matches:
        return "(no external call sites found in this repository)"
    chunks = [f"# {rel}:{ln}\n" + "\n".join(snip) for _, rel, ln, snip in matches[:max_callers]]
    joined = "\n\n".join(chunks)
    if len(joined.encode("utf-8")) > MAX_CALLERS_BYTES:
        joined = joined[:MAX_CALLERS_BYTES] + "\n# [callers truncated]\n"
    return joined


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract Python module seeds from a pinned manifest.")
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

        public_surface, symbols = extract_python_surface(source)
        impl = source
        if len(impl.encode("utf-8")) > MAX_IMPL_BYTES:
            impl = impl[:MAX_IMPL_BYTES] + "\n# [implementation truncated]\n"
        callers = find_python_callers(repo_dir, file_path, symbols)

        seed = {
            "seed_id": sid,
            "repo": repo_name,
            "repo_url": info["url"],
            "commit": info["commit"],
            "license": info["license"],
            "crate": repo_name,
            "file_path": file_path,
            "language": "python",
            "pythonpath": info.get("pythonpath", "src"),
            "test_paths": entry.get("test_paths", []),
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
                "surface_bytes": len(public_surface.encode("utf-8")),
                "impl_bytes": len(source.encode("utf-8")),
                "license": info["license"],
                "commit": info["commit"],
            }
        )

    out_manifest = {
        "name": manifest["name"],
        "language": "python",
        "count": len(rows),
        "by_repo": dict(counts),
        "repos": repos_meta,
        "seeds": rows,
    }
    (out_dir / "manifest.json").write_text(json.dumps(out_manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(rows)} Python seeds to {out_dir} ({dict(counts)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
