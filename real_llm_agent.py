#!/usr/bin/env python3
"""Winter Break Planner with ONE real LLM (GPT-6 Luna via Penn State
AI Studio API), traced with the same Sentry gen_ai spans as agent.py.

Why this exists: agent.py uses a deterministic mock planner
(mock-planner-1) so the buggy-vs-fixed comparison is reproducible.
This variant proves the same instrumentation works on a real model
call with real provider-reported token usage.

Disclosure:
- Fault injection: fetch_deadlines is rigged to time out on its first
  attempt, then succeed on retry. That is deliberate, to show an
  error-status tool span next to its retry.
- Token counts here are REAL usage numbers returned by the API
  (prompt_tokens / completion_tokens), not estimates.
- The API key never appears in this file or the environment: it is
  injected by the Secure Vault surrogate for custom.psu-ai-studio.
- SENTRY_DSN set   -> spans go to Sentry (tekcrec/winter-break-planner)
                      and mirror to traces-real-llm.jsonl.
  SENTRY_DSN unset -> local capture only, traces-real-llm.jsonl.
  Never commit the DSN.
"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import sentry_sdk

sys.path.insert(0, str(Path(__file__).parent))
from agent import Tools, TOOL_DEFS, SYSTEM_PROMPT, init_sentry  # noqa: E402

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request, read_json_response  # noqa: E402

HOST = "apim-n1ai-use2-b53a23b6a.azure-api.net"
URL = f"https://{HOST}/openai/v1/chat/completions"
MODEL = "gpt-6-luna"
AGENT_NAME = "Winter Break Planner (real LLM)"
QUESTION = ("Plan my Dec 24-27 so the Sentry submission is done before "
            "its deadline without wrecking sleep.")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused")


def luna_chat(messages):
    body = json.dumps({
        "model": MODEL,
        "messages": messages,
        "max_completion_tokens": 8000,
    }).encode()
    req = urllib.request.Request(
        URL, data=body, method="POST",
        headers={"Content-Type": "application/json"})
    add_surrogate_to_request(req, "custom.psu-ai-studio",
                             allowed_hosts=[HOST])
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=180) as r:
        return read_json_response(r)


def main() -> int:
    out = Path(__file__).parent / "traces-real-llm.jsonl"
    if out.exists():
        out.unlink()
    transport, where = init_sentry(out)
    print(f"Sentry transport: {where}")
    print(f"Span mirror: {out}")

    conversation_id = f"planner-real-llm-{int(time.time())}"
    tools = Tools()
    stats = {"chat_calls": 0, "tool_calls": 0, "tool_errors": 0,
             "input_tokens": 0, "output_tokens": 0}
    started = time.perf_counter()

    def chat_span(context: str, finish: str):
        attrs = {
            "sentry.op": "gen_ai.chat",
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "penn-state-ai-studio",
            "gen_ai.request.model": MODEL,
            "gen_ai.agent.name": AGENT_NAME,
            "gen_ai.conversation.id": conversation_id,
            "gen_ai.system_instructions": json.dumps(
                [{"type": "text", "content": SYSTEM_PROMPT}]),
            "gen_ai.input.messages": json.dumps(
                [{"role": "user",
                  "parts": [{"type": "text", "content": context}]}]),
            "gen_ai.tool.definitions": json.dumps(TOOL_DEFS),
        }
        with sentry_sdk.start_span(name=f"chat {MODEL}",
                                   attributes=attrs) as span:
            data = luna_chat([
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": context},
            ])
            text = data["choices"][0]["message"]["content"] or ""
            usage = data.get("usage", {})
            span.set_attribute("gen_ai.response.model",
                               data.get("model", MODEL))
            span.set_attribute("gen_ai.output.messages", json.dumps(
                [{"role": "assistant",
                  "parts": [{"type": "text", "content": text}]}]))
            span.set_attribute("gen_ai.usage.input_tokens",
                               usage.get("prompt_tokens", 0))
            span.set_attribute("gen_ai.usage.output_tokens",
                               usage.get("completion_tokens", 0))
            span.set_attribute(
                "gen_ai.usage.total_tokens",
                usage.get("prompt_tokens", 0)
                + usage.get("completion_tokens", 0))
            span.set_attribute("gen_ai.response.finish_reasons",
                               json.dumps([finish]))
        stats["chat_calls"] += 1
        stats["input_tokens"] += usage.get("prompt_tokens", 0)
        stats["output_tokens"] += usage.get("completion_tokens", 0)
        return text

    def tool_span(name, args, fn):
        attrs = {
            "sentry.op": "gen_ai.execute_tool",
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.tool.name": name,
            "gen_ai.agent.name": AGENT_NAME,
            "gen_ai.tool.call.arguments": json.dumps(args),
            "gen_ai.conversation.id": conversation_id,
        }
        stats["tool_calls"] += 1
        with sentry_sdk.start_span(name=f"execute_tool {name}",
                                   attributes=attrs) as span:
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
            [{"role": "user",
              "parts": [{"type": "text", "content": QUESTION}]}]),
        "planner.mode": "real-llm",
        "planner.fault_injection": "fetch_deadlines first attempt "
                                   "times out by design",
    }
    sentry_sdk.new_trace()
    with sentry_sdk.start_span(name=f"invoke_agent {AGENT_NAME}",
                               attributes=root_attrs) as root:
        # Chat 1: real model decides the plan of attack.
        chat_span(
            QUESTION + " Reply in one short sentence: which tools will "
            "you call, in what order?", "tool_calls")
        schedule = tool_span("read_schedule", {}, tools.read_schedule)
        try:
            deadlines = tool_span("fetch_deadlines", {},
                                  tools.fetch_deadlines)
        except TimeoutError:
            deadlines = tool_span("fetch_deadlines", {"retry": 1},
                                  tools.fetch_deadlines)
        estimate = tool_span(
            "estimate_work",
            {"tasks": [t["name"] for t in deadlines[:3]]},
            lambda: tools.estimate_work(deadlines[:3]))
        constraints = tool_span("check_constraints", {},
                                tools.check_constraints)
        # Chat 2: real model writes the final answer from tool results.
        answer = chat_span(
            QUESTION + "\nTool results:\n"
            + json.dumps({"schedule": schedule, "deadlines": deadlines,
                          "estimate": estimate,
                          "constraints": constraints})
            + "\nWrite the final plan in at most 4 short sentences. "
              "Use only these facts.", "stop")
        root.set_attribute("gen_ai.output.messages", json.dumps(
            [{"role": "assistant",
              "parts": [{"type": "text", "content": answer}]}]))
        root.set_attribute("planner.chat_calls", stats["chat_calls"])
        root.set_attribute("planner.tool_calls", stats["tool_calls"])
        root.set_attribute("planner.tool_errors", stats["tool_errors"])
        root.set_attribute("planner.total_tokens",
                           stats["input_tokens"] + stats["output_tokens"])

    sentry_sdk.flush(timeout=30)
    wall = round(time.perf_counter() - started, 3)
    total = stats["input_tokens"] + stats["output_tokens"]
    print(f"\n[real-llm] conversation={conversation_id}")
    print(f"  chat calls={stats['chat_calls']} "
          f"tool calls={stats['tool_calls']} "
          f"(tool errors={stats['tool_errors']})")
    print(f"  REAL tokens in={stats['input_tokens']} "
          f"out={stats['output_tokens']} total={total} wall={wall}s")
    print(f"  answer: {answer}")
    print(f"\nSpans captured: {transport.span_count} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
