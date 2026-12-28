---
name: episode
title: Unified API Design Training Episode Generator
description: >-
  Generates one caller-first SFT and DPO training episode across Rust, C++,
  Python, and JavaScript using declarative Markdown sections, blind fresh
  readers, KV-cached design probes, sandbox verification, fact recording,
  and a fresh prose writer.
runvil: 0
max_tool_iterations: 12
uses: [mcp]
prompts: [fresh-reader.md]
args:
  type: object
  properties:
    seed_id:
      type: string
    repo:
      type: string
    repo_url:
      type: string
    commit:
      type: string
    license:
      type: string
    crate:
      type: string
    file_path:
      type: string
    language:
      type: string
      enum: [rust, python, javascript, cpp, c, go]
    module_format:
      type: string
      default: ""
    pythonpath:
      type: string
      default: ""
    test_paths:
      type: array
      items:
        type: string
      default: []
    public_surface:
      type: string
    private_impl:
      type: string
    callers_summary:
      type: string
  required:
    - seed_id
    - repo
    - repo_url
    - commit
    - license
    - crate
    - file_path
    - language
    - public_surface
    - private_impl
    - callers_summary
  additionalProperties: false
---

# API Design Training Episode Generator

This prompt generates one caller-first API design review episode for training
and evaluation datasets. It is meant to be read by engineers, not only run by
machines, so keep new notes here clear, plain, and easy to follow for readers
whose first language may not be English.

**How this prompt works**

1. `Design Task` writes a short, realistic caller brief from the public surface
   alone.
2. `Blind Readers` run two separate models with no access to the private
   implementation, so every guess is recorded honestly before looking inside.
3. `Probe Findings` fans out focused checks over the code, callers, and blind
   guesses, and `Dedupe Findings` merges repeats while keeping every distinct
   fact and quote.
4. `Draft Candidates` prepares competing options (`minimal_fix`,
   `keep_and_document`, and `over_abstract_contrast`), and `Verify In Sandbox`
   checks patches offline in Docker with no network access.
5. `Judge And Record Facts` reads the source, callers, findings, and clean
   receipts, records verified facts with exact quotes, and picks the verdict.
6. `Write Card` starts fresh with only those saved facts and quotes, turning
   them into clear prose without guessing or inventing new code.

**Guiding principles (what we measured and why)**

- **Separate fact gathering from writing.** Asking one call to verify facts,
  judge tradeoffs, and stay short made the model compress code into bugs. A
  fresh writer given only saved facts stays naturally focused and accurate.
- **Give the judge the real code and callers.** Asking a model to quote files
  it cannot see leads to guesses and broken snippets. Passing the source and
  callers directly removed broken-code defects across our pilot checks.
- **Prefer neutral, concrete checks over defect hunting.** Words like "report a
  defect" push small local models (30B-35B) to invent clever bugs. Neutral
  yes/no checks tied to a specific line keep answers grounded and honest.
- **Share one minimal toolset across parallel probes.** Many models render tool
  schemas before the system prompt, so changing tool names between workers
  breaks KV cache reuse. One identical generic toolset keeps cross-probe cache
  hits around 98-99% without priming the model with unrelated probes.
- **Keep prompts in Markdown and Lua small.** Store instructions and criteria
  in readable prose wrapped near 80 columns. Use `## Lib` helpers so sections
  only wire their tools and flow.
- **Hide internal debug text from models.** Keep raw Lua or harness error
  strings in debug files only. If a model sees an internal error string, it
  will faithfully repeat it on the training card.
- **Recover from length limits instead of losing episodes.** Retry `empty_reply`
  and `malformed_response` with a short nudge telling the model whether it ran
  out of reasoning space or truncated a tool call.

**How we keep outputs honest and aligned**

- **Blind first.** Fresh readers never see private code, tests, or history.
- **Silence beats guessing.** Probes should finish cleanly when nothing hurts
  a caller, and must never speculate about code outside the excerpt.
- **Verify fixes mechanically.** When a sandbox exists, `accept_fix` requires
  `gate_passed: true` on a test that fails before the edit and passes after.
- **Short negative rules.** Keep "do not" alignment rules brief and direct so
  models follow them reliably without drifting.
- **Never judge a design by a broken draft.** A bad compile attempt in one
  candidate does not mean the underlying API idea is wrong.
- **Grow this comment as we learn.** Whenever a small test proves a better
  pattern, record both the rule and the reason here.
- **Keep `Design Task` to one short 3-bullet system prompt.** Longer rules made
  smaller models drop backticks. Naming the exact forbidden guesses (undefined
  behavior, crashes, empty optionals, thread safety) stopped hallucinated
  failures across all 4 languages.
- **Match each step to the model that follows its rules.** In our 4-model by
  4-language `Design Task` test, `strong` (`Ornith-1.0-35B`) stayed clean on
  all 4 languages in 9.8s on average with zero hallucinated failures, while
  `fast` (`Nemotron`) dropped backticks on 3 of 4 languages.

---

## Design Probes

Each item below becomes one focused worker in `Probe Findings`. All workers
share the same `report_finding` and `done` tools and context prefix for KV
cache reuse, and each sees only its own criterion at the end.

1. `report_state`: Does reading, logging, checking emptiness, or iterating
   mutate, cache, or consume state so observing the object changes later
   behavior or breaks read-only or concurrent use?
2. `report_ownership`: Does a harmless local refactor (naming a temporary,
   reordering a check, returning by value instead of reference, passing a
   detached method, or mutating during iteration) break validity, lose
   ownership, or silently change the contract?
3. `report_hidden_cost`: Does the caller's path trigger hidden work (repeated
   evaluations, extra passes, scanning past a requested limit, unbounded
   searches, surprise allocations, or heavy compile or bundle weight) concealed
   by the surface?
4. `report_overloaded_label`: Does one name, type, flag, or option hide
   independent promises (single-pass vs reusable, handle-const vs
   element-const, borrowed vs owning, throwing vs returning an error), silent
   conversions, or surprising defaults?
5. `report_failure_retry`: Does failure, invalid input, timeout, or
   cancellation leave it unclear what already changed, what stays usable, and
   whether retrying is safe?
6. `report_surface_fit`: Does the interface force fragile multi-step sequences,
   split one policy across places, leak internal helpers, or add abstractions
   no concrete caller task needs?

## Language Profiles

Each bullet gives the offline sandbox verifier tool name in parentheses and the
test rules passed to `minimal_fix`. For `keep_design`, leave `test_code` and
`test_name` empty.

- `rust` (`verify_rust_patch`): Plain `#[test]` functions (not wrapped in
  `#[cfg(test)] mod ...`). Compile against both original and patched files;
  fail on the original by assertion or panic.
- `python` (`verify_python_patch`): Self-contained `pytest` file with no
  network access. Fail on the original by assertion or runtime error (not
  `ImportError` on a new symbol or docstring-only asserts).
- `javascript` (`verify_js_patch`): Node 22 built-ins (`node:test`,
  `node:assert/strict`) importing `./<file_path>` in the repo's module format,
  with no network access. Fail on the original by assertion or runtime error.
- `cpp` (`verify_cpp_patch`): Complete C++20 program with `int main()` returning
  `0` on success, compiled offline with `clang++ -std=c++20 -fuse-ld=lld
  -fsanitize=address,undefined` against Boost 1.93.0. Fail on the original by
  assertion, exception, or sanitizer error.
- `c` (`verify_c_patch`): Complete C11 program with `int main(void)` returning
  `0` on success, compiled offline with `clang -std=c11 -O0 -fuse-ld=lld
  -fsanitize=address,undefined`. Fail on the original by assertion, exit code,
  or sanitizer error.
- `go` (`verify_go_patch`): Go test file defining one or more `func TestADT...`
  functions in the package, run offline with `go test`. Fail on the original
  by assertion or runtime error (not a missing-symbol compile error).

## Shared Context

Module: `{{module_label}}` ({{language}})

**Task brief**

{{task_brief}}

**Blind reader predictions**

```json
{{predictions_json}}
```

**Real callers in this repository**

```{{language}}
{{callers_summary}}
```

**Full implementation**

```{{language}}
{{private_impl}}
```

## Design Task

* Use backticks for types, symbols, and method names.
* Put full signatures or multi-step call expressions in language-tagged fenced
  code blocks with connecting prose.
* Never claim undefined behavior, crashes, empty optionals, or thread safety
  unless the declarations state it.

```lua
messages:system(prose)
```

Using ONLY the public surface below, write a concise external-caller brief
using what is ALREADY exported (do not ask to add a new method, function, or
overload inside the module):

1. One routine real-world task for an external caller.
2. One failure, invalid-input, timeout, cancellation, lifetime, move,
   mutation, or retry scenario. If a doc comment already promises a guard,
   frame it as verifying that guarantee rather than claiming it crashes.
3. One plausible small requirement change callers might need next.

Module: `{{var.module_label}}` ({{args.language}})

```{{args.language}}
{{args.public_surface}}
```

Call `submit_task` once.

```lua
local lib = require("/Lib")
var.module_label = args.crate .. "/" .. args.file_path
var.verifier_name, var.test_rules = lib.profile(
  prompt.section("/Language Profiles", "list").items,
  args.language
)
var.has_verifier = (var.verifier_name ~= "none")

messages:user(prose)

lib.offer_tool("submit_task", "Save the three-part caller brief.", {
  routine_task = "External-caller task using only exported APIs.",
  failure_scenario = "Concrete failure, close, cancel, or retry scenario.",
  policy_change = "One small requirement change callers might need next.",
}, function(a)
  var.task = a
  var.task_brief =
    "**Routine:** " .. a.routine_task
    .. "\n\n**Failure:** " .. a.failure_scenario
    .. "\n\n**Hypothetical next change:** " .. a.policy_change
  return "ok"
end, { stop = true })

lib.loop_with_retry("strong", 4096, 8192, 2)
if not var.task then error("submit_task produced no task brief") end
```

## Blind Readers

```lua
local lib = require("/Lib")
local readers = lib.parse_items(prompt.section("Lenses", "list").items)
local predictions = lib.decode_results(tasks.fanout("RunReader", readers), readers, function(e, item)
  e.lens = item.text
  e.reader_role = item.name
  return e
end)

if #predictions == 0 then error("no blind reader predictions returned") end
var.predictions = predictions
var.predictions_json = json.encode(predictions)
store.write("predictions.json", var.predictions_json)
```

### Lenses

- `creative`: Routine caller trying to finish cleanly and safely from the
  public surface and docs alone.
- `fast`: Cautious systems caller checking failure, cancellation, lifetime,
  mutation, defaults, exceptions, and retry safety.

### RunReader

```lua
return execute("fresh-reader.md", {
  language = args.language,
  module_label = var.module_label,
  public_surface = args.public_surface,
  task_brief = var.task_brief,
  reader_lens = item.text,
  role = item.name,
})
```

## Probe Findings

```lua
local lib = require("/Lib")
var.shared_context = lib.fill(prompt.section("/Shared Context"), {
  module_label = var.module_label,
  language = args.language,
  task_brief = var.task_brief,
  predictions_json = var.predictions_json,
  callers_summary = args.callers_summary,
  private_impl = args.private_impl,
})

local probes = lib.parse_items(prompt.section("/Design Probes", "list").items)
local findings = json.array()
for i, r in ipairs(tasks.fanout("RunProbe", probes)) do
  local ok, list = pcall(json.decode, r.ok and r.text or "")
  if ok and type(list) == "table" then
    for _, f in ipairs(list) do
      f.probe = f.probe or probes[i].name
      findings[#findings + 1] = f
    end
  end
end

var.raw_findings = findings
var.raw_findings_json = json.encode(findings)
var.findings = findings
var.findings_json = var.raw_findings_json
store.write("raw_findings.json", var.raw_findings_json)
log("probes: " .. #findings .. " raw finding(s)")
```

### RunProbe

**Active probe (`{{item.name}}`):** {{item.text}}

Record only concrete caller-visible findings matching this probe (at most 2),
with exact quoted source evidence. Call `report_finding` and `done` together
when you have findings, or call `done` immediately if nothing applies.

```lua
local lib = require("/Lib")
messages:system(prompt.section("System"))
messages:user(var.shared_context)
messages:user(prose)

local found = json.array()
local report = lib.tool(
  "report_finding",
  "Record one concrete finding matching the active probe.",
  {
    evidence = "Why it triggers the probe, with a quoted decisive line.",
    line = "Approximate line number or symbol location.",
  },
  function(a)
    a.probe = item.name
    found[#found + 1] = a
    return "recorded"
  end
)
local done = lib.tool("done", "Finish this probe cleanly.", {}, function()
  return "ok"
end, { stop = true })

tools.offer({ report, done })
local ok, err = pcall(lib.loop_with_retry, "strong", 4096, 8192, 1)
if not ok then log("probe " .. item.name .. " failed: " .. tostring(err)) end
return json.encode(found)
```

#### System

You run one focused API design probe against the supplied module, callers, and
blind reader predictions.

- Do not invent findings to use `report_finding`; call `done` when clean.
- Do not guess unseen implementation bodies outside the excerpt.
- Do not report issues belonging to a different probe than the one asked.

Think briefly (at most 3 short bullets).

## Dedupe Findings

Merge overlapping findings below into one clean list. Combine entries for the
same root issue while preserving every distinct fact, symbol, line number, and
verbatim quote. Call `keep_finding` once per distinct item, then call `done`.

**Raw probe findings**

```json
{{var.raw_findings_json}}
```

```lua
local lib = require("/Lib")
if #var.raw_findings > 1 then
  local deduped = json.array()
  messages:system(prompt.section("System"))
  messages:user(prose)

  local keep = lib.tool(
    "keep_finding",
    "Keep one distinct finding preserving every fact and verbatim quote.",
    {
      probes = "Comma-separated probe names merged into this item.",
      evidence = "Merged factual evidence and verbatim quotes.",
      line = "Line numbers or symbol locations.",
    },
    function(a)
      deduped[#deduped + 1] = a
      return "kept #" .. #deduped
    end
  )
  local done = lib.tool("done", "Finish deduplicating.", {}, function()
    if #deduped == 0 then return nil, "call keep_finding first" end
    return "ok"
  end, { stop = true })

  tools.offer({ keep, done })
  local ok = pcall(lib.loop_with_retry, "strong", 4096, 8192, 1)
  if ok and #deduped > 0 then
    var.findings = deduped
    var.findings_json = json.encode(deduped)
    log("deduped " .. #var.raw_findings .. " -> " .. #deduped)
  end
end
var.defect_found = (#var.findings > 0)
store.write("findings.json", var.findings_json)
```

### System

You deduplicate API design findings strictly from the JSON supplied. Never
invent new claims and never drop any distinct fact, symbol, error code, or
verbatim quote when merging.

## Draft Candidates

```lua
local lib = require("/Lib")
local roles = {
  minimal_fix = "default",
  keep_and_document = "fast",
  over_abstract_contrast = "creative",
}
local strategies = {}
for _, s in ipairs(lib.parse_items(prompt.section("Strategies", "list").items)) do
  if var.defect_found or s.name ~= "minimal_fix" then
    strategies[#strategies + 1] = {
      id = s.name,
      role = s.text,
      model_role = roles[s.name] or "default",
    }
  end
end

local drafts = lib.decode_results(tasks.fanout("RunDrafter", strategies), strategies, function(d, item)
  d.strategy_id = item.id
  d.model_role = item.model_role
  return d
end)

var.drafts = drafts
store.write("drafts.json", json.encode(drafts))
```

### Strategies

- `minimal_fix`: Propose the smallest caller-first fix preventing a reported
  finding. When a verifier is enabled, apply targeted edits with
  `replace_in_file` (preserving indentation) and supply a runtime test.
- `keep_and_document`: Make the strongest honest case for keeping the existing
  interface unchanged (or clarifying docs alone). Show how callers stay safe
  and what stays unpromised.
- `over_abstract_contrast`: Propose a compact over-engineered redesign adding
  2 to 4 unnecessary helper types, wrappers, or builders. Text only: show one
  15-to-30-line snippet (never paste the original file).

### RunDrafter

**Probe findings**

```json
{{var.findings_json}}
```

**Strategy (`{{item.id}}`)**

{{item.role}}

**Language verification rules**

{{var.test_rules}}

Call `submit_draft` once.

```lua
local lib = require("/Lib")
local allow_edit = (var.has_verifier and item.id == "minimal_fix")
local first_max = allow_edit and 24576 or 12288
local retry_max = allow_edit and 24576 or 20480

messages:system(prompt.section("System"))
messages:user(var.shared_context)
messages:user(prose)

local content = args.private_impl
local edits = 0

local replace = lib.tool(
  "replace_in_file",
  "Replace one exact unique substring in the target file.",
  {
    old_string = "Exact verbatim text matching once.",
    new_string = "Replacement text.",
  },
  function(a)
    local first, last = content:find(a.old_string, 1, true)
    if not first then return nil, "old_string not found; copy verbatim" end
    if content:find(a.old_string, last + 1, true) then
      return nil, "old_string matched more than once; add context"
    end
    content = content:sub(1, first - 1) .. a.new_string .. content:sub(last + 1)
    edits = edits + 1
    return "replaced #" .. edits
  end
)

local submit = lib.tool(
  "submit_draft",
  "Submit one candidate fix or keep_design argument.",
  {
    kind = { type = "string", enum = { "fix", "keep_design" } },
    title = "string",
    thinking = "string",
    response = "string",
    test_code = "string",
    test_name = "string",
  },
  function(a)
    if allow_edit and a.kind == "fix" then
      if edits == 0 then return nil, "call replace_in_file first" end
      a.modified_content = content
    else
      a.modified_content = ""
      if not allow_edit and var.has_verifier and a.kind == "fix" then
        a.kind = "keep_design"
      end
    end
    return json.encode(a)
  end,
  { stop = true }
)

tools.offer(allow_edit and { replace, submit } or submit)
local ok, res = pcall(
  lib.loop_with_retry,
  item.model_role or "default",
  first_max,
  retry_max,
  2
)
if not ok then
  return json.encode({ kind = "worker_error", response = "", error = tostring(res) })
end
return res
```

#### System

You draft concise, caller-first API design candidates grounded in quoted
evidence. Think briefly (at most 5 short bullets) and call the required tool.

## Verify In Sandbox

```lua
local drafts = var.drafts
local verifier = var.has_verifier and mcp:tool("adt-sandbox", var.verifier_name) or nil
for _, d in ipairs(drafts) do
  if not var.has_verifier then
    d.receipt = { ok = true, gate_passed = false, gate_reason = "no_verifier_for_language" }
  elseif d.kind == "fix" and #(d.modified_content or "") > 0 and #(d.test_code or "") > 0 then
    local ok, raw = pcall(tools.call, verifier, {
      seed_id = args.seed_id,
      modified_content = d.modified_content,
      test_code = d.test_code,
      test_name = d.test_name or "",
    })
    local dec_ok, rec = pcall(json.decode, raw or "")
    d.receipt = (ok and dec_ok and type(rec) == "table")
      and rec
      or { ok = false, gate_passed = false, gate_reason = "mcp_call_error", raw = tostring(raw) }
  else
    d.receipt = { ok = true, gate_passed = false, gate_reason = "not_a_patch" }
  end
end
var.verified_drafts = drafts
store.write("verified_drafts.json", json.encode(drafts))
```

## Judge And Record Facts

Module: `{{var.module_label}}` ({{args.language}}, license: {{args.license}},
commit: {{args.commit}}, verifier: {{var.verifier_name}})

**Probe findings**

```json
{{var.findings_json}}
```

**Candidate drafts and verification receipts**

```json
{{var.drafts_summary_json}}
```

First call `record_fact` once per decisive, caller-relevant fact (typically
4 to 6 sharp facts — skip trivia — with exact verbatim quotes when code,
overloads, or error strings matter). Then call `submit_verdict` once.

```lua
local lib = require("/Lib")
local summary, by_id = lib.summarize_drafts(var.verified_drafts)
var.drafts_summary = summary
var.drafts_summary_json = json.encode(summary)
var.drafts_by_id = by_id

local facts = json.array()
messages:system(prompt.section("System"))
messages:user(var.shared_context)
messages:user(prose)

local record_fact = lib.tool(
  "record_fact",
  "Record one verified fact with an optional verbatim source quote.",
  {
    sentence = "One plain-English factual sentence.",
    quote = "Verbatim 1-to-5-line quote from source/callers, or empty string.",
  },
  function(a)
    facts[#facts + 1] = a
    return "fact #" .. #facts
  end
)
local submit = lib.tool(
  "submit_verdict",
  "Record decision, chosen/rejected IDs, reason, prompt, and 3 booleans.",
  {
    decision = { type = "string", enum = { "accept_fix", "accept_keep_design", "drop" } },
    chosen_strategy_id = "string",
    rejected_strategy_id = "string",
    judge_notes = "string",
    rejected_reason = "string",
    training_prompt = "string",
    chosen_thinking = "string",
    evidence_grounded = { type = "boolean" },
    caller_first = { type = "boolean" },
    no_over_engineering = { type = "boolean" },
  },
  function(a)
    var.verdict = a
    return "ok"
  end,
  { stop = true }
)

tools.offer({ record_fact, submit })
lib.loop_with_retry("default", 12288, 16384, 2)
if not var.verdict then error("submit_verdict produced no verdict") end

var.facts = facts
var.facts_json = json.encode(facts)
store.write("facts.json", var.facts_json)

local chosen = by_id[var.verdict.chosen_strategy_id]
local rejected = by_id[var.verdict.rejected_strategy_id]
var.verdict.dpo_rejected = (rejected and rejected.response) or ""
if var.verdict.decision == "accept_fix" and chosen and #(chosen.modified_content or "") > 0 then
  var.verdict.chosen_modified_content = chosen.modified_content
end
if var.has_verifier and var.verdict.decision == "accept_fix"
   and not (chosen and chosen.receipt and chosen.receipt.gate_passed) then
  var.verdict.decision = "drop"
  var.verdict.judge_notes = "[auto-dropped: unverified fix] " .. (var.verdict.judge_notes or "")
end

var.decision_label = var.verdict.decision
var.chosen_draft_response = (chosen and chosen.response) or ""
var.chosen_receipt_json = json.encode(lib.clean_receipt(chosen and chosen.receipt))
```

### System

You are a principal library author judging API design review episodes. First
record verified caller-relevant facts with `record_fact`, then call
`submit_verdict`.

- Never choose `accept_fix` when a verifier ran unless `gate_passed: true`.
- Never reject a good design purely because a draft patch hit a compile or
  harness error; judge the design on caller merits and do not cite internal
  harness failures as design arguments.
- Choose `accept_keep_design` when no concrete finding hurts callers or every
  fix costs more than the harm prevented; choose `drop` when evidence is weak.
- Cover every task requirement in `record_fact` so the writer never drops one.

## Write Card

Turn the verified facts below into one clear Step 4 answer (`chosen_response`).
Use ONLY these facts, quotes, and receipt; never invent new source claims.

**Decision:** `{{var.decision_label}}`

**Task brief**

{{var.task_brief}}

**Verified facts and verbatim quotes**

```json
{{var.facts_json}}
```

**Verification receipt**

```json
{{var.chosen_receipt_json}}
```

**Winning draft (for optional caller snippet reference)**

{{var.chosen_draft_response}}

Call `submit_card` once.

```lua
local lib = require("/Lib")
if var.verdict.decision == "drop" then
  var.verdict.chosen_response = ""
else
  messages:system(prompt.section("System"))
  messages:user(prose)
  lib.offer_tool("submit_card", "Submit the finished Step 4 answer.", {
    chosen_response = "Final answer written strictly from the recorded facts.",
  }, function(a)
    var.verdict.chosen_response = a.chosen_response
    return "ok"
  end, { stop = true })
  lib.loop_with_retry("default", 12288, 16384, 2)
end

lib.score(var.verdict, var.verified_drafts, var.drafts_by_id, var.has_verifier)

return json.encode({
  seed_id = args.seed_id,
  repo = args.repo,
  repo_url = args.repo_url,
  commit = args.commit,
  license = args.license,
  crate = args.crate,
  file_path = args.file_path,
  language = args.language,
  compiled_verified = var.has_verifier,
  task = var.task,
  predictions = var.predictions,
  findings = var.findings,
  facts = var.facts,
  drafts = var.drafts_summary,
  verdict = var.verdict,
})
```

### System

You write clean, smooth API design answers strictly from the supplied recorded
facts and verbatim quotes. Copy every supplied quote untouched in a fenced code
block. Backtick individual symbols (1-2 short identifiers inline); put full
signatures and multi-token call expressions in fenced code blocks. Never use
internal strategy slugs or bare "Candidate 2/3". Never claim "Verification
confirms" when no sandbox test ran.

## Lib

```lua
local M = {}

--- Build an ad-hoc tool from compact property specs.
--- A string value becomes { type = "string", description = val }
--- (or plain { type = "string" } when val == "string").
function M.tool(name, description, props, handler, opts)
  opts = opts or {}
  local properties, required = {}, {}
  for k, v in pairs(props or {}) do
    if type(v) == "string" then
      properties[k] = (v == "string") and { type = "string" } or { type = "string", description = v }
    else
      properties[k] = v
    end
    required[#required + 1] = k
  end
  table.sort(required)
  return tools.adhoc({
    name = name,
    description = description,
    parameters = {
      type = "object",
      properties = properties,
      required = required,
      additionalProperties = false,
    },
    stop = opts.stop or false,
  }, handler)
end

--- Build and immediately offer one ad-hoc tool.
function M.offer_tool(name, description, props, handler, opts)
  local t = M.tool(name, description, props, handler, opts)
  tools.offer(t)
  return t
end

--- Parse "`name`: text" items from a list section's items table.
function M.parse_items(items)
  local out = {}
  for _, raw in ipairs(items) do
    local name, text = raw:match("^`([^`]+)`:%s*(.+)$")
    if name and text then out[#out + 1] = { name = name, text = text } end
  end
  return out
end

--- Look up verifier name and test rules from Language Profiles bullets.
function M.profile(items, lang)
  for _, raw in ipairs(items) do
    local name, verifier, rules = raw:match("^`([^`]+)`%s*%(`([^`]+)`%):%s*(.+)$")
    if name == lang then return verifier, rules end
  end
  return "none", ""
end

--- Decode JSON objects from tasks.fanout results and attach fields via tag.
function M.decode_results(results, items, tag)
  local out = json.array()
  for i, r in ipairs(results) do
    local ok, decoded = pcall(json.decode, r.ok and r.text or "")
    local entry = (ok and type(decoded) == "table") and decoded or nil
    if entry then
      out[#out + 1] = tag and tag(entry, items[i]) or entry
    end
  end
  return out
end

--- Copy a receipt without internal debug `raw` error strings.
function M.clean_receipt(receipt)
  local clean = {}
  for k, v in pairs(receipt or {}) do
    if k ~= "raw" then clean[k] = v end
  end
  return clean
end

--- Summarize verified drafts for the Judge without full modified files.
function M.summarize_drafts(drafts)
  local summary, by_id = json.array(), {}
  for _, d in ipairs(drafts) do
    by_id[d.strategy_id] = d
    summary[#summary + 1] = {
      strategy_id = d.strategy_id,
      kind = d.kind,
      title = d.title or "",
      thinking = d.thinking or "",
      response = d.response or "",
      test_name = d.test_name or "",
      receipt = M.clean_receipt(d.receipt),
    }
  end
  return summary, by_id
end

--- Compute the 5-axis quality breakdown (0..5) on verdict in place.
function M.score(verdict, drafts, by_id, has_verifier)
  local chosen = by_id[verdict.chosen_strategy_id]
  local any_ran = false
  for _, d in ipairs(drafts) do
    local r = d.receipt
    if r and r.ok and r.gate_reason ~= "not_a_patch"
       and r.gate_reason ~= "no_verifier_for_language" then
      any_ran = true
    end
  end
  local verified = has_verifier and (
    (verdict.decision == "accept_fix" and chosen and chosen.receipt
     and chosen.receipt.gate_passed == true)
    or (verdict.decision == "accept_keep_design" and any_ran)
  ) or false
  local bd = {
    evidence_grounded = (verdict.evidence_grounded == true),
    caller_first = (verdict.caller_first == true),
    no_over_engineering = (verdict.no_over_engineering == true),
    verified_check = verified,
    strong_contrast = (#(verdict.dpo_rejected or "") >= 80
      and verdict.dpo_rejected ~= verdict.chosen_response),
  }
  local total = 0
  if verdict.decision ~= "drop" then
    for _, v in pairs(bd) do if v then total = total + 1 end end
  end
  verdict.quality_breakdown = bd
  verdict.quality_score = total
end

--- Replace {{key}} placeholders in a Markdown template section.
function M.fill(tmpl, values)
  return (tmpl:gsub("{{([%w_]+)}}", function(k)
    local v = values[k]
    return (v == nil) and "" or tostring(v)
  end))
end

--- Retry models.loop on empty_reply / malformed_response with nudges.
function M.loop_with_retry(role, first_max, retry_max, max_retries)
  local limit = max_retries or 2
  for attempt = 0, limit do
    local cap = (attempt == 0) and first_max or retry_max
    local ok, res = pcall(models.loop, models.get(role, { max_tokens = cap }))
    if ok then return res end
    local code = (type(res) == "table" and res.code) or ""
    local reason = (type(res) == "table" and res.finish_reason) or ""
    if not (code == "empty_reply" or code == "malformed_response")
       or attempt >= limit then
      error(res)
    end
    log("retrying " .. role .. " #" .. (attempt + 1) .. " (" .. code .. ")")
    if code == "empty_reply" and reason == "length" then
      messages:user("Token limit hit in reasoning. Think briefly and call the tool now.")
    elseif code == "malformed_response" then
      messages:user("Tool call truncated. Shorten fields and call the tool once.")
    else
      messages:user("No tool call returned. Call the required tool now.")
    end
  end
end

return M
```
