# api-design-training

Pipeline for generating compiler-verified API design training data (SFT and DPO) and reproducible benchmark episodes across C, C++, Rust, Go, Python, and JavaScript, grounded in information-asymmetric caller testing.

## How it works

All six languages run through one unified Runvil orchestrator (`prompts/episode.md`):

1. **Design Task (`creative`):** Writes a realistic 3-part caller brief strictly from the public surface (no requests to add new methods inside the module).
2. **Blind Readers (`small` and `fast`):** Two isolated readers via `prompts/fresh-reader.md` see only public declarations and docs, recording exact calls, recovery assumptions, and hesitations before looking inside.
3. **Probe Findings (`creative`):** Fans out 11 neutral single-clause checks from the API design rulebook plus 1 language-specific probe over the focused code, sharing one identical `submit_check` toolset for high KV cache reuse. Only `yes` answers move forward.
4. **Dedupe Findings (`small`):** Merges overlapping `yes` answers while preserving every distinct fact and verbatim quote.
5. **Draft Candidates (`default`, `fast`, `small`):** Drafts `minimal_fix` (editing the untouched full file via `replace_in_file` when findings exist), `keep_and_document`, and a plausible `over_abstract_contrast`.
6. **Verify In Sandbox (`adt-sandbox` MCP):** Runs every fix patch offline in Docker (`--network=none`) to verify fail-before, pass-after, and regressions across all six languages.
7. **Judge And Record Facts (`creative`):** Reads the code, callers, findings, and clean receipts, records 4-6 decisive facts with verbatim quotes via `record_fact`, and chooses `accept_fix`, `accept_keep_design`, or `drop`.
8. **Write Card (`creative`):** Starts fresh with only the saved facts and quotes, writing clean prose with no raw JSON or internal slugs.
9. **Card Gate (`scripts/gate_cards.py`):** Runs 3 blind card-following checks per rendered card and keeps only majority `yes_keep` pairs via `--gate-summary`.

## Models and provenance

Published dataset runs use permissively licensed open-weight models and permissive repositories (`MIT`, `Apache-2.0`, `BSD-2-Clause`, `BSD-3-Clause`, `BSL-1.0`, `ISC`, `Unlicense`), with repo URL, commit SHA, and license recorded on every seed:

- `creative`: `unsloth/unsloth/Ornith-1.5-122B-GGUF` (MIT, local GPUs 2+3) - `Design Task`, `Design Probes`, `Judge And Record Facts`, `Write Card`, and `gate_cards.py`
- `small`: `unsloth/unsloth/gemma-4-26B-A4B-it-GGUF` (Apache-2.0, local GPU 1) - `Blind Readers` slot 1, `Dedupe Findings`, and `over_abstract_contrast`
- `fast`: `unsloth/unsloth/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-GGUF` (OpenMDW-1.1, local GPU 0) - `Blind Readers` slot 2 and `keep_and_document`
- `default`: `runpod/deepseek-v4-flash` (self-hosted RunPod) - `minimal_fix` drafting via `replace_in_file`

Note: `prompts/runvil.toml` also binds `strong` to `deepseek/deepseek-flash` solely for fast local prompt experiments; published dataset runs do not call it.

## Layout

- `prompts/` - Runvil workspace (`runvil.toml`, `design-rules.md`, `fresh-reader.md`, `audit-card.md`, `episode.md`)
- `manifests/` - Pinned 40-char SHA manifests (`corpus-sources.json`, `c-pilot-01.json`, `cpp-pilot-01.json`, `go-pilot-01.json`, `python-pilot-01.json`, `js-pilot-01.json`)
- `scripts/extract_*.py` - Seed extractors for Rust, C++, C, Go, Python, JavaScript, linter fixtures (`extract_linter_fixtures.py`), and pre-fix bug commits (`extract_prefix_commits.py`)
- `scripts/build_corpus_240.py` - Builds a balanced 240-seed corpus (20 good + 20 bad per language) into gitignored `seeds/corpus-240/`
- `scripts/focus_seeds.py` - Builds three-tier nested crops (`full`, `mid`, `small`, plus `meta.json`) once at collection time into gitignored `seeds/corpus-240-tiered/`
- `scripts/sandbox_mcp.py` - Zero-dependency stdio MCP server exposing offline Docker verifiers for all six languages (`verify_rust_patch`, `verify_cpp_patch`, `verify_c_patch`, `verify_go_patch`, `verify_python_patch`, `verify_js_patch`)
- `scripts/run_pilot.py` - Resumable batch runner with SQLite journaling, leak-free `sft.jsonl`/`dpo.jsonl` export, review cards, `--min-quality`, and `--gate-summary` filtering
- `scripts/gate_cards.py` - 3-trial blind card-following majority gate (`PASS` vs `FLAGGED`)
- `scripts/export_dataset.py` - Validates and bundles open-weight `PASS` rows into `dist/train_sft.jsonl`, `dist/train_dpo.jsonl`, and a dataset card
- `scripts/score_panel.py` - Multi-model blind evaluation panel runner
- `docker/` - Offline sandbox Dockerfiles (`rust-sandbox`, `cpp-sandbox`, `go-sandbox`, `python-sandbox`, `js-sandbox`)
- `METHODOLOGY.md` - Episode protocol, three-tier cropping, 5-axis rubric, and calibration workflow

## Quickstart

Build the offline Docker images once:

```sh
docker build -t adt-rust-sandbox:latest docker/rust-sandbox
docker build -t adt-cpp-sandbox:latest docker/cpp-sandbox
docker build -t adt-go-sandbox:latest docker/go-sandbox
docker build -t adt-python-sandbox:latest docker/python-sandbox
docker build -t adt-js-sandbox:latest docker/js-sandbox
```

Validate the Runvil workspace offline:

```sh
runvil run --check --workspace prompts episode.md
```

Run a batch, gate the cards, and rebuild filtered JSONL exports:

```sh
python scripts/run_pilot.py --seeds seeds/pilot-cpp --out out/cpp-run --jobs 2
python scripts/gate_cards.py --cards out/cpp-run/reviews --out out/cpp-run-gate --trials 3 --jobs 4
python scripts/run_pilot.py --seeds seeds/pilot-cpp --out out/cpp-run --gate-summary out/cpp-run-gate/gate_summary.json --limit 0
```

## Outputs

- `out/<run>/sft.jsonl` - Leak-free SFT rows (`prompt` with real task + focused code, clean `thinking` trace, `response`, `metadata`)
- `out/<run>/dpo.jsonl` - Preference pairs (`prompt`, `chosen`, `rejected`, `rejected_reason`, `metadata`)
- `out/<run>/raw/<seed_id>.json` - Full structured episode output including blind predictions, findings, facts, drafts, and compiler receipts
- `out/<run>/reviews/<seed_id>.md` - 1-minute human review card with collapsed `<details>` SFT thinking trace and pass/reject checkboxes
- `out/<run>/journals/<seed_id>.sqlite` - Recorded Runvil journal for inspection and replay
- `out/<run>/run_meta.json` - Run provenance (UTC timestamp, repo commit, model bindings, Docker images, decision counts)
