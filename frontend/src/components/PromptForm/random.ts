import type { PokemonEntry } from '../../lib/pokemonIndex'
import { TYPE_SLUGS } from '../../lib/pokemonTypes'

// Random picks are the form's, never the model's: the names end up in the sent sentence,
// so GroundedPokemonNames accepts them. Over the whole index, legendaries included.

function shuffle<T>(items: T[]): T[] {
  const a = [...items]
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[a[i], a[j]] = [a[j], a[i]]
  }
  return a
}

/** `n` distinct slugs, none in `exclude` (every Pokémon already in the form). */
export function randomPokemon(list: PokemonEntry[], exclude: Iterable<string>, n: number): string[] {
  if (n <= 0) return []
  const taken = new Set(exclude)
  const out: string[] = []
  // Rejection sampling: the index has ~1 100 entries and a form holds at most 12.
  for (let tries = 0; out.length < n && tries < n * 50; tries++) {
    const p = list[Math.floor(Math.random() * list.length)]
    if (p && !taken.has(p.slug)) {
      taken.add(p.slug)
      out.push(p.slug)
    }
  }
  return out
}

/** 1 type, or 1..max for a multi-type field. */
export function randomTypes(max: number): string[] {
  const n = max <= 1 ? 1 : 1 + Math.floor(Math.random() * max)
  return shuffle(TYPE_SLUGS).slice(0, n)
}
