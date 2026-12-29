# Methodology

This document explains how `api-design-training` constructs, verifies, scores, and gates API design training samples (SFT and DPO) across C, C++, Rust, Go, Python, and JavaScript.

## Goals

- Measure interface quality by caller outcomes (what a caller must know, decide, and get right) rather than local style rules or AST lint metrics.
- Separate real behavioral defects from cosmetic preferences, and teach restraint (`accept_keep_design`) alongside minimal fixes (`accept_fix`).
- Keep every published dataset row legally clean and reproducible from pinned upstream commits and permissively licensed open-weight models.

## Provenance and Reproducibility

- Upstream source trees are never vendored into Git. Every batch is defined by a manifest under `manifests/` recording repo URL, 40-character commit SHA, SPDX license (`MIT`, `Apache-2.0`, `Apache-2.0 WITH LLVM-exception`, `BSD-2-Clause`, `BSD-3-Clause`, `BSL-1.0`, `ISC`, `Unlicense`), and target file paths.
- Upstream repositories are cloned into gitignored `cache/repos/` at extraction time; extracted seeds live in gitignored `seeds/`.
- Every generation run writes `out/<run>/run_meta.json` recording the UTC completion timestamp, commit SHA of this repository, prompt name, relative seeds directory, `prompts/runvil.toml` model bindings, CLI flags, Docker sandbox images, and decision counts.
- Published generation models are permissively licensed open-weight models (`Ornith-1.5-122B-GGUF` MIT, `gemma-4-26B-A4B-it-GGUF` Apache-2.0, `NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF` OpenMDW-1.1, and self-hosted `runpod/deepseek-v4-flash`). Hosted closed-API outputs are excluded from published datasets.

## Three-Tier Seed Cropping (`full`, `mid`, `small`)

On paired pre-fix vs post-fix commits across all 6 languages, comparing full files scored 5/13 (38.5%, 15 errors), while focused `±12`-line hunks scored **11/12 (91.7%, 0 errors)**. `scripts/focus_seeds.py` therefore cuts every seed once at collection time into gitignored `seeds/corpus-240-tiered/<seed_id>/`:

- `full.<ext>` - complete unmodified source file (kept for `replace_in_file` and offline Docker builds)
- `mid.<ext>` - generous `±60`-line window around the focus area for audits, re-cutting, and context-sensitivity fan-outs
- `small.<ext>` - tight working slice passed into `episode.md` as `focused_code` (~80% fewer input tokens and ~71% fewer reasoning tokens)
- `meta.json` - 1-based line ranges, symbol, polarity, license, repo URL, and commit SHA

## Episode Protocol

All six languages run through one unified Runvil orchestrator (`prompts/episode.md`):

1. **Design Task (`creative`):** Writes a 3-part caller brief strictly from the public surface or `focused_code` (rejects inline multi-argument signatures via Lua).
2. **Blind Readers (`small`, `fast` via `prompts/fresh-reader.md`):** Two isolated readers see only public declarations and docs, recording exact calls, failure recovery, and hesitations.
3. **Probe Findings (`creative`):** Fans out 11 neutral single-clause checks from the API design rulebook plus 1 language-specific probe using one identical `submit_check(answer, quote, outcome)` toolset (high KV cache reuse; 0/485 polarity flips when single-clause). Only `yes` answers move forward.
4. **Dedupe Findings (`small`):** Merges overlapping `yes` answers while preserving every distinct fact and verbatim quote.
5. **Draft Candidates (`default`, `fast`, `small`):** Drafts `minimal_fix` (editing the untouched `full` file with `replace_in_file`), `keep_and_document`, and a plausible `over_abstract_contrast`.
6. **Verify In Sandbox (`adt-sandbox` MCP in `--network=none` Docker):**
   - Rust (`verify_rust_patch`): `cargo test` in `adt-rust-sandbox:latest`
   - C++ (`verify_cpp_patch`): `clang++ -std=c++20 -fuse-ld=lld -fsanitize=address,undefined` against Boost 1.93.0 in `adt-cpp-sandbox:latest`
   - C (`verify_c_patch`): `clang -std=c11 -O0 -fuse-ld=lld -fsanitize=address,undefined` in `adt-cpp-sandbox:latest`
   - Go (`verify_go_patch`): `go test` in `adt-go-sandbox:latest`
   - Python (`verify_python_patch`): `pytest` in `adt-python-sandbox:latest`
   - JavaScript (`verify_js_patch`): `node --test` and `node --check` in `adt-js-sandbox:latest`
7. **Judge And Record Facts (`creative`):** Reads the code, callers, findings, and clean receipts (with internal debug `raw` strings stripped), records 4-6 decisive facts via `record_fact`, and picks `accept_fix`, `accept_keep_design`, or `drop`.
8. **Write Card (`creative`):** Starts fresh with only the saved facts and quotes, writing clean prose with plain-English decision labels (rejects inline multi-argument signatures via Lua).
9. **Card Gate (`scripts/gate_cards.py`):** Runs a mechanical formatting linter (backticks, fenced multi-arg signatures, zero slug leaks) plus 3 blind card-following trials; only majority `yes_keep` cards with zero lint failures pass `--gate-summary` export.

## Quality Rubric (0 to 5, Deterministic Total)

- **`evidence_grounded` (0 or 1):** Every consequential claim cites real source locations and matches the actual code and callers.
- **`caller_first` (0 or 1):** Analysis follows Steps 1 through 4 cleanly, states what stays unchanged, and lists open questions.
- **`no_over_engineering` (0 or 1):** The winning design adds only what the concrete caller task requires.
- **`verified_check` (0 or 1, computed mechanically):** `1` only when an offline sandbox check actually executed cleanly (`gate_passed: true` on `accept_fix`, or `original_compiled ~= false` without compile/harness errors on `accept_keep_design`).
- **`strong_contrast` (0 or 1, computed mechanically):** `1` only when `dpo_rejected` is non-empty, distinct from `chosen_response`, and at least 80 characters long.

## Training Export (`sft.jsonl` and `dpo.jsonl`)

`scripts/run_pilot.py` builds every training row deterministically so prompts never leak answers and thinking traces stay free of pipeline jargon:

- `prompt`: real 3-part caller task plus the actual `focused_code` snippet
- `thinking`: clean Step 1 (blind caller hesitations) and Step 2 (verified facts with verbatim quotes), also tucked inside a collapsed `<details>` block on review cards
- `response` (`chosen`): finished `Write Card` answer
- `rejected`: contrasting `dpo_rejected` draft scored against the exact same `prompt`

Export enforces `--min-quality 4`, artifact hygiene checks, and optional `--gate-summary <gate_summary.json>` filtering.
