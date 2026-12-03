// The 18 types: Spanish label and badge colour (the mockup's, from diseno/prompts-interactivos),
// in PokeAPI's order, the same as backend/prompt_forms.py::TYPES.

export const TYPES: Record<string, { label: string; color: string }> = {
  normal: { label: 'Normal', color: '#a8a878' },
  fire: { label: 'Fuego', color: '#f08030' },
  water: { label: 'Agua', color: '#6890f0' },
  grass: { label: 'Planta', color: '#78c850' },
  electric: { label: 'Eléctrico', color: '#f8d030' },
  ice: { label: 'Hielo', color: '#98d8d8' },
  fighting: { label: 'Lucha', color: '#c03028' },
  poison: { label: 'Veneno', color: '#a040a0' },
  ground: { label: 'Tierra', color: '#e0c068' },
  flying: { label: 'Volador', color: '#a890f0' },
  psychic: { label: 'Psíquico', color: '#f85888' },
  bug: { label: 'Bicho', color: '#a8b820' },
  rock: { label: 'Roca', color: '#b8a038' },
  ghost: { label: 'Fantasma', color: '#705898' },
  dragon: { label: 'Dragón', color: '#7038f8' },
  dark: { label: 'Siniestro', color: '#705848' },
  steel: { label: 'Acero', color: '#b8b8d0' },
  fairy: { label: 'Hada', color: '#ee99ac' },
}

export const TYPE_SLUGS = Object.keys(TYPES)

const FALLBACK_COLOR = '#888888'

export function typeLabel(slug: string): string {
  return TYPES[slug]?.label ?? slug
}

export function typeColor(slug: string | undefined): string {
  return (slug && TYPES[slug]?.color) || FALLBACK_COLOR
}

/** Lowercase without accents: "Eléctrico" → "electrico". */
export function normalize(text: string): string {
  return text.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').trim()
}

// "fuego", "fire", "electrico" → slug.
const ALIASES: Record<string, string> = Object.fromEntries(
  TYPE_SLUGS.flatMap((slug) => [
    [slug, slug],
    [normalize(TYPES[slug].label), slug],
  ]),
)

/** The type a search text names (Spanish or English, any accents), or null. */
export function typeFromText(text: string): string | null {
  return ALIASES[normalize(text)] ?? null
}
