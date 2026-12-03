"""
Pokémon index for the prompt forms (#93): every species' default form plus its regional forms.

The forms need the list of Pokémon (search by name or ``#25``, pick one at random, show
its sprite) without going through the model, the MCP server or PokeAPI at request time.
So the index is **built once by hand and committed** (``backend/data/pokemon_index.json``):

    uv run python -m backend.pokemon_index build

The build reads PokeAPI (species list → each species → each kept variety) and validates
the result before writing it; ``backend/tests/test_pokemon_index.py`` validates the
committed file the same way. Rebuild when PokeAPI adds species or forms.

Each entry: ``id`` (the ``pokemon`` id, for the sprite), ``dex`` (species number),
``slug`` (what the MCP server accepts, already a PokeAPI slug), ``name`` (for display:
"Mr. Mime", "Nidoran♀", "Raichu de Alola") and ``types`` (English slugs, slot order).

Kept per species: the default variety (so species whose bare name is a 404, like
``giratina``, appear as ``giratina-altered``) and the regional forms (Alola, Galar,
Hisui, Paldea). Megas, Gigamax, totems, Pikachu's caps, Zen Darmanitan and cosmetic
forms stay out.

At runtime ``payload()`` reads the file once and returns its bytes with an ETag, which
only changes with a deploy. This module must not import ``backend.agent`` at module
level (that loads strands); ``validate`` imports it lazily.
"""

import argparse
import asyncio
import functools
import hashlib
import json
import random
import re
import sys
from pathlib import Path
from typing import Any, Iterable

PATH = Path(__file__).parent / "data" / "pokemon_index.json"

POKEAPI = "https://pokeapi.co/api/v2"
USER_AGENT = "mcpokedex-index-builder"
CONCURRENCY = 8
RETRIES = 4
MIN_SPECIES = 1025

TYPES = frozenset(
    {
        "normal", "fire", "water", "electric", "grass", "ice", "fighting", "poison", "ground",
        "flying", "psychic", "bug", "rock", "ghost", "dragon", "dark", "steel", "fairy",
    }
)

REGIONS = {"alola": "Alola", "galar": "Galar", "hisui": "Hisui", "paldea": "Paldea"}
# Regional forms that come in more than one variety: Galarian Darmanitan's standard
# mode (the Zen mode stays out) and Paldean Tauros' three breeds.
REGIONAL_SUFFIXES = {
    "standard": None,
    "combat-breed": "raza combatiente",
    "blaze-breed": "raza ardiente",
    "aqua-breed": "raza acuática",
}


def _regional_re(species_slug: str) -> re.Pattern[str]:
    regions = "|".join(REGIONS)
    suffixes = "|".join(REGIONAL_SUFFIXES)
    return re.compile(rf"{re.escape(species_slug)}-(?P<region>{regions})(?:-(?P<suffix>{suffixes}))?")


# ---------------------------------------------------------------------------
# Runtime
# ---------------------------------------------------------------------------


@functools.cache
def payload() -> tuple[bytes, str]:
    """The committed index as served (bytes) and its ETag (quoted, from the content)."""
    data = PATH.read_bytes()
    return data, '"' + hashlib.sha256(data).hexdigest()[:16] + '"'


def load() -> list[dict[str, Any]]:
    """The committed index's entries."""
    return json.loads(payload()[0])["pokemon"]


# ---------------------------------------------------------------------------
# Pure helpers (no network)
# ---------------------------------------------------------------------------


def select_varieties(species: dict[str, Any]) -> list[str]:
    """The variety slugs of a PokeAPI species to keep: the default one, then the regional ones."""
    regional = _regional_re(species["name"])
    default: list[str] = []
    regionals: list[str] = []
    for variety in species.get("varieties") or []:
        slug = variety["pokemon"]["name"]
        if variety.get("is_default"):
            default.append(slug)
        elif regional.fullmatch(slug):
            regionals.append(slug)
    return default + regionals


def english_name(species: dict[str, Any]) -> str:
    """The species' English name from PokeAPI ("Mr. Mime", "Nidoran♀"); its slug if it has none."""
    for name in species.get("names") or []:
        if name.get("language", {}).get("name") == "en" and name.get("name"):
            return name["name"]
    return species["name"]


def display_name(species_name: str, slug: str, species_slug: str) -> str:
    """How the forms show a variety: the species' name, plus its region for a regional form."""
    match = _regional_re(species_slug).fullmatch(slug)
    if not match:
        return species_name
    name = f"{species_name} de {REGIONS[match['region']]}"
    detail = REGIONAL_SUFFIXES.get(match["suffix"]) if match["suffix"] else None
    return f"{name} ({detail})" if detail else name


def entry(pokemon: dict[str, Any], dex: int, name: str) -> dict[str, Any]:
    """An index entry from a PokeAPI ``/pokemon/<slug>`` payload."""
    types = sorted(pokemon.get("types") or [], key=lambda t: t["slot"])
    return {
        "id": pokemon["id"],
        "dex": dex,
        "slug": pokemon["name"],
        "name": name,
        "types": [t["type"]["name"] for t in types],
    }


def validate(entries: list[dict[str, Any]]) -> list[str]:
    """What is wrong with an index (empty when it is good)."""
    from backend.agent import DEFAULT_FORMS, pokemon_slug  # lazy: loads strands

    problems: list[str] = []
    dexes = {e.get("dex") for e in entries}
    if len(dexes) < MIN_SPECIES:
        problems.append(f"{len(dexes)} especies, se esperaban al menos {MIN_SPECIES}")
    slugs = [e.get("slug") for e in entries]
    duplicated = sorted({s for s in slugs if slugs.count(s) > 1})
    if duplicated:
        problems.append(f"slugs repetidos: {duplicated}")
    for e in entries:
        if set(e) != {"id", "dex", "slug", "name", "types"}:
            problems.append(f"{e.get('slug')}: campos {sorted(e)}")
            continue
        if not e["types"] or not set(e["types"]) <= TYPES:
            problems.append(f"{e['slug']}: tipos {e['types']}")
        if pokemon_slug(e["slug"]) != e["slug"]:
            problems.append(f"{e['slug']}: pokemon_slug lo cambia a {pokemon_slug(e['slug'])}")
        if not isinstance(e["id"], int) or not isinstance(e["dex"], int) or not e["name"]:
            problems.append(f"{e['slug']}: id/dex/name inválidos")
    missing = sorted(set(DEFAULT_FORMS.values()) - set(slugs))
    if missing:
        problems.append(f"faltan las formas por defecto {missing}")
    return problems


def dumps(entries: Iterable[dict[str, Any]]) -> str:
    """The index file: one entry per line, so a rebuild's diff reads entry by entry."""
    lines = ",\n".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) for e in entries)
    return '{"pokemon":[\n' + lines + "\n]}\n"


# ---------------------------------------------------------------------------
# Build (network)
# ---------------------------------------------------------------------------


async def _get(client, semaphore: asyncio.Semaphore, url: str) -> dict[str, Any]:
    for attempt in range(RETRIES + 1):
        async with semaphore:
            response = await client.get(url)
        if response.status_code == 429 or response.status_code >= 500:
            if attempt < RETRIES:
                await asyncio.sleep(2**attempt + random.random())
                continue
        response.raise_for_status()
        return response.json()
    raise AssertionError("unreachable")


async def _species_entries(client, semaphore, url: str) -> list[dict[str, Any]]:
    species = await _get(client, semaphore, url)
    name = english_name(species)
    slugs = select_varieties(species)
    pokemon = await asyncio.gather(*(_get(client, semaphore, f"{POKEAPI}/pokemon/{slug}") for slug in slugs))
    entries = [entry(p, species["id"], display_name(name, p["name"], species["name"])) for p in pokemon]
    # Default first, then the regional forms by id.
    return entries[:1] + sorted(entries[1:], key=lambda e: e["id"])


async def build() -> list[dict[str, Any]]:
    """Read PokeAPI and return the index's entries, in dex order."""
    import httpx

    semaphore = asyncio.Semaphore(CONCURRENCY)
    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=30.0) as client:
        listing = await _get(client, semaphore, f"{POKEAPI}/pokemon-species?limit=100000")
        groups = await asyncio.gather(*(_species_entries(client, semaphore, r["url"]) for r in listing["results"]))
    groups.sort(key=lambda g: g[0]["dex"])
    return [e for group in groups for e in group]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.pokemon_index")
    sub = parser.add_subparsers(dest="command", required=True)
    build_cmd = sub.add_parser("build", help="read PokeAPI and write the index")
    build_cmd.add_argument("--out", type=Path, default=PATH)
    args = parser.parse_args(argv)

    entries = asyncio.run(build())
    problems = validate(entries)
    if problems:
        print("Índice inválido, no se escribe:", *problems, sep="\n  ", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(dumps(entries), encoding="utf-8")
    print(f"{len(entries)} entradas ({len({e['dex'] for e in entries})} especies) → {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
