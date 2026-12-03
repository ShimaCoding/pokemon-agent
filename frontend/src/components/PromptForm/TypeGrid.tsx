import { TYPES, TYPE_SLUGS, typeColor } from '../../lib/pokemonTypes'
import type { ViewField } from './fields'
import { randomTypes } from './random'
import styles from './PromptForm.module.css'

/** The 18 types: one (`type`, a second click clears it) or up to `max` (`types`). */
export default function TypeGrid({ field, value, onChange }: { field: ViewField; value: string[]; onChange: (v: string[]) => void }) {
  const multi = field.control === 'types'
  const max = multi ? (field.max ?? TYPE_SLUGS.length) : 1
  const options = field.options?.length ? field.options.map((o) => o.value) : TYPE_SLUGS

  function pick(t: string) {
    if (value.includes(t)) onChange(value.filter((x) => x !== t))
    else onChange(multi ? [...value, t] : [t])
  }

  return (
    <>
      <div className={styles.subrow}>
        <button type="button" className={styles.randomButton} onClick={() => onChange(randomTypes(max))}>
          🎲 {multi ? 'Tipos al azar' : 'Tipo al azar'}
        </button>
      </div>
      <div className={styles.typeGrid} role="group" aria-label={field.label}>
        {options.map((t) => {
          const on = value.includes(t)
          return (
            <button
              key={t}
              type="button"
              className={styles.typeButton}
              style={{ '--c': typeColor(t) } as React.CSSProperties}
              aria-pressed={on}
              disabled={multi && !on && value.length >= max}
              onClick={() => pick(t)}
            >
              {TYPES[t]?.label ?? t}
            </button>
          )
        })}
      </div>
    </>
  )
}
