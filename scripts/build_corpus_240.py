#!/usr/bin/env python3
"""Assemble a strictly balanced 240-seed corpus (20 good + 20 bad per language across 6 languages) in seeds/corpus-240/."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

MAX_BYTES = 28000
GOOD_PER_LANG = 20
BAD_PER_LANG = 20

EXTRA_GOOD_SOURCES: dict[str, list[tuple[str, str, str, str, str]]] = {
    # (repo_name, dir_rel, glob_pat, url, license)
    "c": [
        ("c-ares", "src/lib", "*.c", "https://github.com/c-ares/c-ares", "MIT"),
    ],
    "cpp": [
        ("fmt-hist", "include/fmt", "*.h", "https://github.com/fmtlib/fmt", "MIT"),
    ],
    "rust": [
        ("bytes-hist", "src", "*.rs", "https://github.com/tokio-rs/bytes", "MIT"),
    ],
    "go": [
        ("chi", "middleware", "*.go", "https://github.com/go-chi/chi", "MIT"),
        ("pflag", ".", "*.go", "https://github.com/spf13/pflag", "BSD-3-Clause"),
    ],
    "python": [
        ("requests-hist", "src/requests", "*.py", "https://github.com/psf/requests", "Apache-2.0"),
        ("urllib3", "src/urllib3", "*.py", "https://github.com/urllib3/urllib3", "MIT"),
    ],
    "javascript": [
        ("axios-hist", "lib", "*.js", "https://github.com/axios/axios", "MIT"),
        ("express", "lib", "*.js", "https://github.com/expressjs/express", "MIT"),
    ],
}

EXISTING_GOOD = {
    "c": "seeds/pilot-c",
    "cpp": "seeds/pilot-cpp",
    "rust": "seeds/pilot-rust",
    "go": "seeds/pilot-go",
    "python": "seeds/pilot-python",
    "javascript": "seeds/pilot-js",
}


def clip(text: str) -> str:
    b = text.encode("utf-8", errors="replace")
    return text if len(b) <= MAX_BYTES else b[:MAX_BYTES].decode("utf-8", errors="ignore") + "\n/* ... truncated ... */\n"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48]


def main() -> int:
    cache = Path("cache/repos")
    out = Path("seeds/corpus-240")
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.json"):
        old.unlink()

    all_rows: list[dict[str, object]] = []

    # 1. GOOD (20 per language: existing 10 + 10 fresh cached files)
    for lang, gdir in EXISTING_GOOD.items():
        d = Path(gdir)
        m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        seen_paths: set[str] = set()
        kept: list[dict[str, object]] = []
        for row in m["seeds"][:GOOD_PER_LANG]:
            s = json.loads((d / f"{row['seed_id']}.json").read_text(encoding="utf-8"))
            s["language"] = lang
            s["polarity"] = "good"
            s["source_kind"] = "head_lib"
            seen_paths.add(str(s.get("file_path", "")))
            kept.append(s)

        for repo_name, sub, pat, url, lic in EXTRA_GOOD_SOURCES[lang]:
            if len(kept) >= GOOD_PER_LANG:
                break
            rdir = cache / repo_name
            base = rdir / sub if sub != "." else rdir
            if not base.is_dir():
                continue
            for p in sorted(base.rglob(pat)):
                if len(kept) >= GOOD_PER_LANG:
                    break
                nl = p.name.lower()
                if any(tok in nl for tok in ("test", "bench", "example", "__init__", "version", "setup", "conftest")):
                    continue
                rel = p.relative_to(rdir).as_posix()
                if rel in seen_paths:
                    continue
                txt = p.read_text(encoding="utf-8", errors="replace")
                if len(txt.splitlines()) < 30:
                    continue
                txt = clip(txt)
                sid = f"good-{lang}-{repo_name}-{slug(p.stem)}"
                kept.append({
                    "seed_id": sid,
                    "polarity": "good",
                    "source_kind": "head_lib",
                    "repo": repo_name,
                    "repo_url": url,
                    "commit": "HEAD",
                    "license": lic,
                    "crate": repo_name,
                    "file_path": rel,
                    "language": lang,
                    "public_surface": txt,
                    "private_impl": txt,
                    "callers_summary": f"// Library source from {repo_name} ({rel})",
                })
                seen_paths.add(rel)

        for s in kept[:GOOD_PER_LANG]:
            (out / f"{s['seed_id']}.json").write_text(json.dumps(s, indent=2) + "\n", encoding="utf-8")
            all_rows.append({"seed_id": s["seed_id"], "language": lang, "polarity": "good", "source_kind": "head_lib", "file_path": s["file_path"], "license": s["license"]})

    # 2. BAD (20 per language: 10 pre-fix commits + 10 clean linter fixtures)
    prefix_all = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path("seeds/corpus-bad-prefix").glob("*.json")) if p.name != "manifest.json"]
    lint_all = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path("seeds/corpus-bad-linters").glob("*.json")) if p.name != "manifest.json"]
    for lang in EXISTING_GOOD:
        bp = [s for s in prefix_all if s["language"] == lang][:10]
        bl = [s for s in lint_all if s["language"] == lang][:10]
        bad_lang = (bp + bl)[:BAD_PER_LANG]
        # Top up from remaining prefix or linter if one bucket was short
        if len(bad_lang) < BAD_PER_LANG:
            extras = [s for s in (prefix_all + lint_all) if s["language"] == lang and s["seed_id"] not in {x["seed_id"] for x in bad_lang}]
            bad_lang.extend(extras[: BAD_PER_LANG - len(bad_lang)])
        for s in bad_lang:
            (out / f"{s['seed_id']}.json").write_text(json.dumps(s, indent=2) + "\n", encoding="utf-8")
            all_rows.append({"seed_id": s["seed_id"], "language": lang, "polarity": "bad", "source_kind": s.get("source_kind", "bad"), "file_path": s["file_path"], "license": s["license"]})

    (out / "manifest.json").write_text(json.dumps({"name": "corpus-240", "count": len(all_rows), "seeds": all_rows}, indent=2) + "\n", encoding="utf-8")
    cnt = Counter((r["language"], r["polarity"]) for r in all_rows)
    print(f"Built seeds/corpus-240: {len(all_rows)} seeds")
    for lang in sorted(EXISTING_GOOD):
        print(f"  {lang:10s}: good={cnt[(lang,'good')]:2d}  bad={cnt[(lang,'bad')]:2d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
