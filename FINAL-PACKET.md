# Sentry DEV post — FINAL APPROVAL PACKET

Status: NOT POSTED. Repo still PRIVATE. Nothing outward done.
Deadline: Dec 27, 2026, 11:59 PM PST. Tags: devchallenge, sentrychallenge, ai, python.

## Decisions for Utkarsh (only these)
1. Approve exact post text below? yes / edits
2. Approve making github.com/sonawaneutkarsh/winter-break-planner PUBLIC
   as the demo/working link? (challenge requires demo: video OR working
   link; demo.gif below also satisfies visual demo once uploaded to DEV)
3. Post it yourself, or say "you post" for jarvis to post?

## Verification done Dec 24, 2026
- Numbers: buggy chats 184+325+411+488+518 = 1,926. Fixed
  178+184+203+211+214 = 990. Saving 936 = 48.6%, stated as 49%.
  Dashboard total 2,946 = 1,926 + 990 + 30 (two 15-token test traces).
  Matches screenshots (Tokens Used 2,946; buggy LLM Calls 5, 1.9K,
  Errors 1, timeline spans 184/325/411/488/518).
- Secret scan: no DSN/key/token in code, draft, README. Only hit is
  README placeholder `SENTRY_DSN='https://...@...ingest.sentry.io/...'`.
- Screenshots: originals are print-rendered with ugly raw link text.
  Cropped versions in screenshots/clean/ (header/footer link junk cut).
  Still readable; project name winter-break-planner visible, no secrets.
- Demo: demo.gif regenerated Dec 24 from actual terminal output
  (script capture of agent.py --mode both), frames rendered with
  on-gif label "rendered frames of real terminal output", plus
  demo-final-frame.png. Not a screen recording, post says so.
- README stale numbers/ids FIXED Dec 24 (184-518 / 178-214, real
  conversation ids, 2,946 explained, Traces and Screenshots heading).
- Neon FIX Dec 24 (budget 14%) applied: fault injection + mock +
  token estimates + sleep latency disclosed in post; span tree
  labelled FIXED run; tags add ai, python; parsed_dsn clarified.
- Real LLM trace: real_llm_agent.py run Dec 24, GPT-6 Luna via AI
  Studio API, conversation planner-real-llm-1798089591, real usage
  679/437/1,116, 2 chat + 5 tool + 1 injected error, local proof
  traces-real-llm.jsonl (10 spans incl. 2 auto HTTP client spans).
  DSN RUN PENDING: no DSN locally; parent to run with DSN from
  Sentry Client Keys (tekcrec/winter-break-planner) so real trace
  lands in dashboard before posting. Post text does not claim it is
  in Sentry yet.

## Upload order on DEV
1. demo.gif in Demo section
2. screenshots/clean/01-ai-agents-overview-1.png
3. screenshots/clean/04-buggy-timeline-1.png
4. screenshots/clean/02-buggy-transcript-1.png
5. screenshots/clean/03-fixed-transcript-1.png

---

## EXACT POST TEXT (copy from here; replace UPLOAD markers by uploading
## the named file in DEV editor; replace REPO_URL only after approval)

---
title: My planner agent read the same schedule five times. Sentry traces showed the token bill.
published: true
tags: devchallenge, sentrychallenge, ai, python
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02).*

## What I Built

A small winter-break planner agent. You ask it to plan Dec 24–27 around
your deadlines, and it works through four tools before answering:
`read_schedule`, `fetch_deadlines`, `estimate_work`, and
`check_constraints`.

The planner itself is a deterministic local mock (`mock-planner-1`). No
paid API, no network, same result every run. I built it that way on
purpose: I wanted to debug the agent loop and its cost, not fight a
model. Token counts in the buggy-vs-fixed comparison are estimates
from the text sent to the mock planner (~4 chars/token), not
provider-reported usage, and I say so wherever I use them. Wall
times are mostly artificial `time.sleep` latency I put in the mock
planner (20ms per call) and tools (10-50ms), so treat them as trace
shape, not model latency. One more disclosure: the broken tool call
below is fault injection. `fetch_deadlines` is rigged to time out on
its first attempt and succeed on retry, on purpose, so the trace
shows an error span next to its retry.

Full disclosure: I built this with AI assistance, which the challenge
rules allow. The bug below is real in the code I shipped, and the
numbers are from actual local runs.

## Demo

![Buggy vs fixed run](UPLOAD: demo.gif)

Rendered frames of the real terminal output (not a screen
recording), labelled as such in the gif. Same question, same final
answer. Buggy: 9 tool calls, 1,926 tokens. Fixed: 5 tool calls,
990 tokens.

## Code

https://github.com/sonawaneutkarsh/winter-break-planner

Run it offline, no Sentry account needed:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python agent.py --mode both
```

## How I Traced My Agent with Sentry

Python SDK (`sentry-sdk` 3.1.0), manual instrumentation following
Sentry's GenAI span conventions, because a hand-written loop has no
framework integration to auto-instrument. One run is one trace.
This is the FIXED run's span tree; the buggy run has four extra
`read_schedule` spans interleaved before steps 2-5:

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

## One real LLM trace, same instrumentation

The mock comparison is reproducible, but a mock is a mock. So I also
ran the same planner shape against a real model: GPT-6 Luna through
my university's AI Studio API (`real_llm_agent.py` in the repo).
Two real chat calls, five tool calls, the same injected
`fetch_deadlines` timeout and retry. This time the token counts are
real provider-reported usage, not estimates: 679 in, 437 out, 1,116
total, 5.9s wall, conversation `planner-real-llm-1798089591`. The
chat spans carry the real response model (`gpt-6-luna-2026-09-22`)
and real usage; nothing in the instrumentation changed except the
planner. That is the point: the trace shape that caught the mock's
waste is the same shape a real model produces.

## What the Traces Showed

![Sentry AI Agents overview](UPLOAD: screenshots/clean/01-ai-agents-overview-1.png)

## Traces and Screenshots

Conversation ids in my Sentry project (`winter-break-planner`):
buggy `planner-buggy-1798072326`, fixed `planner-fixed-1798072327`,
plus two early 15-token test traces. That is why the overview below
shows Tokens Used 2,946: 1,926 buggy + 990 fixed + 30 test. The
comparison in this post uses only the buggy and fixed runs.

### 1. How the agent performs

Same question, same final answer, two versions:

| version | chat calls | tool calls | tokens (est.) | est. cost | wall time |
|---|---|---|---|---|---|
| buggy | 5 | 9 | 1,926 | $0.0026 | 0.38s |
| fixed | 5 | 5 | 990 | $0.0014 | 0.25s |

Cost uses a hypothetical $1.25/$4.25 per-1M-token list price. The mock
model is free; the point is the ratio. Fixed uses 49% fewer tokens.

### 2. What went wrong

![Buggy trace timeline](UPLOAD: screenshots/clean/04-buggy-timeline-1.png)

Two things, both obvious in the trace and invisible in the output:

First, the buggy planner re-read the schedule before every step. Five
`read_schedule` spans, four of them with results nothing used. The
answer was correct, so without traces I would never have looked.

Second, every model call re-sent the full raw context: schedule,
deadlines, constraints, and accumulated state, as one JSON dump. The
chat spans grow call by call: 184, 325, 411, 488, 518 tokens. Input
tokens were 1,870 of the 1,926 total. The agent wasn't thinking more.
It was re-reading its own notes at full price, every step.

There was also the injected broken tool call: `fetch_deadlines`
is rigged to time out on the first attempt (fault injection, see
disclosure above). In the trace it's an error-status span with
`error.type=TimeoutError`, right before the successful retry. The
retry worked, but the failure is recorded instead of swallowed.

![Buggy conversation transcript](UPLOAD: screenshots/clean/02-buggy-transcript-1.png)

### 3. How I fixed it

Read the schedule once and cache it. After the first call, send a
short summary ("free hours Dec24-27: 21 | next deadline: ...") instead
of the raw dump. Chat spans go nearly flat: 178, 184, 203, 211, 214 tokens.
Tool calls drop from 9 to 5. The answer did not change by one word.

![Fixed conversation transcript](UPLOAD: screenshots/clean/03-fixed-transcript-1.png)

### 4. The traces that silently never arrived

My first runs returned HTTP 200 from Sentry ingest and showed nothing
in the dashboard. The cause was my own custom transport: it left
`parsed_dsn` unset. The SDK reads the public key from
`transport.parsed_dsn` to build the DSC trace header on span
envelopes; the default transport sets it, my custom one did not, so
envelopes went out without the public key in that header and Sentry
dropped them downstream of the 200.
HTTP 200 from ingest means received, not accepted. Setting
`self.parsed_dsn` on the transport fixed it, and the full buggy and
fixed traces appeared within a minute.

## Bonus

Wasted tokens and a broken tool call, both above. The wasted-token
find is the one that matters: 936 of 1,926 tokens (49%) were context
the planner already had. If this loop ran on a paid model a thousand
times a day, that's the whole bill, and the output would still look
fine. The trace was the only place it showed.
