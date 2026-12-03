import { useState } from 'react'
import { flushSync } from 'react-dom'
import { sendChatMessage } from '../../hooks/useAgentStream'
import { useMediaQuery } from '../../hooks/useMediaQuery'
import { useChat, useSettings } from '../../store/useStore'
import type { SlashPrompt } from '../../types'
import { randomSuggestions } from './suggestions'
import { useMessageInput } from './useMessageInput'
import styles from './Welcome.module.css'

/**
 * Send the first message and let the typed question fly into the first "TÚ"
 * bubble: both share `view-transition-name: dexter-query`; the rest of the
 * choreography lives in global.css.
 */
function sendWithTransition(query: string) {
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  if (typeof document.startViewTransition !== 'function' || reduceMotion) {
    void sendChatMessage(query)
    return
  }
  // The new snapshot must already show the chat, so render synchronously.
  document.startViewTransition(() => flushSync(() => void sendChatMessage(query)))
}

/** The MCP prompts as cards, by group (Batalla, Aprender, then the rest): each opens its form. */
function PromptCards() {
  const prompts = useSettings((s) => s.prompts)
  const openPromptForm = useChat((s) => s.openPromptForm)
  const withForms = prompts.filter((p) => p.form)
  if (!withForms.length) return null
  const groups = [...new Set(withForms.map((p) => p.group))]
  const byGroup = (g: string): SlashPrompt[] => withForms.filter((p) => p.group === g)

  return (
    <>
      {groups.map((g) => (
        <section key={g} className={styles.promptGroup} aria-label={`Prompts · ${g}`}>
          <h2 className={styles.sectionLabel}>── PROMPTS · {g.toUpperCase()} ──</h2>
          <div className={styles.cards}>
            {byGroup(g).map((p) => (
              <button key={p.name} type="button" className={styles.card} onClick={() => openPromptForm(p.name)}>
                <span className={styles.cardTitle}>
                  {p.icon && <span className={styles.cardIcon} aria-hidden="true">{p.icon}</span>}
                  {p.title}
                </span>
                <span className={styles.cardDesc}>{p.desc}</span>
                <span className={styles.cardName}>{p.name}</span>
              </button>
            ))}
          </div>
        </section>
      ))}
    </>
  )
}

export default function Welcome() {
  const hasForms = useSettings((s) => s.prompts.some((p) => p.form))
  const [hover, setHover] = useState(0)
  // Picked once per mount, so every page load shows different examples.
  const [suggestions] = useState(randomSuggestions)
  const { inFlight, rateLimitSeconds, canSend, submit, slashMenu, inputRef, inputProps } = useMessageInput({
    onSend: sendWithTransition,
    keepValueOnSend: true,
    slashPlacement: 'below',
  })
  // On touch screens the keyboard should only open when the user taps the box.
  const touch = useMediaQuery('(pointer: coarse)')

  return (
    <section className={styles.welcome}>
      {/* The whole box is the input: a click anywhere puts the cursor in it. */}
      <div className={styles.dialog} onClick={() => inputRef.current?.focus()}>
        {slashMenu}
        <p className={styles.line}>¡Hola, entrenador! Soy DEXTER, la Pokédex del Profesor Oak.</p>
        <p className={styles.line}>
          Pregúntame lo que quieras. Consultaré el servidor MCP y juzgaré tu pregunta con rigor científico.
        </p>
        <form
          className={styles.inputRow}
          onSubmit={(e) => {
            e.preventDefault()
            submit()
          }}
        >
          <span className={styles.prompt} aria-hidden="true">▶</span>
          <textarea
            {...inputProps}
            className={styles.input}
            placeholder="Escribe aquí tu pregunta…"
            aria-label="Mensaje para Dexter"
            autoFocus={!touch}
          />
          <button className={styles.more} type="submit" disabled={!canSend} aria-label="Enviar">
            ▼
          </button>
        </form>
        {rateLimitSeconds > 0 ? (
          <p className={styles.status} role="status">⚡ Límite de consultas · espera {rateLimitSeconds}s</p>
        ) : (
          inFlight && <p className={styles.status}>█ pensando…</p>
        )}
      </div>
      <nav className={styles.menu} aria-label="Ejemplos">
        {suggestions.map((s, i) => (
          <button
            key={s.title}
            className={styles.option}
            onMouseEnter={() => setHover(i)}
            onFocus={() => setHover(i)}
            onClick={() => sendWithTransition(s.prompt)}
          >
            <span className={styles.cursor}>{hover === i ? '▶' : ''}</span>
            <span className={styles.optionTitle}>{s.title}</span>
            <span className={styles.optionPrompt}>{s.prompt}</span>
          </button>
        ))}
      </nav>
      <PromptCards />
      {!hasForms && <p className={styles.hint}>Escribe / en el cuadro para usar los prompts del servidor MCP.</p>}
    </section>
  )
}
