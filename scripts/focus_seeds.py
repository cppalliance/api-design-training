#!/usr/bin/env python3
"""Build three-tier nested crops (`full` >= `mid` >= `small`) once at collection time.

Layout per seed under `--out/<seed_id>/`:
  - `full.<ext>` : complete unmodified source file (for edits and Docker builds)
  - `mid.<ext>`  : generous +/-60-line window around `small` for re-cutting,
                   audits, and context-sensitivity fan-outs
  - `small.<ext>`: tight working slice fed to episode/eval runs
  - `meta.json`  : exact 1-based line ranges, symbol, polarity, license, and SHA

Pre-fix commits use deterministic `git diff` (`-U12` small, `-U60` mid).
Large whole files run ONE local `select_ranges` call (`Ornith-1.0-35B-GGUF`),
then Python slices both `small` and `mid` verbatim so nothing is rewritten.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

EXT_MAP = {
    "c": ".c",
    "cpp": ".cpp",
    "rust": ".rs",
    "go": ".go",
    "python": ".py",
    "javascript": ".js",
}

SELECTOR_PROMPT = r"""---
name: select-ranges
title: Seed Focus Range Selector
description: Picks 1 to 3 compact verbatim line ranges forming one self-contained API unit.
runvil: 0
max_tool_iterations: 4
args:
  type: object
  properties:
    language:
      type: string
    file_path:
      type: string
    numbered_code:
      type: string
  required: [language, file_path, numbered_code]
  additionalProperties: false
---

# Select Focus Unit

Choose the single most interesting self-contained public API unit (plus any
essential struct, type, or constant lines it directly depends on) from the
numbered file below. Keep total selected lines between roughly 30 and 120 so
downstream reviewers can read it quickly with full context.

File: `{{args.file_path}}` (`{{args.language}}`)

```{{args.language}}
{{args.numbered_code}}
```

Call `select_ranges` once.

```lua
messages:system(
  "Pick compact verbatim line ranges (1-based inclusive) covering one "
  .. "complete public API unit and its essential types. Do not copy code."
)
messages:user(prose)

tools.offer(tools.adhoc({
  name = "select_ranges",
  description = "Return 1 to 3 inclusive 1-based [start, end] line ranges.",
  parameters = {
    type = "object",
    properties = {
      symbol = { type = "string", description = "Primary public symbol name." },
      why = { type = "string", description = "One short sentence why this unit matters." },
      ranges = {
        type = "array",
        items = {
          type = "array",
          items = { type = "integer" },
        },
        description = "1 to 3 [start_line, end_line] inclusive pairs.",
      },
    },
    required = { "symbol", "why", "ranges" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  var.out = a
  return "ok"
end))

models.loop(models.get("strong", { max_tokens = 2048 }))
return json.encode(var.out or {})
```
"""


def resolve_runvil() -> str:
    on_path = shutil.which("runvil")
    if on_path:
        return on_path
    repo_root = Path(__file__).resolve().parent.parent
    for rel in ("../runvil-agent/target/release/runvil.exe", "../runvil-agent/target/release/runvil"):
        cand = (repo_root / rel).resolve()
        if cand.is_file():
            return str(cand)
    raise SystemExit("Could not locate runvil binary.")


def prepare_ws(prompts_dir: Path, ws_dir: Path) -> Path:
    ws_dir.mkdir(parents=True, exist_ok=True)
    (ws_dir / "select-ranges.md").write_text(SELECTOR_PROMPT, encoding="utf-8")
    toml_text = (prompts_dir / "runvil.toml").read_text(encoding="utf-8")
    kept, in_models = [], False
    for line in toml_text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            in_models = (s == "[models]")
            if in_models:
                kept.append(line)
            continue
        if in_models:
            kept.append(line)
    (ws_dir / "runvil.toml").write_text("\n".join(kept).strip() + "\n", encoding="utf-8")
    return ws_dir


def merge_ranges(ranges: list[list[int]], max_line: int, pad: int = 0) -> list[tuple[int, int]]:
    clean: list[tuple[int, int]] = []
    for pair in ranges:
        if not isinstance(pair, list) or len(pair) != 2:
            continue
        a, b = int(pair[0]) - pad, int(pair[1]) + pad
        a = max(1, min(a, max_line))
        b = max(a, min(b, max_line))
        clean.append((a, b))
    if not clean:
        return []
    clean.sort()
    merged = [clean[0]]
    for a, b in clean[1:]:
        pa, pb = merged[-1]
        if a <= pb + 2:
            merged[-1] = (pa, max(pb, b))
        else:
            merged.append((a, b))
    return merged


def slice_lines(code: str, ranges: list[tuple[int, int]]) -> str:
    lines = code.splitlines()
    parts: list[str] = []
    for i, (a, b) in enumerate(ranges):
        if i > 0:
            parts.append("... (omitted lines) ...")
        parts.extend(lines[a - 1 : b])
    return "\n".join(parts) + "\n"


def prefix_ranges_from_diff(seed: dict[str, object], cache_dir: Path, max_line: int) -> list[list[int]]:
    repo_dir = cache_dir / str(seed.get("repo", ""))
    parent = str(seed.get("commit", ""))
    fix = str(seed.get("fix_commit", ""))
    fp = str(seed.get("file_path", ""))
    if not repo_dir.is_dir() or not parent or not fix or not fp:
        return []
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "diff", "-U0", parent, fix, "--", fp],
        capture_output=True,
        text=True,
        errors="replace",
    )
    if proc.returncode != 0:
        return []
    import re
    out: list[list[int]] = []
    for ln in proc.stdout.splitlines():
        m = re.match(r"^@@ -(\d+)(?:,(\d+))? \+", ln)
        if m:
            start = max(1, int(m.group(1)))
            count = int(m.group(2)) if m.group(2) is not None else 1
            end = max(start, start + max(0, count - 1))
            out.append([min(start, max_line), min(end, max_line)])
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", default="seeds/corpus-240")
    parser.add_argument("--out", default="seeds/corpus-240-tiered")
    parser.add_argument("--cache", default="cache/repos")
    parser.add_argument("--prompts", default="prompts")
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--small-pad", type=int, default=12)
    parser.add_argument("--mid-pad", type=int, default=60)
    parser.add_argument("--short-limit", type=int, default=120)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    seeds_dir = Path(args.seeds).resolve()
    out_root = Path(args.out).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    cache_dir = Path(args.cache).resolve()
    manifest = json.loads((seeds_dir / "manifest.json").read_text(encoding="utf-8"))
    runvil_bin = resolve_runvil()

    with tempfile.TemporaryDirectory(prefix="adt-focus-ws-") as tmp_ws:
        ws_dir = prepare_ws(Path(args.prompts).resolve(), Path(tmp_ws))
        files = [seeds_dir / f"{r['seed_id']}.json" for r in manifest["seeds"]]

        def process_one(sf: Path) -> dict[str, object]:
            s = json.loads(sf.read_text(encoding="utf-8"))
            sid = str(s.get("seed_id", sf.stem))
            lang = str(s.get("language", "txt"))
            ext = Path(str(s.get("file_path", ""))).suffix or EXT_MAP.get(lang, ".txt")
            sdir = out_root / sid
            meta_p = sdir / "meta.json"
            if meta_p.is_file() and not args.force:
                return json.loads(meta_p.read_text(encoding="utf-8"))

            code = str(s.get("private_impl", ""))
            lines = code.splitlines()
            total_n = max(1, len(lines))
            method = "full_short"
            symbol = ""
            why = ""
            small_ranges: list[tuple[int, int]] = [(1, total_n)]
            mid_ranges: list[tuple[int, int]] = [(1, total_n)]

            if total_n > args.short_limit:
                raw_ranges: list[list[int]] = []
                if s.get("source_kind") == "prefix_commit":
                    raw_ranges = prefix_ranges_from_diff(s, cache_dir, total_n)
                    if raw_ranges:
                        method = "git_diff"
                        small_ranges = merge_ranges(raw_ranges, total_n, pad=args.small_pad)
                        mid_ranges = merge_ranges(raw_ranges, total_n, pad=args.mid_pad)
                        symbol = str(s.get("fix_subject", ""))[:60]

                if not raw_ranges:
                    numbered = "\n".join(f"{i + 1:4d}| {ln}" for i, ln in enumerate(lines))
                    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
                        json.dump({"language": lang, "file_path": s["file_path"], "numbered_code": numbered}, tf)
                        tp = Path(tf.name)
                    try:
                        proc = subprocess.run(
                            [runvil_bin, "run", "--workspace", str(ws_dir), "select-ranges.md", "--input-file", str(tp), "--timeout", "120"],
                            capture_output=True, text=True, errors="replace",
                        )
                    finally:
                        tp.unlink(missing_ok=True)
                    if proc.returncode == 0 and proc.stdout.strip():
                        try:
                            sel = json.loads(proc.stdout.strip())
                            cand = sel.get("ranges") or []
                            if cand:
                                sr = merge_ranges(cand, total_n, pad=0)
                                mr = merge_ranges(cand, total_n, pad=args.mid_pad)
                                if sr:
                                    method = "model_ranges"
                                    small_ranges = sr
                                    mid_ranges = mr
                                    symbol = str(sel.get("symbol", ""))
                                    why = str(sel.get("why", ""))
                        except Exception:
                            pass
                    if method == "full_short":
                        method = "fallback_full"

            small_code = code if method in ("full_short", "fallback_full") else slice_lines(code, small_ranges)
            mid_code = code if method in ("full_short", "fallback_full") else slice_lines(code, mid_ranges)

            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / f"full{ext}").write_text(code, encoding="utf-8")
            (sdir / f"mid{ext}").write_text(mid_code, encoding="utf-8")
            (sdir / f"small{ext}").write_text(small_code, encoding="utf-8")
            meta = {
                "seed_id": sid,
                "language": lang,
                "polarity": s.get("polarity", ""),
                "source_kind": s.get("source_kind", ""),
                "repo_url": s.get("repo_url", ""),
                "commit": s.get("commit", ""),
                "license": s.get("license", ""),
                "file_path": s.get("file_path", ""),
                "method": method,
                "symbol": symbol,
                "why": why,
                "lines": {
                    "full": total_n,
                    "mid": len(mid_code.splitlines()),
                    "small": len(small_code.splitlines()),
                },
                "small_ranges": [list(p) for p in small_ranges],
                "mid_ranges": [list(p) for p in mid_ranges],
                "files": {
                    "full": f"{sid}/full{ext}",
                    "mid": f"{sid}/mid{ext}",
                    "small": f"{sid}/small{ext}",
                },
            }
            meta_p.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
            return meta

        t0 = time.monotonic()
        metas: list[dict[str, object]] = []
        done = 0
        with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            futs = [pool.submit(process_one, sf) for sf in files]
            for fut in as_completed(futs):
                m = fut.result()
                metas.append(m)
                done += 1
                if done % 30 == 0 or done == len(files) or m["method"] == "fallback_full":
                    ln = m["lines"]
                    print(f"[{done:3d}/{len(files)}] {m['seed_id']:32s} {m['method']:13s} full={ln['full']:4d} mid={ln['mid']:3d} small={ln['small']:3d}", flush=True)

        metas.sort(key=lambda x: str(x["seed_id"]))
        (out_root / "manifest.json").write_text(
            json.dumps({"name": "corpus-240-tiered", "count": len(metas), "small_pad": args.small_pad, "mid_pad": args.mid_pad, "seeds": metas}, indent=2) + "\n",
            encoding="utf-8",
        )
        methods = Counter(str(m["method"]) for m in metas)
        tot_f = sum(int(m["lines"]["full"]) for m in metas)
        tot_m = sum(int(m["lines"]["mid"]) for m in metas)
        tot_s = sum(int(m["lines"]["small"]) for m in metas)
        print(f"\nDONE {len(metas)} tiered seeds in {time.monotonic() - t0:.1f}s | methods={dict(methods)}")
        print(f"Total lines: full={tot_f:,d} -> mid={tot_m:,d} ({100*tot_m/tot_f:.0f}%) -> small={tot_s:,d} ({100*tot_s/tot_f:.0f}%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
