---
name: js-episode
title: JavaScript API Design Training Episode Generator
description: Generates one node:test-verified SFT and DPO training episode from a JavaScript module using blind fresh readers, parallel candidate drafts, offline Docker node verification, and a strong judge.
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
    module_format:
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

# JavaScript API Design Training Episode Generator

## Design Task

Using ONLY the public JavaScript module surface below, write a concise, realistic caller brief:
1. One routine real-world task for an external JS caller using what is already exported (do NOT ask to add a new named function inside this module).
2. One failure, invalid-input, abort/cancellation, mutation, prototype, or retry recovery scenario where the caller must know what already happened, what stays usable, and whether retrying is safe.
3. One plausible small policy or requirement change callers might need next.

Keep the brief concrete and strictly grounded in this module.

---

Module: `{{args.crate}}` / `{{args.file_path}}` ({{args.language}}, {{args.module_format}})

```javascript
{{args.public_surface}}
```

Call `submit_task` once.

```lua
var.seed_id = args.seed_id
var.module_label = args.crate .. "/" .. args.file_path

messages:system(prompt.section("System"))
messages:user(prose)

local submit = tools.adhoc({
  name = "submit_task",
  description = "Save the JavaScript caller task brief for blind fresh readers.",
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

You craft concrete, realistic JavaScript caller tasks strictly from a module's public declarations and JSDoc comments.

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

- Routine JavaScript caller trying to finish cleanly and safely from the public surface and JSDoc alone.
- Cautious systems JS caller checking mutation, defaults, async/error/abort behavior, prototype traps, and retry safety.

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

Check every consequential blind-caller prediction against documented promises, real callers, and the full module implementation.

Distinguish five categories:
- `documented_guarantee` - explicitly promised in JSDoc or signatures
- `relied_on_undocumented` - callers rely on it, yet docs omit it
- `incidental_detail` - true of today's code, not promised; callers should not depend on it
- `active_defect` - silent mutation, surprising default, error/abort hazard, prototype/coercion trap, split policy, or code/doc mismatch hurting a caller
- `open_question` - cannot be verified from the available material

Group related symptoms under one decision and keep independent issues separate. If the design earns keeping unchanged, set `defect_found` to `false`.

---

Module: `{{var.module_label}}`

**Task brief**

{{var.task.task_brief}}

**Blind reader predictions**

```json
{{var.predictions_json}}
```

**Real callers in this repository**

```javascript
{{args.callers_summary}}
```

**Full module implementation**

```javascript
{{args.private_impl}}
```

Call `submit_comparison` once.

```lua
var.predictions_json = json.encode(var.predictions)

messages:system(prompt.section("System"))
messages:user(prose)

local submit = tools.adhoc({
  name = "submit_comparison",
  description = "Record verified JavaScript API surprises, grouped causes, and defect assessment.",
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
            defect_axis = { type = "string", enum = { "none", "guarantee_gap", "hidden_state", "retry_hazard", "silent_mutation", "misleading_default", "split_policy", "misleading_name", "missing_validation", "type_gap" } },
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

tools.offer(submit)
models.loop(models.get("default", { max_tokens = 8192 }))
if not var.comparison then error("submit_comparison produced no comparison") end
store.write("comparison.json", json.encode(var.comparison))
log("comparison done: defect_found=" .. tostring(var.comparison.defect_found) .. ", severity=" .. var.comparison.severity)
```

### System

You compare blind JavaScript caller predictions against real implementation and callers. Keep analysis tight and evidence-grounded.

## Draft Candidates

```lua
var.comparison_json = json.encode(var.comparison)

local items = prompt.section("Strategies", "list").items
local strategies = {}
for _, raw in ipairs(items) do
  local id, role = raw:match("^`([^`]+)`:%s*(.+)$")
  if not id or not role then
    error("invalid strategy bullet: " .. tostring(raw))
  end
  if var.comparison.defect_found or id == "keep_and_document" or id == "over_abstract_contrast" then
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
      drafts[#drafts + 1] = { strategy_id = strategies[i].id, kind = "parse_error", raw = r.text }
    end
  else
    drafts[#drafts + 1] = { strategy_id = strategies[i].id, kind = "worker_error", raw = r.text or "" }
  end
end

var.drafts = drafts
store.write("drafts.json", json.encode(drafts))
log("drafted " .. tostring(#drafts) .. " candidates")
```

### Strategies

- `minimal_fix`: Propose the smallest caller-first JS fix that prevents the defect without breaking existing callers unnecessarily. Edit the target file with `replace_in_file` and provide a self-contained `node:test` file using `node:assert/strict` that fails via assertion or thrown error on the ORIGINAL unmodified module and passes after your fix.
- `keep_and_document`: Make the strongest honest case for keeping the existing interface unchanged (or clarifying JSDoc alone). Show how a caller stays safe today and what incidental behavior remains unpromised.
- `over_abstract_contrast`: Propose a compact over-engineered JS refactor adding 2 to 4 extra wrapper classes, strategy maps, option builders, or factories for hypothetical future callers. Keep it realistic enough to tempt a careless reviewer.

### RunDrafter

Draft one candidate following the strategy below.

Strategy ID: `{{item.id}}`
Instruction: {{item.role}}

Module: `{{var.module_label}}` ({{args.module_format}})

**Task brief**

{{var.task.task_brief}}

**Comparison findings**

```json
{{var.comparison_json}}
```

**Original file (`{{args.file_path}}`)**

```javascript
{{args.private_impl}}
```

Rules when `kind` is `"fix"`:
- Do NOT rewrite the whole file. Apply targeted edits with `replace_in_file` (each `old_string` must match exactly once verbatim). Call `replace_in_file` multiple times for multiple edits.
- `test_code` must use Node 22 built-ins (`node:test`, `node:assert/strict`) only and import `./{{args.file_path}}` (ESM `import` for `esm`, CommonJS `require` for `cjs`). No network access (`--network=none`).
- Write `test_code` so it executes against BOTH the original file and your modified file and fails on the original via an assertion or runtime behavior bug (not a SyntaxError or missing export).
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
  description = "Submit one candidate JS fix or keep_design argument.",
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

You draft concise JavaScript API design reviews and minimal, valid patches grounded strictly in caller outcomes. Keep `thinking` and `response` crisp and accurate.

## Verify In Sandbox

```lua
local verifier = mcp:tool("adt-sandbox", "verify_js_patch")
if verifier == nil then
  error("MCP tool adt-sandbox/verify_js_patch is unavailable; check RUNVIL_MCP_CONFIG")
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

Evaluate the three drafts and their offline Docker `node --test` receipts.

**Hard gates**

1. Never choose `accept_fix` unless the chosen candidate's receipt shows `gate_passed: true` (`original_test_failed: true`, `patched_test_passed: true`, `existing_tests_passed: true`).
2. Prefer `accept_keep_design` when no concrete defect hurts callers or when every fix adds more ceremony/migration cost than harm prevented.
3. Choose `drop` if evidence is weak or all drafts are unreliable.
4. For `dpo_rejected`, pick the most tempting flawed contrast (typically `over_abstract_contrast` adding needless classes/wrappers, or a patch that failed the Node test gate).

---

Module: `{{var.module_label}}` (javascript, license: {{args.license}}, commit: {{args.commit}})

**Task brief**

{{var.task.task_brief}}

**Comparison findings**

```json
{{var.comparison_json}}
```

**Candidate drafts and Node test receipts**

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
messages:user(prose)

local submit = tools.adhoc({
  name = "submit_verdict",
  description = "Submit final JavaScript judgment plus polished SFT and DPO outputs.",
  parameters = {
    type = "object",
    properties = {
      decision = { type = "string", enum = { "accept_fix", "accept_keep_design", "drop" } },
      chosen_strategy_id = { type = "string" },
      rejected_strategy_id = { type = "string" },
      judge_notes = { type = "string" },
      rejected_reason = { type = "string" },
      training_prompt = { type = "string" },
      chosen_thinking = { type = "string", description = "Concise working analysis from Steps 1-3 leading into Step 4." },
      chosen_response = { type = "string", description = "Complete Step 4 report (never a placeholder or stub) ranked by mistakes prevented, work saved, and migration cost, ending with what stays unchanged and open questions." },
      dpo_rejected = { type = "string" },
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

-- Hard mechanical safety check: never emit accept_fix without a passing Node test receipt.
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

You are a veteran JavaScript library maintainer judging API design reviews of widely used libraries. Reward caller simplicity, explicit error/abort/mutation semantics, minimal surface, and verified node:test receipts. Penalize wrapper/factory over-engineering and unverified claims. Keep internal reasoning brief and write complete, sharp `chosen_thinking` and `chosen_response` text with no placeholders.
