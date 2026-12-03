import { createPortal } from 'react-dom'
import { useEffect, useRef, useState } from 'react'
import type { McpResource, McpTool, SlashPrompt } from '../../types'
import styles from './McpBadgeDropdown.module.css'

type BadgeKind = 'tool' | 'resource' | 'prompt'

// .dropdown's min-width, and the margin kept from the screen's edge.
const DROPDOWN_MIN_WIDTH = 320
const EDGE = 8

interface Props {
  kind: BadgeKind
  items: McpTool[] | McpResource[] | SlashPrompt[]
  loading?: boolean
  /** Prompts only: a prompt with a form opens it in the chat (#95). */
  onSelectPrompt?: (name: string) => void
}

function getLabel(kind: BadgeKind): string {
  return { tool: 'TOOL', resource: 'RESOURCE', prompt: 'PROMPT' }[kind]
}

function getHeaderLabel(kind: BadgeKind, count: number): string {
  const labels: Record<BadgeKind, string> = {
    tool:     'HERRAMIENTAS MCP',
    resource: 'RECURSOS MCP',
    prompt:   'PROMPTS MCP',
  }
  return `${labels[kind]} (${count})`
}

function renderItem(
  kind: BadgeKind,
  item: McpTool | McpResource | SlashPrompt,
  idx: number,
  select?: (name: string) => void,
) {
  if (kind === 'tool') {
    const t = item as McpTool
    return (
      <div key={idx} className={styles.item}>
        <div className={styles.itemName}>
          {t.name}
          {t.ui_resource_uri && <span className={styles.widgetTag}>WIDGET</span>}
        </div>
        {t.description && <div className={styles.itemDesc}>{t.description}</div>}
      </div>
    )
  }
  if (kind === 'resource') {
    const r = item as McpResource
    return (
      <div key={idx} className={styles.item}>
        <div className={styles.itemName}>{r.name || r.uri}</div>
        {r.description && <div className={styles.itemDesc}>{r.description}</div>}
        {r.uri && <div className={styles.itemDesc} style={{ opacity: 0.5 }}>{r.uri}</div>}
      </div>
    )
  }
  // prompt: one with a form is a button that opens it (see McpBadgeDropdown's onSelectPrompt)
  const p = item as SlashPrompt
  if (p.form && select) {
    return (
      <button key={idx} type="button" className={`${styles.item} ${styles.promptItem}`} onClick={() => select(p.name)}>
        <div className={styles.itemName}>
          {p.icon && <span className={styles.promptIcon} aria-hidden="true">{p.icon}</span>}
          {p.title}
          <span className={styles.promptName}>{p.name}</span>
        </div>
        <div className={`${styles.itemDesc} ${styles.promptDesc}`}>{p.desc}</div>
        {p.form.fields.length > 0 && (
          <div className={styles.promptArgs}>
            {p.form.fields.map((f) => (
              <span key={f.name} className={f.required ? styles.argRequired : styles.arg}>
                {f.label}
                {f.required ? '*' : ''}
              </span>
            ))}
          </div>
        )}
      </button>
    )
  }
  return (
    <div key={idx} className={styles.item}>
      <div className={styles.itemName}>{p.name}</div>
      {p.desc && <div className={styles.itemDesc}>{p.desc}</div>}
    </div>
  )
}

export default function McpBadgeDropdown({ kind, items, loading, onSelectPrompt }: Props) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  // The dropdown lives in a portal (outside `ref`): a click in it is not an outside click.
  const dropRef = useRef<HTMLDivElement>(null)
  const [dropPos, setDropPos] = useState<{ top: number; left?: number; right?: number } | null>(null)

  // Compute fixed position when opening
  useEffect(() => {
    if (open && ref.current) {
      const rect = ref.current.getBoundingClientRect()
      // Anchored to the badge's left edge, or to the screen's right edge when it would not fit
      // (the PROMPT badge on a phone).
      const fits = rect.left + DROPDOWN_MIN_WIDTH <= window.innerWidth - EDGE
      setDropPos(fits ? { top: rect.bottom + 4, left: rect.left } : { top: rect.bottom + 4, right: EDGE })
    }
  }, [open])

  // Close on outside click
  useEffect(() => {
    if (!open) return
    function handle(e: MouseEvent) {
      const target = e.target as Node
      if (ref.current && !ref.current.contains(target) && !dropRef.current?.contains(target)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', handle)
    return () => document.removeEventListener('mousedown', handle)
  }, [open])

  const count = items.length

  const dropdown = open && dropPos ? (
    <div
      ref={dropRef}
      className={styles.dropdown}
      style={{ position: 'fixed', top: dropPos.top, left: dropPos.left, right: dropPos.right }}
    >
      <div className={`${styles.header} ${styles[kind]}`}>
        {loading ? '...' : getHeaderLabel(kind, count)}
      </div>
      {loading ? (
        <div className={styles.loading}>CARGANDO...</div>
      ) : count === 0 ? (
        <div className={styles.empty}>Sin datos</div>
      ) : (
        items.map((item, idx) =>
          renderItem(
            kind,
            item,
            idx,
            onSelectPrompt &&
              ((name) => {
                setOpen(false)
                onSelectPrompt(name)
              }),
          ),
        )
      )}
    </div>
  ) : null

  return (
    <div className={styles.wrapper} ref={ref}>
      <button
        className={`${styles.badge} ${styles[kind]} ${open ? styles.active : ''}`}
        onClick={() => setOpen((v) => !v)}
        title={`Ver ${getLabel(kind)}s del servidor MCP`}
      >
        {getLabel(kind)}
        {!loading && count > 0 && (
          <span className={styles.count}>({count})</span>
        )}
      </button>
      {dropdown && createPortal(dropdown, document.body)}
    </div>
  )
}
