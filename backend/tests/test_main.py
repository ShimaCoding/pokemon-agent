"""Tests for the HTTP surface in backend/main.py (MCP calls are faked)."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import main, mcp_gateway

STATS_URI = "ui://pokedex/stats.html"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(main, "init_db", lambda: None)
    main.limiter.reset()
    with TestClient(main.app) as c:
        yield c


def test_health_reports_version(client, monkeypatch):
    monkeypatch.setenv("DD_VERSION", "abc1234")
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["version"] == "abc1234"


# --- /api/agent/run validation ----------------------------------------------


@pytest.mark.parametrize("conversation_id", ["../../etc", "UPPER-CASE-ID", "short", ""])
def test_run_rejects_bad_conversation_ids(client, conversation_id):
    res = client.post("/api/agent/run", json={"query": "hola", "conversation_id": conversation_id})
    assert res.status_code == 422


def test_run_requires_conversation_id(client):
    res = client.post("/api/agent/run", json={"query": "hola"})
    assert res.status_code == 422


def test_lifespan_purges_inactive_boxes(monkeypatch, tmp_path):
    # Next to the session cleanup: both start with the app and stop with it.
    from backend import box

    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(main, "init_db", lambda: None)
    monkeypatch.setattr(box, "DB_PATH", str(tmp_path / "box.db"))
    old = "c" * 36
    box.store(old, [box.Entry(name="pikachu", pokemon_id=25, types=["electric"], base_stats={"hp": 35})], now=0)
    with TestClient(main.app) as c:
        assert c.get("/health").status_code == 200
        for _ in range(200):
            if box.list_box(old, now=0)["count"] == 0:
                break
            import time

            time.sleep(0.01)
    assert box.list_box(old, now=0)["count"] == 0


# --- trainer_id (#77) ----------------------------------------------------------------

TRAINER = "0f8fad5b-d9cb-469f-a165-70867728950e"


@pytest.fixture
def captured_run(client, monkeypatch):
    """/api/agent/run without the agent: returns what reached _sse_generator."""
    seen: list[dict] = []

    async def gen(query, conversation_id, *, authenticated, trainer_id=None, prompt=None):
        seen.append({"conversation_id": conversation_id, "trainer_id": trainer_id})
        yield "data: {}\n\n"

    monkeypatch.setattr(main, "_sse_generator", gen)
    return seen


@pytest.mark.parametrize(
    "trainer_id",
    [
        "short-id",  # the conversation pattern (8+) is not enough for a credential
        "a" * 31,
        "a" * 65,
        TRAINER.upper(),
        "../../../../../../../../../../../etc/passwd",
        "0f8fad5b d9cb 469f a165 70867728950e",
        "",
    ],
)
def test_run_rejects_bad_trainer_ids(client, captured_run, trainer_id):
    body = {"query": "hola", "conversation_id": "conv-12345678", "trainer_id": trainer_id}
    assert client.post("/api/agent/run", json=body).status_code == 422
    assert captured_run == []


@pytest.mark.parametrize("trainer_id", [TRAINER, "a" * 32, "a" * 64])
def test_run_passes_the_trainer_id_to_the_agent_run(client, captured_run, trainer_id):
    body = {"query": "hola", "conversation_id": "conv-12345678", "trainer_id": trainer_id}
    assert client.post("/api/agent/run", json=body).status_code == 200
    assert captured_run == [{"conversation_id": "conv-12345678", "trainer_id": trainer_id}]


def test_run_works_without_a_trainer_id(client, captured_run):
    # A bundle cached before the box existed: the turn runs, and Bill reports the box unavailable.
    assert client.post("/api/agent/run", json={"query": "hola", "conversation_id": "conv-12345678"}).status_code == 200
    assert captured_run == [{"conversation_id": "conv-12345678", "trainer_id": None}]


# --- GET /api/box (#93) ------------------------------------------------------------------


def _entry(name, pokemon_id, types):
    from backend import box

    return box.Entry(name=name, pokemon_id=pokemon_id, types=types, base_stats={"hp": 1}, defense={"x2": ["rock"]})


def test_box_lists_the_trainers_pokemon_without_stats(client):
    from backend import box

    # Current timestamps: the purge the client's lifespan starts would delete boxes dated 1970.
    # Same second or not, the box keeps insertion order (ORDER BY added_at, rowid).
    box.store(TRAINER, [_entry("pikachu", 25, ["electric"])])
    box.store(TRAINER, [_entry("raichu-alola", 10100, ["electric", "psychic"])])
    box.store("b" * 36, [_entry("mew", 151, ["psychic"])])

    res = client.get("/api/box", headers={"X-Trainer-Id": TRAINER})
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    assert res.json() == {
        "count": 2,
        "capacity": box.MAX_POKEMON,
        "pokemon": [
            {"name": "pikachu", "id": 25, "types": ["electric"]},
            {"name": "raichu-alola", "id": 10100, "types": ["electric", "psychic"]},
        ],
    }


def test_an_unknown_trainer_gets_an_empty_box_and_no_row(client):
    import sqlite3

    from backend import box

    res = client.get("/api/box", headers={"X-Trainer-Id": TRAINER})
    assert res.status_code == 200
    assert res.json() == {"count": 0, "capacity": box.MAX_POKEMON, "pokemon": []}
    with sqlite3.connect(box.DB_PATH) as conn:
        assert conn.execute("SELECT COUNT(*) FROM box_trainers").fetchone()[0] == 0


def test_box_requires_the_trainer_header(client):
    # In the query string it does not count: the id must never reach a URL (access logs).
    res = client.get(f"/api/box?trainer_id={TRAINER}")
    assert res.status_code == 422
    assert res.json() == {"detail": "X-Trainer-Id ausente o inválido"}


@pytest.mark.parametrize(
    "trainer_id",
    [
        "short-id",
        "a" * 31,
        "a" * 65,
        TRAINER.upper(),
        "../../../../../../../../../../../etc/passwd",
        "0f8fad5b d9cb 469f a165 70867728950e",
        "",
    ],
)
def test_box_rejects_bad_trainer_ids_without_echoing_them(client, trainer_id):
    res = client.get("/api/box", headers={"X-Trainer-Id": trainer_id})
    assert res.status_code == 422
    assert res.json() == {"detail": "X-Trainer-Id ausente o inválido"}


def test_the_trainer_id_never_leaves_the_server(client, monkeypatch, tmp_path, caplog):
    """A whole turn through the real agents: no SSE frame, log record or query-log row carries the id."""
    import logging

    from backend import box
    from backend.tests.test_bill import Stage, _delegate, _store_then_report

    monkeypatch.setattr(box, "DB_PATH", str(tmp_path / "box.db"))
    stage = Stage(monkeypatch, tmp_path)
    stage.scripts["dexter"] = _delegate("guarda a pikachu", "Pikachu queda almacenado. Ocupas 1 de 30.")
    stage.scripts["bill"] = _store_then_report(["pikachu"])
    logged: list[dict] = []
    monkeypatch.setattr(main, "log_query", lambda **kw: logged.append(kw))

    body = {"query": "guarda a pikachu en mi caja", "conversation_id": "conv-12345678", "trainer_id": TRAINER}
    with caplog.at_level(logging.DEBUG):
        res = client.post("/api/agent/run", json=body)

    events = _sse_events(res)
    assert [e["type"] for e in events][-1] == "done" and "error" not in [e["type"] for e in events]
    # The id did its job: the Pokémon is in that trainer's box, through Bill's tools.
    assert [p["name"] for p in box.list_box(TRAINER)["pokemon"]] == ["pikachu"]
    assert [e.get("agent") for e in events if e["type"] == "tool_call"] == [None, "bill"]
    init = next(e for e in events if e["type"] == "agent_init")
    assert "bill" in init["tool_names"] and init["mcp_tools_count"] == len(init["tool_names"]) - 1

    with caplog.at_level(logging.DEBUG):
        # The prompt forms read the same box (#93): the id goes in, only the box comes out.
        box_res = client.get("/api/box", headers={"X-Trainer-Id": TRAINER})
        bad_res = client.get("/api/box", headers={"X-Trainer-Id": TRAINER.upper()})

    assert TRAINER not in res.text
    assert TRAINER not in caplog.text
    assert TRAINER.upper() not in caplog.text
    assert all(TRAINER not in str(record.__dict__) for record in caplog.records)
    assert logged and TRAINER not in str(logged)
    assert [p["name"] for p in box_res.json()["pokemon"]] == ["pikachu"]
    assert TRAINER not in box_res.text
    assert bad_res.status_code == 422 and TRAINER.upper() not in bad_res.text


# --- Telemetry on setup failures ----------------------------------------------------


@pytest.fixture
def failed_requests(monkeypatch):
    from backend import telemetry

    recorded = []
    monkeypatch.setattr(main, "log_query", lambda **kw: None)
    monkeypatch.setattr(
        telemetry,
        "record_failed_request",
        lambda session_id, exc, *, input_data=None: recorded.append((session_id, str(exc), input_data)),
    )
    return recorded


def _run_events(client) -> list[dict]:
    import json

    res = client.post("/api/agent/run", json={"query": "hola", "conversation_id": "conv-12345678"})
    assert res.status_code == 200
    return [json.loads(line[len("data: ") :]) for line in res.text.splitlines() if line.startswith("data: ")]


def test_setup_failure_records_error_span(client, monkeypatch, failed_requests):
    """MCP down (create_agent raises before the agent span opens) still reaches the error monitor."""
    from backend import agent

    def create_agent(*args, **kwargs):
        raise RuntimeError("mcp down")

    monkeypatch.setattr(agent, "create_agent", create_agent)
    assert [e["type"] for e in _run_events(client)] == ["start", "error", "done"]
    assert failed_requests == [("conv-12345678", "mcp down", "hola")]


def test_run_failure_is_left_to_the_agent_span(client, monkeypatch, failed_requests):
    """A failure inside the agent span is already marked there; no second error span."""
    from backend import agent

    async def stream_async(prompt):
        raise RuntimeError("groq down")
        yield  # pragma: no cover

    fake = SimpleNamespace(tool_names=[], messages=[], stream_async=stream_async, cleanup=lambda: None)
    monkeypatch.setattr(agent, "create_agent", lambda *args, **kwargs: fake)
    assert [e["type"] for e in _run_events(client)] == ["start", "agent_init", "error", "done"]
    assert failed_requests == []


# --- /api/ui-resource ---------------------------------------------------------


def test_ui_resource_rejects_non_ui_scheme(client):
    assert client.get("/api/ui-resource", params={"uri": "https://evil.example"}).status_code == 400


def test_ui_resource_unknown_uri_is_404(client, monkeypatch):
    monkeypatch.setattr(mcp_gateway, "read_ui_resource", lambda uri: None)
    assert client.get("/api/ui-resource", params={"uri": "ui://nope/x.html"}).status_code == 404


def test_ui_resource_returns_html_and_csp(client, monkeypatch):
    payload = {"uri": STATS_URI, "mimeType": "text/html;profile=mcp-app", "html": "<!doctype html>", "csp": {}}
    monkeypatch.setattr(mcp_gateway, "read_ui_resource", lambda uri: payload if uri == STATS_URI else None)
    res = client.get("/api/ui-resource", params={"uri": STATS_URI})
    assert res.status_code == 200
    assert res.json() == payload


# --- /api/mcp/call-tool -------------------------------------------------------


def test_call_tool_forbids_tools_without_ui(client, monkeypatch):
    monkeypatch.setattr(mcp_gateway, "call_ui_tool", lambda name, args: None)
    res = client.post("/api/mcp/call-tool", json={"name": "search_pokemon", "arguments": {}})
    assert res.status_code == 403


def test_call_tool_forwards_ui_tools(client, monkeypatch):
    result = {"content": [{"type": "text", "text": "ok"}], "isError": False, "structuredContent": {"pokemon": []}}
    monkeypatch.setattr(mcp_gateway, "call_ui_tool", lambda name, args: result)
    res = client.post("/api/mcp/call-tool", json={"name": "compare_pokemon", "arguments": {"pokemon_names": ["a", "b"]}})
    assert res.status_code == 200
    assert res.json() == result


# --- mcp_gateway allowlists -------------------------------------------------------


def test_gateway_only_calls_ui_bound_tools(monkeypatch):
    monkeypatch.setattr(mcp_gateway, "ui_tools", lambda: {"compare_pokemon": STATS_URI})
    monkeypatch.setattr(mcp_gateway, "_client", lambda: pytest.fail("must not connect"))
    assert mcp_gateway.call_ui_tool("search_pokemon", {}) is None
    assert mcp_gateway.read_ui_resource("ui://other/x.html") is None


def test_to_call_tool_result():
    strands_result = {
        "status": "success",
        "toolUseId": "t1",
        "content": [{"text": "hola"}],
        "structuredContent": {"id": 25},
    }
    assert mcp_gateway.to_call_tool_result(strands_result) == {
        "content": [{"type": "text", "text": "hola"}],
        "isError": False,
        "structuredContent": {"id": 25},
    }


# --- Tool hook → SSE events ---------------------------------------------------------


def _tool_events(name: str, meta: dict | None, status: str = "success"):
    events: list[dict] = []
    trace = main._ToolTrace(events.append)
    tool_use = {"toolUseId": "tu-1", "name": name, "input": {"pokemon_names": ["pikachu", "snorlax"]}}
    trace._on_call(SimpleNamespace(tool_use=tool_use))
    selected = SimpleNamespace(mcp_tool=SimpleNamespace(meta=meta)) if meta is not None else SimpleNamespace()
    result = {"status": status, "content": [{"text": "tabla"}], "structuredContent": {"pokemon": []}}
    trace._on_result(SimpleNamespace(tool_use=tool_use, result=result, selected_tool=selected))
    return events


def test_ui_bound_tool_emits_ui_resource():
    events = _tool_events("compare_pokemon", {"ui": {"resourceUri": STATS_URI}})
    assert [e["type"] for e in events] == ["tool_call", "tool_result", "ui_resource"]
    ui = events[-1]
    assert ui["tool_id"] == "tu-1"
    assert ui["index"] == events[0]["index"] == 0
    assert ui["resource_uri"] == STATS_URI
    assert ui["tool_input"] == {"pokemon_names": ["pikachu", "snorlax"]}
    assert ui["tool_result"]["structuredContent"] == {"pokemon": []}


def test_plain_tool_emits_no_ui_resource():
    events = _tool_events("search_pokemon", None)
    assert [e["type"] for e in events] == ["tool_call", "tool_result"]


def test_failed_ui_tool_emits_no_widget():
    events = _tool_events("compare_pokemon", {"ui": {"resourceUri": STATS_URI}}, status="error")
    assert "ui_resource" not in [e["type"] for e in events]


def test_unknown_tool_result_passes_through():
    # An old conversation may still call the removed `skills` tool (#16): its
    # error result is shown as is, with no widget.
    events = _tool_events("skills", None, status="error")
    assert [e["type"] for e in events] == ["tool_call", "tool_result"]
    assert events[1]["result"] == "tabla"


def test_agent_used_as_a_tool_gets_no_tool_span(monkeypatch):
    # Its own agent span (telemetry.SubAgentTrace) stands for the call; the SSE events stay.
    from backend import telemetry

    started: list[str] = []
    finished: list[object] = []
    monkeypatch.setattr(telemetry, "start_tool_span", lambda name: started.append(name) or name)
    monkeypatch.setattr(telemetry, "finish_tool_span", lambda span, **kw: finished.append(span))

    events: list[dict] = []
    trace = main._ToolTrace(events.append)
    result = {"status": "success", "content": [{"text": "Mew pesa 4 kg."}]}
    for uid, name, tool_type in (("tu-1", "researcher", "agent"), ("tu-2", "search_pokemon", "python")):
        tool_use = {"toolUseId": uid, "name": name, "input": {"input": "mew"}}
        selected = SimpleNamespace(tool_type=tool_type)
        trace._on_call(SimpleNamespace(tool_use=tool_use, selected_tool=selected))
        trace._on_result(SimpleNamespace(tool_use=tool_use, result=result, selected_tool=selected))

    assert started == ["search_pokemon"]
    assert finished == [None, "search_pokemon"]
    assert [(e["type"], e["tool"]) for e in events] == [
        ("tool_call", "researcher"),
        ("tool_result", "researcher"),
        ("tool_call", "search_pokemon"),
        ("tool_result", "search_pokemon"),
    ]
    assert trace.names == ["researcher", "search_pokemon"]


def test_tool_result_carries_its_status():
    assert _tool_events("search_pokemon", None)[1]["status"] == "success"
    assert _tool_events("search_pokemon", None, status="error")[1]["status"] == "error"


def test_sub_agent_tools_are_tagged_and_mount_no_widget():
    # Dexter calls `bill`; Bill calls a UI-bound MCP tool and one of his own.
    events: list[dict] = []
    root = main._ToolTrace(events.append)
    sub = root.for_sub_agent("bill")
    ui = SimpleNamespace(mcp_tool=SimpleNamespace(meta={"ui": {"resourceUri": STATS_URI}}))
    result = {"status": "success", "content": [{"text": "ok"}]}

    def call(trace, uid, name, selected):
        return trace._on_call(SimpleNamespace(tool_use={"toolUseId": uid, "name": name, "input": {}}, selected_tool=selected))

    def finish(trace, uid, name, selected):
        tool_use = {"toolUseId": uid, "name": name, "input": {}}
        return trace._on_result(SimpleNamespace(tool_use=tool_use, result=result, selected_tool=selected))

    agent_tool = SimpleNamespace(tool_type="agent")
    call(root, "tu-1", "bill", agent_tool)
    call(sub, "tu-2", "analyze_team", ui)
    finish(sub, "tu-2", "analyze_team", ui)
    call(sub, "tu-3", "box_list", SimpleNamespace())
    finish(sub, "tu-3", "box_list", SimpleNamespace())
    finish(root, "tu-1", "bill", agent_tool)
    call(root, "tu-4", "analyze_team", ui)
    finish(root, "tu-4", "analyze_team", ui)

    assert [(e["type"], e["tool"], e.get("agent")) for e in events] == [
        ("tool_call", "bill", None),
        ("tool_call", "analyze_team", "bill"),
        ("tool_result", "analyze_team", "bill"),
        ("tool_call", "box_list", "bill"),
        ("tool_result", "box_list", "bill"),
        ("tool_result", "bill", None),
        ("tool_call", "analyze_team", None),
        ("tool_result", "analyze_team", None),
        ("ui_resource", "analyze_team", None),  # the root's call of the same tool does mount it
    ]
    assert all("agent" not in e for e in events if e["tool"] == "bill")
    # One index per call across both agents, and each result keeps its call's.
    calls = {e["tool_id"]: e["index"] for e in events if e["type"] == "tool_call"}
    assert sorted(calls.values()) == [0, 1, 2, 3]
    assert all(e["index"] == calls[e["tool_id"]] for e in events)
    # What the query log, `done` and the rule evals read is the root agent's only.
    assert root.names == ["bill", "analyze_team"] and root.count == 2
    assert [o.name for o in root.observations] == ["bill", "analyze_team"]
    assert sub.names == ["analyze_team", "box_list"]


def test_a_cancelled_call_is_tagged_and_is_not_an_error_span(monkeypatch):
    from backend import telemetry

    finished: list[dict] = []
    monkeypatch.setattr(telemetry, "start_tool_span", lambda name: name)
    monkeypatch.setattr(telemetry, "finish_tool_span", lambda span, **kw: finished.append({"span": span, **kw}))
    events: list[dict] = []
    trace = main._ToolTrace(events.append)
    reason = {"status": "error", "content": [{"text": "Herramienta no ejecutada: …"}]}
    failure = {"status": "error", "content": [{"text": "❌ Error: PokeAPI no responde"}]}
    for uid, result, cancel_message in (("tu-1", reason, "Herramienta no ejecutada: …"), ("tu-2", failure, None)):
        tool_use = {"toolUseId": uid, "name": "analyze_team", "input": {}}
        trace._on_call(SimpleNamespace(tool_use=tool_use))
        trace._on_result(SimpleNamespace(tool_use=tool_use, result=result, selected_tool=None, cancel_message=cancel_message))

    cancelled, failed = finished
    assert (cancelled["error"], cancelled["tags"]) == (False, {"cancelled": "true"})
    assert (failed["error"], failed["tags"]) == (True, None)
    # The SSE contract is unchanged: the harness reads status and cancelled.
    results = [e for e in events if e["type"] == "tool_result"]
    assert [(e["status"], e["cancelled"]) for e in results] == [("error", True), ("error", False)]


# --- /api/agent/run turn counter ----------------------------------------------------


class _StubAgent:
    """Just enough of a strands Agent for _sse_generator, without MCP or a model."""

    def __init__(self, messages):
        from strands.agent.state import AgentState

        self.tool_names = ["get_pokedex_entry"]
        self.messages = messages
        self.state = AgentState()

    async def stream_async(self, prompt):
        self.messages.append({"role": "user", "content": [{"text": prompt}]})
        yield {"data": "Escaneo completado."}
        yield {"result": SimpleNamespace(metrics=SimpleNamespace(accumulated_usage={"inputTokens": 10}))}

    def cleanup(self):
        pass


# --- Agent run: `done` ids and post-done rule evals ---------------------------------------

POKEDEX_JSON = (
    '{"id": 1, "name": "bulbasaur", "genus": "Pokémon Semilla", '
    '"base_stats": {"hp": 45, "attack": 49, "defense": 49, "special-attack": 65, "special-defense": 65, "speed": 45}}'
)
IDS = {"trace_id": "ab" * 16, "span_id": "1234567890"}


class _FakeAgent:
    """Stands in for the harness agent: one get_pokedex_entry call, then a narrated reply."""

    tool_names = ["get_pokedex_entry"]

    def __init__(self, hooks):
        self._trace = hooks[0]
        self.messages = [{"role": "user", "content": [{"text": "háblame de bulbasaur"}]}]

    async def stream_async(self, prompt):
        tool_use = {"toolUseId": "tu-1", "name": "get_pokedex_entry", "input": {"pokemon": "bulbasaur"}}
        self._trace._on_call(SimpleNamespace(tool_use=tool_use))
        result = {"status": "success", "content": [{"text": POKEDEX_JSON}]}
        self._trace._on_result(SimpleNamespace(tool_use=tool_use, result=result, selected_tool=SimpleNamespace()))
        self.messages += [
            {"role": "assistant", "content": [{"toolUse": tool_use}]},
            {"role": "user", "content": [{"toolResult": {"toolUseId": "tu-1", **result}}]},
        ]
        yield {"data": "BULBASAUR. El Pokémon Semilla. Velocidad 45; tu intelecto, "}
        yield {"data": "por desgracia, no figura en mis registros."}
        yield {"result": SimpleNamespace(metrics=SimpleNamespace(accumulated_usage={}))}

    def cleanup(self):
        pass


def _sse_events(res) -> list[dict]:
    import json

    return [json.loads(line[6:]) for line in res.text.splitlines() if line.startswith("data: ")]


def test_run_reports_conversation_turn(client, monkeypatch):
    from backend import agent as agent_module
    from backend import telemetry

    history = [
        {"role": "user", "content": [{"text": "háblame de bulbasaur"}]},
        {"role": "assistant", "content": [{"text": "BULBASAUR. El Pokémon Semilla."}]},
    ]
    stub = _StubAgent(history)
    annotations: list[dict] = []
    monkeypatch.setattr(agent_module, "create_agent", lambda *args, **kwargs: stub)
    monkeypatch.setattr(main, "log_query", lambda **kwargs: None)
    monkeypatch.setattr(telemetry, "annotate", lambda span, **fields: annotations.append(fields))

    body = {"query": "¿y la de charmander?", "conversation_id": "turn-test-1234"}
    events = _sse_events(client.post("/api/agent/run", json=body))
    init = next(e for e in events if e["type"] == "agent_init")
    # Restored history without a counter (pre-#18 snapshot): 1 past turn, so this is turn 2.
    assert init["turn"] == 2
    assert init["history_messages"] == 2
    assert annotations[-1]["metadata"]["turn"] == 2
    assert annotations[-1]["metadata"]["history_messages"] == 3

    events = _sse_events(client.post("/api/agent/run", json=body))
    assert next(e for e in events if e["type"] == "agent_init")["turn"] == 3


def test_tool_result_reports_cache_status_and_duration():
    events: list[dict] = []
    trace = main._ToolTrace(events.append)
    tool_use = {"toolUseId": "tu-1", "name": "get_pokedex_entry", "input": {"pokemon": "pikachu"}}
    trace._on_call(SimpleNamespace(tool_use=tool_use))
    result = {"status": "success", "content": [{"text": "{}"}]}
    state = {"mcpokedex:tool_cache": {"tu-1": "hit"}}
    trace._on_result(
        SimpleNamespace(tool_use=tool_use, result=result, selected_tool=None, invocation_state=state, duration=0.0004)
    )
    assert events[1]["cached"] is True
    assert events[1]["duration_ms"] == 0.4


def test_tool_result_without_cache_status():
    events = _tool_events("search_pokemon", None)
    assert events[1]["cached"] is False
    assert events[1]["duration_ms"] is None


@pytest.fixture
def fake_run(monkeypatch):
    """Patch the agent factory and telemetry so `_sse_generator` runs offline; returns captured evals."""
    from contextlib import nullcontext

    from backend import agent as agent_module, telemetry
    from backend.feedback import FeedbackRegistry

    monkeypatch.setattr(agent_module, "create_agent", lambda conversation_id, **kw: _FakeAgent(kw["hooks"]))
    monkeypatch.setattr(main, "log_query", lambda **kw: None)
    monkeypatch.setattr(main, "feedback_registry", FeedbackRegistry())
    monkeypatch.setattr(telemetry, "agent_span", lambda session_id, **kw: nullcontext(object()))
    monkeypatch.setattr(telemetry, "annotate", lambda span, **kw: None)
    monkeypatch.setattr(telemetry, "export_ids", lambda span: dict(IDS))
    submitted = []
    monkeypatch.setattr(telemetry, "submit_evaluations", lambda ids, results: submitted.append((ids, results)))
    return submitted


def _run_eval_events(stop_after_done: bool = False) -> list[dict]:
    import asyncio
    import json

    async def collect():
        events = []
        gen = main._sse_generator("háblame de bulbasaur", "conv-12345678")
        async for frame in gen:
            events.append(json.loads(frame[len("data: ") :]))
            if stop_after_done and events[-1]["type"] == "done":
                await gen.aclose()  # what a client disconnect does to the generator
                break
        return events

    return asyncio.run(collect())


def test_done_carries_ids_and_rule_evals_are_submitted(fake_run):
    events = _run_eval_events()
    done = events[-1]
    assert done["type"] == "done"
    assert (done["trace_id"], done["span_id"]) == (IDS["trace_id"], IDS["span_id"])

    [(ids, results)] = fake_run
    assert ids == IDS
    assert main.feedback_registry.claim(IDS["span_id"], IDS["trace_id"]) == ("ok", "conv-12345678")
    by_label = {r.label: r for r in results}
    assert set(by_label) == {"pokemon_tool_used", "dexter_persona", "grounded_facts"}
    assert all(r.passed for r in results), [(r.label, r.reasoning) for r in results]


def test_no_ids_and_no_evals_when_telemetry_disabled(fake_run, monkeypatch):
    from backend import telemetry

    monkeypatch.setattr(telemetry, "export_ids", lambda span: None)
    done = _run_eval_events()[-1]
    assert "trace_id" not in done and "span_id" not in done
    assert fake_run == []
    assert len(main.feedback_registry) == 0


def test_evals_skipped_when_client_disconnects_at_done(fake_run):
    assert _run_eval_events(stop_after_done=True)[-1]["type"] == "done"
    assert fake_run == []


def test_eval_errors_never_break_the_stream(fake_run, monkeypatch):
    from backend.evals import checks

    monkeypatch.setattr(checks, "evaluate_turn", lambda turn: 1 / 0)
    events = _run_eval_events()
    assert events[-1]["type"] == "done"
    assert "error" not in [e["type"] for e in events]


# --- Tokens of a run with a sub-agent -------------------------------------------------


def _model_events(*, text=None, tool=None, usage):
    """Stream events of one scripted model call: a reply or a tool call, with its token usage."""
    import json

    if tool:
        name, arguments = tool
        body = [
            {"contentBlockStart": {"start": {"toolUse": {"name": name, "toolUseId": f"call-{name}"}}}},
            {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(arguments)}}}},
        ]
    else:
        body = [{"contentBlockDelta": {"delta": {"text": text}}}]
    return [
        {"messageStart": {"role": "assistant"}},
        *body,
        {"contentBlockStop": {}},
        {"messageStop": {"stopReason": "tool_use" if tool else "end_turn"}},
        {"metadata": {"usage": usage, "metrics": {"latencyMs": 1}}},
    ]


def _usage(inp, out, cached=None):
    usage = {"inputTokens": inp, "outputTokens": out, "totalTokens": inp + out}
    return usage if cached is None else {**usage, "cacheReadInputTokens": cached}


def test_done_counts_the_tokens_of_the_sub_agent_too(monkeypatch):
    # Two real Strands agents: metrics.accumulated_usage of the root's result leaves the sub-agent out.
    import asyncio
    import json

    from strands import Agent
    from strands.models.litellm import LiteLLMModel

    from backend import agent as agent_module
    from backend.providers import TracedLiteLLMModel

    def dexter_script(messages):
        if any("toolResult" in b for m in messages for b in m["content"]):
            return _model_events(text="Pikachu queda almacenado.", usage=_usage(200, 20, cached=50))
        return _model_events(tool=("bill", {"input": "guarda a pikachu"}), usage=_usage(100, 5))

    scripts = {"dexter": dexter_script, "bill": lambda messages: _model_events(text="Guardado. 1 de 30.", usage=_usage(10, 2))}

    async def fake_stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        for event in scripts[system_prompt](messages):
            yield event

    monkeypatch.setattr(LiteLLMModel, "stream", fake_stream)
    model = lambda: TracedLiteLLMModel(model_id="groq/openai/gpt-oss-20b")  # noqa: E731
    bill = Agent(name="bill", model=model(), system_prompt="bill", callback_handler=None)
    dexter = Agent(name="dexter", model=model(), system_prompt="dexter", tools=[bill.as_tool()], callback_handler=None)

    logged: dict = {}
    monkeypatch.setattr(agent_module, "create_agent", lambda conversation_id, **kw: dexter)
    monkeypatch.setattr(main, "log_query", lambda **kw: logged.update(kw))

    async def collect():
        return [json.loads(f[len("data: ") :]) async for f in main._sse_generator("guarda a pikachu", "conv-12345678")]

    done = asyncio.run(collect())[-1]
    assert done["type"] == "done"
    assert (done["input_tokens"], done["output_tokens"], done["total_tokens"]) == (310, 27, 337)
    assert done["cached_tokens"] == 50
    assert (logged["input_tokens"], logged["output_tokens"], logged["total_tokens"]) == (310, 27, 337)


def test_run_usage_falls_back_to_the_root_metrics():
    usage = {"inputTokens": 10, "outputTokens": 2, "totalTokens": 12}
    without_context = SimpleNamespace(metrics=SimpleNamespace(accumulated_usage=usage))
    assert main._run_usage(without_context) == usage
    empty_context = SimpleNamespace(metrics=SimpleNamespace(accumulated_usage=usage), invocation_context=None)
    assert main._run_usage(empty_context) == usage
    assert main._run_usage(SimpleNamespace(metrics=SimpleNamespace(accumulated_usage=None))) == {}


# --- RATE_LIMIT_DISABLED (local evals only) ---------------------------------------


@pytest.fixture
def quick_run(client, monkeypatch):
    """/api/agent/run without the agent: each call is one hit on the rate limit."""

    async def gen(query, conversation_id, *, authenticated, trainer_id=None, prompt=None):
        yield "data: {}\n\n"

    monkeypatch.setattr(main, "_sse_generator", gen)
    monkeypatch.delenv("API_KEY", raising=False)

    def post() -> int:
        return client.post("/api/agent/run", json={"query": "hola", "conversation_id": "conv-12345678"}).status_code

    return post


@pytest.mark.parametrize(("flag", "env", "disabled"), [
    ("1", "", True),
    ("true", "local", True),
    ("1", "dev", True),
    ("1", "prod", False),
    ("1", "PROD", False),
    ("1", "preview", False),
    ("", "", False),
    ("0", "local", False),
])
def test_rate_limit_disabled_only_outside_prod(monkeypatch, flag, env, disabled):
    monkeypatch.setenv("RATE_LIMIT_DISABLED", flag)
    monkeypatch.setenv("DD_ENV", env)
    assert main.rate_limit_disabled() is disabled


def test_agent_run_keeps_limit_by_default(quick_run, monkeypatch):
    monkeypatch.delenv("RATE_LIMIT_DISABLED", raising=False)
    assert [quick_run() for _ in range(4)] == [200, 200, 200, 429]


def test_agent_run_limit_lifted_in_dev(quick_run, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_DISABLED", "1")
    monkeypatch.setenv("DD_ENV", "local")
    assert {quick_run() for _ in range(6)} == {200}


def test_rate_limit_flag_has_no_effect_in_prod(quick_run, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_DISABLED", "1")
    monkeypatch.setenv("DD_ENV", "prod")
    assert [quick_run() for _ in range(4)] == [200, 200, 200, 429]


# --- Admin key --------------------------------------------------------------------------

ADMIN_PATHS = ["/admin/api/stats", "/admin/api/queries", "/admin/api/traces"]


@pytest.fixture
def admin_api(client, monkeypatch):
    """The admin endpoints over stubs, so only the key decides the answer."""
    from backend import traces

    monkeypatch.setattr(main, "get_stats", lambda: {})
    monkeypatch.setattr(main, "get_queries", lambda **kw: {})
    monkeypatch.setattr(traces, "reader", lambda: SimpleNamespace(list_traces=lambda limit: []))
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.delenv("ADMIN_API_KEY", raising=False)

    def statuses(key: str | bytes | None) -> set[int]:
        headers = {"X-API-Key": key} if key else {}
        return {client.get(path, headers=headers).status_code for path in ADMIN_PATHS}

    return statuses


def test_admin_api_is_closed_without_any_key_configured(admin_api):
    assert admin_api(None) == {401}
    assert admin_api("anything") == {401}


def test_admin_key_opens_the_admin_and_the_chat_key_no_longer_does(admin_api, client, monkeypatch):
    monkeypatch.setenv("API_KEY", "chat-key")
    monkeypatch.setenv("ADMIN_API_KEY", "admin-key")
    assert admin_api("admin-key") == {200}
    assert admin_api("chat-key") == {401}  # skipping the rate limit is not reading what visitors asked
    assert admin_api(None) == {401}
    # A header with non-ASCII bytes is a wrong key, not a crash.
    assert admin_api("clave-ñ".encode("latin-1")) == {401}
    # And the admin key is no chat key: it does not lift the rate limit.
    assert main._is_valid_api_key("admin-key") is False


def test_admin_key_alone_leaves_the_public_chat_untouched(admin_api, client, monkeypatch):
    monkeypatch.setenv("ADMIN_API_KEY", "admin-key")
    assert admin_api("admin-key") == {200}
    # No API_KEY: /config must not tell visitors a key exists (it opens the settings dialog).
    assert client.get("/config").json() == {"require_api_key": False}


def test_chat_key_opens_the_admin_when_it_has_no_key_of_its_own(admin_api, monkeypatch):
    monkeypatch.setenv("API_KEY", "chat-key")
    assert admin_api("chat-key") == {200}
    assert admin_api("admin-key") == {401}
