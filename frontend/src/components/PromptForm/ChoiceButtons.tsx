import type { ViewField } from './fields'
import styles from './PromptForm.module.css'

/** `choice`: one value, the server's default preselected. */
export function ChoiceButtons({ field, value, onChange }: { field: ViewField; value: string; onChange: (v: string) => void }) {
  return (
    <div className={styles.choices} role="radiogroup" aria-label={field.label}>
      {field.options?.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={value === o.value}
          className={styles.chip}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

/** `multi`: any subset. */
export function ChipToggle({ field, value, onChange }: { field: ViewField; value: string[]; onChange: (v: string[]) => void }) {
  const toggle = (v: string) => onChange(value.includes(v) ? value.filter((x) => x !== v) : [...value, v])
  return (
    <div className={styles.choices} role="group" aria-label={field.label}>
      {field.options?.map((o) => {
        const on = value.includes(o.value)
        return (
          <button key={o.value} type="button" aria-pressed={on} className={`${styles.chip} ${styles.chipSmall}`} onClick={() => toggle(o.value)}>
            {on ? '✓ ' : ''}
            {o.label}
          </button>
        )
      })}
    </div>
  )
}
