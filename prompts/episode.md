---
name: episode
title: Unified API Design Training Episode Generator
description: >-
  Generates one caller-first SFT and DPO training episode across Rust, C++,
  Python, JavaScript, C, and Go using declarative Markdown sections, blind
  fresh readers, neutral rulebook probes, sandbox verification, fact
  recording, and a fresh prose writer.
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
    sources:
      type: array
      items:
        type: string
      default: []
    companions:
      type: array
      items:
        type: string
      default: []
    public_surface:
      type: string
    private_impl:
      type: string
    focused_code:
      type: string
      default: ""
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
3. `Probe Findings` fans out 11 neutral single-clause checks from the API
   design rulebook over the code, callers, and blind guesses. Only `yes`
   answers move forward, and `Dedupe Findings` merges repeats while keeping
   every distinct fact and quote.
4. `Draft Candidates` prepares competing options (`minimal_fix`,
   `keep_and_document`, and `over_abstract_contrast`), and `Verify In Sandbox`
   checks patches offline in Docker with no network access.
5. `Judge And Record Facts` reads the source, callers, findings, and clean
   receipts, records 4-6 decisive facts with exact quotes, and picks a verdict.
6. `Write Card` starts fresh with only those saved facts and quotes, turning
   them into clear prose without guessing or inventing new code.

**Guiding principles (what we measured and why)**

- **Separate fact gathering from writing.** Asking one call to verify facts,
  judge tradeoffs, and stay short made the model compress code into bugs. A
  fresh writer given only saved facts stays naturally focused and accurate.
- **Give the judge the real code and callers.** Asking a model to quote files
  it cannot see leads to guesses and broken snippets. Passing the source and
  callers directly removed broken-code defects across our pilot checks.
- **Prefer neutral yes/no checks over defect hunting.** Words like "report a
  finding" or "report a defect" push 30B-35B models to invent clever bugs. In
  our full 6-language sweep (49 seeds, 485/490 checks, 75.3% mean KV cache),
  single-clause `submit_check(answer, quote, outcome)` questions anchored to
  the first word of `answer` achieved **0/485 polarity flips (0.00%)** and
  **458/485 verbatim quotes (94.4%)**.
- **Keep probe questions tight and single-clause.** Double-clause "or"
  questions flipped `yes`/`no` polarity. Broad questions fired too often on
  dynamic languages (for example, saying "JS has no type system") or flagged
  ordinary helper reuse, so ask about concrete contracts and inline copies.
- **Drop negative probe names from tool schemas.** Extra `report_*` names add
  bias and tokens. One generic `submit_check` tool keeps schemas tiny and
  gives ~98-99% cross-probe KV cache reuse because every worker shares the
  same tool list and context prefix.
- **Keep `Design Task` to one short 3-bullet system prompt.** Longer rules made
  smaller models drop backticks. Naming exact forbidden guesses (undefined
  behavior, crashes, empty optionals, thread safety) stopped hallucinated
  failures across all 6 languages.
- **Match each step to the model that follows its rules.** In our 4-model by
  4-language `Design Task` test, `strong` (`Ornith-1.0-35B`) stayed clean on
  all 4 languages in 9.8s average with zero hallucinated failures, while
  `fast` (`Nemotron`) dropped backticks on 3 of 4 languages.
- **Keep prompts in Markdown and Lua small.** Store instructions and criteria
  in readable prose wrapped near 80 columns. Use `## Lib` helpers so sections
  only wire their tools and flow.
- **Hide internal debug text from models.** Keep raw Lua or harness error
  strings in debug files only. If a model sees an internal error string, it
  will faithfully repeat it on the training card.
- **Recover from length limits instead of losing episodes.** Retry
  `empty_reply` and `malformed_response` with a short nudge telling the model
  whether it ran out of reasoning space or truncated a tool call.

- **Split double-clause probes and keep `P6` scoped to inline copies.** In
  our 12-seed, 6-language follow-up, splitting `P2` into error-reporting and
  mutation checks hit **0 flips** and **17% `yes`**, `P4` narrowed to public
  constructors/factories dropped from **92% to 67% `yes` (12/12 verbatim)**,
  and inline-only `P6` dropped from **96% to 58% `yes`**.

- **Use `default` for `Dedupe Findings`.** In our 4-model by 6-language
  benchmark (24 calls), `default` (`deepseek-v4-flash`) kept **30/30 verbatim
  quotes (100%)** in **6.3s average**, over 6x faster than `creative`
  (`36/37`, 39.0s) and sharper than `strong` (`33/37`, 20.5s).

- **Match thinking mode to the step.** On `small` (`deepseek-flash`), use
  `effort = "low"` for code reasoning (`Design Probes`: **66/66**, **0 flips**,
  **98.5% verbatim**, **87.3% KV cache** in 41.3s; `thinking = false` bailed
  out with `unclear` on 38/66). Use `thinking = false` for mechanical merging
  (`Dedupe Findings`: **37/37 quotes kept (100%)** in **5.7s** vs 27.0s and a
  dropped Go batch on `effort = "low"`). On `Write Card`, `effort = "low"`
  beat `thinking = false` on both quote fidelity (**33/34 = 97.1%** vs 88.2%)
  and conciseness (**74L / 388w** vs 84L / 508w) in 9.5s total.

- **Keep diverse models; anchor the bar with "default to keep".** In a clean
  12-good vs 12-bad calibration (192 calls, 6 languages), `fast` (`Nemotron`)
  flipped from **0% specificity / 87.5% change** on a neutral prompt to
  **91.7% specificity / 75% precision / 58.3% balanced accuracy** under a
  "default to keep unless quoting a concrete bug" bar. Each model caught real
  bugs the others missed (union **5/12 caught, 1/12 false positive = 83%
  precision**).

- **Focus context on the function or hunk, not whole files.** On paired
  pre-fix vs post-fix commits across all 6 languages, comparing two full files
  scored **5/13 (38.5%, 15 errors)**, while comparing focused `±12`-line hunks
  jumped to **11/12 (91.7%, 0 errors)**. General yes/no probes describe API
  properties (`net = -4` on 2-line bug diffs), so pair them with focused
  context and sandbox tests for bug detection.

- **Gate finished cards with 3 parallel blind card-following checks.** On
  our v2 Rust card, 1 of 3 strict `small` (`effort = "low"`) checks caught
  the exact ownership contradiction a frontier reviewer caught (37s total).

**How we keep outputs honest and aligned**

- **Blind first.** Fresh readers never see private code, tests, or history.
- **Unclear beats guessing.** Probes return `unclear` when deciding code is
  hidden, and must never speculate about bodies outside the excerpt.
- **Verify fixes mechanically.** When a sandbox exists, `accept_fix` requires
  `gate_passed: true` on a test that fails before the edit and passes after.
- **Short negative rules.** Keep "do not" alignment rules brief and direct so
  models follow them reliably without drifting.
- **Never judge a design by a broken draft.** A bad compile attempt in one
  candidate does not mean the underlying API idea is wrong.
- **Grow this comment as we learn.** Whenever a small test proves a better
  pattern, record both the rule and the reason here.

---

## System Prompts

Short 3-bullet system prompts kept together at the top so they are easy to
read, compare, and tune.

### Design Task

* Use backticks for types, symbols, and method names.
* Put full signatures or multi-step call expressions in language-tagged fenced
  code blocks with connecting prose.
* Never claim undefined behavior, crashes, empty optionals, or thread safety
  unless the declarations state it.

### Design Probe

* Answer strictly from lines visible in the excerpt; return `unclear` when the
  deciding code is not shown.
* Copy `quote` verbatim from the excerpt so the reader can check your answer
  without opening the file.
* Do not hunt for extra bugs outside the exact question asked.

### Dedupe

* Deduplicate findings strictly from the JSON supplied.
* Never invent new claims or drop any distinct fact, symbol, error code, or
  verbatim quote when merging.
* Keep `answer` and `quote` concise and readable.

### Draft

* Draft concise, caller-first API design candidates grounded in quoted
  evidence.
* Preserve existing indentation and whitespace when editing files.
* Think briefly (at most 5 short bullets) and call `submit_draft` right away.

### Judge

* Record 4 to 6 decisive caller-relevant facts with `record_fact` first, then
  call `submit_verdict`.
* Never choose `accept_fix` when a verifier ran unless `gate_passed: true`.
* Never reject a good design just because a draft patch hit a compile or
  harness error; write `rejected_reason` in plain English (no raw
  `gate_reason` slugs).

### Writer

* Write a standalone answer strictly from the recorded facts and verbatim
  source quotes; never paste raw JSON, mention a contrasting draft, or quote
  internal fields (`gate_passed`, `gate_reason`, `not_a_patch`, probe lists).
* Match the decision label: for `accept_keep_design`, defend keeping the
  existing API without sneaking in a new public method signature.
* Backtick individual symbols (1-2 inline); put full signatures and multi-token
  call expressions in fenced code blocks. Never use internal strategy slugs.

## Design Probes

Neutral, language-independent checks grounded in the API design rulebook. Each
numbered line becomes one parallel `submit_check` call sharing the exact same
tool schema and context prefix. No probe names are shown to the model.

1. Does the common caller action require following multiple steps in a
   specific order?
2. Do two public overloads with the same name report errors differently
   (for example, throwing vs returning)?
3. Do two public methods or overloads with the same name differ in whether
   they mutate the receiver or argument?
4. Is the unsafe call shorter to write than the safe call?
5. Does any public constructor or factory store caller input without checking
   its invariants first?
6. Can bad input pass past the public entry point without a check or error?
7. Is one rule or policy reimplemented inline in more than one place (not just
   calling a shared helper)?
8. Does a result force the caller to convert or unwrap it before the next
   call?
9. Does this excerpt leave unclear what stays usable after failure or close?
10. Does checking or reading the object mutate or cache state seen later?
11. Does keeping a returned value past the current expression break validity?

### Language Probe

Probe #12 is appended automatically based on `args.language` so each language
checks its own classic footgun in one single-clause question:

- `c`: Is any pointer or buffer parameter used without checking `NULL` or
  length first?
- `cpp`: Does any returned view, reference, or pointer risk outliving the
  object it borrows?
- `rust`: Can a caller trigger a panic (`unwrap`, `expect`, indexing) through
  public input?
- `go`: Does any call path ignore or drop a returned `error` value?
- `python`: Does any public function swallow a broad exception silently?
- `javascript`: Does any function assign caller-supplied keys onto a plain
  object without guarding prototype keys?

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

Using ONLY the public surface below, write a concise external-caller brief
using what is ALREADY exported (do not ask to add a new method, function, or
overload inside the module):

1. One routine real-world task for an external caller.
2. One failure, invalid-input, timeout, cancellation, lifetime, move,
   mutation, or retry scenario. If a doc comment already promises a guard,
   frame it as verifying that guarantee rather than claiming it crashes.
3. One plausible small requirement change callers might need next.

```lua
local lib = require("/Lib")
var.module_label = args.crate .. "/" .. args.file_path
var.verifier_name, var.test_rules = lib.profile(
  prompt.section("/Language Profiles", "list").items,
  args.language
)
var.has_verifier = (var.verifier_name ~= "none")
var.review_surface = (#(args.focused_code or "") > 0)
  and args.focused_code
  or args.public_surface
var.review_impl = (#(args.focused_code or "") > 0)
  and args.focused_code
  or args.private_impl

context:system(prompt.section("/System Prompts/Design Task"))
context:user(
  prose .. "\n\n```" .. args.language .. "\n" .. var.review_surface .. "\n```"
)

lib.offer_tool("submit_task", "Save the three-part caller brief.", {
  routine_task = "External-caller task using only exported APIs.",
  failure_scenario = "Concrete failure, close, cancel, or retry scenario.",
  policy_change = "One small requirement change callers might need next.",
}, function(a)
  for _, fld in ipairs({ "routine_task", "failure_scenario", "policy_change" }) do
    local msg = lib.lint_prose(a[fld] or "")
    if msg then return nil, fld .. ": " .. msg end
  end
  var.task = a
  var.task_brief =
    "**Routine:** " .. a.routine_task
    .. "\n\n**Failure:** " .. a.failure_scenario
    .. "\n\n**Hypothetical next change:** " .. a.policy_change
  return "ok"
end, { stop = true })

lib.loop_with_retry("creative", 4096, 8192, 2)
if not var.task then error("submit_task produced no task brief") end
```

## Blind Readers

```lua
local lib = require("/Lib")
local readers = lib.parse_items(prompt.section("Lenses", "list").items)
local predictions = lib.decode_results(
  tasks.fanout("RunReader", readers),
  readers,
  function(e, item)
    e.lens = item.text
    e.reader_role = item.name
    return e
  end
)

if #predictions == 0 then error("no blind reader predictions returned") end
var.predictions = predictions
var.predictions_json = json.encode(predictions)
store.write("predictions.json", var.predictions_json)
```

### Lenses

- `small`: Routine caller trying to finish cleanly and safely from the
  public surface and docs alone.
- `fast`: Cautious systems caller checking failure, cancellation, lifetime,
  mutation, defaults, exceptions, and retry safety.

### RunReader

```lua
return execute("fresh-reader.md", {
  language = args.language,
  module_label = var.module_label,
  public_surface = var.review_surface,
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
  private_impl = var.review_impl,
})

local questions = prompt.section("/Design Probes", "list").items
local lang_probes = lib.parse_items(
  prompt.section("/Design Probes/Language Probe", "list").items
)
for _, lp in ipairs(lang_probes) do
  if lp.name == args.language then
    questions[#questions + 1] = lp.text
  end
end
local items = {}
for i, q in ipairs(questions) do
  items[#items + 1] = { index = i, question = q }
end

local checks = lib.decode_results(tasks.fanout("RunProbe", items), items)
local yes_findings = json.array()
for _, c in ipairs(checks) do
  if c.outcome == "yes" then yes_findings[#yes_findings + 1] = c end
end

var.raw_findings = yes_findings
var.raw_findings_json = json.encode(yes_findings)
var.findings = yes_findings
var.findings_json = var.raw_findings_json
store.write("probe_checks.json", json.encode(checks))
store.write("raw_findings.json", var.raw_findings_json)
log("probes: " .. #yes_findings .. "/" .. #items .. " answered yes")
```

### RunProbe

Question: {{item.question}}

Call `submit_check` once.

```lua
local lib = require("/Lib")
context:system(prompt.section("/System Prompts/Design Probe"))
context:user(var.shared_context)
context:user(prose)

local out = nil
lib.offer_tool(
  "submit_check",
  "Record yes, no, or unclear with the exact line(s) that decide it.",
  {
    answer = "Start with Yes, No, or Unclear, then explain in 1-2 sentences.",
    quote = "Verbatim 1-to-5-line excerpt deciding it, or empty if unclear.",
    outcome = {
      type = "string",
      enum = { "yes", "no", "unclear" },
      description = "Must match the first word of answer (Yes/No/Unclear).",
    },
  },
  function(a)
    a.question = item.question
    out = a
    return "ok"
  end,
  { stop = true }
)

local ok, err = pcall(lib.loop_with_retry, "creative", 8192, 12288, 1)
if not ok then log("probe #" .. item.index .. " failed: " .. tostring(err)) end
return out and json.encode(out) or ""
```

## Dedupe Findings

Merge overlapping `yes` answers below into one clean list. Combine entries for
the same root issue while preserving every distinct fact, symbol, line number,
and verbatim quote. Call `keep_finding` once per distinct item, then `done`.

**Probe answers (`yes`)**

```json
{{var.raw_findings_json}}
```

```lua
local lib = require("/Lib")
if #var.raw_findings > 1 then
  local deduped = json.array()
  context:system(prompt.section("/System Prompts/Dedupe"))
  context:user(prose)

  local keep = lib.tool(
    "keep_finding",
    "Keep one distinct item preserving every fact and verbatim quote.",
    {
      answer = "Merged factual answer preserving every distinct detail.",
      quote = "Verbatim source quote(s) from the merged entries.",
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
  local ok = pcall(lib.loop_with_retry, "small", 6144, 10240, 2)
  if ok and #deduped > 0 then
    var.findings = deduped
    var.findings_json = json.encode(deduped)
    log("deduped " .. #var.raw_findings .. " -> " .. #deduped)
  end
end
var.defect_found = (#var.findings > 0)
store.write("findings.json", var.findings_json)
```

## Draft Candidates

```lua
local lib = require("/Lib")
local roles = {
  minimal_fix = "default",
  keep_and_document = "fast",
  over_abstract_contrast = "small",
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

local drafts = lib.decode_results(
  tasks.fanout("RunDrafter", strategies),
  strategies,
  function(d, item)
    d.strategy_id = item.id
    d.model_role = item.model_role
    return d
  end
)

var.drafts = drafts
store.write("drafts.json", json.encode(drafts))
```

### Strategies

- `minimal_fix`: Propose the smallest caller-first fix preventing a reported
  issue. When a verifier is enabled, apply targeted edits with
  `replace_in_file` (preserving indentation) and supply a runtime test.
- `keep_and_document`: Make the strongest honest case for keeping the existing
  interface unchanged (or clarifying docs alone). Show how callers stay safe
  and what stays unpromised.
- `over_abstract_contrast`: Propose a plausible competing design a careful
  engineer might actually consider (for example, an extra wrapper type, owned
  return, exposed field, or policy option) that adds unnecessary surface or
  complexity for this caller task. Text only: one 15-to-30-line snippet.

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

context:system(prompt.section("/System Prompts/Draft"))
context:user(var.shared_context)
context:user(prose)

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
    local msg = lib.lint_prose(a.response or "")
    if msg then return nil, "response: " .. msg end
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

## Verify In Sandbox

```lua
local drafts = var.drafts
local verifier = var.has_verifier
  and mcp:tool("adt-sandbox", var.verifier_name)
  or nil
for _, d in ipairs(drafts) do
  local ready = d.kind == "fix"
    and #(d.modified_content or "") > 0
    and #(d.test_code or "") > 0
  if not var.has_verifier then
    d.receipt = {
      ok = true,
      gate_passed = false,
      gate_reason = "no_verifier_for_language",
    }
  elseif ready then
    local ok, raw = pcall(tools.call, verifier, {
      seed_id = args.seed_id,
      modified_content = d.modified_content,
      test_code = d.test_code,
      test_name = d.test_name or "",
    })
    local dec_ok, rec = pcall(json.decode, raw or "")
    d.receipt = (ok and dec_ok and type(rec) == "table") and rec or {
      ok = false,
      gate_passed = false,
      gate_reason = "mcp_call_error",
      raw = tostring(raw),
    }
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
4 to 6 sharp facts, skipping trivia, with exact verbatim quotes when code,
overloads, or error strings matter). Then call `submit_verdict` once.

```lua
local lib = require("/Lib")
local summary, by_id = lib.summarize_drafts(var.verified_drafts)
var.drafts_summary = summary
var.drafts_summary_json = json.encode(summary)
var.drafts_by_id = by_id

local facts = json.array()
context:system(prompt.section("/System Prompts/Judge"))
context:user(var.shared_context)
context:user(prose)

local record_fact = lib.tool(
  "record_fact",
  "Record one verified fact with an optional verbatim source quote.",
  {
    sentence = "Plain factual sentence (no internal strategy names).",
    quote = "Verbatim 1-to-5-line source/caller quote, or empty string.",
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
    decision = {
      type = "string",
      enum = { "accept_fix", "accept_keep_design", "drop" },
    },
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
    local msg = lib.lint_prose(a.rejected_reason or "")
    if msg then return nil, "rejected_reason: " .. msg end
    var.verdict = a
    return "ok"
  end,
  { stop = true }
)

tools.offer({ record_fact, submit })
lib.loop_with_retry("creative", 16384, 24576, 2)
if not var.verdict then error("submit_verdict produced no verdict") end

var.facts = facts
var.facts_json = json.encode(facts)
store.write("facts.json", var.facts_json)

local chosen = by_id[var.verdict.chosen_strategy_id]
local rejected = by_id[var.verdict.rejected_strategy_id]
var.verdict.dpo_rejected = (rejected and rejected.response) or ""
if var.verdict.decision == "accept_fix"
   and chosen and #(chosen.modified_content or "") > 0 then
  var.verdict.chosen_modified_content = chosen.modified_content
end
if var.has_verifier and var.verdict.decision == "accept_fix"
   and not (chosen and chosen.receipt and chosen.receipt.gate_passed) then
  var.verdict.decision = "drop"
  var.verdict.judge_notes = "[auto-dropped: unverified fix] "
    .. (var.verdict.judge_notes or "")
end

var.decision_label = (var.verdict.decision == "accept_fix")
  and "Recommend change"
  or ((var.verdict.decision == "accept_keep_design") and "Keep existing API" or "Dropped")
var.chosen_draft_response = (chosen and chosen.response) or ""
var.chosen_receipt_json = json.encode(
  lib.clean_receipt(chosen and chosen.receipt)
)
```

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
  context:system(prompt.section("/System Prompts/Writer"))
  context:user(prose)
  lib.offer_tool("submit_card", "Submit the finished Step 4 answer.", {
    chosen_response = "Final answer written strictly from the recorded facts.",
  }, function(a)
    local msg = lib.lint_prose(a.chosen_response or "")
    if msg then return nil, msg end
    var.verdict.chosen_response = a.chosen_response
    return "ok"
  end, { stop = true })
  lib.loop_with_retry("creative", 12288, 16384, 2)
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
      properties[k] = (v == "string")
        and { type = "string" }
        or { type = "string", description = v }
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
    local name, verifier, rules =
      raw:match("^`([^`]+)`%s*%(`([^`]+)`%):%s*(.+)$")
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
    local compiled_ok = (r and r.original_compiled ~= false
      and r.gate_reason ~= "original_compile_error_only"
      and r.gate_reason ~= "patched_compile_or_test_failed"
      and r.gate_reason ~= "mcp_call_error")
    if r and r.ok and compiled_ok and r.gate_reason ~= "not_a_patch"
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

--- Check prose outside fenced blocks for formatting rules and slug leaks.
function M.lint_prose(text)
  local body = (text or ""):gsub("```.-```", ""):gsub("%[[^%]]*%]%([^%)]*%)", "")
  if body:match("[%w_%.]+%([^%)`\n]*,[^%)`\n]*,[^%)`\n]*%)") then
    return "move multi-arg signatures into a language-tagged fenced code block"
  end
  for _, slug in ipairs({
    "minimal_fix", "keep_and_document", "over_abstract_contrast",
    "gate_passed", "gate_reason", "original_test_already_passed",
    "original_compile_error_only", "patched_compile_or_test_failed",
  }) do
    if body:find(slug, 1, true) then
      return "remove internal slug `" .. slug .. "` from prose"
    end
  end
  local unstyled = body:gsub("`[^`]*`", "")
  if unstyled:match("[%w_]+%.[%w_]+%([^%)\n]*%)")
     or unstyled:match("[%a_][%w_]*%(%)") then
    return "put backticks around every method/function call in prose"
  end
  return nil
end

--- Replace {{key}} placeholders in a Markdown template section.
function M.fill(tmpl, values)
  return (tmpl:gsub("{{([%w_]+)}}", function(k)
    local v = values[k]
    return (v == nil) and "" or tostring(v)
  end))
end

--- Retry models.loop on empty_reply / malformed_response with nudges.
function M.loop_with_retry(role, first_max, retry_max, max_retries, extra)
  local limit = max_retries or 2
  for attempt = 0, limit do
    local opts = { max_tokens = (attempt == 0) and first_max or retry_max }
    for k, v in pairs(extra or {}) do opts[k] = v end
    local ok, res = pcall(models.loop, models.get(role, opts))
    if ok then return res end
    local code = (type(res) == "table" and res.code) or ""
    local reason = (type(res) == "table" and res.finish_reason) or ""
    if not (code == "empty_reply" or code == "malformed_response")
       or attempt >= limit then
      error(res)
    end
    log("retrying " .. role .. " #" .. (attempt + 1) .. " (" .. code .. ")")
    if code == "empty_reply" and reason == "length" then
      context:user("Token limit hit in reasoning. Think briefly; call tool.")
    elseif code == "malformed_response" then
      context:user("Tool call truncated. Shorten fields; call tool once.")
    else
      context:user("No tool call returned. Call the required tool now.")
    end
  end
end

return M
```
