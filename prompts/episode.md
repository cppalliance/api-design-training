---
name: episode
title: API Design Training Episode Generator
description: Generates one compiler-verified SFT and DPO training episode from a repository module using blind fresh readers, parallel candidate drafts, Docker compiler verification, and a strong judge.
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

You are designing a realistic evaluation brief for a fresh caller who has never seen this module's implementation.

Using ONLY the public surface below, write:
1. One routine real-world task for an external CALLER using the existing module (do NOT ask to add a new named function inside this module; ask how a caller completes the job with what is already exported).
2. One failure, error, invalid-input, or cancellation recovery scenario where the caller must know what already happened, what stays usable, and whether retrying is safe.
3. One plausible small policy or requirement change that callers might need to handle next.

Do not invent unrelated features, specify arbitrary output formatting nitpicks, or ask for speculative frameworks. Keep the brief concise, concrete, and answerable against this module.

---

Module: `{{args.crate}}` / `{{args.file_path}}` ({{args.language}})

```{{args.language}}
{{args.public_surface}}
```

Call `submit_task` once with the brief.

```lua
var.seed_id = args.seed_id
var.module_label = args.crate .. "/" .. args.file_path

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
  var.task = a
  return "ok"
end)

tools.offer(submit)
models.loop(models.get("default", { max_tokens = 4096 }))
if not var.task then error("submit_task produced no task brief") end
log("task brief ready for " .. var.seed_id)
```

### System

You craft concrete, realistic caller tasks strictly from a module's public declarations and doc comments.

## Blind Readers

```lua
local lenses = prompt.section("Lenses", "list").items

local results = tasks.fanout(models.get("default", { max_tokens = 8192 }), "RunReader", lenses)
local predictions = json.array()
for i, r in ipairs(results) do
  if r.ok and r.text and r.text ~= "" then
    local ok, decoded = pcall(json.decode, r.text)
    if ok and type(decoded) == "table" then
      decoded.lens = lenses[i]
      predictions[#predictions + 1] = decoded
    else
      predictions[#predictions + 1] = { lens = lenses[i], raw = r.text }
    end
  end
end

if #predictions == 0 then error("no blind reader predictions returned") end
var.predictions = predictions
store.write("predictions.json", json.encode(predictions))
log("collected " .. tostring(#predictions) .. " blind reader predictions")
```

### Lenses

- Routine first-time caller trying to finish quickly and safely from docs alone.
- Cautious systems caller checking failure, cancellation, partial state, and retry safety.
- Maintainer adapting an existing caller to the plausible policy change without reading internals.

### RunReader

```lua
return execute("fresh-reader.md", {
  language = args.language,
  module_label = var.module_label,
  public_surface = args.public_surface,
  task_brief = var.task.task_brief,
  reader_lens = item,
})
```

## Compare Predictions

Compare those predictions against documented promises, existing callers, tests and the implementation.

Distinguish five categories for every consequential point:
- `documented_guarantee` - explicitly promised in public docs or types
- `relied_on_undocumented` - callers rely on it, yet public docs omit it
- `incidental_detail` - true of today's code, not promised; callers should not depend on it
- `active_defect` - code, docs or interface trap actively hurts a caller or breaks a sound contract
- `open_question` - cannot be verified from the available material

Group related symptoms under the decision behind them and keep independent issues separate. Follow values across calls to spot repeated conversions, hidden rules or split policy. Change one policy or representation on paper to see which callers and tests move together and who should own it.

Focus on surprises and gaps that hurt a caller or block a likely change. If the existing design earns being kept, set `defect_found` to `false`. Do not invent lint nitpicks just to force a change.

---

Module: `{{var.module_label}}`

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

**Private implementation**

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
  description = "Record verified surprises, root cause, and whether a real caller-visible defect exists.",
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
            defect_axis = { type = "string", enum = { "none", "guarantee_gap", "hidden_state", "retry_hazard", "repeated_caller_work", "split_policy", "misleading_name", "missing_validation", "type_gap" } },
          },
          required = { "prediction", "actual", "caller_consequence", "source_location", "kind", "defect_axis" },
        },
      },
      root_causes = {
        type = "array",
        description = "Grouped causes (one decision behind related symptoms; keep independent issues separate).",
        items = { type = "string" },
      },
      open_questions = {
        type = "array",
        description = "Questions that still need evidence beyond what is shown.",
        items = { type = "string" },
      },
      keep_design_argument = { type = "string", description = "The strongest honest reason to keep the existing design unchanged." },
      verification_target = { type = "string", description = "Exact behavior a unit test on the existing module could assert to prove the defect (or empty if no defect)." },
    },
    required = { "defect_found", "severity", "surprises", "root_causes", "open_questions", "keep_design_argument", "verification_target" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  var.comparison = a
  return "ok"
end)

tools.offer(submit)
models.loop(models.get("default", { max_tokens = 8192 }))
if not var.comparison then error("submit_comparison produced no comparison") end
store.write("comparison.json", json.encode(var.comparison))
log("comparison done: defect_found=" .. tostring(var.comparison.defect_found) .. ", severity=" .. var.comparison.severity)
```

### System

You compare blind caller predictions against real implementation and callers. Distinguish real caller harm from cosmetic preferences. Set defect_found=false when the existing design earns being kept. Keep your internal reasoning concise and go straight to concrete evidence.

## Draft Candidates

```lua
var.comparison_json = json.encode(var.comparison)

local items = prompt.section("Strategies", "list").items
local strategies = {}
for _, raw in ipairs(items) do
  local id, role = raw:match("^`([^`]+)`:%s*(.+)$")
  if not id or not role then
    error("invalid strategy bullet (expected `- `id`: role`): " .. tostring(raw))
  end
  if var.comparison.defect_found or id == "keep_design" or id == "over_abstract_contrast" then
    strategies[#strategies + 1] = { id = id, role = role }
  end
end

local results = tasks.fanout(models.get("default", { max_tokens = 12288 }), "RunDrafter", strategies)
local drafts = json.array()
for i, r in ipairs(results) do
  if r.ok and r.text and r.text ~= "" then
    local ok, decoded = pcall(json.decode, r.text)
    if ok and type(decoded) == "table" then
      decoded.strategy_id = strategies[i].id
      drafts[#drafts + 1] = decoded
    else
      drafts[#drafts + 1] = {
        strategy_id = strategies[i].id,
        kind = "parse_error",
        raw = r.text,
      }
    end
  else
    drafts[#drafts + 1] = {
      strategy_id = strategies[i].id,
      kind = "worker_error",
      raw = r.text or "",
    }
  end
end

var.drafts = drafts
store.write("drafts.json", json.encode(drafts))
log("drafted " .. tostring(#drafts) .. " candidates")
```

### Strategies

- `minimal_fix`: Try existing operations first; if a code change is earned, propose the smallest caller-first fix that keeps needed representation changes free. Write a unit test in `adt_verify_tests` that reproduces the defect on the ORIGINAL unmodified module (fails via assertion or panic, NOT by referencing a brand-new symbol name) and passes after your fix.
- `minimal_fix_alt`: Write an alternative minimal caller-first fix (or tighter boundary validation / contract enforcement inside the module) with a self-contained unit test that fails on the original implementation and passes after your fix. Avoid silent meaning shifts for existing callers.
- `keep_design`: Test the strongest case for keeping the current interface unchanged (or clarifying docs alone). Show how a caller accomplishes the task today and explain why adding new surface would cost more than it prevents.
- `over_abstract_contrast`: Propose a compact but over-abstracted refactor introducing 2 to 4 extra helper types, option structs, or traits for hypothetical future callers. Keep code concise so it contrasts caller simplicity against minimal designs without sprawling.

### RunDrafter

Draft one candidate solution following the strategy below.

Strategy ID: `{{item.id}}`
Instruction: {{item.role}}

Module: `{{var.module_label}}`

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

Rules when `kind` is `"fix"`:
- Do NOT rewrite the whole file. Apply targeted edits with `replace_in_file` (each `old_string` must match exactly once verbatim). Call `replace_in_file` multiple times for multiple edits. Preserve existing style, doc comments, and lint compliance.
- `test_code` must contain one or more plain `#[test]` functions (NOT wrapped in `#[cfg(test)] mod ...`, because the sandbox wraps it in `#[cfg(test)] mod adt_verify_tests { use super::*; ... }`).
- Whenever possible, write `test_code` so it compiles against BOTH the original file and your modified file and fails on the original due to the behavioral bug, wrong state, or missing invariant (not a missing function name).
- When `kind` is `"keep_design"`, skip `replace_in_file` and set `test_code` and `test_name` to `""`.

Call `submit_draft` once.

```lua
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
  description = "Submit one candidate fix or keep_design argument.",
  parameters = {
    type = "object",
    properties = {
      kind = { type = "string", enum = { "fix", "keep_design" } },
      title = { type = "string" },
      thinking = { type = "string", description = "Step-by-step caller-first reasoning tracing blind-caller prediction, root cause, smallest fix considered, and tradeoff." },
      response = { type = "string", description = "Polished final answer citing source locations, caller consequence, tradeoff, before/after caller snippet, and verification test explanation." },
      test_code = { type = "string", description = "Rust #[test] function body (without outer mod wrapper) when kind=fix, else empty string." },
      test_name = { type = "string", description = "Exact name of the test function when kind=fix, else empty string." },
    },
    required = { "kind", "title", "thinking", "response", "test_code", "test_name" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  local allow_edit = (item.id ~= "keep_design" and item.id ~= "keep_and_document" and item.id ~= "over_abstract_contrast")
  if a.kind == "fix" and allow_edit then
    if edit_count == 0 then
      return nil, "call replace_in_file at least once before submitting kind=fix"
    end
    a.modified_content = content
  else
    a.modified_content = ""
  end
  return json.encode(a)
end)

local allow_edit = (item.id ~= "keep_design" and item.id ~= "keep_and_document" and item.id ~= "over_abstract_contrast")
if allow_edit then
  tools.offer({ replace, submit })
else
  tools.offer(submit)
end
return models.loop(models.get("default", { max_tokens = 12288 }))
```

#### System

You draft software design review analyses and minimal, compilable patches grounded strictly in caller outcomes. Keep reasoning tight and concise (under 400 words for `thinking` and under 400 words for `response`); put effort into making `modified_content` and `test_code` compile and behave accurately.

## Verify In Sandbox

```lua
local verifier = mcp:tool("adt-sandbox", "verify_rust_patch")
if verifier == nil then
  error("MCP tool adt-sandbox/verify_rust_patch is unavailable; check RUNVIL_MCP_CONFIG")
end

local drafts = var.drafts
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
```

## Judge And Emit

You are the final judge evaluating one API design training episode against the caller-first rubric.

**Hard gates (never override)**

1. Never choose a `"fix"` candidate unless its compiler receipt shows `gate_passed: true` (`original_test_failed: true`, `patched_test_passed: true`, and `existing_tests_passed: true`).
2. If the only reason the original test failed is `original_failure_kind: "compile_error"` (for example, testing a brand-new method name rather than proving a defect against the existing interface), penalize that heavily: prefer `"keep_design"` or return `decision: "drop"` unless the missing API itself is undeniably required by the real caller task and existing callers cannot express it cleanly.
3. Choose `"keep_design"` when no real defect survived comparison OR when every proposed fix adds more caller ceremony/migration cost than harm prevented. Restraint is a high-value positive training example!
4. Reject the entire episode (`decision: "drop"`) if no candidate is trustworthy enough to train a model on.
5. For `dpo_rejected`, pick the most **tempting plausible mistake** (for example: the `over_abstract_contrast` refactor that adds needless ceremony, a draft that invented a fake critique on a sound API, or a fix that failed the compiler gate). Do NOT pick a trivially empty or garbled `worker_error`. If no strong contrasting rejected response exists, leave `dpo_rejected` as `""`.

---

Module: `{{var.module_label}}` ({{args.language}}, license: {{args.license}}, commit: {{args.commit}})

**Task brief**

{{var.task.task_brief}}

**Comparison summary**

```json
{{var.comparison_json}}
```

**Candidate drafts and compiler receipts**

```json
{{var.drafts_summary_json}}
```

Call `submit_verdict` once to finalize the episode.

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
messages:user(prose)

local submit = tools.adhoc({
  name = "submit_verdict",
  description = "Submit final judgment plus polished SFT and DPO outputs.",
  parameters = {
    type = "object",
    properties = {
      decision = { type = "string", enum = { "accept_fix", "accept_keep_design", "drop" } },
      chosen_strategy_id = { type = "string" },
      rejected_strategy_id = { type = "string" },
      judge_notes = { type = "string" },
      rejected_reason = { type = "string" },
      training_prompt = { type = "string", description = "Self-contained user prompt presenting the module's public surface, callers, implementation, and task for SFT/DPO training." },
      chosen_thinking = { type = "string", description = "Concise working analysis from Steps 1-3 (fresh reader, compare with evidence, trace to causes) leading into Step 4." },
      chosen_response = { type = "string", description = "Step 4 report ranked by mistakes prevented, work saved, and migration cost, stating either the exact change and its new or existing verification test or missing evidence needed, ending with what stays unchanged (including incidental behavior left unpromised) and why, plus open questions." },
      dpo_rejected = { type = "string", description = "Complete rejected response for DPO contrast, or empty string if none qualifies." },
      quality_score = { type = "integer", description = "1 (noisy/drop) to 5 (gold benchmark quality)." },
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
      "quality_score",
    },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  if a.quality_score < 1 or a.quality_score > 5 then
    return nil, "quality_score must be between 1 and 5"
  end
  if a.decision ~= "drop" then
    local resp = (a.chosen_response or ""):gsub("^%s+", ""):gsub("%s+$", "")
    local upper = resp:upper()
    if #resp < 80 or upper == "PLACEHOLDER" or upper:find("PLACEHOLDER", 1, true) then
      return nil, "chosen_response must contain the complete Step 4 report, never a placeholder or stub"
    end
    local prompt_txt = (a.training_prompt or ""):gsub("^%s+", ""):gsub("%s+$", "")
    if #prompt_txt < 40 then
      return nil, "training_prompt must be non-empty and self-contained"
    end
  end
  var.verdict = a
  return "ok"
end)

tools.offer(submit)
models.loop(models.get("strong", { max_tokens = 24576 }))
if not var.verdict then error("submit_verdict produced no verdict") end

-- Hard mechanical safety check: never emit accept_fix without a passing compiler receipt.
local chosen_receipt = nil
for i = 1, #var.verified_drafts do
  if var.verified_drafts[i].strategy_id == var.verdict.chosen_strategy_id then
    chosen_receipt = var.verified_drafts[i].receipt
  end
end
if var.verdict.decision == "accept_fix" and (not chosen_receipt or not chosen_receipt.gate_passed) then
  var.verdict.decision = "drop"
  var.verdict.judge_notes = "[auto-dropped: chosen fix lacked gate_passed=true] " .. (var.verdict.judge_notes or "")
end

local output = {
  seed_id = args.seed_id,
  repo = args.repo,
  repo_url = args.repo_url,
  commit = args.commit,
  license = args.license,
  crate = args.crate,
  file_path = args.file_path,
  language = args.language,
  task = var.task,
  predictions = var.predictions,
  comparison = var.comparison,
  drafts = summary,
  verdict = var.verdict,
}

return json.encode(output)
```

### System

You are a principal library author judging API design review episodes. Reward caller simplicity, verified behavioral defects, minimal fixes, and calibrated restraint. Penalize over-engineering, lint noise, and unverified claims. Keep internal reasoning brief and decisive: trust the compiler receipts, do not re-derive every draft from scratch, and keep `chosen_thinking` and `chosen_response` crisp and sharp (no bloated repetition).
