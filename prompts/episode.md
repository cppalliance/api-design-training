---
name: episode
title: Unified API Design Training Episode Generator
description: Generates one caller-first SFT and DPO training episode across Rust, C++, Python, and JavaScript using declarative Markdown sections, a clean Lua helper library, blind fresh readers, one-tool-per-worker design probes, sandbox verification, fact recording, and a fresh prose writer.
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
      enum: [rust, python, javascript, cpp]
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
  required: [seed_id, repo, repo_url, commit, license, crate, file_path, language, public_surface, private_impl, callers_summary]
  additionalProperties: false
---

# API Design Training Episode Generator

## Design Probes

Each numbered bullet becomes one focused worker in `Probe Findings`. Every worker shares the exact same `report_finding` + `done` toolset and context prefix for KV cache reuse, and receives only its own single probe criterion at the end of the prompt. Grounded in caller-first design principles: make the common safe path shortest, prevent mistakes through the interface, give each decision one owner, make results compose across retries/restarts, and promise only what callers need.

1. `report_state`: Call this when reading, logging, checking emptiness, or iterating mutates, caches, or consumes state so observing the object changes later behavior or breaks read-only or concurrent use.
2. `report_ownership`: Call this when a harmless local refactor (naming a temporary, reordering a check, returning by value instead of reference, passing a detached method, or mutating during iteration) breaks validity, loses ownership, or silently changes the contract.
3. `report_hidden_cost`: Call this when the caller's path triggers hidden work (repeated evaluations, extra passes, scanning past a requested limit, unbounded searches, surprise allocations, or heavy compile or bundle weight) concealed by the surface.
4. `report_overloaded_label`: Call this when one name, type, flag, or option hides independent promises (single-pass vs reusable, handle-const vs element-const, borrowed vs owning, throwing vs returning an error), silent conversions, or surprising defaults.
5. `report_failure_retry`: Call this when failure, invalid input, timeout, or cancellation leaves it unclear what already changed, what stays usable, and whether retrying is safe.
6. `report_surface_fit`: Call this when the interface forces callers through a fragile multi-step sequence, splits one policy across places, leaks internal helpers, or adds abstractions no concrete caller task needs.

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

Using ONLY the public surface below, write a concise, realistic external-caller brief using what is ALREADY exported (do not ask to add a new method, function, or overload inside the module):

1. One routine real-world task for an external caller.
2. One failure, invalid-input, timeout, cancellation, lifetime, move, mutation, or retry scenario.
3. One plausible small requirement change callers might need next.

Format code cleanly: put backticks around individual type, symbol, or method names (one or two short identifiers inline), and put full signatures or multi-step call expressions in language-tagged fenced code blocks with connecting prose.

Module: `{{var.module_label}}` ({{args.language}})

```{{args.language}}
{{args.public_surface}}
```

Call `submit_task` once.

```lua
local lib = require("/Lib")
var.seed_id = args.seed_id
var.module_label = args.crate .. "/" .. args.file_path
var.verifier_name = prompt.section("/Language Profiles/" .. args.language .. "/Verifier"):gsub("^%s+", ""):gsub("%s+$", "")
var.test_rules = prompt.section("/Language Profiles/" .. args.language .. "/Test Rules")
var.has_verifier = (var.verifier_name ~= "none")

messages:system(prompt.section("System"))
messages:user(prose)

lib.offer_tool("submit_task", "Save the three-part external-caller task brief for blind fresh readers.", {
  routine_task = "One routine external-caller task using only exported APIs, with clean backticks and fenced code for full signatures or call chains.",
  failure_scenario = "One concrete failure, invalid-input, close, cancel, lifetime, move, mutation, or retry scenario (no invented unexported calls).",
  policy_change = "One plausible small requirement change callers might need next (never 'None').",
}, function(a)
  var.task = a
  var.task_brief =
    "**Routine:** " .. a.routine_task .. "\n\n"
    .. "**Failure:** " .. a.failure_scenario .. "\n\n"
    .. "**Hypothetical next change:** " .. a.policy_change
  return "ok"
end, { stop = true })

lib.loop_with_retry("fast", 4096, 8192, 2)
if not var.task then error("submit_task produced no task brief") end
log("task brief ready for " .. var.seed_id)
```

### System

You craft concrete, realistic external-caller tasks strictly from public declarations and doc comments.

## Blind Readers

```lua
local lib = require("/Lib")
local readers = lib.parse_items(prompt.section("Lenses", "list").items)
local predictions = json.array()

for i, r in ipairs(tasks.fanout("RunReader", readers)) do
  if r.ok and r.text and r.text ~= "" then
    local ok, decoded = pcall(json.decode, r.text)
    local entry = (ok and type(decoded) == "table") and decoded or { raw = r.text }
    entry.lens = readers[i].text
    entry.reader_role = readers[i].name
    predictions[#predictions + 1] = entry
  end
end

if #predictions == 0 then error("no blind reader predictions returned") end
var.predictions = predictions
var.predictions_json = json.encode(predictions)
store.write("predictions.json", var.predictions_json)
log("collected " .. tostring(#predictions) .. " blind reader predictions")
```

### Lenses

- `creative`: Routine caller trying to finish cleanly and safely from the public surface and docs alone.
- `fast`: Cautious systems caller checking failure, cancellation, lifetime, mutation, defaults, exceptions, and retry safety.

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
var.probes = probes
local findings = json.array()
for i, r in ipairs(tasks.fanout("RunProbe", probes)) do
  if r.ok and r.text and r.text ~= "" then
    local ok, decoded = pcall(json.decode, r.text)
    if ok and type(decoded) == "table" then
      for _, f in ipairs(decoded) do
        if not f.probe then f.probe = probes[i].name end
        findings[#findings + 1] = f
      end
    end
  end
end

var.raw_findings = findings
var.raw_findings_json = json.encode(findings)
var.findings = findings
var.findings_json = var.raw_findings_json
var.defect_found = (#findings > 0)
store.write("raw_findings.json", var.raw_findings_json)
log("probes complete: " .. tostring(#findings) .. " raw finding(s) across " .. tostring(#probes) .. " probes")
```

### RunProbe

**Active probe (`{{item.name}}`):** {{item.text}}

Record only concrete caller-visible findings matching this single probe (at most 2), with exact quoted source evidence. Call `report_finding` and `done` together in the same turn when you have findings, or call `done` immediately if nothing applies.

```lua
local lib = require("/Lib")
messages:system(prompt.section("System"))
messages:user(var.shared_context)
messages:user(prose)

-- Identical minimal toolset on every worker gives ~99% cross-probe KV cache reuse with zero unrelated tool priming.
local found = json.array()
local report = lib.tool(
  "report_finding",
  "Record one concrete caller-visible finding matching the active probe, with exact quoted source evidence.",
  {
    evidence = "Why the interface triggers the active probe, naming the symbol and quoting the decisive line.",
    line = "Approximate line number or symbol location.",
  },
  function(a)
    a.probe = item.name
    found[#found + 1] = a
    return "recorded"
  end
)
local done = lib.tool("done", "Finish this probe cleanly with zero or more recorded findings.", {}, function()
  return "ok"
end, { stop = true })

tools.offer({ report, done })
local ok, err = pcall(lib.loop_with_retry, "strong", 4096, 8192, 1)
if not ok then
  log("probe " .. item.name .. " failed: " .. tostring(err))
end
return json.encode(found)
```

#### System

You run one focused API design probe against the supplied module, callers, and blind reader predictions.

- Do not invent findings just to use `report_finding`; call `done` immediately when nothing clearly hurts a caller.
- Do not guess unseen implementation bodies or assert behavior not visible in the excerpt.
- Do not report issues belonging to a different probe than the active one asked.

Think briefly (at most 3 short bullets).

## Dedupe Findings

Merge overlapping probe findings below into a clean, deduplicated list. Combine entries that describe the same root issue, while **preserving every single distinct fact, symbol, line number, and verbatim quote**. Call `keep_finding` once per distinct finding, then call `done` (call them together if convenient).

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
    "Keep one distinct, deduplicated finding. When merging overlapping entries, preserve every distinct fact, symbol, line number, and verbatim quote.",
    {
      probes = "Comma-separated probe names merged into this finding.",
      evidence = "Merged factual evidence preserving every distinct detail and verbatim source quote.",
      line = "Line numbers or symbol locations.",
    },
    function(a)
      deduped[#deduped + 1] = a
      return "kept #" .. tostring(#deduped)
    end
  )
  local done = lib.tool("done", "Finish deduplicating findings after calling keep_finding at least once.", {}, function()
    if #deduped == 0 then
      return nil, "call keep_finding for each distinct finding before calling done"
    end
    return "ok"
  end, { stop = true })
  tools.offer({ keep, done })
  local ok, err = pcall(lib.loop_with_retry, "strong", 4096, 8192, 1)
  if ok and #deduped > 0 then
    var.findings = deduped
    var.findings_json = json.encode(deduped)
    log("deduped " .. tostring(#var.raw_findings) .. " raw findings -> " .. tostring(#deduped) .. " distinct finding(s)")
  else
    log("dedupe skipped or empty (" .. tostring(err) .. "); keeping raw findings")
  end
end
var.defect_found = (#var.findings > 0)
store.write("findings.json", var.findings_json)
```

### System

You deduplicate overlapping API design findings strictly from the JSON supplied. Never invent new claims and never drop any distinct fact, symbol, error code, or verbatim quote when merging.

## Draft Candidates

```lua
local lib = require("/Lib")
local strategy_roles = {
  minimal_fix = "default",
  keep_and_document = "fast",
  over_abstract_contrast = "creative",
}
local strategies = {}
for _, s in ipairs(lib.parse_items(prompt.section("Strategies", "list").items)) do
  if var.defect_found or s.name ~= "minimal_fix" then
    strategies[#strategies + 1] = { id = s.name, role = s.text, model_role = strategy_roles[s.name] or "default" }
  end
end

local drafts = json.array()
for i, r in ipairs(tasks.fanout("RunDrafter", strategies)) do
  if r.ok and r.text and r.text ~= "" then
    local ok, decoded = pcall(json.decode, r.text)
    if ok and type(decoded) == "table" then
      decoded.strategy_id = strategies[i].id
      decoded.model_role = strategies[i].model_role
      drafts[#drafts + 1] = decoded
    end
  end
end

var.drafts = drafts
store.write("drafts.json", json.encode(drafts))
log("drafted " .. tostring(#drafts) .. " candidates")
```

### Strategies

- `minimal_fix`: Propose the smallest caller-first fix preventing a reported finding. When a sandbox verifier is enabled, apply targeted edits with `replace_in_file` (preserving existing indentation and whitespace) and supply a focused runtime test.
- `keep_and_document`: Make the strongest honest case for keeping the existing interface unchanged (or clarifying docs alone). Show how callers stay safe today and what incidental behavior stays unpromised.
- `over_abstract_contrast`: Propose a compact over-engineered redesign adding 2 to 4 unnecessary helper types, wrappers, or builders for hypothetical future callers. Text only: show one 15-to-30-line illustrative snippet (never paste the original file).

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
local edit_count = 0

local replace = lib.tool("replace_in_file", "Replace one exact unique substring in the target file.", {
  old_string = "Exact verbatim text matching once.",
  new_string = "Replacement text.",
}, function(a)
  local first, last = content:find(a.old_string, 1, true)
  if not first then return nil, "old_string not found; copy verbatim text" end
  if content:find(a.old_string, last + 1, true) then return nil, "old_string matched more than once; include more context" end
  content = content:sub(1, first - 1) .. a.new_string .. content:sub(last + 1)
  edit_count = edit_count + 1
  return "replaced #" .. tostring(edit_count)
end)

local submit = lib.tool("submit_draft", "Submit one candidate fix or keep_design argument.", {
  kind = { type = "string", enum = { "fix", "keep_design" } },
  title = "string",
  thinking = "string",
  response = "string",
  test_code = "string",
  test_name = "string",
}, function(a)
  if allow_edit and a.kind == "fix" then
    if edit_count == 0 then return nil, "call replace_in_file before submitting kind=fix" end
    a.modified_content = content
  else
    a.modified_content = ""
    if not allow_edit and var.has_verifier and a.kind == "fix" then a.kind = "keep_design" end
  end
  return json.encode(a)
end, { stop = true })

tools.offer(allow_edit and { replace, submit } or submit)
local ok, res = pcall(lib.loop_with_retry, item.model_role or "default", first_max, retry_max, 2)
if not ok then
  return json.encode({ kind = "worker_error", title = "", thinking = "", response = "", test_code = "", test_name = "", modified_content = "", error = tostring(res) })
end
return res
```

#### System

You draft concise, caller-first API design candidates grounded in quoted evidence. Think briefly (at most 5 short bullets) and call the required tool right away.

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
    local dec_ok, receipt = pcall(json.decode, raw or "")
    d.receipt = (ok and dec_ok and type(receipt) == "table") and receipt or { ok = false, gate_passed = false, gate_reason = "mcp_call_error", raw = tostring(raw) }
  else
    d.receipt = { ok = true, gate_passed = false, gate_reason = "not_a_patch" }
  end
end
var.verified_drafts = drafts
store.write("verified_drafts.json", json.encode(drafts))
```

## Judge And Record Facts

Module: `{{var.module_label}}` ({{args.language}}, license: {{args.license}}, commit: {{args.commit}}, verifier: {{var.verifier_name}})

**Probe findings**

```json
{{var.findings_json}}
```

**Candidate drafts and verification receipts**

```json
{{var.drafts_summary_json}}
```

First call `record_fact` once for each verified, caller-relevant fact needed to explain the decision (typically 4 to 8 short facts, attaching exact verbatim quotes whenever a code line, signature, or error message matters). Then call `submit_verdict` once.

```lua
local lib = require("/Lib")
local summary = json.array()
local by_id = {}
for _, d in ipairs(var.verified_drafts) do
  by_id[d.strategy_id] = d
  -- Strip internal debug `raw` error text before handing receipts to the Judge or Writer.
  local clean_receipt = {}
  for k, v in pairs(d.receipt or {}) do
    if k ~= "raw" then clean_receipt[k] = v end
  end
  summary[#summary + 1] = {
    strategy_id = d.strategy_id,
    kind = d.kind,
    title = d.title or "",
    thinking = d.thinking or "",
    response = d.response or "",
    test_name = d.test_name or "",
    receipt = clean_receipt,
  }
end
var.drafts_summary_json = json.encode(summary)
var.drafts_by_id = by_id

local facts = json.array()
messages:system(prompt.section("System"))
messages:user(var.shared_context)
messages:user(prose)

local record_fact = lib.tool(
  "record_fact",
  "Record one verified fact about this module, callers, or verification receipt. Include a short verbatim source quote whenever citing code, overloads, preconditions, or error strings.",
  {
    sentence = "One plain-English factual sentence.",
    quote = "Exact verbatim 1-to-5-line snippet from the source or callers, or empty string.",
  },
  function(a)
    facts[#facts + 1] = a
    return "fact #" .. tostring(#facts) .. " recorded"
  end
)

local submit = lib.tool(
  "submit_verdict",
  "Record the final decision, winning and rejected strategy IDs, rejection reason, training prompt, and 3 quality booleans.",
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
var.drafts_summary = summary
store.write("facts.json", var.facts_json)

local chosen = by_id[var.verdict.chosen_strategy_id]
local rejected = by_id[var.verdict.rejected_strategy_id]
var.verdict.dpo_rejected = (rejected and type(rejected.response) == "string") and rejected.response or ""
if var.verdict.decision == "accept_fix" and chosen and #(chosen.modified_content or "") > 0 then
  var.verdict.chosen_modified_content = chosen.modified_content
end
if var.has_verifier and var.verdict.decision == "accept_fix" and not (chosen and chosen.receipt and chosen.receipt.gate_passed) then
  var.verdict.decision = "drop"
  var.verdict.judge_notes = "[auto-dropped: chosen fix lacked gate_passed=true] " .. (var.verdict.judge_notes or "")
end
var.decision_label = var.verdict.decision
var.chosen_draft_response = (chosen and type(chosen.response) == "string") and chosen.response or ""
local clean_chosen_receipt = {}
for k, v in pairs((chosen and chosen.receipt) or {}) do
  if k ~= "raw" then clean_chosen_receipt[k] = v end
end
var.chosen_receipt_json = json.encode(clean_chosen_receipt)
```

### System

You are a principal library author judging API design review episodes. First record only verified, caller-relevant facts with `record_fact` (including verbatim quotes for load-bearing code or error strings), then submit the verdict with `submit_verdict`.

- Never choose `accept_fix` when a sandbox verifier ran unless the chosen receipt has `gate_passed: true`.
- Choose `accept_keep_design` when no concrete finding hurts callers or every fix costs more than the harm prevented; choose `drop` when evidence is weak or drafts are unreliable.
- Record facts covering every task requirement so the fresh prose writer never drops one or guesses.

## Write Card

Turn the verified facts below into one smooth, clear Step 4 answer (`chosen_response`) for the training pair and human review card. Use ONLY the facts, quotes, and receipt below — never invent new source claims or unverified code.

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
  lib.offer_tool("submit_card", "Submit the finished Step 4 response written strictly from the recorded facts.", {
    chosen_response = "string",
  }, function(a)
    var.verdict.chosen_response = a.chosen_response
    return "ok"
  end, { stop = true })
  lib.loop_with_retry("default", 12288, 16384, 2)
end

local chosen = var.drafts_by_id[var.verdict.chosen_strategy_id]
local any_sandbox_ran = false
for _, d in ipairs(var.verified_drafts) do
  local r = d.receipt
  if r and r.ok and r.gate_reason ~= "not_a_patch" and r.gate_reason ~= "no_verifier_for_language" then
    any_sandbox_ran = true
  end
end
local breakdown = {
  evidence_grounded = (var.verdict.evidence_grounded == true),
  caller_first = (var.verdict.caller_first == true),
  no_over_engineering = (var.verdict.no_over_engineering == true),
  verified_check = var.has_verifier and ((var.verdict.decision == "accept_fix" and chosen and chosen.receipt and chosen.receipt.gate_passed == true) or (var.verdict.decision == "accept_keep_design" and any_sandbox_ran)) or false,
  strong_contrast = (#(var.verdict.dpo_rejected or "") >= 80 and var.verdict.dpo_rejected ~= var.verdict.chosen_response),
}
local score = 0
if var.verdict.decision ~= "drop" then
  for _, v in pairs(breakdown) do if v then score = score + 1 end end
end
var.verdict.quality_breakdown = breakdown
var.verdict.quality_score = score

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

You write clean, smooth API design answers strictly from the supplied recorded facts and verbatim quotes. Copy every supplied quote untouched inside a language-tagged fenced code block. Backtick individual symbols in prose (1-2 short identifiers inline); put full signatures and multi-token call expressions in fenced code blocks. Never mention internal strategy slugs or bare "Candidate 2/3". Never claim "Verification confirms" when no sandbox test ran.

## Language Profiles

### rust

#### Verifier

verify_rust_patch

#### Test Rules

- Apply targeted edits with `replace_in_file`. `test_code` must contain plain `#[test]` functions (not wrapped in `#[cfg(test)] mod ...`). Compile against both original and patched files; fail on the original by assertion or panic. For `keep_design`, leave `test_code` and `test_name` empty.

### python

#### Verifier

verify_python_patch

#### Test Rules

- Apply targeted edits with `replace_in_file`. `test_code` must be a self-contained `pytest` file with no network access. Fail on the original by assertion or runtime exception (not `ImportError` on a brand-new symbol, and not docstring-only assertions). For `keep_design`, leave `test_code` and `test_name` empty.

### javascript

#### Verifier

verify_js_patch

#### Test Rules

- Apply targeted edits with `replace_in_file`. `test_code` must use Node 22 built-ins (`node:test`, `node:assert/strict`) importing `./<file_path>` in the repo's module format, with no network access. Fail on the original by assertion or runtime error. For `keep_design`, leave `test_code` and `test_name` empty.

### cpp

#### Verifier

verify_cpp_patch

#### Test Rules

- Apply targeted edits with `replace_in_file`. `test_code` must be a complete C++20 program with `int main()` returning `0` on success (compiled with `clang++ -std=c++20 -fuse-ld=lld -fsanitize=address,undefined` against Boost 1.93.0 offline). Fail on the original by assertion, exception, or sanitizer error. For `keep_design`, leave `test_code` and `test_name` empty.

## Lib

```lua
local M = {}

--- Build an ad-hoc tool with compact property specs:
--- string value -> { type = "string", description = val } (or { type = "string" } if val == "string")
--- table value  -> used verbatim as JSON schema property.
function M.tool(name, description, props, handler, opts)
  opts = opts or {}
  local properties = {}
  local required = {}
  for k, v in pairs(props or {}) do
    if type(v) == "string" then
      if v == "string" then
        properties[k] = { type = "string" }
      else
        properties[k] = { type = "string", description = v }
      end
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

--- Parse "`name`: description" items from a Markdown list section's items table.
function M.parse_items(items)
  local out = {}
  for _, raw in ipairs(items) do
    local name, text = raw:match("^`([^`]+)`:%s*(.+)$")
    if name and text then
      out[#out + 1] = { name = name, text = text }
    end
  end
  return out
end

--- Replace {{key}} placeholders in a Markdown template section.
function M.fill(tmpl, values)
  return (tmpl:gsub("{{([%w_]+)}}", function(k)
    local v = values[k]
    return (v == nil) and "" or tostring(v)
  end))
end

--- Run models.loop with cause-specific retries on empty_reply / malformed_response.
function M.loop_with_retry(role, first_max, retry_max, max_retries)
  local limit = max_retries or 2
  for attempt = 0, limit do
    local cap = (attempt == 0) and first_max or retry_max
    local ok, res = pcall(models.loop, models.get(role, { max_tokens = cap }))
    if ok then return res end
    local code = (type(res) == "table" and res.code) or ""
    local reason = (type(res) == "table" and res.finish_reason) or ""
    if not (code == "empty_reply" or code == "malformed_response") or attempt >= limit then
      error(res)
    end
    log("retrying " .. tostring(role) .. " attempt " .. tostring(attempt + 1) .. " after " .. tostring(code) .. " finish_reason=" .. tostring(reason) .. " (max_tokens " .. tostring(cap) .. " -> " .. tostring(retry_max) .. ")")
    if code == "empty_reply" and reason == "length" then
      messages:user("You spent the token budget inside reasoning with no tool call. Think in at most 3 short bullets and call the required tool immediately.")
    elseif code == "malformed_response" then
      messages:user("Your previous tool call was truncated before the JSON closed. Shorten fields and call the required tool once.")
    else
      messages:user("Your previous response had no tool call. Call the required tool immediately.")
    end
  end
end

return M
```
