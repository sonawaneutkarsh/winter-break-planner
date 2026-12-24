#!/usr/bin/env python3
"""Winter Break Planner: a small agent traced with Sentry Agent Tracing.

The planner is a deterministic local mock (no paid API, no network), so the
whole thing runs offline and every run is reproducible. The point of the
project is the trace shape, not the model: one gen_ai.invoke_agent root,
one gen_ai.chat span per planner call, one gen_ai.execute_tool span per
tool run, token usage on the chat spans, and a conversation id per run.

Two modes exist so the traces can be compared:
  buggy  - the planner re-reads the schedule before every step and stuffs
           the full raw context into every model call (wasted tool calls
           and wasted tokens).
  fixed  - the schedule is read once and cached, and later model calls
           carry a short summary instead of the raw dump.

One tool (fetch_deadlines) is flaky on purpose: the first attempt times
out, the retry succeeds. That failure is visible in the trace as an
error-status execute_tool span.

Sentry wiring:
  - SENTRY_DSN set    -> spans go to Sentry, and are mirrored to a local
                         JSONL file so you can diff runs offline.
  - SENTRY_DSN unset  -> a local capture transport records the exact
                         envelopes the SDK would have sent, to the same
                         JSONL file. No network, no account needed.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests
import sentry_sdk
from sentry_sdk.transport import Transport
from sentry_sdk.utils import Dsn

MODEL = "mock-planner-1"
PROVIDER = "local"
AGENT_NAME = "Winter Break Planner"
# Hypothetical list price used only to turn token counts into a cost
# estimate in the report. The mock model itself costs $0 to run.
PRICE_IN_PER_1M = 1.25
PRICE_OUT_PER_1M = 4.25

SYSTEM_PROMPT = (
    "You are a planning agent. Use tools to read the schedule, fetch "
    "deadlines, estimate work, and check constraints before answering. "
    "Never invent a deadline. Keep the plan inside the available hours."
)

SCHEDULE = [
    {"day": "2026-12-24", "free_hours": 5, "notes": "gym, family call"},
    {"day": "2026-12-25", "free_hours": 4, "notes": "rest day, light work only"},
    {"day": "2026-12-26", "free_hours": 6, "notes": "gym, no meetings"},
    {"day": "2026-12-27", "free_hours": 6, "notes": "MLH package pickup, IEEE meeting 7pm"},
    {"day": "2026-12-28", "free_hours": 7, "notes": "open"},
    {"day": "2026-12-29", "free_hours": 7, "notes": "gym"},
    {"day": "2026-12-30", "free_hours": 7, "notes": "open"},
    {"day": "2026-12-31", "free_hours": 3, "notes": "new year eve, stop early"},
]
DEADLINES = [
    {"name": "DEV Sentry challenge submission", "due": "2026-12-27 23:59 PST", "est_hours": 4},
    {"name": "Scholarship essay draft", "due": "2027-01-05", "est_hours": 6},
    {"name": "Cognizant challenge submission", "due": "2027-01-11 11:00 EST", "est_hours": 14},
    {"name": "Spring classes start", "due": "2027-01-11", "est_hours": 0},
]
CONSTRAINTS = {"sleep_by": "00:00", "max_work_hours_per_day": 7, "gym_days": ["2026-12-24", "2026-12-26", "2026-12-29"]}

TOOL_DEFS = [
    {"name": "read_schedule", "description": "Read free hours per day, Dec 24-31."},
    {"name": "fetch_deadlines", "description": "Fetch upcoming deadlines with hour estimates. Flaky: may time out once."},
    {"name": "estimate_work", "description": "Sum estimated hours for a list of tasks."},
    {"name": "check_constraints", "description": "Return sleep and daily-work constraints."},
]


def est_tokens(text: str) -> int:
    """Rough token estimate (~4 chars/token), labelled as an estimate."""
    return max(1, len(text) // 4)


class LocalCaptureTransport(Transport):
    """Records envelopes to JSONL instead of sending them anywhere."""

    def __init__(self, out_path: Path):
        super().__init__()
        self.parsed_dsn = Dsn("https://public@example.invalid/1")
        self.out_path = out_path
        self.span_count = 0

    def capture_envelope(self, envelope):
        with self.out_path.open("a", encoding="utf-8") as fh:
            for item in envelope.items:
                payload = item.payload.json
                if isinstance(payload, dict):
                    for span in payload.get("items", []):
                        self.span_count += 1
                        fh.write(json.dumps({"transport": "local-capture", "span": span}) + "\n")

    def flush(self, timeout=None, callback=None):
        pass

    def kill(self):
        pass


class MirrorTransport(Transport):
    """Wraps the real transport and mirrors span envelopes to JSONL."""

    def __init__(self, inner, out_path: Path):
        super().__init__()
        # Span v2 envelopes need a valid DSC; the SDK reads public_key
        # from transport.parsed_dsn. Leaving it None = silent Relay drops
        # after HTTP 200 (Neon review B1, Dec 23 2026).
        self.parsed_dsn = getattr(inner, "parsed_dsn", None)
        self.inner = inner
        self.out_path = out_path
        self.span_count = 0

    def capture_envelope(self, envelope):
        with self.out_path.open("a", encoding="utf-8") as fh:
            for item in envelope.items:
                payload = item.payload.json
                if isinstance(payload, dict):
                    for span in payload.get("items", []):
                        self.span_count += 1
                        fh.write(json.dumps({"transport": "sentry+mirror", "span": span}) + "\n")
        self.inner.capture_envelope(envelope)

    def flush(self, timeout=None, callback=None):
        self.inner.flush(timeout=timeout, callback=callback)

    def kill(self):
        self.inner.kill()


class RequestsTransport(Transport):
    """Sends envelopes with requests.

    The SDK's default urllib3 transport hangs behind this machine's
    authenticated egress proxy (flush times out, spans dropped), while
    requests honours the proxy env vars and delivers in <1s. Verified
    Dec 23, 2026: default transport dropped every envelope; this one
    returns HTTP 200 from the ingest endpoint.
    """

    def __init__(self, dsn: str):
        super().__init__()
        parsed = Dsn(dsn)
        self.parsed_dsn = parsed
        self.url = (f"{parsed.scheme}://{parsed.host}"
                    f"/api/{parsed.project_id}/envelope/")
        self.auth = parsed.to_auth(
            f"sentry.python/{sentry_sdk.VERSION}").to_header()

    def capture_envelope(self, envelope):
        body = envelope.serialize()
        try:
            resp = requests.post(
                self.url, data=body, timeout=15, allow_redirects=False,
                headers={"Content-Type": "application/x-sentry-envelope",
                         "X-Sentry-Auth": self.auth,
                         "User-Agent": f"sentry.python/{sentry_sdk.VERSION}"})
        except requests.RequestException as exc:
            print(f"  [sentry] envelope send failed: {type(exc).__name__}")
            return
        if resp.status_code != 200:
            print(f"  [sentry] envelope -> HTTP {resp.status_code} "
                  f"{resp.text[:120]}")
            return
        print(f"  [sentry] envelope {len(body)}B -> HTTP {resp.status_code}")

    def flush(self, timeout=None, callback=None):
        pass

    def kill(self):
        pass


def init_sentry(out_path: Path):
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if dsn:
        mirror = MirrorTransport(RequestsTransport(dsn), out_path)
        sentry_sdk.init(dsn=dsn, transport=mirror,
                        traces_sample_rate=1.0,
                        release="winter-break-planner@1.0.0")
        return mirror, "sentry (DSN from SENTRY_DSN)"
    transport = LocalCaptureTransport(out_path)
    sentry_sdk.init(dsn="https://public@example.invalid/1",
                    transport=transport, traces_sample_rate=1.0,
                    release="winter-break-planner@1.0.0")
    return transport, "local capture (no SENTRY_DSN set)"


class Tools:
    def __init__(self):
        self.deadline_attempts = 0

    def read_schedule(self):
        time.sleep(0.03)
        return SCHEDULE

    def fetch_deadlines(self):
        time.sleep(0.05)
        self.deadline_attempts += 1
        if self.deadline_attempts == 1:
            raise TimeoutError("deadline source timed out after 50ms (simulated flaky tool)")
        return DEADLINES

    def estimate_work(self, tasks):
        time.sleep(0.01)
        return {"tasks": tasks, "total_hours": sum(t["est_hours"] for t in tasks)}

    def check_constraints(self):
        time.sleep(0.01)
        return CONSTRAINTS


class Planner:
    """Deterministic stand-in for an LLM planner.

    decide() returns the next action. The context string passed in is what
    a real model would have been sent, so token estimates track it.
    """

    STEPS = ["read_schedule", "fetch_deadlines", "estimate_work",
             "check_constraints", "answer"]

    def decide(self, step_index: int, context: str) -> dict:
        time.sleep(0.02)  # simulated model latency
        action = self.STEPS[step_index]
        if action == "answer":
            text = "All inputs collected. Writing the final plan."
        else:
            text = f"Next I need {action} before I can plan."
        return {"action": action, "text": text,
                "input_tokens": est_tokens(
                    SYSTEM_PROMPT + json.dumps(TOOL_DEFS) + context),
                "output_tokens": est_tokens(text)}


def run_agent(mode: str, question: str) -> dict:
    conversation_id = f"planner-{mode}-{int(time.time())}"
    tools = Tools()
    planner = Planner()
    state = {}
    stats = {"chat_calls": 0, "tool_calls": 0, "tool_errors": 0,
             "input_tokens": 0, "output_tokens": 0, "schedule_reads": 0}
    started = time.perf_counter()

    def context_for(step: int) -> str:
        if mode == "buggy":
            # The bug: full raw state re-sent on every model call.
            return json.dumps({"question": question, "state": state})
        # Fixed: one short summary line per known fact.
        facts = [f"Q: {question}"]
        if "schedule" in state:
            facts.append(f"free hours Dec24-27: "
                         f"{sum(d['free_hours'] for d in state['schedule'][:4])}")
        if "deadlines" in state:
            facts.append("next deadline: " + state["deadlines"][0]["name"]
                         + " due " + state["deadlines"][0]["due"])
        if "constraints" in state:
            facts.append(f"sleep by {state['constraints']['sleep_by']}")
        if "estimate" in state:
            facts.append(f"total estimated work: {state['estimate']['total_hours']}h")
        return " | ".join(facts)

    def chat_span(step: int, context: str):
        attrs = {
            "sentry.op": "gen_ai.chat",
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": PROVIDER,
            "gen_ai.request.model": MODEL,
            "gen_ai.agent.name": AGENT_NAME,
            "gen_ai.conversation.id": conversation_id,
            "gen_ai.system_instructions": json.dumps(
                [{"type": "text", "content": SYSTEM_PROMPT}]),
            "gen_ai.input.messages": json.dumps(
                [{"role": "user", "parts": [{"type": "text", "content": context}]}]),
            "gen_ai.tool.definitions": json.dumps(TOOL_DEFS),
        }
        with sentry_sdk.start_span(name=f"chat {MODEL}", attributes=attrs) as span:
            decision = planner.decide(step, context)
            span.set_attribute("gen_ai.response.model", MODEL)
            span.set_attribute("gen_ai.output.messages", json.dumps(
                [{"role": "assistant",
                  "parts": [{"type": "text", "content": decision["text"]}]}]))
            span.set_attribute("gen_ai.usage.input_tokens", decision["input_tokens"])
            span.set_attribute("gen_ai.usage.output_tokens", decision["output_tokens"])
            span.set_attribute("gen_ai.usage.total_tokens",
                               decision["input_tokens"] + decision["output_tokens"])
            span.set_attribute("gen_ai.response.finish_reasons", json.dumps(
                ["stop" if decision["action"] == "answer" else "tool_calls"]))
        stats["chat_calls"] += 1
        stats["input_tokens"] += decision["input_tokens"]
        stats["output_tokens"] += decision["output_tokens"]
        return decision

    def tool_span(name: str, args: dict, fn):
        attrs = {
            "sentry.op": "gen_ai.execute_tool",
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.tool.name": name,
            "gen_ai.agent.name": AGENT_NAME,
            "gen_ai.tool.call.arguments": json.dumps(args),
            "gen_ai.conversation.id": conversation_id,
        }
        stats["tool_calls"] += 1
        if name == "read_schedule":
            stats["schedule_reads"] += 1
        with sentry_sdk.start_span(name=f"execute_tool {name}", attributes=attrs) as span:
            try:
                result = fn()
            except Exception as exc:
                span.status = "error"
                span.set_attribute("error.type", type(exc).__name__)
                span.set_attribute("sentry.status.message", str(exc))
                stats["tool_errors"] += 1
                raise
            span.set_attribute("gen_ai.tool.call.result",
                               json.dumps(result)[:2000])
            return result

    root_attrs = {
        "sentry.op": "gen_ai.invoke_agent",
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.agent.name": AGENT_NAME,
        "gen_ai.conversation.id": conversation_id,
        "gen_ai.input.messages": json.dumps(
            [{"role": "user", "parts": [{"type": "text", "content": question}]}]),
        "planner.mode": mode,
    }
    sentry_sdk.new_trace()  # each run is its own trace, not a continuation
    with sentry_sdk.start_span(name=f"invoke_agent {AGENT_NAME}",
                               attributes=root_attrs) as root:
        for step in range(len(Planner.STEPS)):
            if mode == "buggy" and step > 0:
                # The bug: schedule re-read before every step, result unused.
                tool_span("read_schedule", {"reason": "refresh (buggy)"},
                          tools.read_schedule)
            decision = chat_span(step, context_for(step))
            action = decision["action"]
            if action == "read_schedule":
                state["schedule"] = tool_span("read_schedule", {}, tools.read_schedule)
            elif action == "fetch_deadlines":
                try:
                    state["deadlines"] = tool_span("fetch_deadlines", {},
                                                   tools.fetch_deadlines)
                except TimeoutError:
                    # Retry once; the failed span stays in the trace.
                    state["deadlines"] = tool_span(
                        "fetch_deadlines", {"retry": 1}, tools.fetch_deadlines)
            elif action == "estimate_work":
                tasks = state["deadlines"][:3]
                state["estimate"] = tool_span(
                    "estimate_work", {"tasks": [t["name"] for t in tasks]},
                    lambda: tools.estimate_work(tasks))
            elif action == "check_constraints":
                state["constraints"] = tool_span("check_constraints", {},
                                                 tools.check_constraints)
            elif action == "answer":
                break

        free_24_27 = sum(d["free_hours"] for d in state["schedule"][:4])
        answer = (
            f"You have {free_24_27} free hours Dec 24-27. The Sentry "
            f"submission needs ~4h and is due Dec 27 23:59 PST, so do it "
            f"Dec 26-27 and keep Dec 25 light. Total estimated work across "
            f"the next three deadlines is {state['estimate']['total_hours']}h. "
            f"Stop work by {state['constraints']['sleep_by']}."
        )
        root.set_attribute("gen_ai.output.messages", json.dumps(
            [{"role": "assistant", "parts": [{"type": "text", "content": answer}]}]))
        # Run totals live under planner.* so dashboard token sums (which
        # aggregate gen_ai.usage.* on chat spans) are not double-counted.
        root.set_attribute("planner.chat_calls", stats["chat_calls"])
        root.set_attribute("planner.tool_calls", stats["tool_calls"])
        root.set_attribute("planner.tool_errors", stats["tool_errors"])
        root.set_attribute("planner.schedule_reads", stats["schedule_reads"])
        root.set_attribute("planner.total_tokens",
                           stats["input_tokens"] + stats["output_tokens"])

    stats["wall_seconds"] = round(time.perf_counter() - started, 3)
    stats["total_tokens"] = stats["input_tokens"] + stats["output_tokens"]
    stats["est_cost_usd"] = round(
        stats["input_tokens"] / 1e6 * PRICE_IN_PER_1M
        + stats["output_tokens"] / 1e6 * PRICE_OUT_PER_1M, 6)
    stats["answer"] = answer
    stats["mode"] = mode
    stats["conversation_id"] = conversation_id
    return stats


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=["buggy", "fixed", "both"], default="both")
    ap.add_argument("--question",
                    default="Plan my Dec 24-27 so the Sentry submission is "
                            "done before its deadline without wrecking sleep.")
    ap.add_argument("--out", type=Path, default=Path("traces.jsonl"))
    args = ap.parse_args()

    if args.out.exists():
        args.out.unlink()
    transport, where = init_sentry(args.out)
    print(f"Sentry transport: {where}")
    print(f"Span mirror: {args.out}")

    modes = ["buggy", "fixed"] if args.mode == "both" else [args.mode]
    results = [run_agent(m, args.question) for m in modes]
    sentry_sdk.flush(timeout=30)

    for r in results:
        print(f"\n[{r['mode']}] conversation={r['conversation_id']}")
        print(f"  chat calls={r['chat_calls']} tool calls={r['tool_calls']} "
              f"(schedule reads={r['schedule_reads']}, tool errors={r['tool_errors']})")
        print(f"  tokens in={r['input_tokens']} out={r['output_tokens']} "
              f"total={r['total_tokens']} est. cost=${r['est_cost_usd']:.6f} "
              f"wall={r['wall_seconds']}s")
        print(f"  answer: {r['answer']}")
    if len(results) == 2:
        b, f = results
        print(f"\nFixed vs buggy: {b['total_tokens'] - f['total_tokens']} fewer "
              f"tokens ({100 * (1 - f['total_tokens'] / b['total_tokens']):.0f}% less), "
              f"{b['tool_calls'] - f['tool_calls']} fewer tool calls.")
    print(f"\nSpans captured: {transport.span_count} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
