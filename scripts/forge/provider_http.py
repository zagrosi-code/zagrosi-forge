"""One packet, one HTTPS request to an explicitly selected provider."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import http.client
import json
import os
from pathlib import Path
import sys

from . import CLI_PATH
from .provider_output import optional_object


@dataclass(frozen=True)
class Endpoint:
    credential_env: str
    host: str
    path: str


ENDPOINTS = {
    "grok": Endpoint("XAI_API_KEY", "api.x.ai", "/v1/responses"),
    "deepseek": Endpoint("DEEPSEEK_API_KEY", "api.deepseek.com", "/chat/completions"),
    "mistral": Endpoint("MISTRAL_API_KEY", "api.mistral.ai", "/v1/chat/completions"),
}

# Load the same manifest-verified package as the public CLI in a deadline-bound child.
WORKER = """import importlib, runpy, sys
entrypoint = runpy.run_path(sys.argv[1], run_name="nicodeen_entrypoint")
package = entrypoint["load_runtime"]()
transport = importlib.import_module(".provider_http", package.__name__)
sys.exit(transport.worker(sys.argv[2], int(sys.argv[3])))
"""


class RequestFailure(ValueError):
    def __init__(self, kind: str, message: str, recovery: str):
        super().__init__(message)
        self.kind = kind
        self.recovery = recovery


def status() -> list[dict]:
    return [{"provider": name, "credential_env": endpoint.credential_env,
             "credential_configured": bool(os.environ.get(endpoint.credential_env, "").strip()),
             "authentication": "unchecked"} for name, endpoint in ENDPOINTS.items()]


def request(provider: str, model: str | None, instruction: str, packet: str,
            workspace: Path, timeout: float, output_limit: int, execute) -> dict:
    if not model or not model.strip():
        raise ValueError("Select an exact --model for an API review")
    endpoint = ENDPOINTS[provider]
    key = os.environ.get(endpoint.credential_env, "").strip()
    if not key:
        raise RequestFailure("authentication", "The selected API credential is missing.",
                             f"Set {endpoint.credential_env} for the selected provider before retrying.")
    if not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise RequestFailure("authentication", "The selected API credential is malformed.",
                             f"Check the value of {endpoint.credential_env} before retrying.")
    messages = [{"role": "system", "content": instruction}, {"role": "user", "content": packet}]
    body = {"model": model, "stream": False}
    if provider == "grok":
        body.update(input=messages, store=False, tools=[])
    else:
        body["messages"] = messages
    # A fresh interpreter needs SystemRoot on Windows. Only its selected credential crosses over.
    env = {name: os.environ[name] for name in ("SystemRoot",) if name in os.environ}
    env[endpoint.credential_env] = key
    argv = [sys.executable, "-I", "-S", "-c", WORKER, str(CLI_PATH), provider, str(output_limit)]
    return execute(argv, workspace, prompt=json.dumps(body, ensure_ascii=False), timeout=timeout,
                   output_limit=output_limit, env=env, inherit_env=False)


def worker(provider: str, output_limit: int) -> int:
    """Write bounded response bytes on success. Failed requests emit only their HTTP status."""
    endpoint = ENDPOINTS[provider]
    headers = {"Authorization": "Bearer " + os.environ[endpoint.credential_env],
               "Content-Type": "application/json"}
    try:
        # Direct TLS to a fixed host. HTTPConnection never follows redirects or retries requests.
        with closing(http.client.HTTPSConnection(endpoint.host)) as connection:
            connection.request("POST", endpoint.path, body=sys.stdin.buffer.read(), headers=headers)
            with connection.getresponse() as response:
                if response.status != 200:
                    print(response.status)
                    return 1
                body = response.read(output_limit + 1)
                if len(body) > output_limit:
                    return 2
                if response.length:
                    return 3
        body.decode("utf-8", errors="strict")
        sys.stdout.buffer.write(body)
        return 0
    except UnicodeDecodeError:
        return 3
    except (http.client.HTTPException, OSError, ValueError):
        return 1


def failure(provider: str, result: dict) -> RequestFailure:
    code = result["returncode"]
    if code == 2:
        return RequestFailure("output_limit", "Provider response exceeded the output limit.",
                              "Split the packet to request a shorter complete review.")
    if code == 3:
        return RequestFailure("invalid_output", "Provider response is incomplete or contains invalid UTF-8.",
                              "Check the provider's response format before retrying.")
    status_code = result["stdout"].strip()
    if not result.get("stdout_truncated") and status_code.isascii() and status_code.isdigit() and len(status_code) == 3:
        message = f"Provider returned HTTP {status_code}."
        if status_code in {"401", "403"}:
            return RequestFailure("authentication", message, f"Check {ENDPOINTS[provider].credential_env} and model access.")
    else:
        message = "Provider HTTPS request failed."
    return RequestFailure("request_failed", message, "Check connectivity, service status and model access before retrying.")


def _grok_text(data: dict, usage: dict) -> str:
    if data.get("status") != "completed" or data.get("incomplete_details"):
        raise ValueError("Expected a completed Grok response")
    counts = optional_object(usage.get("server_side_tool_usage_details"), "server-side tool statistics")
    if usage.get("num_sources_used") or usage.get("num_server_side_tools_used") or any(counts.values()):
        raise ValueError("Packet review attempted tool activity")
    items = data.get("output")
    if not isinstance(items, list):
        raise ValueError("Expected Grok response items")
    text = []
    for item in items:
        if isinstance(item, dict) and item.get("type") == "reasoning":
            continue
        if not isinstance(item, dict) or item.get("type") != "message" or item.get("role") != "assistant":
            raise ValueError("Expected packet-only Grok response messages")
        if item.get("status") != "completed" or not isinstance(item.get("content"), list):
            raise ValueError("Expected a completed Grok response message")
        for part in item["content"]:
            if (not isinstance(part, dict) or part.get("type") != "output_text"
                    or not isinstance(part.get("text"), str) or part.get("annotations")):
                raise ValueError("Expected a text-only Grok response")
            text.append(part["text"])
    return "\n".join(text)


def _chat_text(data: dict) -> str:
    choices = data.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise ValueError("Expected one chat completion")
    message = choices[0].get("message")
    if choices[0].get("finish_reason") != "stop" or not isinstance(message, dict) or message.get("role") != "assistant":
        raise ValueError("Expected a completed assistant message")
    if any(message.get(field) for field in ("tool_calls", "function_call", "server_tool_calls", "annotations", "refusal")):
        raise ValueError("Expected a text-only review without tool activity or refusal")
    content = message.get("content")
    # Mistral can return typed thinking and text chunks instead of one string.
    if isinstance(content, list):
        text = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "thinking":
                continue
            if not isinstance(part, dict) or part.get("type") != "text" or not isinstance(part.get("text"), str):
                raise ValueError("Expected text in the chat completion")
            text.append(part["text"])
        return "\n".join(text)
    return content


def review_output(provider: str, raw: str) -> dict:
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("error"):
        raise ValueError("Expected a successful API response")
    model = data.get("model")
    if not isinstance(model, str) or not model.strip():
        raise ValueError("API response omitted the model identifier")
    usage = optional_object(data.get("usage"), "token usage")
    if provider == "grok":
        review = _grok_text(data, usage)
        input_field, output_field = "input_tokens", "output_tokens"
    else:
        tool_counts = optional_object(usage.get("server_tool_use"), "server-side tool statistics")
        if any(tool_counts.values()):
            raise ValueError("Packet review attempted tool activity")
        review = _chat_text(data)
        input_field, output_field = "prompt_tokens", "completion_tokens"
    if not isinstance(review, str) or not review.strip():
        raise ValueError("Provider returned no review text")
    credential = os.environ.get(ENDPOINTS[provider].credential_env, "").strip()
    if credential and (credential in review or credential in model):
        raise ValueError("API response echoed its credential")
    details = optional_object(usage.get(input_field + "_details"), "input token details")
    counts = {"input_tokens": usage.get(input_field), "output_tokens": usage.get(output_field),
              "cached_input_tokens": details.get("cached_tokens")}
    return {"review": review, "observed_models": [model],
            "usage": {name: count for name, count in counts.items() if type(count) is int and count >= 0}}
