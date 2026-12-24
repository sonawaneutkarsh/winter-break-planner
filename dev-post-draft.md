---
title: My planner agent read the same schedule five times. Sentry traces showed the token bill.
published: false
tags: devchallenge, sentrychallenge
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02).*

<!-- DRAFT — not posted. Before publishing: add Sentry screenshots,
     demo link/video, and code link. See README.md checklist. -->

## What I Built

A small winter-break planner agent. You ask it to plan Dec 24–27 around
your deadlines, and it works through four tools before answering:
`read_schedule`, `fetch_deadlines`, `estimate_work`, and
`check_constraints`.

The planner itself is a deterministic local mock (`mock-planner-1`). No
paid API, no network, same result every run. I built it that way on
purpose: I wanted to debug the agent loop and its cost, not fight a
model. Token counts are estimates from the text sent to the planner
(~4 chars/token), and I say so wherever I use them.

Full disclosure: I built this with AI assistance, which the challenge
rules allow. The bug below is real in the code I shipped, and the
numbers are from actual local runs.

## Demo

<!-- TODO (Utkarsh): embed a short screen recording of
     `.venv/bin/python agent.py --mode both` plus the Sentry trace view,
     or link a working demo. Required by the challenge. -->

## Code

<!-- TODO (Utkarsh): link the public repo after you approve publishing it.
     A public repo is optional for this challenge. -->

## How I Traced My Agent with Sentry

Python SDK (`sentry-sdk` 3.1.0), manual instrumentation following
Sentry's GenAI span conventions, because a hand-written loop has no
framework integration to auto-instrument. One run is one trace:

```text
invoke_agent Winter Break Planner        gen_ai.invoke_agent
├── chat mock-planner-1                  gen_ai.chat        (x5)
├── execute_tool read_schedule           gen_ai.execute_tool
├── chat mock-planner-1
├── execute_tool fetch_deadlines         gen_ai.execute_tool  (error)
├── execute_tool fetch_deadlines         gen_ai.execute_tool  (retry, ok)
├── chat mock-planner-1
├── execute_tool estimate_work
├── chat mock-planner-1
├── execute_tool check_constraints
└── chat mock-planner-1                  (final answer)
```

- `gen_ai.chat` spans carry the model, input/output messages, finish
  reason (`tool_calls` vs `stop`), and
  `gen_ai.usage.input_tokens` / `output_tokens` / `total_tokens`.
- `gen_ai.execute_tool` spans carry the tool name, arguments, and
  result. A failed call gets error status and `error.type`.
- Every span in a run carries the same `gen_ai.conversation.id`
  (one id per run, e.g. `planner-buggy-<timestamp>`), so the two versions
  sit side by side in the Conversations view.
- Run totals live on the root span under `planner.*`, not
  `gen_ai.usage.*`, so dashboard token sums don't double-count.

The DSN comes from the environment. With no DSN set, a local capture
transport writes the exact envelopes the SDK would have sent to a
JSONL file, so the demo runs offline.

## What the Traces Showed

### 1. How the agent performs

Same question, same final answer, two versions:

| version | chat calls | tool calls | tokens (est.) | est. cost | wall time |
|---|---|---|---|---|---|
| buggy | 5 | 9 | 1,926 | $0.0026 | 0.38s |
| fixed | 5 | 5 | 990 | $0.0014 | 0.25s |

Cost uses a hypothetical $1.25/$4.25 per-1M-token list price. The mock
model is free; the point is the ratio. Fixed uses 49% fewer tokens.

### 2. What went wrong

Two things, both obvious in the trace and invisible in the output:

First, the buggy planner re-read the schedule before every step. Five
`read_schedule` spans, four of them with results nothing used. The
answer was correct, so without traces I would never have looked.

Second, every model call re-sent the full raw context: schedule,
deadlines, constraints, and accumulated state, as one JSON dump. The
chat spans grow call by call: 184, 325, 411, 488, 518 tokens. Input
tokens were 1,870 of the 1,926 total. The agent wasn't thinking more.
It was re-reading its own notes at full price, every step.

There was also a broken tool call: `fetch_deadlines` times out on the
first attempt. In the trace it's an error-status span with
`error.type=TimeoutError`, right before the successful retry. The
retry worked, but the failure is recorded instead of swallowed.

### 3. How I fixed it

Read the schedule once and cache it. After the first call, send a
short summary ("free hours Dec24-27: 21 | next deadline: ...") instead
of the raw dump. Chat spans go nearly flat: 178, 184, 203, 211, 214 tokens.
Tool calls drop from 9 to 5. The answer did not change by one word.

## Traces and Screenshots

<!-- TODO (Utkarsh): required. Insert, from your Sentry project:
     1. AI Agents overview with both runs
     2. Buggy trace waterfall (5x read_schedule, growing chat spans)
     3. Fixed trace waterfall (1x read_schedule, flat chat spans)
     4. Failed fetch_deadlines span + retry -->

### 4. The traces that silently never arrived

My first runs returned HTTP 200 from Sentry ingest and showed nothing
in the dashboard. The cause was my own custom transport: it left
`parsed_dsn` unset, so span envelopes went out without the public key
in their trace header, and Sentry dropped them downstream of the 200.
HTTP 200 from ingest means received, not accepted. Setting
`self.parsed_dsn` on the transport fixed it, and the full buggy and
fixed traces appeared within a minute.

## Bonus

Wasted tokens and a broken tool call, both above. The wasted-token
find is the one that matters: 936 of 1,926 tokens (49%) were context
the planner already had. If this loop ran on a paid model a thousand
times a day, that's the whole bill, and the output would still look
fine. The trace was the only place it showed.
