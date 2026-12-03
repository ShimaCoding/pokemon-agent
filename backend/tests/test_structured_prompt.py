"""A structured MCP prompt on /api/agent/run (#94): validation, expansion and grounding.

MCP is faked with the recorded ``prompts/list`` (``fixtures/mcp_prompts_list.json``);
``get_prompt_text`` records what reached it.
"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from backend import main, mcp_gateway, prompt_forms
from backend.tests.test_prompt_forms import SERVER

TEAM6 = ["gengar", "mewtwo", "dragonite", "lapras", "snorlax", "alakazam"]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(main, "init_db", lambda: None)
    main.limiter.reset()
    with TestClient(main.app) as c:
        yield c


@pytest.fixture
def sent(monkeypatch):
    """Fake MCP prompts; returns the (name, arguments) that reached ``get_prompt_text``."""
    calls: list[tuple[str, dict]] = []

    def get_prompt_text(name, arguments):
        calls.append((name, dict(arguments)))
        return f"Analiza este equipo: {', '.join(arguments.get('team', '').split(','))}."

    monkeypatch.setattr(mcp_gateway, "list_prompts", lambda: SERVER)
    monkeypatch.setattr(mcp_gateway, "get_prompt_text", get_prompt_text)
    return calls


@pytest.fixture
def captured_run(monkeypatch):
    """/api/agent/run without the agent: returns the prompts that reached _sse_generator."""
    seen: list = []

    async def gen(query, conversation_id, *, authenticated, trainer_id=None, prompt=None):
        seen.append(prompt)
        yield "data: {}\n\n"

    monkeypatch.setattr(main, "_sse_generator", gen)
    return seen


def _post(client, name, arguments, query="Analiza mi equipo"):
    body = {"query": query, "conversation_id": "conv-12345678", "prompt": {"name": name, "arguments": arguments}}
    return client.post("/api/agent/run", json=body)


def _events(res) -> list[dict]:
    return [json.loads(line[6:]) for line in res.text.splitlines() if line.startswith("data: ")]


# --- 422: one reason each --------------------------------------------------------------


@pytest.mark.parametrize(
    "name, arguments, reason",
    [
        ("battle/no-existe", {"team": "gengar"}, "Prompt desconocido: battle/no-existe"),
        ("battle/team-preview", {"team": "gengar", "equipo": "x"}, "Argumento no declarado en battle/team-preview: equipo"),
        ("battle/team-preview", {"analysis_depth": "quick"}, "Falta el argumento requerido: team"),
        ("battle/team-preview", {"team": " , ,"}, "Falta el argumento requerido: team"),
        ("battle/team-preview", {"team": "gengar", "analysis_depth": "deep"}, "Valor no válido para analysis_depth: deep"),
        ("battle/team-preview", {"team": "gengar", "focus_areas": "offense,luck"}, "Valor no válido para focus_areas: luck"),
        ("educational/type-effectiveness", {"attacking_type": "sound"}, "Valor no válido para attacking_type: sound"),
        ("educational/type-effectiveness", {"defending_types": "water,cosmic"}, "Valor no válido para defending_types: cosmic"),
        ("battle/team-preview", {"team": ",".join([*TEAM6, "pikachu"])}, "Demasiados elementos en team: 7 (máximo 6)"),
        ("educational/type-effectiveness", {"defending_types": "water,fire,grass"}, "Demasiados elementos en defending_types: 3 (máximo 2)"),
        ("battle/matchup-analysis", {"pokemon1": "x" * 41, "pokemon2": "gengar"}, "Nombre de Pokémon demasiado largo en pokemon1"),
        ("educational/team-building", {"restrictions": "x" * 301}, "restrictions supera 300 caracteres"),
    ],
)
def test_an_invalid_prompt_is_a_422_with_its_reason(client, sent, captured_run, name, arguments, reason):
    res = _post(client, name, arguments)
    assert res.status_code == 422
    assert res.json()["detail"].startswith(reason)
    assert captured_run == [] and sent == []


def test_the_total_length_is_capped(client, sent, captured_run, monkeypatch):
    # Two full teams of 40-char names are 490: below the 600 cap, so lower it for the test.
    arguments = {"user_team": ",".join(["a" * 40] * 6), "opponent_team": ",".join(["b" * 40] * 6)}
    assert _post(client, "battle/strategy", arguments).status_code == 200
    monkeypatch.setattr(prompt_forms, "ARGUMENTS_MAX_CHARS", 400)
    res = _post(client, "battle/strategy", arguments)
    assert res.status_code == 422
    assert res.json()["detail"] == "Los argumentos suman 490 caracteres (máximo 400)"
    assert len(captured_run) == 1


@pytest.mark.parametrize(
    "prompt",
    [
        {"name": "", "arguments": {}},
        {"name": "battle/team-preview; rm", "arguments": {}},
        {"name": "battle/team-preview", "arguments": {"team": ["gengar"]}},
        {"name": "battle/team-preview", "arguments": {"team": 6}},
    ],
)
def test_a_malformed_prompt_is_rejected_by_the_model(client, sent, captured_run, prompt):
    body = {"query": "Analiza mi equipo", "conversation_id": "conv-12345678", "prompt": prompt}
    assert client.post("/api/agent/run", json=body).status_code == 422
    assert captured_run == []


def test_the_prompt_list_down_is_a_502(client, captured_run, monkeypatch):
    def down():
        raise RuntimeError("mcp down")

    monkeypatch.setattr(mcp_gateway, "list_prompts", down)
    res = _post(client, "battle/team-preview", {"team": "gengar"})
    assert res.status_code == 502
    assert res.json()["detail"] == "No se pudo leer la lista de prompts"
    assert captured_run == []


# --- a valid prompt ----------------------------------------------------------------------


def test_a_valid_prompt_reaches_the_run_normalized(client, sent, captured_run):
    arguments = {"team": " gengar, mewtwo ,dragonite,lapras,snorlax,alakazam, ", "analysis_depth": "Quick", "focus_areas": ""}
    assert _post(client, "battle/team-preview", arguments).status_code == 200
    [prompt] = captured_run
    assert prompt.name == "battle/team-preview"
    # Spaces and empty items gone, enum lowercased, the empty value left out.
    assert prompt.arguments == {"team": ",".join(TEAM6), "analysis_depth": "quick"}


def test_a_query_without_prompt_runs_as_before(client, sent, captured_run):
    body = {"query": "Usa el prompt battle/team-preview con team=gengar", "conversation_id": "conv-12345678"}
    assert client.post("/api/agent/run", json=body).status_code == 200
    assert captured_run == [None] and sent == []


# --- expansion: one path for both ways in ---------------------------------------------


def test_a_team_of_six_reaches_the_mcp_prompt_whole(sent):
    prompt = main.PromptRequest(
        name="battle/team-preview",
        arguments=prompt_forms.validate(
            "battle/team-preview", {"team": "gengar, mewtwo ,dragonite,lapras,snorlax,alakazam"}, SERVER
        ),
    )
    text = asyncio.run(main._expand_prompt("Analiza mi equipo", prompt))
    assert sent == [("battle/team-preview", {"team": ",".join(TEAM6)})]
    assert text.startswith("Using MCP prompt 'battle/team-preview':") and all(n in text for n in TEAM6)


def test_the_structured_prompt_wins_over_a_typed_one(sent):
    prompt = main.PromptRequest(name="battle/team-preview", arguments={"team": "gengar"})
    asyncio.run(main._expand_prompt("Usa el prompt battle/strategy con user_team=pikachu", prompt))
    assert sent == [("battle/team-preview", {"team": "gengar"})]


def test_an_mcp_error_leaves_the_readable_query(sent, monkeypatch):
    def broken(name, arguments):
        raise RuntimeError("mcp down")

    monkeypatch.setattr(mcp_gateway, "get_prompt_text", broken)
    prompt = main.PromptRequest(name="battle/team-preview", arguments={"team": "gengar"})
    assert asyncio.run(main._expand_prompt("Analiza mi equipo", prompt)) == "Analiza mi equipo"


@pytest.fixture
def stub_run(monkeypatch):
    """_sse_generator over test_main's stub agent; returns (stub, annotations)."""
    from backend import agent as agent_module
    from backend import telemetry
    from backend.tests.test_main import _StubAgent

    stub = _StubAgent([])
    annotations: list[dict] = []
    monkeypatch.setattr(agent_module, "create_agent", lambda *args, **kwargs: stub)
    monkeypatch.setattr(main, "log_query", lambda **kwargs: annotations.append({"log": kwargs}))
    monkeypatch.setattr(telemetry, "annotate", lambda span, **fields: annotations.append(fields))
    return stub, annotations


def test_end_to_end_the_agent_gets_the_expanded_text_and_the_trace_names_the_prompt(client, sent, stub_run):
    stub, annotations = stub_run
    res = _post(client, "battle/team-preview", {"team": "gengar, mewtwo ,dragonite,lapras,snorlax,alakazam"})
    events = _events(res)

    assert sent == [("battle/team-preview", {"team": ",".join(TEAM6)})]
    [user] = [m for m in stub.messages if m["role"] == "user"]
    assert user["content"][0]["text"].startswith("Using MCP prompt 'battle/team-preview':")
    assert "gengar, mewtwo, dragonite, lapras, snorlax, alakazam" in user["content"][0]["text"]

    assert events[0] == {
        "type": "start",
        "provider": main.PROVIDER_LABEL,
        "conversation_id": "conv-12345678",
        "prompt_name": "battle/team-preview",
    }
    [span] = [a for a in annotations if "metadata" in a]
    assert span["metadata"]["prompt_name"] == "battle/team-preview"
    # The span input and the query log keep the readable sentence.
    assert span["input_data"] == "Analiza mi equipo"
    assert [a["log"]["query"] for a in annotations if "log" in a] == ["Analiza mi equipo"]


def test_without_a_prompt_start_has_no_prompt_name(client, sent, stub_run):
    _, annotations = stub_run
    events = _events(client.post("/api/agent/run", json={"query": "hola", "conversation_id": "conv-12345678"}))
    assert "prompt_name" not in events[0]
    [span] = [a for a in annotations if "metadata" in a]
    assert span["metadata"]["prompt_name"] is None


# --- GroundedPokemonNames accepts a team chosen in the form -----------------------------


@pytest.mark.parametrize("with_prompt", [True, False])
def test_a_team_from_the_form_is_grounded(client, sent, monkeypatch, tmp_path, with_prompt):
    """Real Dexter, scripted model: analyze_team with the form's 6 runs; without the prompt it is cancelled."""
    from backend.tests.test_bill import Stage, _results
    from backend.tests.test_bill import _events as model_events

    stage = Stage(monkeypatch, tmp_path)
    stage.scripts["dexter"] = lambda messages: (
        model_events(text="Equipo analizado.")
        if _results(messages)
        else model_events(tools=[("analyze_team", {"pokemon_names": TEAM6}, "tu-team")])
    )
    monkeypatch.setattr(main, "log_query", lambda **kw: None)

    if with_prompt:
        res = _post(client, "battle/team-preview", {"team": ",".join(TEAM6)})
    else:
        # The same sentence alone names no Pokémon: the six come from nowhere.
        res = client.post("/api/agent/run", json={"query": "Analiza mi equipo", "conversation_id": "conv-12345678"})
    events = _events(res)
    assert events[-1]["type"] == "done" and "error" not in [e["type"] for e in events]

    [result] = [e for e in events if e["type"] == "tool_result" and e["tool"] == "analyze_team"]
    if with_prompt:
        assert result["cancelled"] is False and result["status"] == "success"
        assert stage.mcp_calls == [("analyze_team", {"pokemon_names": TEAM6})]
    else:
        assert result["cancelled"] is True
        assert stage.mcp_calls == []
