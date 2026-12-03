import { useCallback, useEffect, useRef, useState } from 'react'
import { normalize } from '../../lib/pokemonTypes'
import { useSettings } from '../../store/useStore'
import type { SlashPrompt } from '../../types'
import styles from './SlashMenu.module.css'

interface Props {
  filter: string
  /** Open above the input (bottom bar) or below it (welcome dialog). */
  placement?: 'above' | 'below'
  onSelect: (prompt: SlashPrompt) => void
  onClose: () => void
}

/** Remount with `key={filter}` to reset the selection when the filter changes. */
export default function SlashMenu({ filter, placement = 'above', onSelect, onClose }: Props) {
  const prompts = useSettings((s) => s.prompts)
  const [selected, setSelected] = useState(0)
  const containerRef = useRef<HTMLDivElement>(null)

  const needle = normalize(filter)
  const filtered: SlashPrompt[] = needle
    ? prompts.filter((p) => normalize([p.name, p.title, p.desc, p.template ?? ''].join(' ')).includes(needle))
    : prompts

  const onKeyDown = useCallback(
    (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        onClose()
        return
      }
      if (!filtered.length) return
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        setSelected((i) => Math.min(i + 1, filtered.length - 1))
      } else if (e.key === 'ArrowUp') {
        e.preventDefault()
        setSelected((i) => Math.max(i - 1, 0))
      } else if (e.key === 'Enter' || e.key === 'Tab') {
        e.preventDefault()
        const item = filtered[selected]
        if (item) onSelect(item)
      }
    },
    [filtered, selected, onSelect, onClose],
  )

  useEffect(() => {
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onKeyDown])

  useEffect(() => {
    function onMouseDown(e: MouseEvent) {
      if (!containerRef.current?.contains(e.target as Node)) onClose()
    }
    document.addEventListener('mousedown', onMouseDown)
    return () => document.removeEventListener('mousedown', onMouseDown)
  }, [onClose])

  if (!filtered.length) return null

  return (
    <div ref={containerRef} className={`${styles.slashMenu} ${placement === 'below' ? styles.below : ''}`} role="listbox" aria-label="Prompts MCP">
      {filtered.map((p, i) => (
        <div key={`${p.group}-${p.name}`}>
          {(i === 0 || filtered[i - 1].group !== p.group) && <div className={styles.groupHeader}>── {p.group} ──</div>}
          <button
            role="option"
            aria-selected={i === selected}
            className={`${styles.slashItem} ${i === selected ? styles.selected : ''}`}
            onMouseEnter={() => setSelected(i)}
            onClick={() => onSelect(p)}
          >
            <span className={styles.slashItemName}>
              {p.icon && <span className={styles.icon} aria-hidden="true">{p.icon}</span>}
              {p.title}
              {p.isMcp && <span className={styles.mcpBadge}>MCP</span>}
            </span>
            <span className={styles.slashItemDesc}>{p.desc}</span>
            {p.form && p.form.fields.length > 0 && (
              <span className={styles.args}>
                {p.form.fields.map((f) => (
                  <span key={f.name} className={f.required ? styles.argRequired : styles.arg}>
                    {f.label}
                    {f.required ? '*' : ''}
                  </span>
                ))}
              </span>
            )}
          </button>
        </div>
      ))}
    </div>
  )
}
