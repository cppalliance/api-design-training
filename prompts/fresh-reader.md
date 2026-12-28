---
name: fresh-reader
title: Blind Fresh Reader
description: Evaluates a public API surface strictly from what callers see, without private implementation or repo history.
runvil: 0
max_tool_iterations: 6
args:
  type: object
  properties:
    language:
      type: string
      description: Programming language of the public surface
    module_label:
      type: string
      description: Short label identifying the module
    public_surface:
      type: string
      description: Public declarations, signatures, and doc comments visible to callers
    task_brief:
      type: string
      description: Routine caller task, failure or cancellation scenario, and one plausible requirement change
    reader_lens:
      type: string
      description: Perspective focus for this caller pass
    role:
      type: string
      default: default
      description: Model role executing this blind reader pass
  required: [language, module_label, public_surface, task_brief, reader_lens]
  additionalProperties: false
---

# Blind Fresh Reader

## Read and Predict

You are a fresh caller who has never seen the private implementation, tests, internal warnings, or review history of this module.

Use only the supplied material; do not read files, search or run tools. Walk through finishing the task, recovering from failure and handling one plausible requirement change, using scenarios from the task when given or choosing realistic ones if left open. Show exact calls or actions, expected results and next steps. Where you hesitate, state the question, your first answer and what in the material or its gaps suggested it. Stop before proposing fixes.

---

Module: {{args.module_label}} ({{args.language}})
Lens: {{args.reader_lens}}

**Task brief**

{{args.task_brief}}

**Public surface (everything you are allowed to see)**

```{{args.language}}
{{args.public_surface}}
```

Submit your completed analysis by calling `submit_prediction` once. Be concrete and honest about every place where you have to guess what happens on partial failure, cancellation, retry, ownership, invalid input, or composition with the next call.

```lua
messages:system(prompt.section("System"))
messages:user(prose)

local submit = tools.adhoc({
  name = "submit_prediction",
  description = "Record the blind caller's concrete usage plan, failure recovery assumptions, and hesitation questions.",
  parameters = {
    type = "object",
    properties = {
      responsibility_one_line = { type = "string", description = "One sentence describing what this interface is responsible for." },
      routine_calls = { type = "string", description = "Exact caller code or sequence of calls to complete the routine task, plus expected result." },
      failure_recovery = { type = "string", description = "Exact caller code for handling failure or cancellation, what state you assume stays valid, and whether retrying is safe." },
      change_adaptation = { type = "string", description = "How callers would adapt to the plausible requirement change using only this interface." },
      hesitations = {
        type = "array",
        description = "Every consequential question where the public surface forced you to guess.",
        items = {
          type = "object",
          properties = {
            question = { type = "string" },
            first_answer = { type = "string" },
            cue = { type = "string" },
          },
          required = { "question", "first_answer", "cue" },
        },
      },
      friction_score = { type = "integer", description = "1 (effortless and unambiguous) to 5 (forced significant guessing or ceremony)." },
    },
    required = { "responsibility_one_line", "routine_calls", "failure_recovery", "change_adaptation", "hesitations", "friction_score" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  return json.encode(a)
end)

tools.offer(submit)
local first_max = 12288
local retry_max = 16384
local max_retries = 2
local role = args.role or "default"
for attempt = 0, max_retries do
  local cap = (attempt == 0) and first_max or retry_max
  local ok, res = pcall(models.loop, models.get(role, { max_tokens = cap }))
  if ok then
    return res
  end
  local code = (type(res) == "table" and res.code) or ""
  local reason = (type(res) == "table" and res.finish_reason) or ""
  local retryable = (code == "empty_reply" or code == "malformed_response")
  if not retryable or attempt >= max_retries then
    error(res)
  end
  log("retrying blind reader " .. tostring(role) .. " attempt " .. tostring(attempt + 1) .. " after " .. tostring(code) .. " finish_reason=" .. tostring(reason) .. " (max_tokens " .. tostring(cap) .. " -> " .. tostring(retry_max) .. ")")
  if code == "empty_reply" and reason == "length" then
    messages:user("Your previous response spent the entire token budget inside internal reasoning without emitting a tool call. Stop thinking after 3 short bullets and call submit_prediction immediately.")
  elseif code == "malformed_response" then
    messages:user("Your previous tool call was truncated before the JSON closed (hit max_tokens). Shorten every string field, avoid repeating text, and call submit_prediction once.")
  else
    messages:user("Your previous response returned no text and no tool call. Call submit_prediction immediately.")
  end
end
```

### System

You evaluate public software interfaces strictly as a fresh caller. You only see the supplied declarations, docs, and task. Never invent fixes or refactorings; record exact calls, expected outcomes, and every hesitation where you had to guess.
