"""The committed Pokémon index (#93) and GET /api/pokemon/index. No network."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import main, pokemon_index
from backend.agent import NormalizePokemonNames

ENTRIES = pokemon_index.load()
SLUGS = [e["slug"] for e in ENTRIES]


# --- The committed file ----------------------------------------------------------------


def test_the_committed_index_is_valid():
    assert pokemon_index.validate(ENTRIES) == []


def test_every_species_is_there_once_with_unique_slugs():
    assert len({e["dex"] for e in ENTRIES}) >= 1025
    assert len(SLUGS) == len(set(SLUGS))
    assert all(set(e["types"]) <= pokemon_index.TYPES and 1 <= len(e["types"]) <= 2 for e in ENTRIES)
    assert len(pokemon_index.TYPES) == 18


@pytest.mark.parametrize("slug", ["mr-mime", "nidoran-f", "giratina-altered", "raichu-alola", "farfetchd"])
def test_hard_names_are_in_the_index(slug):
    assert slug in SLUGS


def test_display_names_and_ids():
    by_slug = {e["slug"]: e for e in ENTRIES}
    assert by_slug["mr-mime"]["name"] == "Mr. Mime"
    assert by_slug["nidoran-f"]["name"] == "Nidoran♀"
    assert by_slug["raichu-alola"] == {
        "id": 10100, "dex": 26, "slug": "raichu-alola", "name": "Raichu de Alola", "types": ["electric", "psychic"]
    }
    assert by_slug["giratina-altered"]["name"] == "Giratina"
    assert by_slug["pikachu"]["id"] == by_slug["pikachu"]["dex"] == 25


def test_every_slug_goes_through_normalize_pokemon_names_unchanged():
    # Each slug is already a PokeAPI slug: the hook that rewrites tool arguments leaves it alone.
    tool_input = {"pokemon_names": list(SLUGS)}
    event = SimpleNamespace(tool_use={"name": "analyze_team", "input": tool_input})
    NormalizePokemonNames()._on_call(event)
    assert tool_input["pokemon_names"] == SLUGS


@pytest.mark.parametrize("word", ["-mega", "-gmax", "-totem", "-cap", "-zen", "-starter"])
def test_no_megas_gigamax_totems_or_cosmetic_forms(word):
    assert [s for s in SLUGS if word in s] == []


def test_entries_are_in_dex_order_with_the_default_form_first():
    dexes = [e["dex"] for e in ENTRIES]
    assert dexes == sorted(dexes)
    first = {}
    for e in ENTRIES:
        first.setdefault(e["dex"], e)
    assert all(e["id"] < 10000 for e in first.values())


def test_the_file_has_one_entry_per_line():
    text = pokemon_index.PATH.read_text(encoding="utf-8")
    assert text == pokemon_index.dumps(ENTRIES)
    assert len(text.splitlines()) == len(ENTRIES) + 2


# --- Pure helpers ----------------------------------------------------------------------


def _species(name, *varieties, default=None):
    default = default or varieties[0]
    return {
        "name": name,
        "varieties": [{"is_default": v == default, "pokemon": {"name": v}} for v in varieties],
    }


@pytest.mark.parametrize(
    ("species", "kept"),
    [
        (
            _species("raticate", "raticate", "raticate-alola", "raticate-totem-alola"),
            ["raticate", "raticate-alola"],
        ),
        (
            _species("pikachu", "pikachu", "pikachu-alola-cap", "pikachu-gmax", "pikachu-starter"),
            ["pikachu"],
        ),
        (
            _species("darmanitan", "darmanitan-standard", "darmanitan-zen", "darmanitan-galar-standard", "darmanitan-galar-zen"),
            ["darmanitan-standard", "darmanitan-galar-standard"],
        ),
        (
            _species("charizard", "charizard", "charizard-mega-x", "charizard-mega-y", "charizard-gmax"),
            ["charizard"],
        ),
        (
            _species("tauros", "tauros", "tauros-paldea-combat-breed", "tauros-paldea-blaze-breed", "tauros-paldea-aqua-breed"),
            ["tauros", "tauros-paldea-combat-breed", "tauros-paldea-blaze-breed", "tauros-paldea-aqua-breed"],
        ),
        # A regional form of another species never counts: the slug must start with this one's.
        (_species("mime-jr", "mime-jr", "mr-mime-galar"), ["mime-jr"]),
        (_species("giratina", "giratina-altered", "giratina-origin"), ["giratina-altered"]),
    ],
)
def test_select_varieties(species, kept):
    assert pokemon_index.select_varieties(species) == kept


@pytest.mark.parametrize(
    ("args", "name"),
    [
        (("Raichu", "raichu", "raichu"), "Raichu"),
        (("Raichu", "raichu-alola", "raichu"), "Raichu de Alola"),
        (("Darmanitan", "darmanitan-galar-standard", "darmanitan"), "Darmanitan de Galar"),
        (("Tauros", "tauros-paldea-aqua-breed", "tauros"), "Tauros de Paldea (raza acuática)"),
        (("Giratina", "giratina-altered", "giratina"), "Giratina"),
    ],
)
def test_display_name(args, name):
    assert pokemon_index.display_name(*args) == name


def test_english_name_falls_back_to_the_slug():
    species = {"name": "mr-mime", "names": [{"name": "M. Mime", "language": {"name": "fr"}}]}
    assert pokemon_index.english_name(species) == "mr-mime"
    species["names"].append({"name": "Mr. Mime", "language": {"name": "en"}})
    assert pokemon_index.english_name(species) == "Mr. Mime"


def test_entry_orders_types_by_slot():
    pokemon = {
        "id": 10100,
        "name": "raichu-alola",
        "types": [
            {"slot": 2, "type": {"name": "psychic"}},
            {"slot": 1, "type": {"name": "electric"}},
        ],
    }
    assert pokemon_index.entry(pokemon, 26, "Raichu de Alola") == {
        "id": 10100, "dex": 26, "slug": "raichu-alola", "name": "Raichu de Alola", "types": ["electric", "psychic"]
    }


def test_validate_reports_problems():
    good = [{"id": 1, "dex": 1, "slug": "bulbasaur", "name": "Bulbasaur", "types": ["grass", "poison"]}]
    bad = good + [
        {"id": 1, "dex": 1, "slug": "bulbasaur", "name": "Bulbasaur", "types": ["grass"]},
        {"id": 122, "dex": 122, "slug": "Mr. Mime", "name": "Mr. Mime", "types": ["shadow"]},
    ]
    problems = "\n".join(pokemon_index.validate(bad))
    assert "especies" in problems
    assert "slugs repetidos: ['bulbasaur']" in problems
    assert "Mr. Mime: tipos ['shadow']" in problems
    assert "Mr. Mime: pokemon_slug lo cambia a mr-mime" in problems
    assert "giratina-altered" in problems


# --- GET /api/pokemon/index ------------------------------------------------------------


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(main, "init_db", lambda: None)
    main.limiter.reset()
    with TestClient(main.app) as c:
        yield c


def test_index_endpoint_serves_the_file_with_etag_and_long_cache(client):
    res = client.get("/api/pokemon/index")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/json"
    assert res.content == pokemon_index.PATH.read_bytes()
    assert json.loads(res.content)["pokemon"] == ENTRIES
    assert res.headers["etag"] == pokemon_index.payload()[1]
    assert res.headers["etag"].startswith('"') and res.headers["etag"].endswith('"')
    assert res.headers["cache-control"] == "public, max-age=86400"


@pytest.mark.parametrize("header", ["{etag}", "W/{etag}", '"other", {etag}', "*"])
def test_index_endpoint_answers_304_when_the_etag_matches(client, header):
    etag = pokemon_index.payload()[1]
    res = client.get("/api/pokemon/index", headers={"If-None-Match": header.format(etag=etag)})
    assert res.status_code == 304
    assert res.content == b""
    assert res.headers["etag"] == etag
    assert res.headers["cache-control"] == "public, max-age=86400"


def test_index_endpoint_answers_200_to_another_etag(client):
    res = client.get("/api/pokemon/index", headers={"If-None-Match": '"0000000000000000"'})
    assert res.status_code == 200
    assert res.content == pokemon_index.PATH.read_bytes()
