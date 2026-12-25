"""Trusted, default-closed proxy with durable request/usage accounting."""

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from openai import OpenAI
from starlette.concurrency import run_in_threadpool

ALLOWED_MODEL = "gpt-6.2-sol"
UPSTREAM_URL = "https://api.zhangsan.shop/v1"
MAX_REQUEST_BYTES = 256 * 1024
UPSTREAM_TOKEN_OVERHEAD = 16384
ALLOWED_FIELDS = {"model", "messages", "temperature", "n", "response_format",
                  "tools", "tool_choice", "max_tokens", "stream"}
DEFAULT_LIMITS = {
    "approved": False, "max_api_calls": 20, "max_total_tokens": 600000,
    "max_output_tokens": 4096, "max_concurrent_requests": 1,
    "max_experiment_seconds": 1800, "request_timeout_seconds": 60,
}


class BudgetLedger:
    def __init__(self, config, path=":memory:"):
        self.config = {**DEFAULT_LIMITS, **config}
        self.lock = threading.Lock()
        self.connection = sqlite3.connect(str(path), check_same_thread=False)
        self.connection.execute("PRAGMA synchronous=FULL")
        self.connection.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, data TEXT)")
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time REAL, data TEXT)")
        row = self.connection.execute("SELECT data FROM state WHERE id=1").fetchone()
        digest = hashlib.sha256(json.dumps(self.config, sort_keys=True).encode()).hexdigest()
        if row:
            self.state = json.loads(row[0])
            if self.state["config_sha256"] != digest:
                raise RuntimeError("Budget configuration changed for an existing ledger")
            if self.state["active_requests"]:
                self.state["budget_blocked"] = True
                self.state["unknown_usage_requests"] += self.state["active_requests"]
                self.state["budget_debit_tokens"] += self.state["reserved_tokens"]
                self.state.update(active_requests=0, reserved_tokens=0)
                self._save("interrupted_requests_unknown")
        else:
            self.state = {
                "config_sha256": digest, "api_calls": 0, "observed_total_tokens": 0,
                "budget_debit_tokens": 0, "reserved_tokens": 0, "active_requests": 0,
                "unknown_usage_requests": 0, "budget_blocked": False, "started_at": None,
            }
            self._save("created")

    def _save(self, event, **fields):
        with self.connection:
            self.connection.execute(
                "INSERT OR REPLACE INTO state VALUES (1, ?)", (json.dumps(self.state),))
            self.connection.execute("INSERT INTO events(time,data) VALUES (?,?)",
                                    (time.time(), json.dumps({"event": event, **fields})))

    def status(self):
        with self.lock:
            return {
                **self.state, "approved": self.config["approved"],
                "approval_id": self.config.get("approval_id"),
                "protocol_sha256": self.config.get("protocol_sha256"),
                "max_api_calls": self.config["max_api_calls"],
                "max_total_tokens": self.config["max_total_tokens"],
                "max_output_tokens": self.config["max_output_tokens"],
                "max_concurrent_requests": self.config["max_concurrent_requests"],
                "max_experiment_seconds": self.config["max_experiment_seconds"],
                "request_timeout_seconds": self.config["request_timeout_seconds"],
                "actual_total_tokens": (None if self.state["unknown_usage_requests"]
                                        else self.state["observed_total_tokens"]),
                "api_cost": None,
            }

    def reserve(self, reservation, request_sha256):
        with self.lock:
            config, state = self.config, self.state
            if config["approved"] is not True:
                raise HTTPException(403, "Paid API budget has not been approved")
            if not config.get("approval_id") or not config.get("protocol_sha256"):
                raise HTTPException(403, "Approval is not bound to a protocol")
            if state["budget_blocked"]:
                raise HTTPException(429, "Budget blocked")
            if state["started_at"] is not None and (
                    time.time() - state["started_at"] >= config["max_experiment_seconds"]):
                state["budget_blocked"] = True
                self._save("deadline_exhausted")
                raise HTTPException(429, "Experiment deadline exhausted")
            if state["api_calls"] >= config["max_api_calls"]:
                raise HTTPException(429, "Request budget exhausted")
            if state["active_requests"] >= config["max_concurrent_requests"]:
                raise HTTPException(429, "Concurrency limit reached")
            if state["budget_debit_tokens"] + state["reserved_tokens"] + reservation > config["max_total_tokens"]:
                raise HTTPException(429, "Conservative token budget exhausted")
            state["started_at"] = state["started_at"] or time.time()
            state["api_calls"] += 1
            state["active_requests"] += 1
            state["reserved_tokens"] += reservation
            request_id = state["api_calls"]
            self._save("request_reserved", request_id=request_id, reservation=reservation,
                       request_sha256=request_sha256)
            return request_id

    def finish(self, request_id, reservation, usage, elapsed, error=None):
        with self.lock:
            state = self.state
            actual = usage.get("total_tokens") if isinstance(usage, dict) else None
            known = type(actual) is int and actual >= 0
            state["reserved_tokens"] -= reservation
            state["active_requests"] -= 1
            if known:
                state["observed_total_tokens"] += actual
                state["budget_debit_tokens"] += actual
            else:
                state["unknown_usage_requests"] += 1
                state["budget_debit_tokens"] += reservation
            if error or not known or actual > reservation or state["budget_debit_tokens"] >= self.config["max_total_tokens"]:
                state["budget_blocked"] = True
            self._save("request_completed", request_id=request_id, usage=usage if known else None,
                       actual_usage_known=known, budget_debit=actual if known else reservation,
                       elapsed_seconds=elapsed, error=error)
            return known


def load_config():
    path = Path(os.environ.get("RSI_BUDGET_PATH", "configs/budget.approved.json"))
    if not path.exists():
        return dict(DEFAULT_LIMITS)
    value = json.loads(path.read_text(encoding="utf-8"))
    for key in ("max_api_calls", "max_total_tokens", "max_output_tokens",
                "max_concurrent_requests", "max_experiment_seconds", "request_timeout_seconds"):
        if type(value.get(key)) is not int or value[key] <= 0:
            raise RuntimeError("Invalid positive integer budget limit")
    if value["max_output_tokens"] > 8192 or value["max_concurrent_requests"] > 2:
        raise RuntimeError("Budget exceeds implementation safety limits")
    return value


config = load_config()
ledger_path = os.environ.get("RSI_LEDGER_PATH", ":memory:")
if config["approved"]:
    approval_id = config.get("approval_id", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", approval_id) or ledger_path == ":memory:":
        raise RuntimeError("An approved run requires an identified durable ledger")
    base = Path(ledger_path)
    ledger_path = base.with_name(f"{base.stem}_{approval_id}{base.suffix}")
else:
    # A locked development start must not occupy a future approval's ledger.
    ledger_path = ":memory:"
ledger = BudgetLedger(config, ledger_path)
api_key = os.environ.get("UPSTREAM_API_KEY")
client = (OpenAI(api_key=api_key, base_url=UPSTREAM_URL,
                 timeout=config["request_timeout_seconds"], max_retries=0) if api_key else None)
app = FastAPI()


def forward_request(data, reservation, request_id):
    started = time.monotonic()
    usage = None
    error = None
    try:
        if client is None:
            raise RuntimeError("Upstream credentials unavailable")
        response = client.chat.completions.create(**data)
        dump = response.model_dump()
        usage = dump.get("usage")
        actual = usage.get("total_tokens") if isinstance(usage, dict) else None
        if type(actual) is not int or actual < 0:
            error = "usage_unknown"
            raise HTTPException(502, "Upstream token usage unavailable")
        return JSONResponse(dump)
    except HTTPException:
        raise
    except Exception:
        error = "upstream_failure"
        raise HTTPException(502, "Upstream API request failed") from None
    finally:
        ledger.finish(request_id, reservation, usage, time.monotonic() - started, error)


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_REQUEST_BYTES:
            raise HTTPException(413, "Request too large")
        body.extend(chunk)
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "Invalid JSON") from None
    if not isinstance(data, dict) or set(data) - ALLOWED_FIELDS:
        raise HTTPException(400, "Unsupported request fields")
    if data.get("model") != ALLOWED_MODEL:
        raise HTTPException(400, "Model not allowed")
    if data.get("stream", False) is not False or type(data.get("n", 1)) is not int or data.get("n", 1) != 1:
        raise HTTPException(400, "Only non-streaming n=1 requests are allowed")
    messages = data.get("messages")
    if not isinstance(messages, list) or not messages:
        raise HTTPException(400, "Invalid messages")
    for message in messages:
        if (not isinstance(message, dict)
                or message.get("role") not in {"system", "user", "assistant", "tool"}
                or not isinstance(message.get("content", ""), (str, type(None)))):
            raise HTTPException(400, "Only text messages are allowed")
    maximum = ledger.config["max_output_tokens"]
    requested = data.get("max_tokens", maximum)
    if type(requested) is not int or not 1 <= requested <= maximum:
        raise HTTPException(400, "Invalid max_tokens")
    data.update(n=1, stream=False, max_tokens=requested)
    encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
    # A conservative debit reservation, never represented as observed usage.
    reservation = len(encoded) + 256 + UPSTREAM_TOKEN_OVERHEAD + requested
    request_id = ledger.reserve(reservation, hashlib.sha256(encoded).hexdigest())
    return await run_in_threadpool(forward_request, data, reservation, request_id)


@app.get("/health")
def health():
    return {"status": "ok", "approved": ledger.config["approved"]}


@app.get("/budget")
def budget():
    return ledger.status()
