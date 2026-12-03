"""The Rust engine's proxy (backend/engines.py): the sidecar is a scripted HTTP transport."""

import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import bill, engines, main, mcp_gateway, telemetry
from backend.agent import DEFAULT_FORMS, MCP_TOOLS, SYSTEM_PROMPT, pokemon_slug

CONVERSATION = "conv-rust-0001"
TRAINER = "0f8fad5b-d9cb-469f-a165-70867728950e"
CARD_URI = "ui://pokedex/card.html"
ENTRY = '{"id": 25, "name": "pikachu", "genus": "Pokémon Ratón", "genus_lang": "es"}'
REPLY = "PIKACHU. El Pokémon Ratón. " + "Lectura de hardware completada. " * 12
USAGE = {"inputTokens": 100, "outputTokens": 20, "totalTokens": 120, "cacheReadInputTokens": 64}


def _turn(reply: str = REPLY) -> list[dict]:
    """A turn as the sidecar reports it: one tool call, then the narration."""
    return [
        {"type": "init", "tool_names": [*sorted(MCP_TOOLS), "bill"], "history_messages": 0, "turn": 1, "t_ms": 300},
        {"type": "llm_call", "model": "groq/openai/gpt-oss-120b", "call_role": "routing", "reasoning_effort": "low",
         "messages": [{"role": "user", "content": "háblame de pikachu"}], "t_ms": 301},
        {"type": "model_attempt", "model": "groq/openai/gpt-oss-120b", "status": "success",
         "usage": {"inputTokens": 40, "outputTokens": 5, "totalTokens": 45, "cacheReadInputTokens": 0}, "t_ms": 500},
        {"type": "tool_call", "tool_id": "t1", "tool": "get_pokedex_entry", "args": {"pokemon": "pikachu"}, "t_ms": 501},
        {"type": "tool_result", "tool_id": "t1", "tool": "get_pokedex_entry", "status": "success", "text": ENTRY,
         "raw": {"content": [{"type": "text", "text": ENTRY}], "isError": False, "structuredContent": {"id": 25}},
         "duration_ms": 120.5, "t_ms": 621},
        {"type": "llm_call", "model": "groq/openai/gpt-oss-120b", "call_role": "final", "reasoning_effort": "medium",
         "messages": [{"role": "user", "content": "háblame de pikachu"}], "t_ms": 622},
        {"type": "text", "delta": reply[:40], "t_ms": 900},
        {"type": "text", "delta": reply[40:], "t_ms": 950},
        {"type": "model_attempt", "model": "groq/openai/gpt-oss-120b", "status": "success", "usage": USAGE, "t_ms": 960},
        {"type": "result", "usage": USAGE, "history_messages": 4, "evidence": ["háblame de pikachu", ENTRY], "t_ms": 961},
    ]


class _Sidecar:
    """Stands in for agent-rs: answers ``/run`` with ``events`` and keeps what it was sent."""

    def __init__(self, events, *, status=200, die_after=None, health=None):
        self.events = events
        self.status = status
        self.die_after = die_after
        self.health = health
        self.requests: list[httpx.Request] = []

    def body(self) -> dict:
        return json.loads(self.requests[-1].content)

    async def _stream(self):
        yield b": ping\n\n"
        for index, event in enumerate(self.events):
            if self.die_after is not None and index >= self.die_after:
                raise httpx.ReadError("sidecar went away")
            yield f"data: {json.dumps(event)}\n\n".encode()

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/health":
            if self.health is None:
                raise httpx.ConnectError("refused")
            return httpx.Response(200, json=self.health)
        if self.status != 200:
            return httpx.Response(self.status)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=self._stream())


@pytest.fixture
def sidecar(monkeypatch):
    """A Rust engine open to everyone, with a sidecar the test scripts; returns ``install(sidecar)``."""
    monkeypatch.setenv("AGENT_RS_URL", "http://agent-rs:8787")
    monkeypatch.setenv("AGENT_RS_TOKEN", "s3cret")
    monkeypatch.setenv("RUST_ENGINE_ACCESS", "public")
    monkeypatch.delenv("DD_ENV", raising=False)
    monkeypatch.setattr(telemetry, "_dd_enabled", False)
    monkeypatch.setattr(telemetry, "_phoenix", None)
    monkeypatch.setattr(mcp_gateway, "ui_tools", lambda: {"get_pokedex_entry": CARD_URI})
    engines._reset_cache()

    def install(fake: _Sidecar) -> _Sidecar:
        monkeypatch.setattr(
            engines, "_client", lambda timeout=None: httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
        )
        return fake

    yield install
    engines._reset_cache()


@pytest.fixture
def logged(monkeypatch):
    rows: list[dict] = []
    monkeypatch.setattr(main, "log_query", lambda **row: rows.append(row))
    return rows


def _run(**kwargs) -> list[dict]:
    """Every SSE event of one Rust run."""

    async def collect():
        frames = []
        async for frame in engines.rust_sse("háblame de pikachu", CONVERSATION, **kwargs):
            assert frame.startswith("data: ") and frame.endswith("\n\n")
            frames.append(json.loads(frame[6:]))
        return frames

    return asyncio.run(collect())


def _of(events: list[dict], kind: str) -> list[dict]:
    return [event for event in events if event["type"] == kind]


# --- who may use it ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "url, access, dd_env, expected",
    [
        ("", "public", "", "off"),  # no sidecar: no Rust engine, whatever the mode says
        ("http://agent-rs:8787", "", "", "key"),  # the safe default
        ("http://agent-rs:8787", "key", "prod", "key"),
        ("http://agent-rs:8787", "public", "", "public"),
        ("http://agent-rs:8787", "public", "preview", "public"),
        ("http://agent-rs:8787", "public", "prod", "key"),  # prod never opens it to everyone
        ("http://agent-rs:8787", "off", "", "off"),
        ("http://agent-rs:8787", "everyone", "", "key"),
    ],
)
def test_access_mode(monkeypatch, url, access, dd_env, expected):
    monkeypatch.setenv("AGENT_RS_URL", url)
    monkeypatch.setenv("RUST_ENGINE_ACCESS", access)
    monkeypatch.setenv("DD_ENV", dd_env)
    assert engines.access_mode() == expected


def test_require_access_tells_absent_from_forbidden(monkeypatch):
    monkeypatch.delenv("AGENT_RS_URL", raising=False)
    with pytest.raises(HTTPException) as absent:
        engines.require_access(True)
    assert absent.value.status_code == 503

    monkeypatch.setenv("AGENT_RS_URL", "http://agent-rs:8787")
    monkeypatch.setenv("RUST_ENGINE_ACCESS", "key")
    with pytest.raises(HTTPException) as forbidden:
        engines.require_access(False)
    assert forbidden.value.status_code == 403
    engines.require_access(True)  # a valid API key opens it


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("API_KEY", "visitor-key")
    monkeypatch.setattr(main, "init_db", lambda: None)
    main.limiter.reset()
    with TestClient(main.app) as c:
        yield c


def _post(client, engine=None, headers=None, **extra):
    body = {"query": "hola", "conversation_id": CONVERSATION, **extra}
    if engine is not None:
        body["engine"] = engine
    return client.post("/api/agent/run", json=body, headers=headers or {})


def test_run_without_a_sidecar_refuses_the_rust_engine(client, monkeypatch):
    monkeypatch.delenv("AGENT_RS_URL", raising=False)
    assert _post(client, "rust").status_code == 503


def test_run_with_key_access_needs_the_api_key(client, monkeypatch):
    monkeypatch.setenv("AGENT_RS_URL", "http://agent-rs:8787")
    monkeypatch.setenv("RUST_ENGINE_ACCESS", "key")
    seen = []

    async def rust(query, conversation_id, **kwargs):
        seen.append(kwargs)
        yield "data: {}\n\n"

    monkeypatch.setattr(engines, "rust_sse", rust)
    assert _post(client, "rust").status_code == 403
    assert _post(client, "rust", headers={"X-API-Key": "wrong"}).status_code == 403
    assert seen == []
    assert _post(client, "rust", headers={"X-API-Key": "visitor-key"}).status_code == 200
    assert seen == [{"authenticated": True, "prompt": None}]


def test_the_engine_key_opens_the_rust_engine_and_nothing_else(client, monkeypatch):
    # API_KEY changes the public chat (the settings dialog opens for every visitor); this key does not.
    monkeypatch.setenv("AGENT_RS_URL", "http://agent-rs:8787")
    monkeypatch.setenv("RUST_ENGINE_ACCESS", "key")
    monkeypatch.setenv("RUST_ENGINE_KEY", "rust-only-key")
    seen = []

    async def rust(query, conversation_id, **kwargs):
        seen.append(kwargs)
        yield "data: {}\n\n"

    monkeypatch.setattr(engines, "rust_sse", rust)
    monkeypatch.setattr(engines, "_sidecar_health", lambda: _health_ok())
    assert _post(client, "rust", headers={"X-API-Key": "rust-only-key"}).status_code == 200
    # Let in, but not "authenticated": that is what lifts the rate limit.
    assert seen == [{"authenticated": False, "prompt": None}]
    assert client.get("/api/engines", headers={"X-API-Key": "rust-only-key"}).json()["vs"] is True
    assert client.get("/api/engines", headers={"X-API-Key": "rust-only-ke"}).json()["vs"] is False
    assert main._is_valid_api_key("rust-only-key") is False
    assert main._is_valid_admin_key("rust-only-key") is False
    assert client.get("/config").json() == {"require_api_key": True}  # API_KEY's doing, in this fixture

    # The limit still counts its runs: 3 per minute, and this was the first.
    codes = [_post(client, "rust", headers={"X-API-Key": "rust-only-key"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_an_unset_engine_key_matches_nothing(monkeypatch):
    monkeypatch.delenv("RUST_ENGINE_KEY", raising=False)
    assert engines.holds_engine_key("") is False
    assert engines.holds_engine_key(None) is False
    monkeypatch.setenv("RUST_ENGINE_KEY", "  ")
    assert engines.holds_engine_key("  ") is False
    monkeypatch.setenv("RUST_ENGINE_KEY", "clave-ñ")
    assert engines.holds_engine_key("clave-ñ") is True


async def _health_ok():
    return {"status": "ok", "sdk": {}}


def test_run_rejects_an_unknown_engine(client):
    assert _post(client, "go").status_code == 422


def test_the_python_engine_is_the_default_and_never_reaches_the_sidecar(client, monkeypatch):
    monkeypatch.setenv("AGENT_RS_URL", "http://agent-rs:8787")
    monkeypatch.setenv("RUST_ENGINE_ACCESS", "public")
    seen = []

    async def python(query, conversation_id, *, authenticated, trainer_id=None, prompt=None):
        seen.append(trainer_id)
        yield "data: {}\n\n"

    async def rust(*args, **kwargs):
        raise AssertionError("the Rust engine was not asked for")
        yield  # pragma: no cover

    monkeypatch.setattr(main, "_sse_generator", python)
    monkeypatch.setattr(engines, "rust_sse", rust)
    assert _post(client, trainer_id=TRAINER).status_code == 200
    assert _post(client, "python", trainer_id=TRAINER).status_code == 200
    assert seen == [TRAINER, TRAINER]


def test_the_trainer_id_never_reaches_the_rust_engine(client, sidecar, logged):
    fake = sidecar(_Sidecar(_turn()))
    res = _post(client, "rust", trainer_id=TRAINER)
    assert res.status_code == 200
    assert '"type": "done"' in res.text
    sent = fake.requests[-1]
    assert TRAINER not in sent.content.decode()
    assert TRAINER not in str(sent.url) + str(dict(sent.headers))
    assert TRAINER not in res.text
    assert TRAINER not in json.dumps(logged)


# --- GET /api/engines -------------------------------------------------------------------


def test_engines_lists_only_python_without_a_sidecar(client, monkeypatch):
    monkeypatch.delenv("AGENT_RS_URL", raising=False)
    body = client.get("/api/engines").json()
    assert [engine["id"] for engine in body["engines"]] == ["python"]
    assert body["vs"] is False
    assert set(body["engines"][0]["sdk"]) == {"strands-agents", "strands-harness"}


def test_engines_lists_rust_when_the_sidecar_answers(client, sidecar):
    sidecar(_Sidecar([], health={"status": "ok", "sdk": {"strands": "0.1.0", "strands-harness": "0.1.0"}}))
    body = client.get("/api/engines").json()
    assert [engine["id"] for engine in body["engines"]] == ["python", "rust"]
    assert body["engines"][1]["sdk"] == {"strands": "0.1.0", "strands-harness": "0.1.0"}
    assert body["vs"] is True


def test_engines_hides_rust_while_the_sidecar_is_down(client, sidecar):
    sidecar(_Sidecar([], health=None))
    body = client.get("/api/engines").json()
    assert [engine["id"] for engine in body["engines"]] == ["python"]


def test_engines_hides_rust_from_callers_without_the_key(client, sidecar, monkeypatch):
    sidecar(_Sidecar([], health={"status": "ok", "sdk": {}}))
    monkeypatch.setenv("RUST_ENGINE_ACCESS", "key")
    assert client.get("/api/engines").json()["vs"] is False
    assert client.get("/api/engines", headers={"X-API-Key": "visitor-key"}).json()["vs"] is True


# --- the request the sidecar gets ------------------------------------------------------------


def test_the_sidecar_gets_the_python_engines_own_rules(sidecar, logged):
    fake = sidecar(_Sidecar(_turn()))
    _run()
    request = fake.requests[-1]
    assert request.url == "http://agent-rs:8787/run"
    assert request.headers[engines.TOKEN_HEADER] == "s3cret"
    body = fake.body()
    assert body["input"] == "háblame de pikachu"
    assert body["conversation_id"] == CONVERSATION
    assert body["system_prompt"] == SYSTEM_PROMPT
    assert body["models"] == ["groq/openai/gpt-oss-120b", "groq/openai/gpt-oss-20b"]
    assert body["reasoning_effort"] == {"routing": "low", "final": "medium"}
    assert set(body["expected_tools"]) == set(MCP_TOOLS)
    assert body["default_forms"] == DEFAULT_FORMS
    assert body["stub_tools"] == [
        {
            "name": bill.NAME,
            "description": bill.DESCRIPTION,
            "input_schema": engines.AGENT_TOOL_SCHEMA,
            "reply": bill.NOT_IN_ENGINE,
        }
    ]
    assert "trainer_id" not in body


def test_slug_rules_shared_with_the_rust_engine():
    # agent-rs/src/names.rs asserts the same file: the two engines look up the same Pokémon.
    with open("backend/tests/fixtures/pokemon_slugs.json", encoding="utf-8") as f:
        fixture = json.load(f)
    assert fixture["default_forms"] == DEFAULT_FORMS
    assert len(fixture["cases"]) >= 20
    for name, slug in fixture["cases"]:
        assert pokemon_slug(name) == slug, name


def test_widgets_get_the_same_result_shape_from_both_engines():
    raw = {"content": [{"type": "text", "text": ENTRY}, {"type": "image", "data": "x"}], "isError": False,
           "structuredContent": {"id": 25}}
    python = mcp_gateway.to_call_tool_result(
        {"status": "success", "content": [{"text": ENTRY}], "structuredContent": {"id": 25}}
    )
    assert engines.call_tool_result(raw) == python
    assert "structuredContent" not in engines.call_tool_result({"content": [], "isError": True})


# --- the SSE contract ------------------------------------------------------------------


def test_a_rust_run_speaks_the_public_sse_contract(sidecar, logged):
    sidecar(_Sidecar(_turn()))
    events = _run()

    assert [e["type"] for e in events if e["type"] != "text"] == [
        "start", "agent_init", "llm_call", "model_attempt", "tool_call", "tool_result", "ui_resource",
        "llm_call", "model_attempt", "done",
    ]
    start, init, done = events[0], events[1], events[-1]
    assert start == {"type": "start", "provider": "Groq", "conversation_id": CONVERSATION, "engine": "rust"}
    assert init["mcp_tools_count"] == len(MCP_TOOLS)
    assert "bill" in init["tool_names"]
    assert (init["turn"], init["history_messages"]) == (1, 0)

    first, second = _of(events, "llm_call")
    assert (first["call_index"], first["call_role"], first["reasoning_effort"]) == (1, "routing", "low")
    assert (second["call_index"], second["call_role"]) == (2, "final")
    assert all(set(a) == {"type", "model", "status", "timestamp_ms"} for a in _of(events, "model_attempt"))

    (call,), (result,), (widget,) = _of(events, "tool_call"), _of(events, "tool_result"), _of(events, "ui_resource")
    assert call["index"] == result["index"] == widget["index"] == 0
    assert call["tool_id"] == result["tool_id"] == widget["tool_id"] == "t1"
    assert call["args"] == {"pokemon": "pikachu"}
    assert result["result"] == ENTRY
    assert (result["status"], result["cached"], result["cancelled"], result["duration_ms"]) == ("success", False, False, 120.5)
    assert widget["resource_uri"] == CARD_URI
    assert widget["tool_input"] == {"pokemon": "pikachu"}
    assert widget["tool_result"] == {
        "content": [{"type": "text", "text": ENTRY}],
        "isError": False,
        "structuredContent": {"id": 25},
    }

    assert "".join(e["delta"] for e in _of(events, "text")) == REPLY
    assert done["engine"] == "rust"
    assert done["models_tried"] == ["groq/openai/gpt-oss-120b"]
    assert (done["llm_calls"], done["total_tool_calls"], done["guard"]) == (2, 1, None)
    assert (done["input_tokens"], done["output_tokens"], done["total_tokens"], done["cached_tokens"]) == (100, 20, 120, 64)
    assert done["ttft_ms"] is not None and done["elapsed_ms"] >= done["ttft_ms"]


def test_sidecar_times_are_shifted_onto_this_requests_clock(sidecar, logged, monkeypatch):
    # The sidecar's clock starts when it gets the request; this one had already spent time on it.
    async def slow_ui_tools():
        await asyncio.sleep(0.05)
        return {}

    monkeypatch.setattr(engines, "_ui_tools", slow_ui_tools)
    sidecar(_Sidecar(_turn()))
    events = _run()
    stamps = [e["timestamp_ms"] for e in events if "timestamp_ms" in e]
    assert stamps == sorted(stamps)
    assert stamps[0] >= 300 + 50  # init's t_ms plus the time before the sidecar was called
    assert _of(events, "tool_result")[0]["timestamp_ms"] - _of(events, "tool_call")[0]["timestamp_ms"] == 120


def test_no_widget_for_a_failed_tool_or_a_tool_without_one(sidecar, logged):
    turn = _turn()
    turn[4] = {**turn[4], "status": "error", "raw": {"content": [], "isError": True}}
    sidecar(_Sidecar(turn))
    events = _run()
    assert _of(events, "tool_result")[0]["status"] == "error"
    assert _of(events, "ui_resource") == []


def test_the_reply_goes_through_the_stream_guard(sidecar, logged):
    # A raw tool JSON instead of a narration: the guard replaces it, as on the Python engine.
    sidecar(_Sidecar(_turn(reply='{"name": "get_pokedex_entry", "arguments": {"pokemon": "pikachu"}}')))
    events = _run()
    text = "".join(e["delta"] for e in _of(events, "text"))
    assert "get_pokedex_entry" not in text
    assert events[-1]["guard"] is not None


def test_a_finished_run_is_logged_as_the_rust_engines(sidecar, logged):
    sidecar(_Sidecar(_turn()))
    _run()
    (row,) = logged
    assert row["engine"] == "rust"
    assert row["status"] == "done"
    assert row["query"] == "háblame de pikachu"
    assert (row["total_tokens"], row["cached_tokens"], row["llm_calls"]) == (120, 64, 2)
    assert row["tool_names"] == ["get_pokedex_entry"]


# --- failures --------------------------------------------------------------------------

GENERIC = "Error interno del agente. Intenta de nuevo más tarde."


def _assert_failed(events: list[dict], logged: list[dict]) -> None:
    assert [e["type"] for e in events[-2:]] == ["error", "done"]
    assert events[-2]["message"] == GENERIC
    assert events[-1]["engine"] == "rust"
    (row,) = logged
    assert (row["status"], row["engine"]) == ("error", "rust")


def test_a_sidecar_error_becomes_a_generic_error_and_done(sidecar, logged):
    turn = _turn()[:4] + [{"type": "error", "message": "secret internals: /app/src/agent.rs", "t_ms": 700}]
    sidecar(_Sidecar(turn))
    events = _run()
    _assert_failed(events, logged)
    assert "secret internals" not in json.dumps(events)
    assert "secret internals" in logged[0]["error_message"]
    assert events[-1]["llm_calls"] == 1


def test_a_sidecar_that_dies_mid_stream_fails_the_run(sidecar, logged):
    sidecar(_Sidecar(_turn(), die_after=5))
    events = _run()
    _assert_failed(events, logged)
    # What had happened before it died still reached the chat.
    assert len(_of(events, "tool_result")) == 1


def test_a_stream_that_ends_without_a_result_fails_the_run(sidecar, logged):
    sidecar(_Sidecar(_turn()[:-1]))
    _assert_failed(_run(), logged)


def test_a_sidecar_that_refuses_the_request_fails_the_run(sidecar, logged):
    sidecar(_Sidecar([], status=401))
    events = _run()
    _assert_failed(events, logged)
    assert _of(events, "agent_init") == []


def test_a_setup_failure_in_the_sidecar_fails_the_run(sidecar, logged):
    sidecar(_Sidecar([{"type": "error", "message": "MCP server: expected tools …", "t_ms": 10}]))
    events = _run()
    _assert_failed(events, logged)
    assert "MCP server" in logged[0]["error_message"]


# --- query log and eval harness ----------------------------------------------------------


def test_the_query_log_keeps_the_engine(monkeypatch, tmp_path):
    from backend import database

    monkeypatch.setattr(database, "_DB_PATH", str(tmp_path / "queries.db"))
    database.init_db()
    row = {"query": "hola", "provider": "Groq", "models_tried": [], "elapsed_ms": 1, "tool_names": [], "status": "done"}
    database.log_query(**row)
    database.log_query(**row, engine="rust")
    assert [item["engine"] for item in database.get_queries()["items"]] == ["rust", "python"]


def test_an_older_query_log_gains_the_engine_column(monkeypatch, tmp_path):
    import sqlite3

    from backend import database

    path = str(tmp_path / "old.db")
    monkeypatch.setattr(database, "_DB_PATH", path)
    database.init_db()
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE query_logs DROP COLUMN engine")
        # Dated now: init_db purges rows older than 30 days.
        conn.execute("INSERT INTO query_logs (timestamp, query, status) VALUES (datetime('now'), 'vieja', 'done')")
    database.init_db()
    assert database.get_queries()["items"][0]["engine"] == "python"


class _Stream:
    status_code = 200
    headers: dict = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_text(self):
        yield 'data: {"type": "done", "elapsed_ms": 1}\n\n'


class _HarnessClient:
    def __init__(self):
        self.calls: list[dict] = []

    def stream(self, method, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        return _Stream()


def test_the_harness_asks_for_the_engine_only_when_it_is_not_python():
    from backend.evals import harness

    client = _HarnessClient()
    harness.run_turn(client, "http://b", "conv-12345678", "hola")
    harness.run_turn(client, "http://b", "conv-12345678", "hola", engine="python")
    harness.run_turn(client, "http://b", "conv-12345678", "hola", engine="rust", api_key="k")
    assert ["engine" in call["json"] for call in client.calls] == [False, False, True]
    assert client.calls[2]["json"]["engine"] == "rust"
    assert [call.get("headers") for call in client.calls] == [None, None, {"X-API-Key": "k"}]


def test_the_harness_cli_takes_the_engine():
    from backend.evals import harness

    parser_args = ["run", "--label", "x", "--engine", "rust", "--api-key", "k", "--only", "__none__"]
    with pytest.raises(SystemExit, match="unknown case ids"):
        harness.main(parser_args)
    with pytest.raises(SystemExit):
        harness.main(["run", "--label", "x", "--engine", "go"])
