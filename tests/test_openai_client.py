"""OpenAICompatClient against a local fake chat-completions server (no network, no key)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from ci_triage.killswitch import KillSwitch
from ci_triage.llm import LLMError, OpenAICompatClient, make_client
from ci_triage.prompts import TOOLS
from tests.helpers import make_cfg

seen = {}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        seen["body"], seen["auth"] = body, self.headers.get("authorization")
        mode = seen.get("mode", "ok")
        if mode == "429_once" and not seen.get("hit"):
            seen["hit"] = True
            self.send_response(429); self.end_headers(); self.wfile.write(b"slow down"); return
        reply = {"choices": [{"finish_reason": "tool_calls", "message": {"content": "looking", "tool_calls": [
                    {"id": "call_9", "type": "function", "function": {"name": "read_file", "arguments": "{\"path\": \"a.py\"}"}}]}}],
                 "usage": {"prompt_tokens": 11, "completion_tokens": 7}}
        data = json.dumps(reply).encode()
        self.send_response(200); self.send_header("content-type", "application/json"); self.end_headers(); self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    seen.clear()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


def test_roundtrip_translates_messages_tools_and_response(server, tmp_path):
    kill = KillSwitch(tmp_path / "STOP")
    client = OpenAICompatClient("test-key", "m", kill, server)
    history = [
        {"role": "user", "content": "start"},
        {"role": "assistant", "content": [{"type": "text", "text": "ok"},
                                          {"type": "tool_use", "id": "t1", "name": "get_run_logs", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "LOG"}]},
    ]
    resp = client.create("SYS", history, TOOLS)
    sent = seen["body"]["messages"]
    assert seen["auth"] == "Bearer test-key" and sent[0] == {"role": "system", "content": "SYS"}
    assert sent[2]["tool_calls"][0]["function"]["name"] == "get_run_logs"
    assert sent[3] == {"role": "tool", "tool_call_id": "t1", "content": "LOG"}
    assert seen["body"]["tools"][0]["type"] == "function" and "parameters" in seen["body"]["tools"][0]["function"]
    assert resp.content[1] == {"type": "tool_use", "id": "call_9", "name": "read_file", "input": {"path": "a.py"}}
    assert (resp.input_tokens, resp.output_tokens) == (11, 7)


def test_retries_on_rate_limit(server, tmp_path, monkeypatch):
    seen["mode"] = "429_once"
    monkeypatch.setattr("ci_triage.llm.time.sleep", lambda s: None)
    client = OpenAICompatClient("k", "m", KillSwitch(tmp_path / "STOP"), server)
    assert client.create("S", [{"role": "user", "content": "x"}], TOOLS).content


def test_factory_requires_base_url_and_key(tmp_path):
    from dataclasses import replace
    cfg = replace(make_cfg(tmp_path), provider="openai", base_url="", api_key="k")
    with pytest.raises(LLMError):
        make_client(cfg, KillSwitch(tmp_path / "STOP"))
    with pytest.raises(LLMError):
        OpenAICompatClient("", "m", KillSwitch(tmp_path / "STOP"), "http://x").create("S", [], [])
