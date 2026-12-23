"""Provider-agnostic structured call for the arena.

OpenRouter is the roster path: one key, and the model id is the slug.
`openai:` is OpenAI directly. `ollama:` is a local server. `unconfigured`
is refused. Tests pass a fake transport. The live smoke test is opt-in.
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import re
import threading
import time
import urllib.error
from urllib.parse import urlsplit
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Optional, Type

from pydantic import BaseModel, ValidationError

from app.league.arena import require_configured_model
from app.league.config import LeagueSettings
from app.league.llm_prices import (
    DEFAULT_MAX_TOKENS,
    PriceCatalog,
    listed_max_usd,
    load_price_catalog,
    price_call,
    resolve_cost,
)
from app.observability.logger import get_logger, log_event
from app.security.secrets import redact_value

logger = get_logger("league.llm")

TEMPERATURE = 0.2
TRANSPORT_RETRIES = 2
# 429: at most this many tries in total, each wait capped at RATE_LIMIT_MAX_WAIT seconds.
RATE_LIMIT_TRIES = 4
RATE_LIMIT_MAX_WAIT = 60.0
# The order schema and both system prompts cap one reply at this many proposals.
MAX_PROPOSALS = 3
# OSError covers URLError (DNS, refused), ConnectionResetError, ssl.SSLError and
# socket timeouts; HTTPException covers RemoteDisconnected and IncompleteRead.
TRANSIENT_NETWORK_ERRORS = (OSError, http.client.HTTPException)
TIMEOUT_SECONDS = 30.0
_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
_OPENAI_URL = "https://api.openai.com/v1/chat/completions"


class LeagueLLMError(RuntimeError):
    """The provider failed, or the response was not the requested JSON."""

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        error_type: str = "provider",
        tokens_in: int = 0,
        tokens_out: int = 0,
        cost_usd: Decimal | None = None,
        cost_status: str = "unknown",
        content: str | None = None,
        normalized: list | None = None,
        finish_reason: str | None = None,
    ):
        super().__init__(message)
        self.retryable = retryable
        self.error_type = error_type
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out
        self.cost_usd = cost_usd
        self.cost_status = cost_status
        self.content = content
        self.normalized = list(normalized or [])
        self.finish_reason = finish_reason
        self.retries = 0
        self.rate_limit_retries = 0


class RunCostCap(Exception):
    """The next call's worst-case cost would pass the run's dollar cap.

    The transport is not called. ``spent`` is the cost already counted.
    ``reserve`` is the amount this call would have added.
    """

    def __init__(self, spent: Decimal, cap: Decimal, reserve: Decimal) -> None:
        self.spent = spent
        self.cap = cap
        self.reserve = reserve
        super().__init__(f"run cost cap: spent {spent} plus {reserve} exceeds {cap}")


class RunSpend:
    """One arena run's summed model cost. Shared by every client in that run.

    Replay workers call it from several threads; every read-modify-write holds
    one lock, so a hold and its settle are never interleaved with another's.
    """

    def __init__(self, cap: Decimal) -> None:
        self.cap = cap
        self.spent = Decimal("0")
        self.stopped = False
        self._lock = threading.Lock()

    def authorize(self, reserve: Decimal) -> None:
        """Hold ``reserve`` before the call. A call that would pass the cap is refused."""
        if reserve < 0:
            raise ValueError("reserve must be >= 0")
        with self._lock:
            if self.stopped or self.spent + reserve > self.cap:
                self.stopped = True
                raise RunCostCap(self.spent, self.cap, reserve)
            self.spent += reserve

    def settle(self, reserve: Decimal, actual: Decimal | None, status: str) -> None:
        """Replace the hold with a priced or reported cost.

        An unknown cost keeps the hold. That hold is the listed maximum,
        not zero.
        """
        with self._lock:
            if status in {"priced", "reported"} and actual is not None:
                self.spent = self.spent - reserve + actual
            if self.spent > self.cap:
                self.stopped = True


class BudgetHold(Exception):
    """The agent is at its daily token budget. The cycle holds."""

    def __init__(self, agent_id: str, tokens_used: int, budget: int) -> None:
        self.agent_id = agent_id
        self.tokens_used = tokens_used
        self.budget = budget
        super().__init__(
            f"agent {agent_id} holds: {tokens_used} tokens used, budget {budget}"
        )


@dataclass(frozen=True)
class Outbound:
    url: str
    headers: dict[str, str]
    body: dict[str, Any]
    timeout: float


@dataclass(frozen=True)
class HTTPResult:
    status: int
    payload: dict[str, Any]
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class LeagueLLMResult:
    data: BaseModel
    model: str
    model_version: str
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal | None
    cost_status: str
    latency_ms: int
    retries: int
    served_provider: str
    max_tokens: int
    content: str = ""
    normalized: tuple = ()
    seed_sent: bool = False
    rate_limit_retries: int = 0


Transport = Callable[[Outbound], HTTPResult]


class _NoOpTracer:
    def span(self, attributes: dict[str, Any]) -> None:
        del attributes


def tracing_enabled() -> bool:
    """True when LangSmith or OpenTelemetry is configured. Keys are not read out."""
    langsmith_key = bool(
        os.getenv("LANGSMITH_API_KEY", "").strip() or os.getenv("LANGCHAIN_API_KEY", "").strip()
    )
    langsmith_on = _truthy("LANGSMITH_TRACING") or _truthy("LANGCHAIN_TRACING_V2")
    otel_on = bool(os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()) or _truthy("OTEL_ENABLED")
    return (langsmith_key and langsmith_on) or otel_on


def urllib_transport(request: Outbound) -> HTTPResult:
    """One POST. The live smoke test uses this. Unit tests do not."""
    import urllib.error
    import urllib.request

    data = json.dumps(request.body).encode("utf-8")
    outbound = urllib.request.Request(
        request.url,
        data=data,
        headers=request.headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(outbound, timeout=request.timeout) as response:
            raw = response.read().decode("utf-8")
            return HTTPResult(response.status, _json_object(raw))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = _json_object(raw)
        except LeagueLLMError:
            payload = {}
        headers = {}
        retry_after = exc.headers.get("Retry-After") if exc.headers is not None else None
        if retry_after is not None:
            headers["Retry-After"] = str(retry_after)
        return HTTPResult(exc.code, payload, headers)


class LeagueLLMClient:
    """One roster model. generate_structured matches the research call shape."""

    def __init__(
        self,
        model: str,
        *,
        catalog: PriceCatalog | None = None,
        transport: Transport | None = None,
        budget: int | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        sleep: Callable[[float], None] | None = None,
        monotonic: Callable[[], float] | None = None,
        tracer: Any = None,
        keys: dict[str, str] | None = None,
        ollama_base_url: str | None = None,
        run_spend: RunSpend | None = None,
    ) -> None:
        self.model_name = require_configured_model(model)
        self._route, self._wire_model = _parse_route(self.model_name)
        self.model_version = "v1"
        desk = LeagueSettings()
        self._catalog = catalog if catalog is not None else load_price_catalog()
        self._transport = transport if transport is not None else urllib_transport
        self._budget = desk.AGENT_DAILY_TOKEN_BUDGET if budget is None else budget
        if timeout_seconds is None:
            self._timeout = (
                float(desk.LEAGUE_OLLAMA_TIMEOUT_SECONDS)
                if self._route == "ollama"
                else TIMEOUT_SECONDS
            )
        else:
            self._timeout = timeout_seconds
        # A local generation can already occupy the Ollama lane for minutes.
        # Only cloud routes get transport retries, even with an explicit cap.
        if self._route == "ollama":
            max_retries = 0
        self._max_retries = TRANSPORT_RETRIES if max_retries is None else max_retries
        self._rate_limit_retries = RATE_LIMIT_TRIES - 1 if max_retries is None else max_retries
        self._sleep = sleep if sleep is not None else time.sleep
        self._monotonic = monotonic if monotonic is not None else time.perf_counter
        self._tracer = tracer
        self._keys = keys
        self._ollama_base_url = ollama_base_url
        self.run_spend = run_spend if run_spend is not None else RunSpend(desk.LEAGUE_RUN_MAX_USD)

    def __repr__(self) -> str:
        return f"LeagueLLMClient(model={self.model_name!r})"

    def generate_structured(
        self,
        *,
        system: str,
        user: str,
        schema: Type[BaseModel],
        prompt_name: str,
        prompt_version: str,
        context: Optional[dict[str, Any]] = None,
        attempts: Optional[int] = None,
        seed: Optional[int] = None,
        cycle_call: bool = False,
    ) -> LeagueLLMResult:
        """Structured JSON at temperature 0.2. Malformed JSON is not retried here."""
        del prompt_name, prompt_version, attempts
        ctx = context or {}
        agent_id = "" if ctx.get("agent_id") is None else str(ctx.get("agent_id"))
        cycle_id = "" if ctx.get("cycle_id") is None else str(ctx.get("cycle_id"))
        tokens_used = _tokens_used(ctx.get("tokens_used", 0))
        if tokens_used >= self._budget:
            log_event(
                logger,
                logging.WARNING,
                "agent holds for the daily token budget",
                agent_id=agent_id,
                cycle_id=cycle_id,
                tokens_used=tokens_used,
                budget=self._budget,
            )
            raise BudgetHold(agent_id, tokens_used, self._budget)

        row = _catalog_row(self._catalog, self.model_name, self._route, self._wire_model)
        max_tokens = row.max_tokens if row is not None else DEFAULT_MAX_TOKENS
        if cycle_call and self._route in {"openrouter", "openai"}:
            max_tokens = min(max_tokens, LeagueSettings().LEAGUE_CYCLE_MAX_TOKENS)
        secret = self._api_key()
        body, seed_sent = _body(
            route=self._route,
            wire_model=self._wire_model,
            system=system,
            user=user,
            schema=schema,
            max_tokens=max_tokens,
            row=row,
            seed=seed,
        )
        outbound = Outbound(
            url=_url(self._route, self._ollama_base_url),
            headers=_headers(secret),
            body=body,
            timeout=self._timeout,
        )
        if self._route == "openrouter" and row is None:
            log_event(
                logger,
                logging.WARNING,
                "openrouter model has no provider pin",
                agent_id=agent_id,
                cycle_id=cycle_id,
                model=self.model_name,
            )
        reserve = _call_reserve(row, self.run_spend.cap, max_tokens)
        self.run_spend.authorize(reserve)
        started = self._monotonic()
        retries = 0
        waited_429 = 0
        try:
            payload, retries, waited_429 = self._send(outbound)
            latency_ms = int((self._monotonic() - started) * 1000)
            served = _served_provider(payload)
            _warn_if_unpinned(row, served, self.model_name, agent_id, cycle_id)
            result = _parse_success(
                payload,
                schema=schema,
                model=self.model_name,
                model_version=_model_version(row),
                row=row,
                latency_ms=latency_ms,
                retries=retries,
                served_provider=served,
                max_tokens=max_tokens,
                seed_sent=seed_sent,
                rate_limit_retries=waited_429,
            )
        except LeagueLLMError as exc:
            if not exc.retries and not exc.rate_limit_retries:
                exc.retries = retries
                exc.rate_limit_retries = waited_429
            self.run_spend.settle(reserve, exc.cost_usd, exc.cost_status)
            raise
        except Exception:
            self.run_spend.settle(reserve, None, "unknown")
            raise
        self.run_spend.settle(reserve, result.cost_usd, result.cost_status)
        self._emit(
            {
                "cycle_id": cycle_id,
                "agent_id": agent_id,
                "model": self.model_name,
                "prompt": _scrub(f"{system}\n{user}", secret),
                "tokens_in": result.tokens_in,
                "tokens_out": result.tokens_out,
                "cost_status": result.cost_status,
                "cost_usd": "unknown" if result.cost_usd is None else str(result.cost_usd),
                "latency_ms": result.latency_ms,
                "served_provider": result.served_provider,
                "seed_sent": result.seed_sent,
            }
        )
        log_event(
            logger,
            logging.INFO,
            "league llm call",
            agent_id=agent_id,
            cycle_id=cycle_id,
            model=self.model_name,
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            cost_status=result.cost_status,
            cost_usd="unknown" if result.cost_usd is None else str(result.cost_usd),
            latency_ms=result.latency_ms,
            served_provider=result.served_provider,
            seed_sent=result.seed_sent,
        )
        return result

    def _api_key(self) -> str:
        if self._route == "ollama":
            return ""
        if self._keys is not None:
            key = self._keys.get(self._route, "")
        elif self._route == "openrouter":
            key = os.environ.get("OPENROUTER_API_KEY", "")
        else:
            key = os.environ.get("OPENAI_API_KEY", "")
        key = key.strip()
        if not key:
            name = "OPENROUTER_API_KEY" if self._route == "openrouter" else "OPENAI_API_KEY"
            raise LeagueLLMError(f"{name} is not configured", retryable=False, error_type="auth")
        return key

    def _send(self, outbound: Outbound) -> tuple[dict[str, Any], int, int]:
        """POST with retries. Returns the payload, total retries, and 429 retries.

        Ollama gets one try. Cloud 429s get up to ``RATE_LIMIT_TRIES`` tries. The wait is
        ``Retry-After`` in seconds when the provider sends it, otherwise
        1, 2, 4 … seconds; either is capped at ``RATE_LIMIT_MAX_WAIT``. A dropped
        connection, reset, DNS or TLS failure, or socket timeout gets the same
        tries and waits, then raises ``error_type='provider'``. 5xx keeps
        ``TRANSPORT_RETRIES`` with 1, 2, 4 … up to 8 seconds.
        """
        retries = 0
        rate_limited = 0
        server_errors = 0
        dropped = 0
        while True:
            try:
                result = self._transport(outbound)
            except TRANSIENT_NETWORK_ERRORS as exc:
                if dropped >= self._rate_limit_retries:
                    attempts = "1 try" if not dropped else f"{dropped + 1} tries"
                    error = LeagueLLMError(
                        f"provider network failure ({network_label(exc)}) after {attempts}",
                        retryable=False,
                        error_type="provider",
                    )
                    error.retries, error.rate_limit_retries = retries, rate_limited
                    error.network_retries = dropped
                    raise error from exc
                self._sleep(rate_limit_wait(None, dropped))
                dropped += 1
                retries += 1
                continue
            if result.status == 429:
                if rate_limited >= self._rate_limit_retries:
                    error = LeagueLLMError(
                        f"provider status {result.status}",
                        retryable=False,
                        error_type="rate_limit",
                    )
                    error.retries, error.rate_limit_retries = retries, rate_limited
                    raise error
                self._sleep(rate_limit_wait(result.headers, rate_limited))
                rate_limited += 1
                retries += 1
                continue
            if 500 <= result.status <= 599:
                if server_errors >= self._max_retries:
                    error = LeagueLLMError(
                        f"provider status {result.status}",
                        retryable=False,
                        error_type="provider",
                    )
                    error.retries, error.rate_limit_retries = retries, rate_limited
                    raise error
                self._sleep(min(2**server_errors, 8))
                server_errors += 1
                retries += 1
                continue
            if result.status in (401, 403):
                raise LeagueLLMError(
                    "llm authentication failure",
                    retryable=False,
                    error_type="auth",
                )
            if result.status != 200:
                raise LeagueLLMError(
                    f"provider status {result.status}",
                    retryable=False,
                    error_type="provider",
                )
            return result.payload, retries, rate_limited

    def _emit(self, attributes: dict[str, Any]) -> None:
        if self._tracer is not None:
            self._tracer.span(attributes)
            return
        if not tracing_enabled():
            return
        _emit_configured_spans(attributes)


def network_label(exc: BaseException) -> str:
    """``timeout`` for any socket or URL timeout, otherwise the exception class name."""
    reason = getattr(exc, "reason", None)
    if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError):
        return "timeout"
    if isinstance(exc, urllib.error.URLError) and isinstance(reason, BaseException):
        return f"URLError:{type(reason).__name__}"
    return type(exc).__name__


def rate_limit_wait(headers: dict[str, str] | None, retry: int) -> float:
    """Seconds to wait before 429 retry number ``retry`` (0-based).

    ``Retry-After`` is honoured when it is a non-negative number of seconds.
    An HTTP-date, a negative, or a missing value falls back to ``2**retry``.
    Either is capped at ``RATE_LIMIT_MAX_WAIT``.
    """
    value = None
    for name, raw in (headers or {}).items():
        if str(name).lower() == "retry-after":
            value = raw
            break
    wait = float(2**retry)
    if value is not None:
        try:
            parsed = float(str(value).strip())
        except ValueError:
            parsed = None
        if parsed is not None and parsed >= 0 and parsed == parsed and parsed != float("inf"):
            wait = parsed
    return min(wait, RATE_LIMIT_MAX_WAIT)


def is_ollama_model(model: str) -> bool:
    text = "" if model is None else str(model).strip()
    return text.startswith("ollama:") or text.startswith("ollama/")


def _parse_route(model: str) -> tuple[str, str]:
    if model.startswith("ollama:") or model.startswith("ollama/"):
        bare = model.split(":", 1)[1].strip() if model.startswith("ollama:") else model.split("/", 1)[1].strip()
        if not bare:
            raise LeagueLLMError("ollama model id is empty", retryable=False, error_type="provider")
        return "ollama", bare
    if model.startswith("openai:"):
        bare = model.split(":", 1)[1].strip()
        if not bare or "/" in bare:
            raise LeagueLLMError("openai direct model id is empty", retryable=False, error_type="provider")
        return "openai", bare
    if "/" in model:
        return "openrouter", model
    raise LeagueLLMError("model id is not a provider slug", retryable=False, error_type="provider")


def _catalog_row(catalog: PriceCatalog, model: str, route: str, wire_model: str):
    if route == "openai":
        return catalog.get(f"openai/{wire_model}")
    if route == "ollama":
        return catalog.get(model)
    return catalog.get(model)


def _tokens_used(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise LeagueLLMError("tokens_used must be an integer", retryable=False, error_type="budget")
    if value < 0:
        raise LeagueLLMError("tokens_used is negative", retryable=False, error_type="budget")
    return value


def _url(route: str, ollama_base_url: str | None) -> str:
    if route == "openrouter":
        return _OPENROUTER_URL
    if route == "openai":
        return _OPENAI_URL
    if ollama_base_url is not None:
        base = ollama_base_url.strip()
    else:
        base = LeagueSettings().OLLAMA_BASE_URL.strip()
    if not base:
        base = "http://127.0.0.1:11434"
    _refuse_remote_ollama(base)
    return base.rstrip("/") + "/v1/chat/completions"


def _headers(secret: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    return headers


def _honors_seed(route: str, row: Any) -> bool:
    """True when this route's price row says the provider honours a seed."""
    if row is None:
        return route in {"ollama", "openai"}
    return bool(row.seed_honored)


def _call_reserve(row: Any, cap: Decimal, max_tokens: int) -> Decimal:
    """USD held before a call. A missing price is the whole cap, not zero.

    The hold uses the ``max_tokens`` this call will send, on both the input
    and the output side. A cycle call to a cloud model sends
    ``LEAGUE_CYCLE_MAX_TOKENS`` when that is below the catalog cap.
    """
    if row is None:
        return cap if cap > 0 else Decimal("0.00000001")
    return price_call(max_tokens, max_tokens, row.input_usd_per_mtok, row.output_usd_per_mtok)


def _body(
    *,
    route: str,
    wire_model: str,
    system: str,
    user: str,
    schema: Type[BaseModel],
    max_tokens: int,
    row: Any,
    seed: int | None = None,
) -> tuple[dict[str, Any], bool]:
    body: dict[str, Any] = {
        "model": wire_model,
        "temperature": TEMPERATURE,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": _response_format(schema),
    }
    if route == "openrouter" and row is not None:
        # require_parameters keeps a pin that drops json_schema from serving the call.
        # https://openrouter.ai/docs/guides/features/structured-outputs
        provider: dict[str, Any] = {
            "order": list(row.provider_order),
            "allow_fallbacks": False,
            "require_parameters": True,
        }
        if row.quantizations:
            provider["quantizations"] = list(row.quantizations)
        body["provider"] = provider
    # A seed goes out only when that route's row says the provider honours it.
    # OpenRouter lists seed on the pinned endpoint's supported_parameters.
    # Ollama documents it on /v1/chat/completions. OpenAI documents it directly.
    seed_sent = seed is not None and _honors_seed(route, row)
    if seed_sent:
        body["seed"] = seed
    return body, seed_sent


def _response_format(schema: Type[BaseModel]) -> dict[str, Any]:
    # Ollama's OpenAI-compatible POST /v1/chat/completions accepts response_format.
    # https://docs.ollama.com/api/openai-compatibility
    # type=json_schema copies json_schema.schema onto the native format field.
    # https://docs.ollama.com/capabilities/structured-outputs
    # The client stays on /v1/chat/completions. Both twins send this same object.
    if schema.__name__ == "ProposalBatch":
        raw = order_proposal_schema()
    else:
        raw = schema.model_json_schema()
        raw.pop("title", None)
        raw.setdefault("additionalProperties", False)
    return {
        "type": "json_schema",
        "json_schema": {
            "name": schema.__name__,
            "strict": True,
            "schema": raw,
        },
    }


def order_proposal_schema() -> dict[str, Any]:
    """Wire schema for an order batch. The parser stays looser than this grammar."""
    hop = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "from": {"type": "string"},
            "rel": {"type": "string"},
            "to": {"type": "string"},
        },
        "required": ["from", "rel", "to"],
    }
    proposal = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "ticker": {"type": "string"},
            "action": {"type": "string", "enum": ["buy", "sell", "hold"]},
            "size_pct_of_equity": {"type": "number", "minimum": 0.5, "maximum": 100},
            "summary": {"type": "string", "maxLength": 280},
            "news_ids": {"type": "array", "items": {"type": "string"}},
            "graph_path": {"type": "array", "items": hop},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "required": [
            "ticker",
            "action",
            "size_pct_of_equity",
            "summary",
            "news_ids",
            "graph_path",
            "confidence",
        ],
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "proposals": {"type": "array", "items": proposal, "maxItems": MAX_PROPOSALS},
        },
        "required": ["proposals"],
    }


_SIZE_NUMBER = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*$")
_SIZE_PERCENT = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*%\s*$")


def normalize_proposal_sizes(payload: Any) -> list[dict[str, str]]:
    """Rewrite only an unambiguous size string. ``10`` and ``10%`` become 10.

    ``0.1`` is left alone. ``+10``, words, and scientific notation are cleared
    so the batch fails as malformed instead of being re-read as a percent.
    """
    found: list[dict[str, str]] = []
    if not isinstance(payload, dict):
        return found
    proposals = payload.get("proposals")
    if not isinstance(proposals, list):
        return found
    for item in proposals:
        if not isinstance(item, dict):
            continue
        raw = item.get("size_pct_of_equity")
        if not isinstance(raw, str):
            continue
        percent = _SIZE_PERCENT.fullmatch(raw)
        number = _SIZE_NUMBER.fullmatch(raw)
        if percent is not None:
            item["size_pct_of_equity"] = Decimal(percent.group(1))
            form = "percent_string"
        elif number is not None:
            item["size_pct_of_equity"] = Decimal(number.group(1))
            form = "numeric_string"
        else:
            item["size_pct_of_equity"] = None
            continue
        found.append(
            {
                "ticker": str(item.get("ticker") or ""),
                "field": "size_pct_of_equity",
                "form": form,
            }
        )
    return found


def _refuse_remote_ollama(base: str) -> None:
    """A local model must not be pointed at another host."""
    parsed = urlsplit(base)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or host not in {"localhost", "127.0.0.1", "::1"}:
        raise LeagueLLMError(
            "ollama base url is not localhost",
            retryable=False,
            error_type="provider",
        )


def _served_provider(payload: dict[str, Any]) -> str:
    value = payload.get("provider")
    if isinstance(value, str):
        return value.strip()
    return ""


def _same_provider(pinned: str, served: str) -> bool:
    if not pinned or not served:
        return False
    return pinned.split("/")[0].strip().lower() == served.split("/")[0].strip().lower()


def _warn_if_unpinned(row: Any, served: str, model: str, agent_id: str, cycle_id: str) -> None:
    if row is None:
        return
    pinned = row.provider_order[0]
    if pinned == "ollama":
        return
    if _same_provider(pinned, served):
        return
    log_event(
        logger,
        logging.WARNING,
        "openrouter served a provider other than the pin",
        agent_id=agent_id,
        cycle_id=cycle_id,
        model=model,
        pinned=pinned,
        served_provider=served,
    )


def _model_version(row: Any) -> str:
    if row is None or row.training_cutoff is None:
        return "not_documented"
    return row.training_cutoff.isoformat()


def _measured_usage(payload: dict[str, Any], row: Any) -> tuple[int, int, Decimal | None, str]:
    """Tokens from a response, including one whose JSON did not parse."""
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    try:
        tokens_in = _usage_int(usage, "prompt_tokens", "input_tokens")
        tokens_out = _usage_int(usage, "completion_tokens", "output_tokens")
        reported = _reported_cost(usage)
    except LeagueLLMError:
        return 0, 0, None, "unknown"
    priced = None
    if row is not None:
        priced = price_call(tokens_in, tokens_out, row.input_usd_per_mtok, row.output_usd_per_mtok)
    cost_usd, cost_status = resolve_cost(reported, priced)
    return tokens_in, tokens_out, cost_usd, cost_status


_RUNAWAY_WHITESPACE = 200


def decoder_runaway(content: str, finish_reason: str | None) -> bool:
    """True when constrained decoding pads a JSON prefix with whitespace.

    A complete JSON value with trailing whitespace still parses and is not a
    runaway. The caller uses this only after ``json.loads`` has failed.
    """
    if not isinstance(content, str):
        return False
    end = len(content)
    while end > 0 and content[end - 1].isspace():
        end -= 1
    head = content[:end]
    trailing = len(content) - end
    if trailing >= _RUNAWAY_WHITESPACE and _json_prefix(head):
        return True
    if (
        finish_reason == "length"
        and len(content) >= _RUNAWAY_WHITESPACE
        and content[-_RUNAWAY_WHITESPACE:].isspace()
    ):
        return True
    return False


def output_truncated(
    content: str, finish_reason: str | None, tokens_out: int, max_tokens: int
) -> bool:
    """True when a reply that did not parse was cut off by the output cap.

    The provider says ``finish_reason='length'``, or the reply used every one
    of ``max_tokens``, and the reply stops on non-whitespace text (cut inside
    the content). A whitespace tail is :func:`decoder_runaway` or stays
    malformed. The caller uses this only after ``json.loads`` has failed, so a
    complete reply at the cap is not counted.
    """
    if not isinstance(content, str) or not content[-1:].strip():
        return False
    return finish_reason == "length" or (max_tokens > 0 and tokens_out >= max_tokens)


def _truncated(
    payload: dict[str, Any],
    row: Any,
    *,
    content: str,
    finish_reason: str | None,
    max_tokens: int,
) -> LeagueLLMError:
    tokens_in, tokens_out, cost_usd, cost_status = _measured_usage(payload, row)
    error = LeagueLLMError(
        "output truncated at the token cap",
        retryable=False,
        error_type="output_truncated",
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_usd=cost_usd,
        cost_status=cost_status,
        content=content,
        finish_reason=finish_reason,
    )
    error.max_tokens = max_tokens
    return error


def _json_prefix(text: str) -> bool:
    """True when ``text`` is JSON that stopped early, or a complete value."""
    body = text.lstrip()
    if not body or body[0] not in "{[":
        return False
    try:
        json.loads(text)
    except json.JSONDecodeError as exc:
        return exc.pos >= len(text)
    return True


def _finish_reason(payload: dict[str, Any]) -> str | None:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None
    reason = choices[0].get("finish_reason")
    if isinstance(reason, str) and reason.strip():
        return reason.strip()
    return None


def _malformed(
    payload: dict[str, Any],
    row: Any,
    *,
    content: str | None = None,
    normalized: list | None = None,
) -> LeagueLLMError:
    tokens_in, tokens_out, cost_usd, cost_status = _measured_usage(payload, row)
    return LeagueLLMError(
        "malformed structured output",
        retryable=False,
        error_type="malformed",
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_usd=cost_usd,
        cost_status=cost_status,
        content=content,
        normalized=normalized,
    )


def _runaway(
    payload: dict[str, Any],
    row: Any,
    *,
    content: str,
    finish_reason: str | None,
) -> LeagueLLMError:
    tokens_in, tokens_out, cost_usd, cost_status = _measured_usage(payload, row)
    return LeagueLLMError(
        "decoder runaway",
        retryable=False,
        error_type="decoder_runaway",
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_usd=cost_usd,
        cost_status=cost_status,
        content=content,
        finish_reason=finish_reason,
    )


def _parse_success(
    payload: dict[str, Any],
    *,
    schema: Type[BaseModel],
    model: str,
    model_version: str,
    row: Any,
    latency_ms: int,
    retries: int,
    served_provider: str,
    max_tokens: int,
    seed_sent: bool = False,
    rate_limit_retries: int = 0,
) -> LeagueLLMResult:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise _malformed(payload, row)
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    finish = _finish_reason(payload)
    if not isinstance(content, str):
        raise _malformed(payload, row)
    normalized: list[dict[str, str]] = []
    try:
        if schema.__name__ == "ProposalBatch":
            parsed = json.loads(content, parse_float=Decimal)
            normalized = normalize_proposal_sizes(parsed)
            listed = parsed.get("proposals") if isinstance(parsed, dict) else None
            if isinstance(listed, list) and len(listed) > MAX_PROPOSALS:
                raise _malformed(payload, row, content=content, normalized=normalized)
        else:
            parsed = json.loads(content)
        data = schema.model_validate(parsed)
    except json.JSONDecodeError as exc:
        if decoder_runaway(content, finish):
            raise _runaway(payload, row, content=content, finish_reason=finish) from exc
        if output_truncated(content, finish, _measured_usage(payload, row)[1], max_tokens):
            raise _truncated(
                payload, row, content=content, finish_reason=finish, max_tokens=max_tokens
            ) from exc
        raise _malformed(payload, row, content=content, normalized=normalized) from exc
    except ValidationError as exc:
        raise _malformed(payload, row, content=content, normalized=normalized) from exc
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    tokens_in = _usage_int(usage, "prompt_tokens", "input_tokens")
    tokens_out = _usage_int(usage, "completion_tokens", "output_tokens")
    reported = _reported_cost(usage)
    priced = None
    if row is not None:
        priced = price_call(tokens_in, tokens_out, row.input_usd_per_mtok, row.output_usd_per_mtok)
    cost_usd, cost_status = resolve_cost(reported, priced)
    return LeagueLLMResult(
        data=data,
        model=model,
        model_version=model_version,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_usd=cost_usd,
        cost_status=cost_status,
        latency_ms=latency_ms,
        retries=retries,
        served_provider=served_provider,
        max_tokens=max_tokens,
        content=content,
        normalized=tuple(normalized),
        seed_sent=seed_sent,
        rate_limit_retries=rate_limit_retries,
    )


def _usage_int(usage: dict[str, Any], primary: str, alternate: str) -> int:
    raw = usage.get(primary, usage.get(alternate, 0))
    if isinstance(raw, bool) or not isinstance(raw, (int, Decimal)):
        raise LeagueLLMError("provider usage is not an integer", retryable=False, error_type="provider")
    value = int(raw)
    if value < 0:
        raise LeagueLLMError("provider usage is negative", retryable=False, error_type="provider")
    return value


def _reported_cost(usage: dict[str, Any]) -> Decimal | None:
    if "cost" not in usage or usage.get("cost") is None:
        return None
    raw = usage.get("cost")
    if isinstance(raw, bool) or not isinstance(raw, (int, Decimal, float, str)):
        raise LeagueLLMError("provider cost is not a number", retryable=False, error_type="provider")
    try:
        amount = raw if isinstance(raw, Decimal) else Decimal(str(raw))
    except Exception as exc:
        raise LeagueLLMError("provider cost is not a number", retryable=False, error_type="provider") from exc
    if amount < 0:
        raise LeagueLLMError("provider cost is negative", retryable=False, error_type="provider")
    return amount


def _json_object(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw, parse_float=Decimal)
    except json.JSONDecodeError as exc:
        raise LeagueLLMError("provider response is not json", retryable=False, error_type="provider") from exc
    if not isinstance(parsed, dict):
        raise LeagueLLMError("provider response is not json", retryable=False, error_type="provider")
    return parsed


def _scrub(text: str, secret: str) -> str:
    cleaned = text.replace(secret, "[redacted]") if secret else text
    redacted = redact_value(cleaned)
    return cleaned if not isinstance(redacted, str) else redacted


def _truthy(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _emit_configured_spans(attributes: dict[str, Any]) -> None:
    if bool(os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()) or _truthy("OTEL_ENABLED"):
        try:
            from opentelemetry import trace

            tracer = trace.get_tracer("quantpilot.league")
            with tracer.start_as_current_span("league.llm") as span:
                for key, value in attributes.items():
                    if isinstance(value, (bool, int, float, str)):
                        span.set_attribute(key, value)
                    elif value is not None:
                        span.set_attribute(key, str(value))
        except Exception:
            log_event(logger, logging.WARNING, "opentelemetry span failed")
    langsmith_key = bool(
        os.getenv("LANGSMITH_API_KEY", "").strip() or os.getenv("LANGCHAIN_API_KEY", "").strip()
    )
    if langsmith_key and (_truthy("LANGSMITH_TRACING") or _truthy("LANGCHAIN_TRACING_V2")):
        try:
            from langsmith import trace as ls_trace

            metadata = {
                key: attributes.get(key, "")
                for key in ("cycle_id", "agent_id", "model", "cost_status", "served_provider")
            }
            with ls_trace(
                "league.llm",
                run_type="llm",
                inputs={"prompt": attributes.get("prompt", "")},
                metadata=metadata,
            ) as run:
                run.end(
                    outputs={
                        "tokens_in": attributes.get("tokens_in", 0),
                        "tokens_out": attributes.get("tokens_out", 0),
                        "cost_status": attributes.get("cost_status", ""),
                    }
                )
        except Exception:
            log_event(logger, logging.WARNING, "langsmith span failed")
