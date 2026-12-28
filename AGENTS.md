# Agents Guide

This repository builds compiler-verified API design training data (SFT and DPO) and reproducible benchmark episodes across C++, Rust, and Python using Runvil, permissive repositories, and permissively licensed open-weight models.

## Repository Rules

- Never vendor or copy third-party source trees into Git. Record upstream URLs, pinned 40-character commit SHAs, licenses, and target file paths in `manifests/*.json`; check out upstream repos into gitignored `cache/repos/` at extraction time.
- Keep `cache/`, `seeds/`, `out/`, raw JSONL exports, and SQLite journals out of Git. Heavy finished dataset splits belong on HuggingFace Hub.
- Keep legal provenance clean: use permissive source repositories (MIT, Apache-2.0, BSD, BSL-1.0) and open-weight models (`unsloth/unsloth/Ornith-1.5-122B-GGUF` MIT, `unsloth/unsloth/gemma-4-26B-A4B-it-GGUF` Apache-2.0). Never bake closed-API outputs into published datasets.
- Use `prompts/design-rules.md` as the single design and review rubric inside this repository. Update it from the caller's perspective before changing downstream prompts or card layouts.
- When evaluating changes to prompts, scripts, or review cards, start with what a human caller or reviewer actually does, work backward to the smallest change, and keep internal pipeline state hidden unless someone asks to audit it.

## Layout

- `manifests/` - Pinned upstream repo URLs, commit SHAs, licenses, and seed lists.
- `prompts/` - Runvil workspace (`runvil.toml`, `design-rules.md`, `fresh-reader.md`, `episode.md`). All four languages share `episode.md` with per-language settings under `## Language Profiles`. Keep prompt prose in Markdown child sections read via `prompt.section`, not inside Lua strings.
- `scripts/` - Pure stdlib Python tools (`extract_seeds.py`, `extract_cpp_seeds.py`, `extract_python_seeds.py`, `extract_js_seeds.py`, `sandbox_mcp.py`, `run_pilot.py`).
- `docker/` - Offline compiler sandbox Dockerfiles (`rust-sandbox`, `python-sandbox`, `js-sandbox`, `cpp-sandbox`).
- `METHODOLOGY.md` - Episode protocol, provenance rules, and deterministic 5-axis quality rubric.

## Human Calibration via GitHub Issues

Use GitHub Issues to calibrate taste on small batches (roughly 10 to 150 cards) before scaling generation:

- Create one GitHub issue per review card with a clickable `- [ ]` task list so assigned reviewers can tick Yes or No directly in the browser without editing raw files, add a short comment when rejecting, and close the issue when done.
- Tag issues with simple labels such as `needs-review`, `accepted`, `rejected`, language (`cpp`, `rust`, `python`), and batch (`batch:cpp-pilot-01`).
- Assign cards round-robin across reviewers so each person grades a manageable slice.
- Harvest completed grades back into calibration JSONL via `gh issue list --label <batch> --json number,title,body,assignees,comments,state`.
- Do not publish bulk production sets (thousands of rows) as GitHub issues. Once a rubric passes team calibration, use issues only for small audit samples (roughly 2 to 5 percent of a batch) and export full splits to HuggingFace.
- This repository is currently `PUBLIC` with issues enabled. Confirm with the maintainer before creating issues or assigning team members.

## Review Card Standard

A review card is written for a domain expert scanning a batch quickly, not as a pipeline debug log. Keep every card compact and readable in both raw Markdown and rendered preview:

- Include a pinned GitHub link to the source file and commit, its license, a plain outcome label (`Keep existing API`, `Recommend change`, or `Dropped`), the `quality_score` with its 5-axis breakdown (`evidence`, `caller-first`, `minimal`, `verified`, `contrast`), and a one-line compiler status.
- Open with a one-line **How to review** instruction telling a first-time reviewer what to read, compare, and tick.
- Put **Your verdict** checkboxes at the **bottom** (right where the reader finishes comparing), with a short plain-English explanation of what each choice means (`Yes, keep this pair`, `No, wrong or broken`, `No, bad tradeoff`, `No, bad task`) and a `Notes:` line.
- Show the task as three short bullets (`Routine`, `Failure`, `Change`), never as one dense paragraph or all-caps labels.
- Show `Teach this (Winner)` and `Not this (Rejected)` with the short reason why it was rejected. Never truncate finding sentences with ellipses.
- Omit internal enum names, raw pasted headers, duplicate judge notes, and blind-reader transcripts from the card itself; link to the sibling `../raw/<seed_id>.json` file for full audit details.
- Current status: the card layout is still being refined with live human feedback before publishing GitHub issues.

## Verification Checks

- Validate Runvil prompts offline after edits: `runvil run --workspace prompts <prompt>.md --check`.
- Confirm Python scripts compile cleanly: `python -m py_compile scripts/*.py`.
- Re-render existing cards without re-running models by calling `rebuild_jsonl` in `scripts/run_pilot.py`.
