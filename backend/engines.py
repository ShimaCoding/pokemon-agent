"""
The Rust engine: Dexter on the Strands Rust SDK, run by the ``agent-rs`` sidecar.

The Python engine (``main._sse_generator``) stays the default and is untouched. This module
is the other way to answer ``POST /api/agent/run``: the request's ``engine: "rust"`` sends the
turn to the sidecar and translates what it reports into the same SSE contract, so the chat,
the trace panel, the evals and the query log read both engines alike.

What stays here, for both engines: who may ask (API key, rate limit), MCP prompt expansion,
``guards.StreamGuard`` over the reply, the ``done`` event, the agent span, 👍/👎 ids, the rule
evals and ``query_logs``. What the sidecar owns: the agent loop (model calls, fallback, tools,
session). Everything the two engines must agree on travels in each request (system prompt,
model order, reasoning effort, name rules), so this process is the single source of truth.

Never sent to the sidecar: ``trainer_id`` (it has no Bill; ``bill`` is a stub there).

Env: ``AGENT_RS_URL`` (unset = no Rust engine, the app behaves as before), ``AGENT_RS_TOKEN``
(shared secret, header ``x-agent-rs-token``) and ``RUST_ENGINE_ACCESS`` = ``off`` | ``key``
(default: only requests whose ``X-API-Key`` opens it) | ``public`` (everyone; read as ``key``
when ``DD_ENV=prod``). Two keys open it in ``key`` mode: ``API_KEY``, and ``RUST_ENGINE_KEY``,
which opens nothing else. The second exists because setting ``API_KEY`` changes the public chat
(``/config`` reports it and the settings dialog opens for every new visitor): with only
``RUST_ENGINE_KEY`` set, the site stays as it is and whoever types that key gets the engine.
"""

import asyncio
import hmac
import json
import logging
import os
import time
from importlib import metadata
from typing import Any, AsyncIterator

import httpx
from fastapi import HTTPException

from backend import bill, guards, mcp_gateway, telemetry
from backend.evals import checks
from backend.sessions import conversation_lock

logger = logging.getLogger(__name__)

ENGINE = "rust"
TOKEN_HEADER = "x-agent-rs-token"
ACCESS_MODES = ("off", "key", "public")
# Messages of history the sidecar keeps (a sliding window: it has no compaction of its own yet).
HISTORY_MESSAGES = 24
# The input schema of an agent used as a tool (``strands.Agent.as_tool``), for the ``bill`` stub.
AGENT_TOOL_SCHEMA = {
    "type": "object",
    "properties": {"input": {"type": "string", "description": "The input to send to the agent tool."}},
    "required": ["input"],
}
# The sidecar sends a comment frame every 5 s, so a silence this long means it is gone.
_TIMEOUT = httpx.Timeout(connect=5.0, read=30.0, write=10.0, pool=5.0)
_HEALTH_TTL_SECONDS = 30.0
_HEALTH_RETRY_SECONDS = 5.0

_health: tuple[float, dict[str, Any] | None] | None = None


class SidecarError(RuntimeError):
    """The sidecar failed the run, or stopped answering in the middle of it."""


def sidecar_url() -> str | None:
    return os.environ.get("AGENT_RS_URL", "").strip().rstrip("/") or None


def access_mode() -> str:
    """Who may use the Rust engine: ``off``, ``key`` or ``public``."""
    if sidecar_url() is None:
        return "off"
    mode = os.environ.get("RUST_ENGINE_ACCESS", "").strip().lower() or "key"
    if mode not in ACCESS_MODES:
        logger.warning("RUST_ENGINE_ACCESS=%r no es válido (%s); uso key", mode, "|".join(ACCESS_MODES))
        return "key"
    if mode == "public" and os.environ.get("DD_ENV", "").strip().lower() == "prod":
        return "key"
    return mode


def holds_engine_key(api_key: str | None) -> bool:
    """True when ``api_key`` is ``RUST_ENGINE_KEY``: it opens this engine and nothing else
    (no rate-limit exemption, no admin). An unset key matches nothing."""
    expected = os.environ.get("RUST_ENGINE_KEY", "").strip()
    if not expected or not api_key:
        return False
    # As bytes: compare_digest refuses non-ASCII str, and a header can carry anything.
    return hmac.compare_digest(api_key.encode(), expected.encode())


def allowed(keyed: bool) -> bool:
    """``keyed``: the caller sent a key that opens the engine (``API_KEY`` or ``RUST_ENGINE_KEY``)."""
    mode = access_mode()
    return mode == "public" or (mode == "key" and keyed)


def require_access(keyed: bool) -> None:
    """503 when there is no Rust engine, 403 when this caller may not use it."""
    if access_mode() == "off":
        raise HTTPException(status_code=503, detail="El motor Rust no está disponible.")
    if not allowed(keyed):
        raise HTTPException(status_code=403, detail="El motor Rust requiere una API key.")


def _client(timeout: Any = _TIMEOUT) -> httpx.AsyncClient:
    """The HTTP client to the sidecar; tests replace it with one over a scripted transport."""
    return httpx.AsyncClient(timeout=timeout)


def _headers() -> dict[str, str]:
    token = os.environ.get("AGENT_RS_TOKEN", "").strip()
    return {TOKEN_HEADER: token} if token else {}


def _python_sdk() -> dict[str, str]:
    versions = {}
    for package in ("strands-agents", "strands-harness"):
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            versions[package] = "?"
    return versions


async def _sidecar_health() -> dict[str, Any] | None:
    """The sidecar's ``/health``, cached; None when it does not answer."""
    global _health
    url = sidecar_url()
    if url is None:
        return None
    if _health is not None:
        checked, health = _health
        ttl = _HEALTH_TTL_SECONDS if health is not None else _HEALTH_RETRY_SECONDS
        if time.monotonic() - checked < ttl:
            return health
    health: dict[str, Any] | None = None
    try:
        async with _client(2.0) as client:
            response = await client.get(f"{url}/health")
        if response.status_code == 200:
            health = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("[RUST] El sidecar no responde /health: %s", exc)
    _health = (time.monotonic(), health)
    return health


def _reset_cache() -> None:
    global _health
    _health = None


async def available(keyed: bool) -> dict[str, Any]:
    """``GET /api/engines``: the engines this caller may use and the SDK each runs on."""
    engines: list[dict[str, Any]] = [{"id": "python", "label": "Python", "sdk": _python_sdk()}]
    if allowed(keyed) and (health := await _sidecar_health()) is not None:
        engines.append({"id": ENGINE, "label": "Rust", "sdk": dict(health.get("sdk") or {})})
    return {"engines": engines, "vs": len(engines) > 1}


def request_body(agent_input: str, conversation_id: str, *, authenticated: bool) -> dict[str, Any]:
    """What the sidecar needs to be the same agent: the Python engine's own constants."""
    from backend import providers
    from backend.agent import DEFAULT_FORMS, MCP_TOOLS, POKEMON_NAME_ARGS, SYSTEM_PROMPT

    return {
        "input": agent_input,
        "conversation_id": conversation_id,
        "system_prompt": SYSTEM_PROMPT,
        "models": providers.model_ids(authenticated),
        "reasoning_effort": {
            "routing": providers.REASONING_EFFORT_ROUTING,
            "final": providers.REASONING_EFFORT_FINAL,
        },
        "expected_tools": sorted(MCP_TOOLS),
        "stub_tools": [
            {
                "name": bill.NAME,
                "description": bill.DESCRIPTION,
                "input_schema": AGENT_TOOL_SCHEMA,
                "reply": bill.NOT_IN_ENGINE,
            }
        ],
        "name_args": sorted(POKEMON_NAME_ARGS),
        "default_forms": DEFAULT_FORMS,
        "max_history_messages": HISTORY_MESSAGES,
    }


def call_tool_result(raw: dict[str, Any]) -> dict[str, Any]:
    """An MCP ``tools/call`` result as the sidecar forwards it → what ``ui_resource`` carries.

    Through ``mcp_gateway.to_call_tool_result``, so both engines mount widgets with one shape.
    """
    content = [
        {"text": item["text"]}
        for item in raw.get("content") or []
        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
    ]
    return mcp_gateway.to_call_tool_result(
        {
            "content": content,
            "status": "error" if raw.get("isError") else "success",
            "structuredContent": raw.get("structuredContent"),
        }
    )


async def _ui_tools() -> dict[str, str]:
    """Tool name → widget URI (``mcp_gateway.ui_tools``, cached); no widgets when the list fails."""
    try:
        return await asyncio.to_thread(mcp_gateway.ui_tools)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[RUST] No se pudo leer la lista de widgets: %s", exc)
        return {}


async def _events(response: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    """The sidecar's events; comment frames (its heartbeat) and blank lines are skipped."""
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            yield json.loads(line[5:])


class _LlmSpans:
    """One llm span per model call, opened on ``llm_call`` and closed on ``model_attempt``.

    Phoenix and the monitors read token counts from llm spans only, so a Rust run without
    them would look like a run that spent nothing.
    """

    def __init__(self, system_prompt: str) -> None:
        self._system = [{"role": "system", "content": system_prompt}]
        self._open: tuple[Any, Any, dict[str, Any]] | None = None
        self.text: list[str] = []

    def start(self, event: dict[str, Any]) -> None:
        self.finish({"status": "failed", "error": "no model_attempt"})
        manager = telemetry.llm_span(event["model"])
        self._open = (manager, manager.__enter__(), event)
        self.text = []

    def finish(self, attempt: dict[str, Any]) -> None:
        if self._open is None:
            return
        manager, span, call = self._open
        self._open = None
        usage = attempt.get("usage") or {}
        metrics = {
            "input_tokens": usage.get("inputTokens", 0),
            "output_tokens": usage.get("outputTokens", 0),
            "total_tokens": usage.get("totalTokens", 0),
            "cache_read_input_tokens": usage.get("cacheReadInputTokens", 0),
        }
        role, effort = call.get("call_role", ""), call.get("reasoning_effort", "")
        telemetry.annotate(
            span,
            input_data=self._system + list(call.get("messages") or []),
            output_data=[{"role": "assistant", "content": "".join(self.text).strip()}],
            metrics=metrics if usage else {},
            metadata={"call_role": role, "reasoning_effort": effort, "engine": ENGINE},
            tags={"call_role": role, "reasoning_effort": effort, "engine": ENGINE},
        )
        if attempt.get("status") == "failed":
            error = SidecarError(attempt.get("error") or "model call failed")
            manager.__exit__(SidecarError, error, None)
        else:
            manager.__exit__(None, None, None)


async def rust_sse(
    query: str,
    conversation_id: str,
    *,
    authenticated: bool = False,
    prompt: Any = None,
) -> AsyncIterator[str]:
    """
    SSE events of one agent run on the Rust engine: the contract of ``main._sse_generator``.

    Same events, same fields; ``start`` and ``done`` also carry ``engine: "rust"`` (absent =
    the Python engine). Times are this process's clock, measured where the Python engine
    measures them: the sidecar stamps its events from the moment it got the request, and
    they are shifted by the time this request had already taken.
    """
    from backend import main
    from backend.agent import AGENT_TOOLS, SKILL_NAME, SYSTEM_PROMPT

    start_time = time.time()

    def elapsed_ms() -> int:
        return int((time.time() - start_time) * 1000)

    log: dict[str, Any] = {
        "provider": main.PROVIDER_LABEL,
        "models_tried": [],
        "elapsed_ms": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "cached_tokens": 0,
        "llm_calls": 0,
        "ttft_ms": None,
        "tool_calls_count": 0,
        "tool_names": [],
        "status": "error",
        "error_message": None,
    }
    models_tried: list[str] = []
    llm_calls = 0
    ttft_ms: int | None = None
    # When the sidecar's clock started, on this request's clock.
    offset_ms = 0
    stamp_ms = 0
    out: list[dict] = []

    def emit(event: dict) -> None:
        out.append({**event, "timestamp_ms": stamp_ms})

    def frames():
        while out:
            yield main._sse(out.pop(0))

    tool_trace = main._ToolTrace(emit)
    call_args: dict[str, dict] = {}
    guard: guards.StreamGuard | None = None

    def agent_report() -> str | None:
        reports = [o.text for o in tool_trace.observations if o.name in AGENT_TOOLS and not o.error]
        return reports[-1] if reports else None

    def done_event(usage: dict) -> dict:
        done = main._done_payload(
            usage,
            total_tool_calls=tool_trace.count,
            elapsed_ms=elapsed_ms(),
            models_tried=models_tried,
            llm_calls=llm_calls,
            ttft_ms=ttft_ms,
            guard=guard.reason if guard else None,
        )
        done["engine"] = ENGINE
        return done

    logger.info("[REQUEST] ─── Nueva consulta al motor Rust (conversación %s) ───", conversation_id)
    logger.info("[REQUEST] Query: %.120s%s", query, "…" if len(query) > 120 else "")

    start: dict = {
        "type": "start",
        "provider": main.PROVIDER_LABEL,
        "conversation_id": conversation_id,
        "engine": ENGINE,
    }
    if prompt is not None:
        start["prompt_name"] = prompt.name
    yield main._sse(start)

    agent_span_opened = False
    # Its own lock: a conversation id used with both engines (the arena never does) must not
    # make one wait for the other; the sidecar serializes its own sessions too.
    async with conversation_lock(f"{ENGINE}:{conversation_id}"):
        try:
            agent_input = await main._expand_prompt(query, prompt)
            ui_tools = await _ui_tools()
            body = request_body(agent_input, conversation_id, authenticated=authenticated)
            url = sidecar_url()
            if url is None:
                raise SidecarError("AGENT_RS_URL is not set")
            offset_ms = elapsed_ms()
            async with (
                _client() as client,
                client.stream("POST", f"{url}/run", json=body, headers=_headers()) as response,
            ):
                if response.status_code != 200:
                    raise SidecarError(f"sidecar answered HTTP {response.status_code}")
                events = _events(response)
                init = await anext(events, None)
                if init is None or init.get("type") != "init":
                    raise SidecarError((init or {}).get("message") or "sidecar sent no init event")
                tool_names = list(init.get("tool_names") or [])
                turn = init.get("turn")
                history_messages = init.get("history_messages", 0)
                yield main._sse(
                    {
                        "type": "agent_init",
                        "mcp_tools_count": len([name for name in tool_names if name not in AGENT_TOOLS]),
                        "tool_names": tool_names,
                        "skill_loaded": SKILL_NAME,
                        "system_prompt_preview": SYSTEM_PROMPT.strip()[:200],
                        "history_messages": history_messages,
                        "turn": turn,
                        "timestamp_ms": offset_ms + int(init.get("t_ms") or 0),
                    }
                )

                guard = guards.StreamGuard(
                    SYSTEM_PROMPT,
                    query,
                    entries=lambda: checks.entry_names(o.text for o in tool_trace.observations),
                    report=agent_report,
                )
                llm_spans = _LlmSpans(SYSTEM_PROMPT)
                finished = False
                with telemetry.agent_span(conversation_id) as agent_obs:
                    agent_span_opened = True
                    async for event in events:
                        kind = event.get("type")
                        stamp_ms = offset_ms + int(event.get("t_ms") or 0)

                        if kind == "text":
                            delta = event.get("delta") or ""
                            llm_spans.text.append(delta)
                            # Model TTFT: the guard may hold the first characters back a little longer.
                            if ttft_ms is None:
                                ttft_ms = elapsed_ms()
                            if shown := guard.feed(delta):
                                yield main._sse({"type": "text", "delta": shown})

                        elif kind == "llm_call":
                            llm_calls += 1
                            # A new model message: text the guard held back from a failed or
                            # retried call must not prefix this one.
                            guard.restart()
                            llm_spans.start(event)
                            emit(
                                {
                                    "type": "llm_call",
                                    "model": event["model"],
                                    "call_role": event.get("call_role"),
                                    "reasoning_effort": event.get("reasoning_effort"),
                                    "messages": event.get("messages") or [],
                                    "call_index": llm_calls,
                                }
                            )

                        elif kind == "model_attempt":
                            models_tried.append(event["model"])
                            llm_spans.finish(event)
                            attempt = {"type": "model_attempt", "model": event["model"], "status": event["status"]}
                            if event.get("error"):
                                attempt["error"] = event["error"]
                            emit(attempt)

                        elif kind == "tool_call":
                            call_args[event["tool_id"]] = dict(event.get("args") or {})
                            tool_trace.record_call(
                                event["tool_id"],
                                event["tool"],
                                call_args[event["tool_id"]],
                                agent_tool=event["tool"] in AGENT_TOOLS,
                            )

                        elif kind == "tool_result":
                            failed = event.get("status") == "error"
                            uri = ui_tools.get(event["tool"])
                            raw = event.get("raw")
                            tool_trace.record_result(
                                event["tool_id"],
                                event["tool"],
                                call_args.pop(event["tool_id"], {}),
                                text=event.get("text") or "",
                                error=failed,
                                duration_ms=event.get("duration_ms"),
                                resource_uri=uri,
                                call_tool_result=call_tool_result(raw) if uri and raw and not failed else None,
                            )

                        elif kind == "error":
                            raise SidecarError(event.get("message") or "sidecar reported an error")

                        elif kind == "result":
                            finished = True
                            for frame in frames():
                                yield frame
                            if tail := guard.finish():
                                yield main._sse({"type": "text", "delta": tail})
                            if guard.reason:
                                logger.warning("[GUARD] Respuesta reemplazada o cortada: %s", guard.reason)
                            done = done_event(dict(event.get("usage") or {}))
                            history_messages = event.get("history_messages", history_messages)
                            logger.info(
                                "[DONE] rust %dms (TTFT %sms) | llamadas LLM: %d | tools: %d | tokens: %d (cache: %d)"
                                " | modelos: %s",
                                done["elapsed_ms"],
                                done["ttft_ms"] if done["ttft_ms"] is not None else "—",
                                done["llm_calls"],
                                done["total_tool_calls"],
                                done["total_tokens"],
                                done["cached_tokens"],
                                ", ".join(done["models_tried"]) or "—",
                            )
                            log.update(
                                models_tried=done["models_tried"],
                                elapsed_ms=done["elapsed_ms"],
                                input_tokens=done["input_tokens"],
                                output_tokens=done["output_tokens"],
                                total_tokens=done["total_tokens"],
                                cached_tokens=done["cached_tokens"],
                                llm_calls=done["llm_calls"],
                                ttft_ms=done["ttft_ms"],
                                tool_calls_count=done["total_tool_calls"],
                                tool_names=tool_trace.names,
                                status="done",
                            )
                            telemetry.annotate(
                                agent_obs,
                                input_data=query,
                                output_data=guard.shown,
                                metadata={
                                    "request_elapsed_ms": done["elapsed_ms"],
                                    "request_ttft_ms": done["ttft_ms"],
                                    "llm_calls": done["llm_calls"],
                                    "models_tried": done["models_tried"],
                                    "turn": turn,
                                    "history_messages": history_messages,
                                    "guard": guard.reason,
                                    "prompt_name": prompt.name if prompt else None,
                                    "engine": ENGINE,
                                },
                                metrics={
                                    "input_tokens": done["input_tokens"],
                                    "output_tokens": done["output_tokens"],
                                    "total_tokens": done["total_tokens"],
                                    "cache_read_input_tokens": done["cached_tokens"],
                                },
                                tags={"authenticated": str(authenticated).lower(), "engine": ENGINE},
                            )
                            ids = telemetry.export_ids(agent_obs)
                            if ids:
                                done.update(ids)  # lets the frontend tie 👍/👎 to this trace
                                main.feedback_registry.register(ids["span_id"], ids["trace_id"], conversation_id)
                            yield main._sse(done)
                            if ids:
                                # What the conversation holds, as the sidecar read it from its history.
                                evidence = [{"role": "user", "content": [{"text": t} for t in event.get("evidence") or []]}]
                                main._submit_rule_evals(ids, query, guard.shown, tool_trace, evidence)
                            break

                        for frame in frames():
                            yield frame

                    if not finished:
                        raise SidecarError("sidecar closed the stream without a result")

        except Exception as exc:
            logger.exception("Rust agent run failed: %s", exc)
            if not agent_span_opened:
                telemetry.record_failed_request(conversation_id, exc, input_data=query)
            for frame in frames():
                yield frame
            log.update(
                models_tried=list(dict.fromkeys(models_tried)),
                elapsed_ms=elapsed_ms(),
                llm_calls=llm_calls,
                ttft_ms=ttft_ms,
                tool_calls_count=tool_trace.count,
                tool_names=tool_trace.names,
                status="error",
                error_message=str(exc),
            )
            # Never the sidecar's own text: it may quote internals.
            yield main._sse({"type": "error", "message": "Error interno del agente. Intenta de nuevo más tarde."})
            yield main._sse(done_event({}))
        finally:
            main.log_query(query=query, engine=ENGINE, **log)
