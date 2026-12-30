"""Nachgebaute Server für Ollama und Claude, damit kein Test je ein echtes Modell anspricht."""

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from django.test import override_settings


@contextmanager
def fake_server(answers):
    """Beantwortet Anfragen der Reihe nach. Eine Antwort ist (Status, Dict) und liefert die Anfragen zurück."""
    requests, queue = [], list(answers)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append({"path": self.path, "body": body})
            status, answer = queue.pop(0) if queue else (500, {"error": "keine Antwort mehr"})
            data = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    env = {"ANTHROPIC_API_KEY": "nur-ein-test", "ANTHROPIC_BASE_URL": url, "NO_PROXY": "127.0.0.1"}
    try:
        with override_settings(OLLAMA_URL=url), mock.patch.dict("os.environ", env):
            yield requests
    finally:
        server.shutdown()
        server.server_close()


def ollama_answer(*calls, text="", **extra):
    message = {
        "role": "assistant",
        "content": text,
        "tool_calls": [{"function": {"name": name, "arguments": args}} for name, args in calls],
    }
    return 200, {"message": message, "prompt_eval_count": 100, "eval_count": 20, "done_reason": "stop"} | extra


def claude_answer(*calls, text="", stop=None, **usage):
    content = [{"type": "thinking", "thinking": "Hm.", "signature": "sig"}]
    if text:
        content.append({"type": "text", "text": text})
    for i, (name, args) in enumerate(calls):
        content.append({"type": "tool_use", "id": f"toolu_{i}", "name": name, "input": args})
    return 200, {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": content,
        "stop_reason": stop or ("tool_use" if calls else "end_turn"),
        "stop_sequence": None,
        "usage": {"input_tokens": 1000, "output_tokens": 100} | usage,
    }
