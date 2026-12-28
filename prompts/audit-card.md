---
name: audit-card
title: Blind Review Card Auditor
description: Audits a single rendered human review card using three independent local models (no raw JSON, no private source) and synthesizes verdict, confirmed defects, and prompt-level fixes.
runvil: 0
max_tool_iterations: 8
args:
  type: object
  properties:
    seed_id:
      type: string
    language:
      type: string
    card_markdown:
      type: string
  required: [seed_id, language, card_markdown]
  additionalProperties: false
---

# Blind Review Card Auditor

## Blind Audit

```lua
local lens_items = prompt.section("Lenses", "list").items
local auditors = {}
for _, raw in ipairs(lens_items) do
  local role, lens = raw:match("^`([^`]+)`:%s*(.+)$")
  if not role or not lens then
    error("invalid lens bullet (expected `- `role`: lens`): " .. tostring(raw))
  end
  auditors[#auditors + 1] = { role = role, lens = lens }
end

local results = tasks.fanout("RunAuditor", auditors)
local audits = json.array()
for i, r in ipairs(results) do
  if r.ok and r.text and r.text ~= "" then
    local ok, decoded = pcall(json.decode, r.text)
    if ok and type(decoded) == "table" then
      decoded.auditor_role = auditors[i].role
      decoded.lens = auditors[i].lens
      audits[#audits + 1] = decoded
    else
      audits[#audits + 1] = { auditor_role = auditors[i].role, lens = auditors[i].lens, parse_error = true, raw = r.text }
    end
  else
    audits[#audits + 1] = { auditor_role = auditors[i].role, lens = auditors[i].lens, worker_error = true, raw = r.text or "" }
  end
end

if #audits == 0 then error("no blind card audits returned") end
var.audits = audits
store.write("audits.json", json.encode(audits))
log("collected " .. tostring(#audits) .. " blind card audits for " .. args.seed_id)
```

### Lenses

- `fast`: Strict task-fairness and technical reviewer. Check whether Task bullets are concrete and internally consistent (never "None" or contradictory), whether Winner's claims match its own evidence and automated check line, and whether Winner deserves its Outcome label.
- `creative`: Busy human reviewer trying to finish this card in about 1 minute. Check readability, heading structure, code formatting (only 1-2 symbols inline in backticks; never unstyled code; full signatures or call chains in language-tagged fenced code blocks connected by grammatical prose), whether Rejected is a fair readable contrast (not a giant code dump or broken artifact), and whether you can confidently check one verdict box without opening raw logs.
- `strong`: Data-hygiene and rubric auditor. Catch leaked full files, trailing JSON/prompt artifacts (like `thinking:` or stubs), doc-only tests disguised as behavioral fixes, suspicious `lines_changed` relative to "tiny edit" claims, mismatched `Why rejected` text, and weak or missing `Change` policy scenarios.

### RunAuditor

```lua
local lib = require("/Lib")
assert(type(args.card_markdown) == "string" and #args.card_markdown > 100, "card_markdown missing or too short")
messages:system(prompt.section("System"))
messages:user(
  "You are reviewing ONE training-data review card blindly. You have NO access to raw JSON logs or repository files. Inspect the card strictly as written, try to complete its Your verdict form, and flag every concrete defect you can quote directly from the card.\n\n"
  .. "Seed: `" .. args.seed_id .. "` (" .. args.language .. ")\n"
  .. "Focus lens: " .. item.lens .. "\n\n"
  .. "===== REVIEW CARD START =====\n"
  .. args.card_markdown .. "\n"
  .. "===== REVIEW CARD END =====\n\n"
  .. "Call `submit_audit` once."
)

local submit = tools.adhoc({
  name = "submit_audit",
  description = "Submit one blind audit filling out the card's verdict form and listing concrete defects.",
  parameters = {
    type = "object",
    properties = {
      verdict = { type = "string", enum = { "yes_keep", "no_wrong_or_broken", "no_bad_tradeoff", "no_bad_task" } },
      one_minute_readable = { type = "boolean" },
      card_defects = {
        type = "array",
        items = {
          type = "object",
          properties = {
            severity = { type = "string", enum = { "low", "medium", "high" } },
            category = {
              type = "string",
              enum = {
                "formatting_or_artifact",
                "dumped_full_file",
                "weak_or_contradictory_task",
                "dishonest_or_unsupported_claim",
                "bad_patch_size",
                "doc_only_test",
                "weak_contrast",
                "verdict_mismatch",
                "other",
              },
            },
            quote_or_location = { type = "string", description = "Short exact snippet or section name on the card." },
            issue = { type = "string", description = "Concrete explanation of what is wrong." },
          },
          required = { "severity", "category", "quote_or_location", "issue" },
        },
      },
      notes = { type = "string", description = "Concise plain-English note matching the card's Notes field." },
    },
    required = { "verdict", "one_minute_readable", "card_defects", "notes" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  return json.encode(a)
end)

tools.offer(submit)
local ok, res = pcall(lib.loop_with_retry, item.role, 8192, 12288, 2)
if not ok then
  return json.encode({ worker_error = true, error = tostring(res) })
end
return res
```

#### System

You audit AI-generated API design training review cards blindly. Judge strictly from the card text shown. Never invent hidden repo facts; quote the exact line or section for every defect you flag. Two conventions are intentional and must NOT be flagged as defects: (1) the trailing `Audit log (...): ../raw/<seed>.json` footer is reviewer provenance metadata, and (2) `Hypothetical next change (for callers)` is the evolution question given to blind callers, not a requirement that Winner implement that change. Think briefly (at most 3 short bullets) and call `submit_audit` immediately.

## Synthesize

```lua
var.audits_json = json.encode(var.audits)
local lib = require("/Lib")
messages:system(prompt.section("System"))
messages:user(
  "Combine the three independent blind card audits into one actionable verdict for this card and concrete, reusable prompt or renderer fixes.\n\n"
  .. "Seed: `" .. args.seed_id .. "` (" .. args.language .. ")\n\n"
  .. "===== REVIEW CARD START =====\n"
  .. args.card_markdown .. "\n"
  .. "===== REVIEW CARD END =====\n\n"
  .. "**Independent blind audits**\n\n```json\n"
  .. var.audits_json .. "\n```\n\n"
  .. "Call `submit_summary` once."
)

local submit = tools.adhoc({
  name = "submit_summary",
  description = "Synthesize the three blind audits into one card verdict, confirmed defects, and reusable prompt fixes.",
  parameters = {
    type = "object",
    properties = {
      final_verdict = { type = "string", enum = { "yes_keep", "no_wrong_or_broken", "no_bad_tradeoff", "no_bad_task" } },
      agreement = { type = "string", enum = { "3/3", "2/3", "split" } },
      confirmed_defects = {
        type = "array",
        items = {
          type = "object",
          properties = {
            severity = { type = "string", enum = { "low", "medium", "high" } },
            category = { type = "string" },
            evidence = { type = "string" },
            fix_target = { type = "string", enum = { "episode_prompt", "card_renderer", "sandbox_gate", "seed_extractor", "none" } },
          },
          required = { "severity", "category", "evidence", "fix_target" },
        },
      },
      prompt_fixes = {
        type = "array",
        items = { type = "string" },
        description = "Reusable rule or renderer improvements that prevent these defects across future batches.",
      },
      filled_verdict_summary = { type = "string", description = "2 to 3 plain-English sentences summarizing why this card passed or failed." },
    },
    required = { "final_verdict", "agreement", "confirmed_defects", "prompt_fixes", "filled_verdict_summary" },
    additionalProperties = false,
  },
  stop = true,
}, function(a)
  var.summary = a
  return "ok"
end)

tools.offer(submit)
lib.loop_with_retry("default", 12288, 16384, 2)
if not var.summary then error("submit_summary produced no summary") end

return json.encode({
  seed_id = args.seed_id,
  language = args.language,
  audits = var.audits,
  summary = var.summary,
})
```

### System

You synthesize three independent blind review-card audits into a single honest verdict. Discard ungrounded nitpicks, keep only defects backed by direct quotes from the card, and distinguish one-off card errors from reusable prompt or renderer fixes. Think briefly (at most 3 short bullets) and call `submit_summary` immediately.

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
