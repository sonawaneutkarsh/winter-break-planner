# Winter Break Planner — Sentry Agent Tracing demo

A small planner agent traced with Sentry Agent Tracing, built for the
[DEV Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)
(closes Dec 27, 2026, 11:59 PM PST).

The planner is a deterministic local mock (`mock-planner-1`, no paid API,
no network), so runs are reproducible offline. The interesting part is
the trace: one `gen_ai.invoke_agent` root, one `gen_ai.chat` span per
planner call with token usage, one `gen_ai.execute_tool` span per tool
run, a conversation id per run, and a flaky tool that fails once and
retries.

Two modes, same answer, different cost:

- `buggy` — re-reads the schedule before every step and re-sends the
  full raw context on every model call.
- `fixed` — reads the schedule once, sends a short summary after that.

Local result (Dec 23, 2026, after Neon review honesty fixes): buggy =
9 tool calls, 1,926 tokens (est.); fixed = 5 tool calls, 990 tokens
(est.). 49% fewer tokens, same answer. Verified in Sentry AI Agents
dashboard: conversation `planner-buggy-1798072326` and
`planner-fixed-1798072327`. Dashboard Tokens Used 2,946 = 1,926 +
990 + 30 (two early 15-token test traces).

Disclosures: the planner is a deterministic mock, token counts in the
comparison are ~4-chars/token estimates, wall times are mostly
artificial `time.sleep` latency (planner 20ms/call, tools 10-50ms),
and `fetch_deadlines` failing once is deliberate fault injection.

## One real LLM trace

`real_llm_agent.py` runs the same planner shape against GPT-6 Luna
via Penn State AI Studio API (key via Secure Vault surrogate, never
in code/env). Real provider usage: 679 in / 437 out / 1,116 total,
2 chat calls, 5 tool calls, 1 injected error, 5.9s wall,
conversation `planner-real-llm-1798089591`, local proof in
`traces-real-llm.jsonl`. DSN run to Sentry pending (parent supplies
DSN from Client Keys); same code sends there when `SENTRY_DSN` set.

## Run it (no Sentry account needed)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python agent.py --mode both
.venv/bin/python test_agent.py
```

Without `SENTRY_DSN`, a local capture transport writes the exact span
envelopes the SDK would have sent to `traces.jsonl`. Nothing leaves
your machine.

## Run it against real Sentry (Utkarsh: this is your step)

1. Create a free Sentry account / project (Python platform) at
   sentry.io. The free Developer plan includes Agent Tracing.
2. Copy the project's DSN.
3. Run:

   ```bash
   SENTRY_DSN='https://...@...ingest.sentry.io/...' .venv/bin/python agent.py --mode both
   ```

   Spans go to Sentry and are still mirrored to `traces.jsonl`.
   Never commit the DSN.
4. In Sentry, open **Dashboards → AI Agents** (Overview / Models /
   Tools), then the two traces / Conversations:
   `planner-buggy-1798072326` and `planner-fixed-1798072327`
   (ids are `planner-<mode>-<timestamp>`, so yours will differ).

## Traces and Screenshots

Captured Dec 23, 2026 in `screenshots/` (clean crops in
`screenshots/clean/`):

1. `01-ai-agents-overview` — Tokens Used 2,946 (1,926 + 990 + 30 test).
2. `04-buggy-timeline` — buggy waterfall, chat spans growing
   184, 325, 411, 488, 518 tokens (est.), 5x `read_schedule`.
3. `02-buggy-transcript` / `03-fixed-transcript` — conversations
   `planner-buggy-1798072326` / `planner-fixed-1798072327`; fixed
   chat spans nearly flat: 178, 184, 203, 211, 214 tokens (est.).
4. Failed `fetch_deadlines` span (error, `TimeoutError`, injected)
   next to its successful retry, visible in both transcripts.

Demo: `demo.gif` is rendered frames of the real terminal output of
`agent.py --mode both`, labelled as such in the gif, not a screen
recording. `demo-final-frame.png` is its last frame.

## Files

- `agent.py` — mock planner + Sentry instrumentation (manual `gen_ai` spans)
- `real_llm_agent.py` — same shape, real GPT-6 Luna call, real usage
- `traces-real-llm.jsonl` — local span proof of the real LLM run
- `demo.gif` — rendered frames of real terminal output (labelled)
- `test_agent.py` — smoke tests (trace shape, error span, token fix)
- `dev-post-draft.md` — DEV submission draft, **not posted**
- `traces.jsonl` — local span mirror from the last run
- `requirements.txt` — `sentry-sdk==3.1.0`

Token counts are estimates (~4 chars/token) because the planner is a
local mock; the post says so. Cost figures use a hypothetical
$1.25/$4.25 per-1M list price to make the token difference concrete.
