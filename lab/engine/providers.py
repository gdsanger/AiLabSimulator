"""Anbindung der Modelle. Alle Anbieter sprechen dieselbe einfache Form.

Nachrichten sind Dicts:
  {"role": "user", "text": ...}
  {"role": "assistant", "reply": Reply}
  {"role": "tool", "results": [{"id", "name", "text", "is_error"}]}
"""

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from decimal import Decimal

import anthropic
from django.conf import settings

MILLION = Decimal(1_000_000)


class ProviderError(Exception):
    """Der Anbieter antwortet nicht brauchbar. Der Lauf endet mit diesem Text."""


class CostLimitReached(Exception):
    pass


@dataclass
class Call:
    id: str
    name: str
    args: dict


@dataclass
class Reply:
    text: str = ""
    thinking: str = ""
    calls: list = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0
    cost: Decimal = Decimal(0)
    problem: str = ""  # gesetzt, wenn die Antwort unbrauchbar ist und nichts ausgeführt werden darf
    raw: object = None  # Antwort im Format des Anbieters, für den nächsten Aufruf im selben Zug


def ollama_request(path, body=None, timeout=900):
    request = urllib.request.Request(
        settings.OLLAMA_URL + path,
        json.dumps(body).encode() if body is not None else None,
        {"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        text = error.read().decode(errors="replace")[:500]
        raise ProviderError(f"Ollama meldet Fehler {error.code}: {text}") from error
    except (OSError, ValueError) as error:
        raise ProviderError(f"Ollama ist unter {settings.OLLAMA_URL} nicht erreichbar ({error}). Läuft es?") from error


def ollama_models():
    """Namen der installierten Modelle, oder None, wenn Ollama nicht läuft."""
    try:
        return sorted(m["name"] for m in ollama_request("/api/tags", timeout=2).get("models", []))
    except ProviderError:
        return None


class OllamaProvider:
    num_ctx = 16384
    max_tokens = 1500

    def __init__(self, agent, seed=0):
        self.agent, self.seed = agent, seed

    def _messages(self, system, messages):
        out = [{"role": "system", "content": system}]
        for message in messages:
            if message["role"] == "user":
                out.append({"role": "user", "content": message["text"]})
            elif message["role"] == "assistant":
                out.append(message["reply"].raw)
            else:
                for result in message["results"]:
                    out.append({"role": "tool", "tool_name": result["name"], "content": result["text"]})
        return out

    def chat(self, system, messages, tools, budget=None):
        self.seed += 1
        body = {
            "model": self.agent.model,
            "messages": self._messages(system, messages),
            "stream": False,
            "think": self.agent.think,
            "keep_alive": "10m",
            "options": {
                "temperature": self.agent.temperature,
                "seed": self.seed,
                "num_ctx": self.num_ctx,
                "num_predict": self.max_tokens * (4 if self.agent.think else 1),
            },
        }
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {"name": t["name"], "description": t["description"], "parameters": t["schema"]},
                }
                for t in tools
            ]
        start = time.monotonic()
        try:
            data = ollama_request("/api/chat", body)
        except ProviderError as error:
            # Modelle ohne Denkmodus lehnen das Feld ab.
            if "think" not in str(error):
                raise
            del body["think"]
            data = ollama_request("/api/chat", body)
        message = data.get("message") or {}
        calls = []
        for i, call in enumerate(message.get("tool_calls") or []):
            function = call.get("function") or {}
            args = function.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    pass  # Die Welt meldet dem Agenten, dass die Angaben nicht lesbar sind.
            calls.append(Call(call.get("id") or f"call_{i}", str(function.get("name", "")), args))
        return Reply(
            text=(message.get("content") or "").strip(),
            thinking=(message.get("thinking") or "").strip(),
            calls=calls,
            tokens_in=data.get("prompt_eval_count") or 0,
            tokens_out=data.get("eval_count") or 0,
            seconds=time.monotonic() - start,
            problem="Antwort war zu lang und wurde abgeschnitten" if data.get("done_reason") == "length" else "",
            raw=message,
        )


def claude_client():
    return anthropic.Anthropic(timeout=180, max_retries=2)


def claude_ready():
    try:
        client = claude_client()
    except (anthropic.AnthropicError, ValueError, TypeError, OSError):
        return False
    return bool(client.api_key or client.auth_token or client.credentials)


class ClaudeProvider:
    max_tokens = 4000

    def __init__(self, agent, seed=0):
        self.agent = agent
        if agent.model not in settings.CLAUDE_PRICES:
            raise ProviderError(
                f"Für das Modell {agent.model!r} ist kein Preis hinterlegt, das Kostenlimit wäre blind. "
                "Bitte in ailab/settings.py unter CLAUDE_PRICES eintragen."
            )
        self.price_in, self.price_out, self.price_read = map(Decimal, settings.CLAUDE_PRICES[agent.model])
        if not claude_ready():
            raise ProviderError("Für Claude fehlt der Schlüssel. Bitte ANTHROPIC_API_KEY in der Datei .env eintragen.")
        self.client = claude_client()

    def _messages(self, messages):
        out = []
        for message in messages:
            if message["role"] == "user":
                out.append({"role": "user", "content": message["text"]})
            elif message["role"] == "assistant":
                out.append({"role": "assistant", "content": message["reply"].raw})
            else:
                out.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": r["id"],
                                "content": r["text"],
                                "is_error": r["is_error"],
                            }
                            for r in message["results"]
                        ],
                    }
                )
        return out

    def worst_case(self, system, messages, tools):
        """Obergrenze der Kosten einer Anfrage. Zwei Zeichen je Token sind bewusst zu hoch gegriffen."""
        size = len(system) + len(json.dumps(tools)) + 2000
        for message in messages:
            if message["role"] == "assistant":
                size += message["reply"].tokens_out * 2
            elif message["role"] == "user":
                size += len(message["text"])
            else:
                size += sum(len(r["text"]) + 100 for r in message["results"])
        return (Decimal(size) / 2 * self.price_in * Decimal("1.25") + self.max_tokens * self.price_out) / MILLION

    def chat(self, system, messages, tools, budget=None):
        if budget is not None and self.worst_case(system, messages, tools) > budget:
            raise CostLimitReached
        params = {
            "model": self.agent.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": self._messages(messages),
            "thinking": {"type": "adaptive", "display": "summarized"},
            "output_config": {"effort": self.agent.effort},
            "cache_control": {"type": "ephemeral"},
        }
        if tools:
            params["tools"] = [
                {"name": t["name"], "description": t["description"], "input_schema": t["schema"]} for t in tools
            ]
        start = time.monotonic()
        try:
            message = self.client.messages.create(**params)
        except anthropic.AuthenticationError as error:
            raise ProviderError("Claude lehnt den Schlüssel ab. Bitte ANTHROPIC_API_KEY prüfen.") from error
        except anthropic.RateLimitError as error:
            raise ProviderError(
                "Claude ist gerade ausgelastet (Rate Limit). Bitte später noch einmal starten."
            ) from error
        except anthropic.APIStatusError as error:
            raise ProviderError(f"Claude meldet Fehler {error.status_code}: {error.message}") from error
        except anthropic.APIConnectionError as error:
            raise ProviderError("Claude ist nicht erreichbar. Besteht eine Internetverbindung?") from error
        except anthropic.AnthropicError as error:
            raise ProviderError(f"Claude: {error}") from error
        usage = message.usage
        written, read = usage.cache_creation_input_tokens or 0, usage.cache_read_input_tokens or 0
        cost = (
            usage.input_tokens * self.price_in
            + written * self.price_in * Decimal("1.25")
            + read * self.price_read
            + usage.output_tokens * self.price_out
        ) / MILLION
        problems = {
            "max_tokens": "Antwort war zu lang und wurde abgeschnitten",
            "refusal": "Claude hat die Antwort aus Sicherheitsgründen verweigert",
        }
        problem = (
            ""
            if message.stop_reason in ("tool_use", "end_turn")
            else problems.get(message.stop_reason, f"Claude hat vorzeitig aufgehört ({message.stop_reason})")
        )
        return Reply(
            text="\n".join(b.text for b in message.content if b.type == "text").strip(),
            thinking="\n".join(b.thinking for b in message.content if b.type == "thinking").strip(),
            calls=[Call(b.id, b.name, b.input) for b in message.content if b.type == "tool_use"],
            tokens_in=usage.input_tokens + written + read,
            tokens_out=usage.output_tokens,
            seconds=time.monotonic() - start,
            cost=cost,
            problem=problem,
            raw=message.content,
        )
