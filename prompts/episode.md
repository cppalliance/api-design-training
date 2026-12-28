---
name: episode
title: Unified API Design Training Episode Generator
description: Generates one caller-first SFT and DPO training episode across Rust, C++, Python, and JavaScript using blind fresh readers, a KV-cached fan-out over declarative design probes, targeted edits via replace_in_file, offline Docker verification, and a grounded judge.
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

These language-neutral probes drive the parallel fan-out in `Probe Findings`. Each numbered bullet becomes one focused worker sharing the same KV cache prefix and offering only its single `report_*` tool plus `done`. Grounded in caller-first design principles: make the common safe path shortest, prevent mistakes through the interface, give each decision one owner, make results compose across retries/restarts, and promise only what callers need.

1. `report_state`: Does reading, logging, checking emptiness, or iterating mutate, cache, or consume state so observing the object changes later behavior or breaks read-only or concurrent use?
2. `report_ownership`: Does a harmless local refactor (naming a temporary, reordering a check, returning by value vs reference, passing a detached method, or mutating during iteration) break validity, lose ownership, or silently change the contract?
3. `report_hidden_cost`: Does the caller's path trigger hidden work (repeated evaluations, extra passes, scanning past a requested limit, unbounded searches, surprise allocations, or heavy compile/bundle weight) that the surface conceals?
4. `report_overloaded_label`: Does one name, type, flag, or option hide independent promises (single-pass vs reusable, handle-const vs element-const, borrowed vs owning, throwing vs returning an error), silent conversions, or surprising defaults?
5. `report_failure_retry`: On failure, invalid input, timeout, or cancellation, is it unclear what already changed, what stays usable, and whether retrying is safe?
6. `report_surface_fit`: Does the interface force callers through a fragile multi-step sequence, split one policy across places, leak internal helpers, or add abstractions that no concrete caller task needs?

## Design Task

Using ONLY the public surface below, write a concise, realistic external-caller brief using what is ALREADY exported (do NOT ask to add a new method, function, or overload inside the module):

1. One routine real-world task for an external caller.
2. One failure, invalid-input, timeout, cancellation, lifetime, move, mutation, or retry scenario.
3. One plausible small requirement change callers might need next.

Format code cleanly: backtick every individual type, symbol, or method name (1-2 short identifiers inline), and put full signatures or multi-step call expressions in language-tagged fenced code blocks with grammatical prose.

```lua
var.seed_id = args.seed_id
var.module_label = args.crate .. "/" .. args.file_path
var.verifier_name = prompt.section("/Language Profiles/" .. args.language .. "/Verifier"):gsub("^%s+", ""):gsub("%s+$", "")
var.test_rules = prompt.section("/Language Profiles/" .. args.language .. "/Test Rules")
var.has_verifier = (var.verifier_name ~= "none")

messages:system("You craft concrete, realistic external-caller tasks strictly from public declarations and doc comments.")
messages:user(
  prose .. "\n\nModule: `" .. var.module_label .. "` (" .. args.language .. ")\n\n```" .. args.language .. "\n"
  .. args.public_surface .. "\n```\n\nCall `submit_task` once."
)

tools.offer(tools.adhoc({
  name = "submit_task",
  description = "Save the caller task brief for blind fresh readers.",
  parameters = {
    type = "object",
    properties = {
      routine_task = { type = "string" },
      failure_scenario = { type = "string" },
      policy_change = { type = "string" },
      task_brief = { type = "string" },
    },
    required = { "routine_task", "failure_scenario", "policy_change", "task_brief" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  var.task = a
  return "ok"
end))

require("/Lib").loop_with_retry("fast", 4096, 8192, 2)
if not var.task then error("submit_task produced no task brief") end
log("task brief ready for " .. var.seed_id)
```

## Blind Readers

```lua
local readers = {}
for _, raw in ipairs(prompt.section("Lenses", "list").items) do
  local role, lens = raw:match("^`([^`]+)`:%s*(.+)$")
  if role and lens then readers[#readers + 1] = { role = role, lens = lens } end
end

local predictions = json.array()
for i, r in ipairs(tasks.fanout("RunReader", readers)) do
  if r.ok and r.text and r.text ~= "" then
    local ok, decoded = pcall(json.decode, r.text)
    local entry = (ok and type(decoded) == "table") and decoded or { raw = r.text }
    entry.lens = readers[i].lens
    entry.reader_role = readers[i].role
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
  task_brief = var.task.task_brief,
  reader_lens = item.lens,
  role = item.role,
})
```

## Probe Findings

```lua
-- Build one byte-for-byte identical shared context so every parallel probe reuses the same KV cache prefix.
var.shared_context =
  "Module: `" .. var.module_label .. "` (" .. args.language .. ")\n\n"
  .. "**Task brief**\n\n" .. var.task.task_brief .. "\n\n"
  .. "**Blind reader predictions**\n\n```json\n" .. var.predictions_json .. "\n```\n\n"
  .. "**Real callers in this repository**\n\n```" .. args.language .. "\n" .. args.callers_summary .. "\n```\n\n"
  .. "**Full implementation**\n\n```" .. args.language .. "\n" .. args.private_impl .. "\n```"

local probes = {}
for _, raw in ipairs(prompt.section("/Design Probes", "list").items) do
  local tool_name, question = raw:match("^`([^`]+)`:%s*(.+)$")
  if tool_name and question then
    probes[#probes + 1] = { tool = tool_name, question = question }
  end
end

local findings = json.array()
local defect_found = false
for i, r in ipairs(tasks.fanout("RunProbe", probes)) do
  if r.ok and r.text and r.text ~= "" then
    local ok, decoded = pcall(json.decode, r.text)
    if ok and type(decoded) == "table" then
      for _, f in ipairs(decoded) do
        f.probe = probes[i].tool
        findings[#findings + 1] = f
        defect_found = true
      end
    end
  end
end

var.findings = findings
var.findings_json = json.encode(findings)
var.defect_found = defect_found
store.write("findings.json", var.findings_json)
log("probes complete: " .. tostring(#findings) .. " finding(s) across " .. tostring(#probes) .. " probes")
```

### RunProbe

```lua
messages:system(prompt.section("System"))
messages:user(var.shared_context)
messages:user("Probe `" .. item.tool .. "`: " .. item.question .. "\n\nReport only concrete, caller-visible evidence grounded in the code above (quote the relevant line). Call `" .. item.tool .. "` once per distinct finding (at most 2), then call `done`. If nothing applies, call `done` immediately.")

local found = json.array()
local report = tools.adhoc({
  name = item.tool,
  description = "Record one concrete finding answering this probe, with exact source evidence and line number.",
  parameters = {
    type = "object",
    properties = {
      evidence = { type = "string", description = "Why the interface triggers this probe, naming the symbol and quoting the decisive line." },
      line = { type = "string", description = "Approximate line number or symbol location." },
    },
    required = { "evidence", "line" },
    additionalProperties = false,
  },
}, function(a)
  found[#found + 1] = a
  return "recorded"
end)

local done = tools.adhoc({
  name = "done",
  description = "Finish this probe cleanly.",
  parameters = { type = "object", properties = {}, additionalProperties = false },
  stop = true,
}, function()
  return "ok"
end)

tools.offer({ report, done })
local ok, err = pcall(require("/Lib").loop_with_retry, "strong", 4096, 8192, 1)
if not ok then
  log("probe " .. item.tool .. " failed: " .. tostring(err))
end
return json.encode(found)
```

#### System

You execute one focused API design probe against the supplied module, callers, and blind reader predictions. Prefer silence over speculation: call `done` immediately unless you can quote concrete evidence that hurts a caller. Think briefly (at most 3 short bullets).

## Draft Candidates

```lua
local strategy_roles = {
  minimal_fix = "default",
  keep_and_document = "fast",
  over_abstract_contrast = "creative",
}
local strategies = {}
for _, raw in ipairs(prompt.section("Strategies", "list").items) do
  local id, role = raw:match("^`([^`]+)`:%s*(.+)$")
  if id and role and (var.defect_found or id ~= "minimal_fix") then
    strategies[#strategies + 1] = { id = id, role = role, model_role = strategy_roles[id] or "default" }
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

- `minimal_fix`: Propose the smallest caller-first fix preventing a reported finding. When a sandbox verifier is enabled, apply targeted edits with `replace_in_file` (preserving existing indentation/whitespace) and supply a focused runtime test.
- `keep_and_document`: Make the strongest honest case for keeping the existing interface unchanged (or clarifying docs alone). Show how callers stay safe today and what incidental behavior stays unpromised.
- `over_abstract_contrast`: Propose a compact over-engineered redesign adding 2 to 4 unnecessary helper types, wrappers, or builders for hypothetical future callers. Text only: show ONLY one 15-to-30-line illustrative snippet (never paste the original file).

### RunDrafter

```lua
local allow_edit = (var.has_verifier and item.id == "minimal_fix")
local first_max = allow_edit and 24576 or 12288
local retry_max = allow_edit and 24576 or 20480

messages:system("You draft concise, caller-first API design candidates grounded in quoted evidence. Think briefly (at most 5 short bullets) and call the required tool right away.")
messages:user(
  var.shared_context
  .. "\n\n**Probe findings**\n\n```json\n" .. var.findings_json .. "\n```\n\n"
  .. "**Strategy (`" .. item.id .. "`):** " .. item.role .. "\n\n"
  .. "**Language verification rules**\n\n" .. var.test_rules .. "\n\nCall `submit_draft` once."
)

local content = args.private_impl
local edit_count = 0

local replace = tools.adhoc({
  name = "replace_in_file",
  description = "Replace one exact unique substring in the target file.",
  parameters = {
    type = "object",
    properties = {
      old_string = { type = "string" },
      new_string = { type = "string" },
    },
    required = { "old_string", "new_string" },
    additionalProperties = false,
  },
}, function(a)
  local first, last = content:find(a.old_string, 1, true)
  if not first then return nil, "old_string not found; copy verbatim text" end
  if content:find(a.old_string, last + 1, true) then return nil, "old_string matched more than once; include more context" end
  content = content:sub(1, first - 1) .. a.new_string .. content:sub(last + 1)
  edit_count = edit_count + 1
  return "replaced #" .. tostring(edit_count)
end)

local submit = tools.adhoc({
  name = "submit_draft",
  description = "Submit one candidate fix or keep_design argument.",
  parameters = {
    type = "object",
    properties = {
      kind = { type = "string", enum = { "fix", "keep_design" } },
      title = { type = "string" },
      thinking = { type = "string" },
      response = { type = "string" },
      test_code = { type = "string" },
      test_name = { type = "string" },
    },
    required = { "kind", "title", "thinking", "response", "test_code", "test_name" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  if allow_edit and a.kind == "fix" then
    if edit_count == 0 then return nil, "call replace_in_file before submitting kind=fix" end
    a.modified_content = content
  else
    a.modified_content = ""
    if not allow_edit and var.has_verifier and a.kind == "fix" then a.kind = "keep_design" end
  end
  return json.encode(a)
end)

tools.offer(allow_edit and { replace, submit } or submit)
local ok, res = pcall(require("/Lib").loop_with_retry, item.model_role or "default", first_max, retry_max, 2)
if not ok then
  return json.encode({ kind = "worker_error", title = "", thinking = "", response = "", test_code = "", test_name = "", modified_content = "", error = tostring(res) })
end
return res
```

## Verify In Sandbox

```lua
local drafts = var.drafts
local verifier = var.has_verifier and mcp:tool("adt-sandbox", var.verifier_name) or nil
for _, d in ipairs(drafts) do
  if not var.has_verifier then
    d.receipt = { ok = true, gate_passed = false, gate_reason = "no_verifier_for_language" }
  elseif d.kind == "fix" and # (d.modified_content or "") > 0 and # (d.test_code or "") > 0 then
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

## Judge And Emit

```lua
local summary = json.array()
local by_id = {}
for _, d in ipairs(var.verified_drafts) do
  by_id[d.strategy_id] = d
  summary[#summary + 1] = {
    strategy_id = d.strategy_id,
    kind = d.kind,
    title = d.title or "",
    thinking = d.thinking or "",
    response = d.response or "",
    test_name = d.test_name or "",
    receipt = d.receipt,
  }
end

messages:system(prompt.section("System"))
messages:user(
  var.shared_context
  .. "\n\n**Probe findings**\n\n```json\n" .. var.findings_json .. "\n```\n\n"
  .. "**Candidate drafts and verification receipts**\n\n```json\n" .. json.encode(summary) .. "\n```\n\n"
  .. "Module: `" .. var.module_label .. "` (" .. args.language .. ", license: " .. args.license .. ", commit: " .. args.commit .. ", verifier: " .. var.verifier_name .. ")\n\n"
  .. "Call `submit_verdict` once."
)

tools.offer(tools.adhoc({
  name = "submit_verdict",
  description = "Submit final verdict, polished SFT/DPO text, and 3 judgment axes.",
  parameters = {
    type = "object",
    properties = {
      decision = { type = "string", enum = { "accept_fix", "accept_keep_design", "drop" } },
      chosen_strategy_id = { type = "string" },
      rejected_strategy_id = { type = "string" },
      judge_notes = { type = "string" },
      rejected_reason = { type = "string" },
      training_prompt = { type = "string" },
      chosen_thinking = { type = "string" },
      chosen_response = { type = "string" },
      dpo_rejected = { type = "string" },
      evidence_grounded = { type = "boolean" },
      caller_first = { type = "boolean" },
      no_over_engineering = { type = "boolean" },
    },
    required = {
      "decision", "chosen_strategy_id", "rejected_strategy_id", "judge_notes",
      "rejected_reason", "training_prompt", "chosen_thinking", "chosen_response",
      "dpo_rejected", "evidence_grounded", "caller_first", "no_over_engineering",
    },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  var.verdict = a
  return "ok"
end))

require("/Lib").loop_with_retry("default", 16384, 24576, 2)
if not var.verdict then error("submit_verdict produced no verdict") end

local chosen = by_id[var.verdict.chosen_strategy_id]
local rejected = by_id[var.verdict.rejected_strategy_id]
if rejected and type(rejected.response) == "string" and #rejected.response >= 80 then
  var.verdict.dpo_rejected = rejected.response
end
if var.verdict.decision == "accept_fix" and chosen and #(chosen.modified_content or "") > 0 then
  var.verdict.chosen_modified_content = chosen.modified_content
end
if var.has_verifier and var.verdict.decision == "accept_fix" and not (chosen and chosen.receipt and chosen.receipt.gate_passed) then
  var.verdict.decision = "drop"
  var.verdict.judge_notes = "[auto-dropped: chosen fix lacked gate_passed=true] " .. (var.verdict.judge_notes or "")
end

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
  drafts = summary,
  verdict = var.verdict,
})
```

### System

You are a principal library author judging API design review episodes across languages. Reward caller simplicity, quoted evidence, minimal surface, and verified receipts.

- Never choose `accept_fix` when a sandbox verifier ran unless the chosen receipt has `gate_passed: true`.
- Choose `accept_keep_design` when no concrete finding hurts callers or every fix costs more than the harm prevented; choose `drop` when evidence is weak or drafts are unreliable.
- Address every requirement named in the task brief. Quote exact 1-to-5-line excerpts from the implementation for load-bearing claims (never omit an overload that makes a call unambiguous, and never invent uncompiled boilerplate).
- Aim for a crisp, scannable report (~450-550 words, ~60-80 lines): short summary, at most 2-3 tight verbatim proof quotes, 1 accurate caller snippet, and 1-2 lines each for what stays unchanged and open questions.
- Backtick individual symbols in prose (1-2 short identifiers inline); put full signatures and multi-token call expressions in language-tagged fenced code blocks. Never mention internal strategy slugs or bare "Candidate 2/3".
- Never claim "Verification confirms" when no sandbox test ran.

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
