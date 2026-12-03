import { useArena } from '../../store/useArena'
import { useChat, useSettings } from '../../store/useStore'
import type { Engine } from '../../types'
import styles from './EngineSwitch.module.css'

type Choice = Engine | 'vs'

const SHORT: Record<Choice, string> = { python: 'PY', rust: 'RS', vs: 'VS' }

/**
 * Python | Rust | VS: which engine answers the chat, or both at once in the arena. Drawn only
 * when this visitor may use more than one engine (`/api/engines`).
 */
export default function EngineSwitch() {
  const engines = useSettings((s) => s.engines)
  const view = useSettings((s) => s.view)
  const setView = useSettings((s) => s.setView)
  const engine = useChat((s) => s.engine)
  const setEngine = useChat((s) => s.setEngine)
  // An engine cannot change under a reply that is still streaming.
  const chatBusy = useChat((s) => s.inFlight)
  const arenaBusy = useArena((s) => s.inFlight)
  const busy = chatBusy || arenaBusy

  if (engines.length < 2) return null

  const current: Choice = view === 'arena' ? 'vs' : engine
  const choices: { id: Choice; label: string; title: string }[] = [
    ...engines.map((e) => ({
      id: e.id,
      label: e.label,
      title: `Dexter con el motor ${e.label} (${Object.entries(e.sdk)
        .map(([name, version]) => `${name} ${version}`)
        .join(', ')})`,
    })),
    { id: 'vs', label: 'VS', title: 'La misma pregunta a los dos motores, lado a lado' },
  ]

  function select(choice: Choice) {
    if (choice === current) return
    if (choice === 'vs') {
      setView('arena')
      return
    }
    setView('chat')
    // Each engine has its own sessions: a chat with messages starts over (the toast can undo it).
    setEngine(choice)
  }

  return (
    <div className={styles.switch} role="radiogroup" aria-label="Motor del agente">
      {choices.map((choice) => (
        <button
          key={choice.id}
          type="button"
          role="radio"
          aria-checked={current === choice.id}
          className={styles.option}
          data-choice={choice.id}
          disabled={busy}
          title={choice.title}
          onClick={() => select(choice.id)}
        >
          <span className={styles.full}>{choice.label}</span>
          <span className={styles.short} aria-hidden="true">
            {SHORT[choice.id]}
          </span>
        </button>
      ))}
    </div>
  )
}
