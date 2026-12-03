import { useState } from 'react'
import { searchPokemon, type PokemonEntry, type PokemonIndex } from '../../lib/pokemonIndex'
import { Sprite, TypeBadge } from './Sprite'
import { capacity, type ViewField } from './fields'
import styles from './PromptForm.module.css'

export interface PickerActions {
  add: (slug: string) => void
  remove: (slug: string) => void
  clear: () => void
  /** Fill the empty slots (or the single one) at random. */
  random: () => void
  /** Replace one slot picked at random with another. */
  reroll: (slug: string) => void
  fromBox: () => void
}

interface Props {
  field: ViewField
  value: string[]
  rolled: string[]
  index: PokemonIndex
  /** Pokémon in the box, when this field offers "Traer de la Caja de Bill". */
  boxCount: number
  actions: PickerActions
  /** The search box, focused when the form opens. */
  inputRef?: React.Ref<HTMLInputElement>
}

const pad = (n: number) => String(n).padStart(3, '0')

/** Slots plus a search over the index: one slot for `pokemon`, `max` for `team`. */
export default function PokemonPicker({ field, value, rolled, index, boxCount, actions, inputRef }: Props) {
  const [query, setQuery] = useState('')
  const [highlight, setHighlight] = useState(0)
  const single = field.control === 'pokemon'
  const max = capacity(field)
  const full = value.length >= max
  const results = query.trim() && index.status === 'ready' ? searchPokemon(index.list, query) : []
  const entry = (slug: string): PokemonEntry | undefined => index.bySlug.get(slug)

  function add(p: PokemonEntry | undefined) {
    if (!p || value.includes(p.slug) || (!single && full)) return
    actions.add(p.slug)
    setQuery('')
    setHighlight(0)
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === 'ArrowDown' && results.length) {
      e.preventDefault()
      setHighlight((i) => Math.min(i + 1, results.length - 1))
    } else if (e.key === 'ArrowUp' && results.length) {
      e.preventDefault()
      setHighlight((i) => Math.max(i - 1, 0))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      add(results[highlight])
    } else if (e.key === 'Backspace' && !query && value.length) {
      actions.remove(value[value.length - 1])
    } else if (e.key === 'Escape' && query) {
      e.preventDefault()
      setQuery('')
    }
  }

  const slots = Array.from({ length: single ? 1 : max }, (_, i) => value[i])
  const teamTypes = single ? [] : [...new Set(value.flatMap((s) => entry(s)?.types ?? []))]
  const searchId = `search-${field.name}`

  return (
    <div className={styles.picker}>
      <div className={`${styles.slots} ${single ? styles.slotsSingle : ''}`}>
        {slots.map((slug, i) => {
          if (!slug) {
            const next = i === value.length
            return (
              <div key={`empty-${i}`} className={`${styles.slot} ${next ? styles.slotNext : ''}`}>
                {next && <span>＋ {single ? 'Busca abajo' : 'Siguiente'}</span>}
              </div>
            )
          }
          const p = entry(slug)
          const isRolled = rolled.includes(slug)
          return (
            <div key={slug} className={`${styles.slot} ${styles.slotFilled} ${isRolled ? styles.slotRolled : ''}`}>
              {isRolled && (
                <button type="button" className={styles.reroll} title="Otro al azar" aria-label={`Cambiar ${p?.name ?? slug} por otro al azar`} onClick={() => actions.reroll(slug)}>
                  🎲
                </button>
              )}
              <Sprite entry={p} />
              <div className={styles.slotText}>
                <div className={styles.slotName}>{p?.name ?? slug}</div>
                <div className={styles.badges}>{p?.types.map((t) => <TypeBadge key={t} type={t} />)}</div>
              </div>
              <button type="button" className={styles.remove} title="Quitar" aria-label={`Quitar a ${p?.name ?? slug}`} onClick={() => actions.remove(slug)}>
                ×
              </button>
            </div>
          )
        })}
      </div>

      {(!full || single) && (
        <div className={styles.search}>
          <span className={styles.searchIcon} aria-hidden="true">⌕</span>
          <input
            ref={inputRef}
            id={searchId}
            className={styles.searchInput}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value)
              setHighlight(0)
            }}
            onKeyDown={onKeyDown}
            autoComplete="off"
            enterKeyHint="done"
            aria-label={`Buscar Pokémon para ${field.label}`}
            aria-controls={`${searchId}-results`}
            placeholder={single && full ? 'Cambiar Pokémon…' : 'Busca por nombre, #número o tipo («fuego»)'}
          />
          {query.trim() && (
            <div id={`${searchId}-results`} className={styles.results} role="listbox">
              {index.status === 'loading' && <div className={styles.resultNone}>Cargando la Pokédex…</div>}
              {index.status === 'error' && <div className={styles.resultNone}>No se pudo cargar la lista de Pokémon.</div>}
              {index.status === 'ready' && !results.length && (
                <div className={styles.resultNone}>Ningún Pokémon coincide. Prueba con el número (#25) o un tipo.</div>
              )}
              {results.map((p, i) => {
                const taken = value.includes(p.slug)
                return (
                  <button
                    key={p.slug}
                    type="button"
                    role="option"
                    aria-selected={i === highlight}
                    className={`${styles.result} ${i === highlight ? styles.resultActive : ''}`}
                    disabled={taken || (!single && full)}
                    // Move, not enter: results appearing under a still pointer must not steal the highlight.
                    onMouseMove={() => i !== highlight && setHighlight(i)}
                    // Keep the focus in the search box so the next name can be typed right away.
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => add(p)}
                  >
                    <Sprite entry={p} size="sm" />
                    <span className={styles.resultNum}>#{pad(p.dex)}</span>
                    <span className={styles.resultName}>{p.name}</span>
                    <span className={styles.badges}>{p.types.map((t) => <TypeBadge key={t} type={t} />)}</span>
                    <span className={styles.resultAdd}>{taken ? (single ? 'elegido' : 'en el equipo') : single ? 'elegir' : '＋ agregar'}</span>
                  </button>
                )
              })}
            </div>
          )}
        </div>
      )}

      <div className={styles.subrow}>
        {(single || !full) && index.status === 'ready' && (
          <button type="button" className={styles.randomButton} onClick={actions.random}>
            🎲 {single ? (full ? 'Otro al azar' : 'Uno al azar') : value.length ? `Completar al azar (${max - value.length})` : 'Equipo al azar'}
          </button>
        )}
        {field.box && !value.length && boxCount > 0 && (
          <button type="button" className={styles.linkButton} onClick={actions.fromBox}>
            ⬚ Traer de la Caja de Bill ({boxCount})
          </button>
        )}
        {teamTypes.length > 0 && (
          <span className={styles.coverage}>
            Tipos del equipo: {teamTypes.map((t) => <TypeBadge key={t} type={t} />)}
          </span>
        )}
        {!single && value.length > 0 && (
          <button type="button" className={styles.linkButton} onClick={actions.clear}>
            Vaciar
          </button>
        )}
      </div>
    </div>
  )
}
