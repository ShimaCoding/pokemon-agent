import { useSyncExternalStore } from 'react'
import { authHeaders } from './api'
import { normalize, typeFromText } from './pokemonTypes'

/** One entry of `GET /api/pokemon/index` (backend/pokemon_index.py). */
export interface PokemonEntry {
  /** PokeAPI `pokemon` id: the sprite's. */
  id: number
  /** National Pokédex number (a regional form shares its species'). */
  dex: number
  slug: string
  name: string
  types: string[]
}

export interface PokemonIndex {
  status: 'loading' | 'ready' | 'error'
  list: PokemonEntry[]
  bySlug: Map<string, PokemonEntry>
  byId: Map<number, PokemonEntry>
}

// Normalized names, built once with the index: every keystroke searches ~1 100 entries.
const searchKeys = new WeakMap<PokemonEntry, string>()

let state: PokemonIndex = { status: 'loading', list: [], bySlug: new Map(), byId: new Map() }
let pending: Promise<void> | null = null
const listeners = new Set<() => void>()

function publish(next: PokemonIndex) {
  state = next
  listeners.forEach((l) => l())
}

/** Fetches the index once per page load; a failure can be retried by the next caller. */
export function loadPokemonIndex(): Promise<void> {
  if (state.status === 'ready') return Promise.resolve()
  if (!pending) {
    if (state.status === 'error') publish({ ...state, status: 'loading' })
    pending = (async () => {
      try {
        const res = await fetch('/api/pokemon/index', { headers: authHeaders() })
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        const { pokemon } = (await res.json()) as { pokemon: PokemonEntry[] }
        for (const p of pokemon) searchKeys.set(p, normalize(p.name))
        publish({
          status: 'ready',
          list: pokemon,
          bySlug: new Map(pokemon.map((p) => [p.slug, p])),
          byId: new Map(pokemon.map((p) => [p.id, p])),
        })
      } catch {
        publish({ ...state, status: 'error' })
      } finally {
        pending = null
      }
    })()
  }
  return pending
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  void loadPokemonIndex()
  return () => listeners.delete(listener)
}

export function usePokemonIndex(): PokemonIndex {
  return useSyncExternalStore(subscribe, () => state)
}

const DEX_RESULTS = 8
const TYPE_RESULTS = 12
const NAME_RESULTS = 8

/**
 * The picker's search: "#25" or digits → Pokédex numbers starting with them; a type name
 * ("fuego", "fire") → Pokémon of that type; else names or slugs starting with the text,
 * then containing it.
 */
export function searchPokemon(list: PokemonEntry[], query: string): PokemonEntry[] {
  const q = normalize(query)
  if (!q) return []
  const digits = q.replace(/^#/, '')
  if (/^\d+$/.test(digits)) return list.filter((p) => String(p.dex).startsWith(digits)).slice(0, DEX_RESULTS)
  const type = typeFromText(q)
  if (type) return list.filter((p) => p.types.includes(type)).slice(0, TYPE_RESULTS)
  const key = (p: PokemonEntry) => searchKeys.get(p) ?? normalize(p.name)
  const starts = list.filter((p) => key(p).startsWith(q) || p.slug.startsWith(q))
  if (starts.length >= NAME_RESULTS) return starts.slice(0, NAME_RESULTS)
  const seen = new Set(starts)
  const contains = list.filter((p) => !seen.has(p) && (key(p).includes(q) || p.slug.includes(q)))
  return [...starts, ...contains].slice(0, NAME_RESULTS)
}

export function spriteUrl(id: number): string {
  return `https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/${id}.png`
}

/** A slug's display name, or the slug itself while the index loads. */
export function pokemonName(index: PokemonIndex, slug: string): string {
  return index.bySlug.get(slug)?.name ?? slug
}
