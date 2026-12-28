# api-design-training

Pipeline for generating compiler-verified API design training data (SFT and DPO) and reproducible benchmark episodes across C++, Rust, and Python, grounded in information-asymmetric caller testing.

## How it works

The pipeline follows the 4-step caller-first review protocol in `prompts/design-rules.md`:

1. **Get a fresh reader:** Show isolated readers only the public declarations and docs, never private code, callers, or tests. Each walks through finishing the task, recovering from failure, and handling one plausible requirement change.
2. **Compare with the evidence:** Check predictions against public docs, real callers, and implementation. Classify each consequential point as `documented_guarantee`, `relied_on_undocumented`, `incidental_detail`, `active_defect`, or `open_question`.
3. **Trace to causes:** Group related symptoms under the decision behind them and keep independent issues separate.
4. **Weigh the smallest fix:** Draft minimal fixes (or keep the existing design / clarify docs) plus an over-abstracted contrast draft. Run every patch in an isolated Docker compiler sandbox (`--network=none`) to verify fail-before, pass-after, and no regressions. A judge model selects the winner and emits SFT and DPO records alongside a human-readable review card.

## Models and provenance

All generation uses permissively licensed open-weight models and permissive repositories (MIT, Apache-2.0, BSD, BSL-1.0), with source repo URL, commit SHA, and license recorded on every seed row:

- `default` (blind readers, task extraction, candidate drafting): `unsloth/unsloth/gemma-4-26B-A4B-it-GGUF` (Apache-2.0)
- `strong` (final judge and trace polish): `unsloth/unsloth/Ornith-1.5-122B-GGUF` (MIT)

Both models stay resident in VRAM simultaneously, so each `prompts/episode.md` run handles drafting and judging in one pass.

## Layout

- `prompts/` - Runvil workspace (`runvil.toml`, `design-rules.md`, `fresh-reader.md`, `episode.md`)
- `scripts/extract_seeds.py` - Extracts module seeds from a local Rust repository (public surface, private impl, real call sites, license and commit metadata)
- `scripts/sandbox_mcp.py` - Zero-dependency stdio MCP server exposing `verify_rust_patch` backed by Docker (`--network=none`)
- `scripts/run_pilot.py` - Resumable batch runner that generates `RUNVIL_MCP_CONFIG`, executes `runvil` with SQLite journaling, exports `sft.jsonl` and `dpo.jsonl`, and writes Markdown review cards for human grading
- `docker/rust-sandbox/Dockerfile` - Offline Rust sandbox container image
- `METHODOLOGY.md` - Full episode protocol, provenance rules, and 5-axis quality rubric

## Milestone 1: 10-module Rust pilot

Build the offline Rust sandbox image once and pre-fetch Cargo dependencies for the pilot crates into the Docker cache volume:

```sh
docker build -t adt-rust-sandbox:latest docker/rust-sandbox
python scripts/sandbox_mcp.py --repo ../runvil-core --warm-crate runvil-vfs --warm-crate runvil-types --warm-crate runvil-markdown
```

Extract 10 module seeds from a local Rust repository (for example, a sibling checkout of `runvil-core`):

```sh
python scripts/extract_seeds.py --repo ../runvil-core --crates runvil-vfs,runvil-types,runvil-markdown --out seeds/pilot-rust --count 10
```

Validate the Runvil workspace offline:

```sh
runvil --workspace prompts episode.md --check
```

Run a 1-module smoke test first, then scale to all 10 seeds:

```sh
python scripts/run_pilot.py --seeds seeds/pilot-rust --out out/pilot-01 --limit 1
python scripts/run_pilot.py --seeds seeds/pilot-rust --out out/pilot-01
```

If `runvil` is not on `PATH`, pass `--runvil /path/to/runvil`.

## Outputs

- `out/pilot-01/sft.jsonl` - Verified SFT records (`prompt`, `thinking`, `response`, metadata)
- `out/pilot-01/dpo.jsonl` - Verified DPO preference pairs (`prompt`, `chosen`, `rejected`, `rejected_reason`, metadata)
- `out/pilot-01/raw/<seed_id>.json` - Full structured episode output including blind-caller predictions, drafts, and compiler receipts
- `out/pilot-01/reviews/<seed_id>.md` - Side-by-side human review card with pass/reject checkboxes
- `out/pilot-01/journals/<seed_id>.sqlite` - Recorded Runvil journal for inspection and replay
