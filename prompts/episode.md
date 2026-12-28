---
name: episode
title: Unified API Design Training Episode Generator
description: Generates one caller-first SFT and DPO training episode across Rust, C++, Python, and JavaScript using blind fresh readers, 5-way evidence classification, targeted edits via replace_in_file, offline Docker verification when available, and a deterministic 5-axis quality score.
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

## Design Task

Using ONLY the public surface below, write a concise, realistic caller brief:
1. One routine real-world task for an external caller using what is already exported (do NOT ask to add a new named function inside this module or header).
2. One failure, error, invalid-input, timeout, cancellation, lifetime, move, mutation, or retry recovery scenario where the caller must know what already happened, what stays usable, and whether retrying is safe.
3. One plausible small policy or requirement change callers might need next.

Keep the brief concrete and strictly grounded in the supplied declarations and docs. Format code cleanly: put backticks around every individual type, method, or symbol name in prose (never leave `boost::cobalt::channel<int>` or `is_open()` unstyled), keep inline backticks strictly to 1-2 short identifiers, and place any full signature, declaration, statement, or multi-step call expression in a language-tagged fenced code block introduced with grammatical prose.

---

Module: `{{args.crate}}` / `{{args.file_path}}` ({{args.language}})

```{{args.language}}
{{args.public_surface}}
```

Call `submit_task` once.

```lua
var.seed_id = args.seed_id
var.module_label = args.crate .. "/" .. args.file_path
var.verifier_name = prompt.section("/Language Profiles/" .. args.language .. "/Verifier"):gsub("^%s+", ""):gsub("%s+$", "")
var.test_rules = prompt.section("/Language Profiles/" .. args.language .. "/Test Rules")
var.has_verifier = (var.verifier_name ~= "none")

messages:system(prompt.section("System"))
messages:user(prose)

local submit = tools.adhoc({
  name = "submit_task",
  description = "Save the caller task brief for blind fresh readers.",
  parameters = {
    type = "object",
    properties = {
      routine_task = { type = "string" },
      failure_scenario = { type = "string" },
      policy_change = { type = "string" },
      task_brief = { type = "string", description = "All three items combined into one clear brief for a fresh caller." },
    },
    required = { "routine_task", "failure_scenario", "policy_change", "task_brief" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  local pc = (a.policy_change or ""):gsub("^%s+", ""):gsub("%s+$", ""):lower()
  if #pc < 10 or pc == "none" or pc == "n/a" or pc == "none." then
    return nil, "policy_change must name one concrete plausible requirement change, never 'None'"
  end
  local rt = (a.routine_task or ""):lower()
  if rt:match("^%s*add%s+a?n?%s*[%w_%-`]+%s+[%w_%-`]*%s*method")
    or rt:match("^%s*add%s+a?n?%s*[%w_%-`]+%s+[%w_%-`]*%s*function")
    or rt:match("^%s*add%s+a?n?%s*method")
    or rt:match("^%s*add%s+a?n?%s*function")
    or rt:match("^%s*add%s+a?n?%s*overload")
    or rt:match("^%s*implement%s+a?n?%s*")
    or rt:match("^%s*create%s+a?n?%s*new%s+method")
    or rt:match("^%s*create%s+a?n?%s*new%s+function") then
    return nil, "routine_task must be an external caller task using what is ALREADY exported — never ask to add a new method, function, or overload inside the module"
  end
  var.task = a
  return "ok"
end)

local lib = require("/Lib")
tools.offer(submit)
lib.loop_with_retry("fast", 4096, 8192)
if not var.task then error("submit_task produced no task brief") end
log("task brief ready for " .. var.seed_id .. " (" .. args.language .. ", verifier=" .. var.verifier_name .. ")")
```

### System

You craft concrete, realistic external-caller tasks strictly from a module's public declarations and doc comments.

## Blind Readers

```lua
local lens_items = prompt.section("Lenses", "list").items
local readers = {}
for _, raw in ipairs(lens_items) do
  local role, lens = raw:match("^`([^`]+)`:%s*(.+)$")
  if not role or not lens then
    error("invalid lens bullet (expected `- `role`: lens`): " .. tostring(raw))
  end
  readers[#readers + 1] = { role = role, lens = lens }
end

local results = tasks.fanout("RunReader", readers)
local predictions = json.array()
for i, r in ipairs(results) do
  if r.ok and r.text and r.text ~= "" then
    local ok, decoded = pcall(json.decode, r.text)
    if ok and type(decoded) == "table" then
      decoded.lens = readers[i].lens
      decoded.reader_role = readers[i].role
      predictions[#predictions + 1] = decoded
    else
      predictions[#predictions + 1] = { lens = readers[i].lens, reader_role = readers[i].role, raw = r.text }
    end
  end
end

if #predictions == 0 then error("no blind reader predictions returned") end
var.predictions = predictions
store.write("predictions.json", json.encode(predictions))
log("collected " .. tostring(#predictions) .. " cross-family blind reader predictions")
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

## Compare Predictions

Check every consequential blind-caller prediction against documented promises, real callers, and the full implementation.

Distinguish five categories:
- `documented_guarantee` - explicitly promised in public docs or signatures
- `relied_on_undocumented` - callers rely on it, yet docs omit it
- `incidental_detail` - true of today's code, not promised; callers should not depend on it
- `active_defect` - real trap, lifetime/cancellation/mutation hazard, surprising default, split policy, implicit conversion, or code/doc mismatch hurting a caller
- `open_question` - cannot be verified from the available material

Group related symptoms under the single decision behind them and keep independent issues separate. Change one policy or representation on paper to see which callers and tests move together and who should own it. If the existing design earns being kept, set `defect_found` to `false`.

---

Module: `{{var.module_label}}` ({{args.language}})

**Task brief**

{{var.task.task_brief}}

**Blind reader predictions (saved unchanged before looking inside)**

```json
{{var.predictions_json}}
```

**Real callers in this repository**

```{{args.language}}
{{args.callers_summary}}
```

**Full implementation**

```{{args.language}}
{{args.private_impl}}
```

Call `submit_comparison` once.

```lua
var.predictions_json = json.encode(var.predictions)

messages:system(prompt.section("System"))
messages:user(prose)

local submit = tools.adhoc({
  name = "submit_comparison",
  description = "Record verified API surprises, grouped causes, and defect assessment.",
  parameters = {
    type = "object",
    properties = {
      defect_found = { type = "boolean" },
      severity = { type = "string", enum = { "none", "low", "medium", "high" } },
      surprises = {
        type = "array",
        items = {
          type = "object",
          properties = {
            prediction = { type = "string" },
            actual = { type = "string" },
            caller_consequence = { type = "string" },
            source_location = { type = "string" },
            kind = { type = "string", enum = { "documented_guarantee", "relied_on_undocumented", "incidental_detail", "active_defect", "open_question" } },
            defect_axis = { type = "string", enum = { "none", "guarantee_gap", "hidden_state", "lifetime_or_move", "cancellation_hazard", "retry_hazard", "silent_mutation", "implicit_conversion", "allocation_or_compile_cost", "misleading_default", "split_policy", "misleading_name", "missing_validation", "type_gap" } },
          },
          required = { "prediction", "actual", "caller_consequence", "source_location", "kind", "defect_axis" },
        },
      },
      root_causes = { type = "array", items = { type = "string" } },
      open_questions = { type = "array", items = { type = "string" } },
      keep_design_argument = { type = "string" },
      verification_target = { type = "string" },
    },
    required = { "defect_found", "severity", "surprises", "root_causes", "open_questions", "keep_design_argument", "verification_target" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  var.comparison = a
  return "ok"
end)

local lib = require("/Lib")
tools.offer(submit)
lib.loop_with_retry("strong", 12288, 16384, 2)
if not var.comparison then error("submit_comparison produced no comparison") end
store.write("comparison.json", json.encode(var.comparison))
log("comparison done: defect_found=" .. tostring(var.comparison.defect_found) .. ", severity=" .. var.comparison.severity)
```

### System

You compare blind caller predictions against the real implementation and callers. Distinguish real caller harm from cosmetic preferences. Think briefly (at most 5 short bullets, never walk through the entire file line by line), then call `submit_comparison` immediately with at most 6 high-signal surprises.

## Draft Candidates

```lua
var.comparison_json = json.encode(var.comparison)

local strategy_roles = {
  minimal_fix = "default",
  keep_and_document = "fast",
  over_abstract_contrast = "creative",
}
local items = prompt.section("Strategies", "list").items
local strategies = {}
for _, raw in ipairs(items) do
  local id, role = raw:match("^`([^`]+)`:%s*(.+)$")
  if not id or not role then
    error("invalid strategy bullet: " .. tostring(raw))
  end
  if var.comparison.defect_found or id == "keep_and_document" or id == "over_abstract_contrast" then
    strategies[#strategies + 1] = { id = id, role = role, model_role = strategy_roles[id] or "default" }
  end
end

local results = tasks.fanout("RunDrafter", strategies)
local drafts = json.array()
for i, r in ipairs(results) do
  if r.ok and r.text and r.text ~= "" then
    local ok, decoded = pcall(json.decode, r.text)
    if ok and type(decoded) == "table" then
      decoded.strategy_id = strategies[i].id
      decoded.model_role = strategies[i].model_role
      drafts[#drafts + 1] = decoded
    else
      drafts[#drafts + 1] = { strategy_id = strategies[i].id, model_role = strategies[i].model_role, kind = "parse_error", raw = r.text }
    end
  else
    drafts[#drafts + 1] = { strategy_id = strategies[i].id, model_role = strategies[i].model_role, kind = "worker_error", raw = r.text or "" }
  end
end

var.drafts = drafts
store.write("drafts.json", json.encode(drafts))
log("drafted " .. tostring(#drafts) .. " candidates")
```

### Strategies

- `minimal_fix`: Propose the smallest caller-first fix that prevents the defect without breaking callers unnecessarily. When a sandbox verifier is enabled, apply targeted edits with `replace_in_file` (preserving existing indentation and whitespace so `lines_changed` reflects only the semantic edit) and supply a focused runtime verification test. Include before-and-after caller code, silent meaning shifts, and tradeoffs.
- `keep_and_document`: Make the strongest honest case for keeping the existing interface unchanged (or clarifying docs alone). Show how callers stay safe today and what incidental behavior remains unpromised.
- `over_abstract_contrast`: Propose a compact over-engineered redesign adding 2 to 4 unnecessary helper types, wrappers, policy objects, or builders for hypothetical future callers. Text only (do not edit files). Show ONLY a compact 15-to-30-line illustrative snippet of the added types/wrappers — NEVER paste the original file or full module. Keep it realistic enough to tempt a careless reviewer.

### RunDrafter

Draft one Step 4 candidate following the strategy below.

Strategy ID: `{{item.id}}`
Instruction: {{item.role}}

Module: `{{var.module_label}}` ({{args.language}})

**Task brief**

{{var.task.task_brief}}

**Comparison findings**

```json
{{var.comparison_json}}
```

**Original file (`{{args.file_path}}`)**

```{{args.language}}
{{args.private_impl}}
```

**Language verification rules**

{{var.test_rules}}

Call `submit_draft` once.

```lua
local allow_edit = (var.has_verifier and item.id == "minimal_fix")
local first_max = allow_edit and 24576 or 12288
local retry_max = allow_edit and 24576 or 20480

messages:system(prompt.section("System"))
messages:user(prose)

local content = args.private_impl
local edit_count = 0

local replace = tools.adhoc({
  name = "replace_in_file",
  description = "Replace one exact unique substring in the target file. Call multiple times for multiple edits.",
  parameters = {
    type = "object",
    properties = {
      old_string = { type = "string", description = "Exact verbatim text to replace (must match once)." },
      new_string = { type = "string", description = "Replacement text." },
    },
    required = { "old_string", "new_string" },
    additionalProperties = false,
  },
}, function(a)
  if a.old_string == "" then return nil, "old_string must be non-empty" end
  local first, last = content:find(a.old_string, 1, true)
  if not first then return nil, "old_string not found in file; copy exact verbatim text" end
  if content:find(a.old_string, last + 1, true) then
    return nil, "old_string matched more than once; include more surrounding lines"
  end
  content = content:sub(1, first - 1) .. a.new_string .. content:sub(last + 1)
  edit_count = edit_count + 1
  return "replaced (edit #" .. tostring(edit_count) .. ")"
end)

local submit = tools.adhoc({
  name = "submit_draft",
  description = "Submit one Step 4 candidate fix or keep_design argument.",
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
    if edit_count == 0 then
      return nil, "call replace_in_file at least once before submitting kind=fix"
    end
    local tc = a.test_code or ""
    if tc:find(".__doc__", 1, true) then
      local doc_asserts = 0
      local total_asserts = 0
      for line in tc:gmatch("[^\r\n]+") do
        if line:find("assert", 1, true) then
          total_asserts = total_asserts + 1
          if line:find(".__doc__", 1, true) then
            doc_asserts = doc_asserts + 1
          end
        end
      end
      if total_asserts > 0 and doc_asserts == total_asserts then
        return nil, "test_code must assert runtime behavior, not only __doc__ text"
      end
    end
    a.modified_content = content
  else
    a.modified_content = ""
    if not var.has_verifier and item.id == "minimal_fix" then
      -- Review-only languages (cpp) keep kind="fix" without a compiled patch.
    elseif not allow_edit and a.kind == "fix" then
      a.kind = "keep_design"
    end
  end
  return json.encode(a)
end)

local lib = require("/Lib")
if allow_edit then
  tools.offer({ replace, submit })
else
  tools.offer(submit)
end
local role = item.model_role or "default"
local ok, res = pcall(lib.loop_with_retry, role, first_max, retry_max, 2)
if not ok then
  log("drafter " .. tostring(item.id) .. " failed after retry: " .. tostring(res))
  return json.encode({ kind = "worker_error", title = "", thinking = "", response = "", test_code = "", test_name = "", modified_content = "", error = tostring(res) })
end
return res
```

#### System

You draft concise, caller-first API design reviews and minimal edits grounded strictly in caller outcomes and evidence. Think briefly (at most 5 short bullets), keep `thinking` and `response` crisp, and call `replace_in_file` / `submit_draft` right away.

## Verify In Sandbox

```lua
local drafts = var.drafts
if not var.has_verifier then
  for i = 1, #drafts do
    drafts[i].receipt = { ok = true, gate_passed = false, gate_reason = "no_verifier_for_language" }
  end
  var.verified_drafts = drafts
  store.write("verified_drafts.json", json.encode(drafts))
  log("skipped sandbox verification for " .. args.language .. " (review-only)")
else
  local verifier = mcp:tool("adt-sandbox", var.verifier_name)
  if verifier == nil then
    error("MCP tool adt-sandbox/" .. var.verifier_name .. " is unavailable; check RUNVIL_MCP_CONFIG")
  end
  for i = 1, #drafts do
    local d = drafts[i]
    if d.kind == "fix" and type(d.modified_content) == "string" and #d.modified_content > 0 and type(d.test_code) == "string" and #d.test_code > 0 then
      local ok, raw = pcall(tools.call, verifier, {
        seed_id = args.seed_id,
        modified_content = d.modified_content,
        test_code = d.test_code,
        test_name = d.test_name or "",
      })
      if ok then
        local dec_ok, receipt = pcall(json.decode, raw)
        if dec_ok and type(receipt) == "table" then
          d.receipt = receipt
        else
          d.receipt = { ok = false, gate_passed = false, gate_reason = "invalid_receipt_json", raw = tostring(raw) }
        end
      else
        d.receipt = { ok = false, gate_passed = false, gate_reason = "mcp_call_error", raw = tostring(raw) }
      end
    else
      d.receipt = { ok = true, gate_passed = false, gate_reason = "not_a_patch" }
    end
    log("verified " .. tostring(d.strategy_id) .. ": " .. tostring(d.receipt.gate_reason))
  end
  var.verified_drafts = drafts
  store.write("verified_drafts.json", json.encode(drafts))
end
```

## Judge And Emit

Evaluate the candidate drafts and their verification receipts (if a verifier ran for this language).

**Hard gates**

1. When a sandbox verifier ran (`has_verifier: true`), never choose `accept_fix` unless the chosen candidate's receipt shows `gate_passed: true`.
2. Choose `accept_keep_design` when no concrete defect hurts callers or when every fix adds more ceremony or migration cost than harm prevented.
3. Choose `drop` if evidence is weak or all drafts are unreliable.
4. For `dpo_rejected`, pick the most tempting flawed contrast (typically `over_abstract_contrast`, a flawed fix, or a draft that failed verification).
5. Score the 3 judgment axes honestly (`true` or `false` only — Lua computes `verified_check`, `strong_contrast`, and total `quality_score` mechanically).

---

Module: `{{var.module_label}}` ({{args.language}}, license: {{args.license}}, commit: {{args.commit}}, verifier: {{var.verifier_name}})

**Task brief**

{{var.task.task_brief}}

**Comparison findings**

```json
{{var.comparison_json}}
```

**Candidate drafts and receipts**

```json
{{var.drafts_summary_json}}
```

Call `submit_verdict` once.

```lua
local summary = json.array()
for i = 1, #var.verified_drafts do
  local d = var.verified_drafts[i]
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
var.drafts_summary_json = json.encode(summary)

messages:system(prompt.section("System"))
messages:user(
  prose
  .. "\n\n**Real callers in this repository (ground truth for examples)**\n\n```" .. args.language .. "\n"
  .. args.callers_summary .. "\n```\n\n"
  .. "**Full implementation (ground truth for verbatim quotes)**\n\n```" .. args.language .. "\n"
  .. args.private_impl .. "\n```\n"
)

local submit = tools.adhoc({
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
      chosen_thinking = { type = "string", description = "Concise Steps 1-3 working analysis leading into Step 4." },
      chosen_response = { type = "string", description = "Complete Step 4 report (never a placeholder or stub) ranked by mistakes prevented, work saved, and migration cost, ending with what stays unchanged (including incidental behavior left unpromised) and open questions." },
      dpo_rejected = { type = "string", description = "Complete contrasting rejected response, or empty string if none qualifies." },
      evidence_grounded = { type = "boolean", description = "True iff every consequential claim cites real source locations and matches actual code and callers." },
      caller_first = { type = "boolean", description = "True iff Steps 1-4 are followed cleanly with unchanged items and open questions listed." },
      no_over_engineering = { type = "boolean", description = "True iff the winning design adds only what the concrete caller task requires." },
    },
    required = {
      "decision",
      "chosen_strategy_id",
      "rejected_strategy_id",
      "judge_notes",
      "rejected_reason",
      "training_prompt",
      "chosen_thinking",
      "chosen_response",
      "dpo_rejected",
      "evidence_grounded",
      "caller_first",
      "no_over_engineering",
    },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  if a.decision ~= "drop" then
    local resp = (a.chosen_response or ""):gsub("^%s+", ""):gsub("%s+$", "")
    local rej = (a.dpo_rejected or "")
    local upper = resp:upper()
    if #resp < 80 or upper == "PLACEHOLDER" or upper:find("PLACEHOLDER", 1, true) then
      return nil, "chosen_response must contain the complete Step 4 report, never a placeholder or stub"
    end
    for _, leak in ipairs({ "</parameter>", "<parameter=", "```,thinking:" }) do
      if resp:find(leak, 1, true) or rej:find(leak, 1, true) then
        return nil, "remove leaked tool/thinking marker " .. leak .. " from chosen_response and dpo_rejected"
      end
    end
    local prompt_txt = (a.training_prompt or ""):gsub("^%s+", ""):gsub("%s+$", "")
    if #prompt_txt < 40 then
      return nil, "training_prompt must be non-empty and self-contained"
    end
  end
  var.verdict = a
  return "ok"
end)

local lib = require("/Lib")
tools.offer(submit)
lib.loop_with_retry("default", 16384, 24576, 2)
if not var.verdict then error("submit_verdict produced no verdict") end

-- Hard mechanical safety check: never emit accept_fix without gate_passed=true when a verifier exists.
local chosen_receipt = nil
local rejected_draft = nil
for i = 1, #var.verified_drafts do
  local d = var.verified_drafts[i]
  if d.strategy_id == var.verdict.chosen_strategy_id then
    chosen_receipt = d.receipt
  end
  if d.strategy_id == var.verdict.rejected_strategy_id then
    rejected_draft = d
  end
end
-- Keep dpo_rejected consistent with rejected_strategy_id whenever that draft has clean prose.
if rejected_draft and type(rejected_draft.response) == "string" then
  local dr = rejected_draft.response:gsub("^%s+", ""):gsub("%s+$", "")
  if #dr >= 80 and not dr:find("</parameter>", 1, true) and not dr:find("<parameter=", 1, true) and not dr:find("```,thinking:", 1, true) then
    var.verdict.dpo_rejected = dr
  end
end
-- Keep only the winning fix's modified_content so review cards can render its unified diff.
local chosen_draft = nil
for i = 1, #var.verified_drafts do
  if var.verified_drafts[i].strategy_id == var.verdict.chosen_strategy_id then
    chosen_draft = var.verified_drafts[i]
  end
end
if var.verdict.decision == "accept_fix" and chosen_draft and type(chosen_draft.modified_content) == "string" and #chosen_draft.modified_content > 0 then
  var.verdict.chosen_modified_content = chosen_draft.modified_content
end
if var.has_verifier and var.verdict.decision == "accept_fix" and (not chosen_receipt or not chosen_receipt.gate_passed) then
  var.verdict.decision = "drop"
  var.verdict.judge_notes = "[auto-dropped: chosen fix lacked gate_passed=true] " .. (var.verdict.judge_notes or "")
end

-- Deterministic 5-axis quality breakdown (0..5).
-- `verified_check` requires an actual offline sandbox check to have executed.
local any_sandbox_ran = false
for i = 1, #var.verified_drafts do
  local r = var.verified_drafts[i].receipt
  if r and r.ok == true and r.gate_reason ~= "not_a_patch" and r.gate_reason ~= "no_verifier_for_language" then
    any_sandbox_ran = true
  end
end
local verified_check = false
if var.has_verifier then
  if var.verdict.decision == "accept_fix" then
    verified_check = (chosen_receipt ~= nil and chosen_receipt.gate_passed == true)
  elseif var.verdict.decision == "accept_keep_design" then
    verified_check = any_sandbox_ran
  end
end
local rej_trim = (var.verdict.dpo_rejected or ""):gsub("^%s+", ""):gsub("%s+$", "")
local resp_trim = (var.verdict.chosen_response or ""):gsub("^%s+", ""):gsub("%s+$", "")
local strong_contrast = (#rej_trim >= 80 and rej_trim ~= resp_trim)

local breakdown = {
  evidence_grounded = (var.verdict.evidence_grounded == true),
  caller_first = (var.verdict.caller_first == true),
  no_over_engineering = (var.verdict.no_over_engineering == true),
  verified_check = verified_check,
  strong_contrast = strong_contrast,
}
local score = 0
if var.verdict.decision ~= "drop" then
  if breakdown.evidence_grounded then score = score + 1 end
  if breakdown.caller_first then score = score + 1 end
  if breakdown.no_over_engineering then score = score + 1 end
  if breakdown.verified_check then score = score + 1 end
  if breakdown.strong_contrast then score = score + 1 end
end
var.verdict.quality_breakdown = breakdown
var.verdict.quality_score = score

local output = {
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
  comparison = var.comparison,
  drafts = summary,
  verdict = var.verdict,
}

return json.encode(output)
```

### System

You are a principal library author judging API design review episodes across languages. Reward caller simplicity, explicit failure/lifetime/cancellation/retry semantics, minimal surface, and verified receipts. Penalize over-engineering, ungrounded claims, and hiding uncertainty. Rules for clean review cards:
- Never write "Verification confirms" or "already verified" when no sandbox test ran.
- Address every symbol named in `Routine` and `Failure` directly in `chosen_response` (never ignore a type or helper the Task named).
- Whenever `chosen_response` asserts an internal behavior (such as a return value, error code, guard, or lifetime rule), include a verbatim 1-to-5-line fenced quote from `private_impl` backing that claim so blind reviewers can verify it from the card alone. Never invent partial structs with uninitialized pointers.
- Keep `chosen_response` truly 1-minute readable: target under 350 words and about 50 lines total, with at most 2 short verbatim source quotes (only the load-bearing claim) plus 1 compact caller snippet. Keep "What stays unchanged" and "Open questions" to 1 or 2 crisp lines each; skip filler subsections.
- Keep every caller code snippet minimal (3 to 12 lines), syntactically complete, and accurate for the library's actual API (never call a free function as a member like `proc.execute()`, never pass a fixed array to `asio::dynamic_buffer`, check lambda captures such as `[&]`, return types, and completion tokens). On `accept_keep_design` (when no compiler test ran), prefer quoting short verbatim lines from `callers_summary` or `private_impl` over inventing new programs from memory.
- Keep `chosen_response` internally consistent: never state a behavior as guaranteed and also list that same behavior as unconfirmed in `Open questions`, and verify preconditions (such as `operator bool()` vs `ready()`) against the quoted line from `private_impl`.
- Never reference bare "Candidate 2" or "Candidate 3" or internal strategy slugs (`minimal_fix`, `keep_and_document`, `over_abstract_contrast`); name and briefly summarize each alternative in plain English.
- Never make absolute claims like "no public API can construct X" when struct fields are public; say "no library constructor or deserializer produces X".
- Never endorse the same edit inside both `chosen_response` and `dpo_rejected`.
- Never emit XML tags or `thinking:` markers inside tool arguments.
- Format code cleanly: backtick every individual type, symbol, or method name in prose (never unstyled), keep inline backticks strictly to 1-2 short identifiers, and move any full signature, statement, `if (...)` guard, or multi-token call expression into a language-tagged fenced code block introduced with grammatical prose.
Think briefly (at most 5 short bullets), then call `submit_verdict` immediately with complete, sharp `chosen_thinking` and `chosen_response` text and no placeholders.

## Language Profiles

### rust

#### Verifier

verify_rust_patch

#### Test Rules

- When `minimal_fix` submits `kind="fix"`, apply targeted edits with `replace_in_file` (do NOT rewrite the whole file). Preserve style, doc comments, and lint compliance.
- `test_code` must contain one or more plain `#[test]` functions (NOT wrapped in `#[cfg(test)] mod ...`, because the sandbox wraps it in `#[cfg(test)] mod adt_verify_tests { use super::*; ... }`).
- Write `test_code` so it compiles against BOTH the original file and your modified file and fails on the original by assertion or panic (not a missing symbol name).
- When `kind` is `"keep_design"`, skip `replace_in_file` and set `test_code` and `test_name` to `""`.

### python

#### Verifier

verify_python_patch

#### Test Rules

- When `minimal_fix` submits `kind="fix"`, apply targeted edits with `replace_in_file` (do NOT rewrite the whole file).
- `test_code` must be a self-contained `pytest` file importing the real module (no network access — the sandbox runs with `--network=none`).
- Write `test_code` so it executes against BOTH the original file and your modified file and fails on the original by assertion or runtime exception (not an `ImportError` on a brand-new symbol).
- When `kind` is `"keep_design"`, skip `replace_in_file` and set `test_code` and `test_name` to `""`.

### javascript

#### Verifier

verify_js_patch

#### Test Rules

- When `minimal_fix` submits `kind="fix"`, apply targeted edits with `replace_in_file` (do NOT rewrite the whole file).
- `test_code` must use Node 22 built-ins (`node:test`, `node:assert/strict`) only and import `./<file_path>` (matching the repo's ESM or CommonJS format). No network access (`--network=none`).
- Write `test_code` so it executes against BOTH the original file and your modified file and fails on the original by assertion or runtime error (not a `SyntaxError` or missing export).
- When `kind` is `"keep_design"`, skip `replace_in_file` and set `test_code` and `test_name` to `""`.

### cpp

#### Verifier

verify_cpp_patch

#### Test Rules

- When `minimal_fix` submits `kind="fix"`, apply targeted edits with `replace_in_file` (do NOT rewrite the whole file).
- `test_code` must be a complete C++20 program with `int main()` returning `0` on success (compiled with `clang++ -std=c++20 -fuse-ld=lld -fsanitize=address,undefined` against Boost 1.93.0 offline under `--network=none`).
- Write `test_code` so it compiles against BOTH the original header and your modified header and fails on the original via assertion, exception, or sanitizer error (not a missing-symbol compile error).
- When `kind` is `"keep_design"`, skip `replace_in_file` and set `test_code` and `test_name` to `""`.

## Lib

```lua
local M = {}

function M.loop_with_retry(role, first_max, retry_max, max_retries)
  local limit = max_retries or 2
  for attempt = 0, limit do
    local cap = (attempt == 0) and first_max or retry_max
    local ok, res = pcall(models.loop, models.get(role, { max_tokens = cap }))
    if ok then
      return res
    end
    local code = (type(res) == "table" and res.code) or ""
    local reason = (type(res) == "table" and res.finish_reason) or ""
    local retryable = (code == "empty_reply" or code == "malformed_response")
    if not retryable or attempt >= limit then
      error(res)
    end
    log("retrying " .. tostring(role) .. " attempt " .. tostring(attempt + 1) .. " after " .. tostring(code) .. " finish_reason=" .. tostring(reason) .. " (max_tokens " .. tostring(cap) .. " -> " .. tostring(retry_max) .. ")")
    if code == "empty_reply" and reason == "length" then
      messages:user("Your previous response spent the entire token budget inside internal reasoning without emitting a tool call. Stop thinking after 3 short bullets and call the required tool immediately.")
    elseif code == "malformed_response" then
      messages:user("Your previous tool call was truncated before the JSON closed (hit max_tokens). Shorten every string field, avoid repeating text, and call the required tool once.")
    else
      messages:user("Your previous response returned no text and no tool call. Call the required tool immediately.")
    end
  end
end

return M
```
