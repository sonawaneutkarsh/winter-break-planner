"""Smoke tests: run with .venv/bin/python -m pytest -q  (or plain python)."""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent


def run_both(tmp_path):
    out = tmp_path / "traces.jsonl"
    env = {k: v for k, v in os.environ.items() if k != "SENTRY_DSN"}
    proc = subprocess.run(
        [sys.executable, str(HERE / "agent.py"), "--mode", "both",
         "--out", str(out)],
        capture_output=True, text=True, env=env, cwd=HERE, timeout=60)
    assert proc.returncode == 0, proc.stderr
    spans = [json.loads(line)["span"] for line in out.read_text().splitlines()]
    return proc.stdout, spans


def test_both_modes_run_and_trace(tmp_path):
    stdout, spans = run_both(tmp_path)
    assert "Fixed vs buggy" in stdout
    traces = {s["trace_id"] for s in spans}
    assert len(traces) == 2, "each run must be its own trace"
    ops = [s["attributes"]["sentry.op"]["value"] for s in spans]
    assert ops.count("gen_ai.invoke_agent") == 2
    assert ops.count("gen_ai.chat") == 10
    # buggy: 9 tool calls, fixed: 5
    assert ops.count("gen_ai.execute_tool") == 14


def test_flaky_tool_error_span_and_retry(tmp_path):
    _, spans = run_both(tmp_path)
    fetch = [s for s in spans if s["name"] == "execute_tool fetch_deadlines"]
    assert len(fetch) == 4  # fail + retry, per mode
    errors = [s for s in fetch if s["status"] == "error"]
    assert len(errors) == 2
    for s in errors:
        assert s["attributes"]["error.type"]["value"] == "TimeoutError"


def test_fixed_uses_fewer_tokens(tmp_path):
    _, spans = run_both(tmp_path)
    def tokens(mode):
        return sum(s["attributes"]["gen_ai.usage.total_tokens"]["value"]
                   for s in spans
                   if s["attributes"].get("gen_ai.conversation.id", {}).get("value", "").startswith(f"planner-{mode}-")
                   and "gen_ai.usage.total_tokens" in s["attributes"])
    assert tokens("fixed") < tokens("buggy")


if __name__ == "__main__":
    import tempfile
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            with tempfile.TemporaryDirectory() as d:
                fn(Path(d))
            print(f"PASS {name}")
