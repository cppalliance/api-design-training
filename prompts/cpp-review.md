---
name: cpp-review
title: C++20 API Review Episode Generator
description: Generates one caller-first SFT and DPO review episode from a C++20 public header and its implementation using blind fresh readers, 5-way evidence classification, parallel drafts, and a strong judge.
runvil: 0
max_tool_iterations: 6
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

# C++20 API Review Episode Generator

## Design Task

Using ONLY the public C++20 header surface below, write a concrete, realistic caller brief:
1. One routine real-world task for an external C++20 caller using what is already exported (do NOT ask to add new helpers inside this header).
2. One failure, cancellation, lifetime, move, exception, or partial-state recovery scenario where the caller must know what already happened, what stays usable, and whether retrying is safe.
3. One plausible small policy or requirement change callers might need next.

Keep the brief tight and specific to this header.

---

Library: `{{args.crate}}` / `{{args.file_path}}` ({{args.language}})

```cpp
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
  description = "Save the C++20 caller task brief for blind fresh readers.",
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

You craft concrete, realistic C++20 caller tasks strictly from a header's public declarations and doc comments.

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

- Routine C++20 caller trying to finish cleanly and safely from the public header alone.
- Cautious systems C++20 caller checking lifetime, move/destruction, cancellation, allocations, implicit conversions, exceptions, and retry safety.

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

Check every consequential blind-caller prediction against the documented promises, existing callers, and full header/implementation.

Distinguish five categories:
- `documented_guarantee` - explicitly promised in public docs or signatures
- `relied_on_undocumented` - callers rely on it, yet public docs omit it
- `incidental_detail` - true of today's code, not promised; callers should not depend on it
- `active_defect` - interface trap, lifetime/cancellation/move hazard, split policy, implicit conversion, hidden allocation/compile cost, or code/doc mismatch actively hurting a caller
- `open_question` - cannot be verified from the available material

Group related symptoms under the single decision behind them and keep independent issues separate. Change one policy or representation on paper to see which callers and tests move together and who should own it.

---

Library: `{{var.module_label}}`

**Task brief**

{{var.task.task_brief}}

**Blind reader predictions (saved unchanged before looking inside)**

```json
{{var.predictions_json}}
```

**Real callers from examples and tests**

```cpp
{{args.callers_summary}}
```

**Full header and companion implementation**

```cpp
{{args.private_impl}}
```

Call `submit_comparison` once.

```lua
var.predictions_json = json.encode(var.predictions)

messages:system(prompt.section("System"))
messages:user(prose)

local submit = tools.adhoc({
  name = "submit_comparison",
  description = "Record verified C++20 API surprises, grouped causes, and defect assessment.",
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
            defect_axis = { type = "string", enum = { "none", "guarantee_gap", "lifetime_or_move", "cancellation_hazard", "implicit_conversion", "allocation_or_compile_cost", "split_policy", "misleading_name", "missing_validation", "type_gap" } },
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

You compare blind C++20 caller predictions against the real header, companion implementation, and callers. Focus strictly on real caller traps, lifetime/move/cancellation hazards, implicit conversions, allocation/compile costs, and split policy. Keep analysis tight and evidence-grounded.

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
  strategies[#strategies + 1] = { id = id, role = role }
end

local results = tasks.fanout(models.get("default", { max_tokens = 8192 }), "RunDrafter", strategies)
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

- `minimal_fix`: Propose the smallest caller-first interface or contract fix that removes the highest-value traps while keeping representation and ABI changes free where possible. Include exact before-and-after caller code, silent meaning shifts, tradeoff vs today's design, and a focused C++20 test or compile-fail check.
- `keep_and_document`: Make the strongest honest case for keeping the existing signatures and clarifying docs/contracts (or noting missing evidence). Show how a caller stays safe today and what incidental behavior remains unpromised.
- `over_abstract_contrast`: Propose a compact over-engineered C++20 redesign adding 2 to 4 unnecessary wrapper classes, policy templates, concepts, or builder objects for hypothetical future callers. Keep it realistic enough to tempt a careless reviewer.

### RunDrafter

Draft one Step 4 review candidate following the strategy below.

Strategy ID: `{{item.id}}`
Instruction: {{item.role}}

Library: `{{var.module_label}}`

**Task brief**

{{var.task.task_brief}}

**Comparison findings**

```json
{{var.comparison_json}}
```

Call `submit_draft` once.

```lua
messages:system(prompt.section("System"))
messages:user(prose)

local submit = tools.adhoc({
  name = "submit_draft",
  description = "Submit one Step 4 C++20 API review candidate.",
  parameters = {
    type = "object",
    properties = {
      kind = { type = "string", enum = { "fix", "keep_design" } },
      title = { type = "string" },
      thinking = { type = "string" },
      response = { type = "string" },
      repro_cpp = { type = "string", description = "Small self-contained C++20 test or compile-fail snippet showing the caller trap or verifying the contract." },
    },
    required = { "kind", "title", "thinking", "response", "repro_cpp" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  return json.encode(a)
end)

tools.offer(submit)
return models.loop(models.get("default", { max_tokens = 8192 }))
```

#### System

You draft concise, principal-engineer C++20 API design reviews grounded strictly in caller outcomes, lifetime/cancellation safety, and physical design (allocations, compile time, split compilation).

## Judge And Emit

Evaluate the three drafts against the caller-first design rubric.

**Rules**

1. Reward designs that eliminate real caller traps (lifetime, move, cancellation, implicit conversions, hidden allocations, header bloat) with the smallest change, ranked by mistakes prevented, work saved, and migration cost.
2. Do NOT accept a critique that only cites style nits, symmetry, or hypothetical callers.
3. Choose `accept_keep_design` when today's signatures already earn keeping (or only docs need tightening); choose `accept_fix` when a concrete interface or contract defect truly hurts callers; choose `drop` if evidence is weak or all drafts are unreliable.
4. For `dpo_rejected`, pick the most tempting flawed contrast (typically `over_abstract_contrast` adding needless templates/wrappers/builders, or a draft that glosses over a real lifetime/cancellation trap).
5. Note honestly that these C++20 repro snippets are **uncompiled review evidence** until verified in a full Boost toolchain container.

---

Library: `{{var.module_label}}` (cpp, license: {{args.license}}, commit: {{args.commit}})

**Task brief**

{{var.task.task_brief}}

**Comparison findings**

```json
{{var.comparison_json}}
```

**Candidate drafts**

```json
{{var.drafts_summary_json}}
```

Call `submit_verdict` once.

```lua
var.drafts_summary_json = json.encode(var.drafts)

messages:system(prompt.section("System"))
messages:user(prose)

local submit = tools.adhoc({
  name = "submit_verdict",
  description = "Submit final C++20 judgment plus polished SFT and DPO outputs.",
  parameters = {
    type = "object",
    properties = {
      decision = { type = "string", enum = { "accept_fix", "accept_keep_design", "drop" } },
      chosen_strategy_id = { type = "string" },
      rejected_strategy_id = { type = "string" },
      judge_notes = { type = "string" },
      rejected_reason = { type = "string" },
      training_prompt = { type = "string" },
      chosen_thinking = { type = "string", description = "Concise working analysis from Steps 1-3 (fresh reader, compare with evidence, trace to causes) leading into Step 4." },
      chosen_response = { type = "string", description = "Complete Step 4 report (never a placeholder or stub) ranked by mistakes prevented, work saved, and migration cost, stating either the exact change and verification test or missing evidence, ending with what stays unchanged (including incidental behavior left unpromised) and why, plus open questions." },
      dpo_rejected = { type = "string", description = "Complete contrasting rejected response, or empty string if none qualifies." },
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

local output = {
  seed_id = args.seed_id,
  repo = args.repo,
  repo_url = args.repo_url,
  commit = args.commit,
  license = args.license,
  crate = args.crate,
  file_path = args.file_path,
  language = args.language,
  compiled_verified = false,
  task = var.task,
  predictions = var.predictions,
  comparison = var.comparison,
  drafts = var.drafts,
  verdict = var.verdict,
}

return json.encode(output)
```

### System

You are a C++ committee veteran judging API design reviews of real Boost libraries. Reward caller simplicity, lifetime/cancellation/move safety, minimal surface, and physical design honesty. Penalize template/wrapper over-engineering, ungrounded critiques, and hiding uncertainty. Keep internal reasoning brief and write complete, sharp `chosen_thinking` and `chosen_response` text with no placeholders.
