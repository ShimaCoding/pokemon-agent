"""The form schema of the MCP prompts (#94) and its place in /api/prompts.

``fixtures/mcp_prompts_list.json`` is the output of ``mcp_gateway.list_prompts()``
against https://mcp.mcpokedex.com/mcp on 2026-12-03 (mcp-pokemon-server ``development``).
When the server changes its prompts, record it again: these tests then say which part
of ``prompt_forms.FORMS`` no longer matches.
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import main, mcp_gateway, prompt_forms
from backend.tests.test_expand_prompt import SERVER_PROMPTS

FIXTURE = Path(__file__).parent / "fixtures" / "mcp_prompts_list.json"
SERVER = json.loads(FIXTURE.read_text())


def _by_name() -> dict[str, dict]:
    return {p["name"]: p for p in SERVER}


# --- the schema against the recorded server list -------------------------------------


def test_the_schema_has_exactly_the_server_prompts():
    assert set(prompt_forms.FORMS) == set(_by_name())


@pytest.mark.parametrize("name", sorted(prompt_forms.FORMS))
def test_each_form_has_exactly_the_server_arguments(name):
    server_args = [a["name"] for a in _by_name()[name]["arguments"]]
    assert sorted(prompt_forms.FORMS[name].fields) == sorted(server_args)
    # The JSON form keeps the server's order and its required flags.
    form = prompt_forms.form_for(_by_name()[name])
    assert [f["name"] for f in form["fields"]] == server_args
    assert {f["name"]: f["required"] for f in form["fields"]} == {
        a["name"]: a["required"] for a in _by_name()[name]["arguments"]
    }


def test_the_fixture_matches_the_fake_server_of_the_expansion_tests():
    assert {p["name"]: [(a["name"], a["required"]) for a in p["arguments"]] for p in SERVER} == SERVER_PROMPTS


@pytest.mark.parametrize(
    "name, arg",
    [(n, a) for n, form in prompt_forms.FORMS.items() for a, f in form.fields.items() if f.control in ("choice", "multi")],
)
def test_enum_defaults_are_among_their_options(name, arg):
    field = prompt_forms.FORMS[name].fields[arg]
    values = {v for v, _ in field.options}
    assert len(values) == len(field.options) >= 2
    default = field.default if isinstance(field.default, tuple) else (field.default,)
    assert set(default) <= values


def test_there_are_18_types():
    assert len(prompt_forms.TYPES) == 18
    form = prompt_forms.form_for(_by_name()["educational/type-effectiveness"])
    fields = {f["name"]: f for f in form["fields"]}
    assert len(fields["attacking_type"]["options"]) == 18
    assert fields["defending_types"]["max"] == 2
    assert {"value": "fire", "label": "Fuego"} in fields["defending_types"]["options"]


def test_a_form_as_json():
    form = prompt_forms.form_for(_by_name()["battle/team-preview"])
    assert (form["title"], form["group"], form["icon"]) == ("Analizar mi equipo", "Batalla", "⚔")
    team, depth, focus = form["fields"]
    assert team == {"name": "team", "label": "Tu equipo", "control": "team", "required": True, "max": 6}
    assert depth["control"] == "choice" and depth["default"] == "standard" and depth["required"] is False
    assert [o["value"] for o in depth["options"]] == ["quick", "standard", "comprehensive"]
    assert focus["control"] == "multi" and focus["default"] == []


# --- what the schema does not know ----------------------------------------------------


def test_an_unknown_prompt_is_all_text():
    prompt = {
        "name": "battle/nuevo",
        "description": "Un prompt que el servidor agregó.",
        "arguments": [{"name": "rival", "description": "", "required": True}],
    }
    assert prompt_forms.form_for(prompt) == {
        "title": "battle/nuevo",
        "description": "Un prompt que el servidor agregó.",
        "group": "Otros",
        "icon": None,
        "fields": [
            {"name": "rival", "label": "rival", "control": "text", "required": True, "max_length": prompt_forms.TEXT_MAX_CHARS}
        ],
    }


def test_an_unknown_argument_of_a_known_prompt_is_text():
    prompt = json.loads(json.dumps(_by_name()["battle/matchup-analysis"]))
    prompt["arguments"].append({"name": "weather", "description": "", "required": False})
    fields = {f["name"]: f for f in prompt_forms.form_for(prompt)["fields"]}
    assert fields["weather"]["control"] == "text"
    assert fields["pokemon1"]["control"] == "pokemon"


# --- /api/prompts ------------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(main, "init_db", lambda: None)
    main.limiter.reset()
    with TestClient(main.app) as c:
        yield c


def test_api_prompts_adds_the_form_and_keeps_the_rest(client, monkeypatch):
    monkeypatch.setattr(mcp_gateway, "list_prompts", lambda: SERVER)
    body = client.get("/api/prompts").json()
    assert [p["name"] for p in body] == [p["name"] for p in SERVER]
    for got, server in zip(body, SERVER):
        # What the slash menu reads today is untouched.
        assert {k: got[k] for k in ("name", "description", "arguments")} == server
        assert got["form"] == prompt_forms.form_for(server)


def test_api_prompts_is_empty_when_mcp_fails(client, monkeypatch):
    def down():
        raise RuntimeError("mcp down")

    monkeypatch.setattr(mcp_gateway, "list_prompts", down)
    assert client.get("/api/prompts").json() == []
