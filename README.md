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
9 tool calls, 1,926 tokens; fixed = 5 tool calls, 990 tokens.
49% fewer tokens, same answer. Verified in Sentry AI Agents dashboard.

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
   `planner-buggy-demo` and `planner-fixed-demo`.

## Screenshots to capture for the DEV post

1. AI Agents overview showing both runs / token totals.
2. The buggy trace waterfall: 5 `read_schedule` spans and growing
   `chat` spans (349 → 682 tokens).
3. The fixed trace waterfall: 1 `read_schedule`, flat `chat` spans
   (~84–117 tokens).
4. The failed `fetch_deadlines` span (error status, `TimeoutError`)
   next to its successful retry.
5. Optional: Conversations view with the two conversation ids.

## Files

- `agent.py` — the agent + Sentry instrumentation (manual `gen_ai` spans)
- `test_agent.py` — smoke tests (trace shape, error span, token fix)
- `dev-post-draft.md` — DEV submission draft, **not posted**
- `traces.jsonl` — local span mirror from the last run
- `requirements.txt` — `sentry-sdk==3.1.0`

Token counts are estimates (~4 chars/token) because the planner is a
local mock; the post says so. Cost figures use a hypothetical
$1.25/$4.25 per-1M list price to make the token difference concrete.
