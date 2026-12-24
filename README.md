# Winter Break Planner

**An AI planner agent, traced end to end with Sentry Agent Tracing, debugged from its own traces: 49% fewer tokens, same answer.**

Built by [Utkarsh Sonawane](https://github.com/sonawaneutkarsh), Penn State CS, for the [DEV Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02).

![Terminal demo, rendered frames of real output](demo.gif)

## What this is

A small planner agent that plans a winter-break schedule around deadlines. It runs a classic agent loop: model call, tool call, observe, repeat, across four tools (`read_schedule`, `fetch_deadlines`, `estimate_work`, `check_constraints`). Every step is instrumented with manual Sentry `gen_ai` spans, so the full run is visible in Sentry's AI Agents dashboard: model calls, tool calls, token usage, errors, and cost.

The point of the project is not the planner. It is debugging an agent loop with traces, the way you would debug any distributed system.

## The bug the traces found

Two modes, same final answer, very different cost:

| | Buggy | Fixed |
|---|---|---|
| Tool calls | 9 | 5 |
| Schedule reads | 5 | 1 |
| Chat tokens (est.) | 1,926 | 990 |
| Token saving | | **936 tokens, 49% less** |
| Failed tool calls | 1 (injected, retried) | 1 (injected, retried) |

The buggy mode re-read the schedule before every step and re-sent the full raw context on every model call. Chat spans grew 184 → 325 → 411 → 488 → 518 tokens. The fixed mode reads once and sends a short summary after that: 178 → 184 → 203 → 211 → 214, nearly flat. Same answer, half the token bill. The trace waterfall made the waste obvious in seconds; the code review had missed it.

![Sentry AI Agents overview](screenshots/clean/01-ai-agents-overview-1.png)

![Buggy run timeline: repeated schedule reads, growing chat spans](screenshots/clean/04-buggy-timeline-1.png)

![Fixed run transcript: flat token spans, same answer](screenshots/clean/03-fixed-transcript-1.png)

## Architecture

```
agent.py
  planner loop (deterministic mock, mock-planner-1)
    gen_ai.invoke_agent        root span, one per run
      gen_ai.chat              one per model call, token usage attached
      gen_ai.execute_tool      one per tool call, args + result + error status
  transports
    local capture              writes span envelopes to traces.jsonl, offline
    requests transport         sends to Sentry, honours proxy env, mirrors locally
real_llm_agent.py
  same loop and spans, real GPT-6 Luna model call, provider-reported usage
```

- Manual `gen_ai` span instrumentation with `sentry-sdk==3.1.0`: agent root, chat spans with token usage and finish reason, tool spans with arguments, results, and error type on failure, conversation ID per run.
- A deliberately flaky tool: `fetch_deadlines` times out on first attempt and succeeds on retry, so error spans and recovery are visible in the trace. Fault injection, disclosed, not an organic failure.
- Offline-first: without a DSN, spans are captured locally. No account, no network, reproducible runs.

## One real LLM trace

The comparison above uses a deterministic mock planner so runs are reproducible and free. Token counts there are estimates from the text sent to the mock (~4 chars/token), labelled as estimates everywhere, and wall times are mostly artificial sleep latency in the mock and tools.

To prove the same instrumentation works on a real model, `real_llm_agent.py` runs the identical loop against GPT-6 Luna: 2 chat calls, 5 tool calls, 1 injected error, provider-reported usage of 679 input / 437 output / 1,116 total tokens. Local span proof is in `traces-real-llm.jsonl`.

## The harder bug: traces that silently never arrived

First runs returned HTTP 200 from Sentry ingest and showed nothing. Cause: my custom transport left `parsed_dsn` unset, so span envelopes lacked the public key in the DSC header and were dropped downstream of the 200. HTTP 200 means received, not accepted. Setting `self.parsed_dsn` fixed delivery. Lesson: verify observability end to end in the dashboard, not at the status code.

## Run it

No Sentry account needed:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python agent.py --mode both
.venv/bin/python test_agent.py
```

Against real Sentry (free Developer plan includes Agent Tracing):

```bash
SENTRY_DSN='https://...@...ingest.sentry.io/...' .venv/bin/python agent.py --mode both
```

Then open Sentry → Dashboards → AI Agents. Never commit a DSN.

## Tests

`test_agent.py` covers trace shape for both modes, the failed-tool error span and retry, and the fixed mode using fewer tokens than buggy. All passing.

## Tech stack

Python, `sentry-sdk==3.1.0` (manual `gen_ai` spans), `requests`. No framework; the loop is hand-written so every span is explicit.

## Engineering decisions and limitations

- Deterministic mock for the buggy-vs-fixed comparison: reproducible and free, but token counts are ~4-chars/token estimates, not provider usage. The real-LLM run separates that out with reported usage.
- Fault injection (`fetch_deadlines` timeout + retry) is deliberate and disclosed, not an organic failure.
- Wall times include artificial sleep latency; they show trace shape, not model latency.
- Small scope by design: four tools, one question. The transferable part is the instrumentation and debugging method, not the planner.

## Files

- `agent.py` — planner loop + Sentry instrumentation
- `real_llm_agent.py` — same shape, real model call, real usage
- `test_agent.py` — smoke tests
- `screenshots/` — Sentry dashboard captures from the verified runs
- `demo.gif` — rendered frames of real terminal output, labelled as such
- `requirements.txt` — `sentry-sdk==3.1.0`, `requests`

AI assistance was used in building this project and is disclosed in the DEV submission. Every number above was verified against the Sentry dashboard or local trace files.
