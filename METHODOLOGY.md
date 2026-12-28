# Methodology

This document explains how `api-design-training` constructs, verifies, scores, and calibrates API design training samples (SFT and DPO) and benchmark episodes across Rust, C++, Python, and JavaScript.

## Goals

- Measure interface quality by caller outcomes (what a caller must know, decide, and get right) rather than local style rules or AST lint metrics.
- Separate real behavioral defects from cosmetic preferences, and teach restraint (`accept_keep_design`) alongside minimal fixes (`accept_fix`).
- Keep every published dataset row legally clean and reproducible from pinned upstream commits and permissively licensed open-weight models.

## Provenance and Reproducibility

- Upstream source trees are never vendored into Git. Every batch is defined by a manifest under `manifests/` recording repo URL, 40-character commit SHA, SPDX license (`MIT`, `Apache-2.0`, `BSD-2-Clause`, `BSD-3-Clause`, `BSL-1.0`), and target file paths.
- Upstream repositories are fetched into gitignored `cache/repos/` at extraction time.
- Every generation run writes `out/<run>/run_meta.json` recording the UTC completion timestamp, commit SHA of this repository, prompt name, relative seeds directory, `prompts/runvil.toml` model bindings, CLI flags, Docker sandbox images, and decision counts.
- Default generation models are permissively licensed open-weight models (`unsloth/unsloth/gemma-4-26B-A4B-it-GGUF` Apache-2.0, `unsloth/unsloth/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF` OpenMDW-1.1, `unsloth/unsloth/Ornith-1.0-35B-GGUF` MIT, and self-hosted `runpod/deepseek-v4-flash`). Closed-API outputs are excluded from published datasets.

## Episode Protocol

All four languages run through one unified Runvil orchestrator (`prompts/episode.md`) parameterized by `args.language`, with per-language settings kept under `## Language Profiles`:

1. **Design Task (`default` model):** From the public surface alone, write a realistic external caller brief covering one routine task, one failure/cancellation/retry scenario, and one plausible requirement change. Do not ask to add new named helpers inside the target module.
2. **Blind Readers (`default` model via `prompts/fresh-reader.md`):** Spawn isolated readers with zero access to implementation, callers, tests, or tools. Each predicts exact calls, failure recovery, change adaptation, and hesitations using only the public declarations and docs.
3. **Compare Predictions (`default` model):** Check saved blind-reader predictions against real callers and the full implementation. Classify every consequential point into five categories: `documented_guarantee`, `relied_on_undocumented`, `incidental_detail`, `active_defect`, or `open_question`. Group related symptoms under shared root causes and set `defect_found` honestly.
4. **Draft Candidates (`default` model):**
   - When `defect_found` is `true`, draft minimal fix candidates (editing a worker-local copy of the target file with the adhoc `replace_in_file` tool) alongside `keep_and_document` and text-only `over_abstract_contrast`.
   - When `defect_found` is `false`, skip code-fix drafts and Docker checks and draft only `keep_and_document` plus text-only `over_abstract_contrast`.
5. **Verify In Sandbox (`adt-sandbox` MCP in `--network=none` Docker):**
   - Rust (`verify_rust_patch`): `cargo test` in `adt-rust-sandbox:latest` with reusable per-crate target volumes.
   - Python (`verify_python_patch`): `pytest` in `adt-python-sandbox:latest` (synthesizing build-generated `_version.py` only inside temp snapshots).
   - JavaScript (`verify_js_patch`): `node --test` (`.mjs` for ESM, `.cjs` for CJS) and `node --check` in `adt-js-sandbox:latest`.
   - C++ (`verify_cpp_patch`): `clang++ -std=c++20 -fuse-ld=lld -O0 -fsanitize=address,undefined` against Boost 1.93.0 in `adt-cpp-sandbox:latest`, recording fail-before, pass-after, compile time, preprocessed TU size (`-E`), and exact `operator new` allocation counts and bytes.
   - Every executed fix candidate must pass three hard gates: fail on the unmodified module by assertion, panic, or runtime exception (not a missing-symbol compile or import error); pass on the patched module; and keep existing checks green.
6. **Judge And Emit (`strong` model):** Select `accept_fix`, `accept_keep_design`, or `drop`, produce working analysis (`chosen_thinking`), Step 4 report (`chosen_response`), and contrasting `dpo_rejected`. A mechanical Lua guard blocks `accept_fix` unless the chosen candidate has `gate_passed: true`, and rejects `PLACEHOLDER` or stub outputs.

## Quality Rubric (0 to 5, Deterministic Total)

Earlier pilots used an unconstrained 1 to 5 judge integer, which clustered near 4/5 and mixed verified fixes with unverified reviews. Each sample now records a five-axis checklist (`quality_breakdown`). The final `quality_score` (0 to 5) is computed mechanically in Lua as the sum of the five axes:

- **`evidence_grounded` (0 or 1):** Every consequential claim cites real source locations and matches the actual implementation and callers, with zero invented behavior.
- **`caller_first` (0 or 1):** Analysis follows Steps 1 through 4 cleanly, states what stays unchanged (including incidental behavior left unpromised), and lists open questions needing evidence.
- **`no_over_engineering` (0 or 1):** The winning design adds only what the concrete caller task requires, avoiding speculative wrappers, traits, classes, or unnecessary surface.
- **`verified_check` (0 or 1, computed mechanically in Lua):** Set to `1` only when an automated offline sandbox check actually executed and backs the verdict: `gate_passed: true` for `accept_fix`, or an `accept_keep_design` episode where at least one candidate patch was run in the sandbox (`gate_reason` other than `not_a_patch` or `no_verifier_for_language`). Episodes where no sandbox run executed cap at 4/5.
- **`strong_contrast` (0 or 1, computed mechanically in Lua):** Set to `1` only when `dpo_rejected` is non-empty, distinct from `chosen_response`, and at least 80 characters long (a real contrasting draft such as over-abstraction, a flawed fix, or a missed trap).

A `drop` verdict receives `quality_score = 0` and is excluded from `sft.jsonl` and `dpo.jsonl`. Export also enforces a configurable quality floor (`--min-quality 4` by default in `scripts/run_pilot.py`), keeping accepted rows below 4/5 in `raw/` and `reviews/` for inspection rather than inside the training files.

## Human Calibration via GitHub Issues

Automated gates catch broken code and ungrounded claims, while human experts calibrate architectural taste:

- Publish small calibration batches (roughly 10 to 150 cards) as GitHub Issues with clickable `- [ ]` Yes / No checkboxes, labels, and round-robin assignment.
- Keep review cards short and decision-focused: pinned source link, outcome, `quality_score` with its 5-axis breakdown, checkboxes, 3-bullet task, Winner vs. Rejected, and a link to `../raw/<seed_id>.json` for full audit details.
- Harvest completed grades via `gh issue list --json` and compare human acceptance rates against each rubric axis to tighten prompt instructions before scaling.
- Once calibrated, export full production splits directly to HuggingFace Hub (Parquet) and use GitHub Issues only for small audit samples.
