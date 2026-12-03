"""
How each MCP prompt is filled in (#94): the form the frontend draws and Dexter prefills.

The MCP server declares its prompts with bare string arguments (``prompts/list`` has names
and ``required`` only). This module adds what a form needs: a Spanish title, description,
group and icon per prompt, and per argument its control and valid values:

- ``team``: comma-separated Pokémon slugs, at most ``max``.
- ``pokemon``: one Pokémon slug.
- ``type``: one of the 18 types; ``types``: a list of them, at most ``max``.
- ``choice``: one value of an enum; ``multi``: a subset of it.
- ``text``: free text, at most ``max_length`` characters.

Enum values and defaults come from the server's prompt docstrings
(``mcp-pokemon-server`` ``src/server/mcp_server.py``); titles and labels from the mockup
(``diseno/prompts-interactivos``). A prompt or argument the schema does not know is
drawn as ``text``, so a new server prompt is usable without touching this file.
Imports nothing from ``main`` or ``agent``.
"""

from dataclasses import dataclass
from typing import Any

# Slug → Spanish label, in PokeAPI's order.
TYPES: dict[str, str] = {
    "normal": "Normal",
    "fire": "Fuego",
    "water": "Agua",
    "grass": "Planta",
    "electric": "Eléctrico",
    "ice": "Hielo",
    "fighting": "Lucha",
    "poison": "Veneno",
    "ground": "Tierra",
    "flying": "Volador",
    "psychic": "Psíquico",
    "bug": "Bicho",
    "rock": "Roca",
    "ghost": "Fantasma",
    "dragon": "Dragón",
    "dark": "Siniestro",
    "steel": "Acero",
    "fairy": "Hada",
}
TYPE_OPTIONS: tuple[tuple[str, str], ...] = tuple(TYPES.items())

ENUM_CONTROLS = frozenset({"choice", "multi", "type", "types"})

# The server keeps the first 6 of a team (PROMPT_TEAM_MAX).
TEAM_MAX = 6
# A ``text`` argument the schema does not size.
TEXT_MAX_CHARS = 200

OTHER_GROUP = "Otros"


@dataclass(frozen=True)
class Field:
    control: str
    label: str
    options: tuple[tuple[str, str], ...] = ()
    default: str | tuple[str, ...] | None = None
    max: int | None = None
    max_length: int | None = None
    help: str | None = None

    def choices(self) -> tuple[tuple[str, str], ...]:
        return TYPE_OPTIONS if self.control in ("type", "types") else self.options


@dataclass(frozen=True)
class Form:
    title: str
    description: str
    group: str
    icon: str | None
    fields: dict[str, Field]


def _team(label: str, help: str | None = None) -> Field:
    return Field("team", label, max=TEAM_MAX, help=help)


FORMS: dict[str, Form] = {
    "battle/team-preview": Form(
        title="Analizar mi equipo",
        description="Sinergia, cobertura y huecos de un equipo de hasta 6.",
        group="Batalla",
        icon="⚔",
        fields={
            "team": _team("Tu equipo"),
            "analysis_depth": Field(
                "choice",
                "Profundidad",
                (("quick", "Rápido"), ("standard", "Estándar"), ("comprehensive", "Completo")),
                default="standard",
            ),
            "focus_areas": Field(
                "multi",
                "Enfocarse en",
                (
                    ("offense", "Ataque"),
                    ("defense", "Defensa"),
                    ("synergy", "Sinergia"),
                    ("speed", "Velocidad"),
                    ("coverage", "Cobertura de tipos"),
                ),
                default=(),
            ),
        },
    ),
    "battle/strategy": Form(
        title="Plan de batalla",
        description="Estrategia para tu equipo, contra un rival si lo conoces.",
        group="Batalla",
        icon="♟",
        fields={
            "user_team": _team("Tu equipo"),
            "opponent_team": _team(
                "Equipo rival", "Opcional: si lo dejas vacío, Dexter planea contra amenazas comunes."
            ),
            "battle_format": Field(
                "choice",
                "Formato",
                (("singles", "Individual"), ("doubles", "Dobles"), ("multi", "Múltiple")),
                default="singles",
            ),
            "strategy_focus": Field(
                "choice",
                "Enfoque",
                (
                    ("offensive", "Ofensivo"),
                    ("defensive", "Defensivo"),
                    ("balanced", "Equilibrado"),
                    ("utility", "Apoyo"),
                ),
                default="balanced",
            ),
        },
    ),
    "battle/matchup-analysis": Form(
        title="Duelo 1 vs 1",
        description="Quién gana entre dos Pokémon y por qué.",
        group="Batalla",
        icon="✕",
        fields={
            "pokemon1": Field("pokemon", "Pokémon 1"),
            "pokemon2": Field("pokemon", "Pokémon 2"),
            "scenario": Field(
                "choice",
                "Escenario",
                (
                    ("1v1", "1 contra 1"),
                    ("team-context", "Dentro de un equipo"),
                    ("switch-prediction", "Predicción de cambio"),
                ),
                default="1v1",
            ),
            "environment": Field(
                "choice",
                "Entorno",
                (("neutral", "Neutral"), ("weather", "Con clima"), ("terrain", "Con campo")),
                default="neutral",
            ),
        },
    ),
    "educational/pokemon-analysis": Form(
        title="Analizar un Pokémon",
        description="Fortalezas, debilidades y rol, a tu nivel.",
        group="Aprender",
        icon="◎",
        fields={
            "pokemon_name": Field("pokemon", "Pokémon"),
            "analysis_type": Field(
                "choice",
                "Tipo de análisis",
                (("general", "General"), ("battle", "Combate"), ("competitive", "Competitivo")),
                default="general",
            ),
            "user_level": Field(
                "choice",
                "Tu nivel",
                (("beginner", "Principiante"), ("intermediate", "Intermedio"), ("advanced", "Avanzado")),
                default="beginner",
            ),
        },
    ),
    "educational/team-building": Form(
        title="Armar un equipo",
        description="Dexter propone un equipo según tema, formato y reglas.",
        group="Aprender",
        icon="✚",
        fields={
            "theme": Field(
                "choice",
                "Tema",
                (
                    ("balanced", "Equilibrado"),
                    ("offensive", "Ofensivo"),
                    ("defensive", "Defensivo"),
                    ("type-specific", "De un tipo"),
                ),
                default="balanced",
            ),
            "format": Field(
                "choice",
                "Formato",
                (("casual", "Casual"), ("competitive", "Competitivo"), ("tournament", "Torneo")),
                default="casual",
            ),
            "restrictions": Field(
                "text",
                "Restricciones",
                max_length=300,
                help="Lo compone el formulario: tipo, «incluir a…», reglas y texto libre, separados por comas.",
            ),
        },
    ),
    "educational/type-effectiveness": Form(
        title="Aprender de tipos",
        description="Qué es súper eficaz contra qué, con quiz si quieres.",
        group="Aprender",
        icon="◆",
        fields={
            "scenario": Field(
                "choice",
                "Modo",
                (("learning", "Explicación"), ("quiz", "Quiz"), ("battle-analysis", "Análisis de combate")),
                default="learning",
            ),
            "attacking_type": Field("type", "Tipo atacante", help="Elige uno."),
            "defending_types": Field("types", "Tipos defensores", max=2, help="Hasta 2: un Pokémon de tipo doble."),
        },
    ),
}


def _field(prompt_name: str, arg_name: str) -> Field:
    """The schema's field, or a plain ``text`` one for what the schema does not know."""
    form = FORMS.get(prompt_name)
    if form and arg_name in form.fields:
        return form.fields[arg_name]
    return Field("text", arg_name, max_length=TEXT_MAX_CHARS)


def _field_json(name: str, field: Field, required: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"name": name, "label": field.label, "control": field.control, "required": required}
    if field.control in ENUM_CONTROLS:
        out["options"] = [{"value": v, "label": label} for v, label in field.choices()]
    if field.default is not None:
        out["default"] = list(field.default) if isinstance(field.default, tuple) else field.default
    if field.max is not None:
        out["max"] = field.max
    if field.control == "text":
        out["max_length"] = field.max_length or TEXT_MAX_CHARS
    if field.help:
        out["help"] = field.help
    return out


def form_for(prompt: dict[str, Any]) -> dict[str, Any]:
    """The form of one ``list_prompts`` entry, its fields in the server's argument order.

    ``required`` is the server's. An unknown prompt keeps its name and the server's
    description, goes to the "Otros" group and has every argument as ``text``.
    """
    name = prompt["name"]
    form = FORMS.get(name)
    return {
        "title": form.title if form else name,
        "description": form.description if form else prompt.get("description", ""),
        "group": form.group if form else OTHER_GROUP,
        "icon": form.icon if form else None,
        "fields": [_field_json(a["name"], _field(name, a["name"]), bool(a.get("required"))) for a in prompt["arguments"]],
    }


def with_forms(prompts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``list_prompts`` with each prompt's ``form`` added (the existing keys stay as they are)."""
    return [{**p, "form": form_for(p)} for p in prompts]

