import { useEffect, useMemo, useRef, useState } from 'react'
import { sendArenaMessage } from '../../hooks/useArenaStream'
import { useMediaQuery } from '../../hooks/useMediaQuery'
import { ENGINES, useArena, type ArenaTurn } from '../../store/useArena'
import { useSettings } from '../../store/useStore'
import type { Engine, EngineInfo } from '../../types'
import { ChatActionsContext, type ChatActions } from '../Chat/chatActions'
import Composer, { type ComposerTarget } from '../Chat/Composer'
import { AssistantReply } from '../Chat/MessageItem'
import { laneStatus, scoreboard } from './metrics'
import styles from './ArenaView.module.css'

// Follow the streams only while the reader is already near the bottom.
const STICK_THRESHOLD_PX = 120
// Below this width two lanes are narrower than a phone: one lane at a time, chosen by tabs.
const TABS_QUERY = '(max-width: 899px)'

const ENGINE_NAMES: Record<Engine, string> = { python: 'PYTHON', rust: 'RUST' }

function sdkLabel(info: EngineInfo | undefined): string {
  if (!info) return ''
  return Object.entries(info.sdk)
    .map(([name, version]) => `${name} ${version}`)
    .join(' · ')
}

function send(query: string) {
  void sendArenaMessage(query)
}

/** The two lane headers; on a narrow screen they are the tabs that choose the lane shown. */
function LaneHeaders({
  tabs,
  active,
  onSelect,
  last,
}: {
  tabs: boolean
  active: Engine
  onSelect: (engine: Engine) => void
  last: ArenaTurn | undefined
}) {
  const engines = useSettings((s) => s.engines)
  return (
    <div className={styles.headers} role={tabs ? 'tablist' : undefined} aria-label={tabs ? 'Motor' : undefined}>
      {ENGINES.map((engine) => {
        const status = laneStatus(last?.replies[engine])
        const won = last?.firstDone === engine
        const content = (
          <>
            <span className={styles.engineName}>{ENGINE_NAMES[engine]}</span>
            <span className={styles.sdk}>{sdkLabel(engines.find((e) => e.id === engine))}</span>
            <span className={styles.status} data-tone={status.tone}>
              {status.tone === 'live' && <span className={styles.pulse} aria-hidden="true">█ </span>}
              {status.text}
              {won && <span className={styles.first}> · 1º</span>}
            </span>
          </>
        )
        return tabs ? (
          <button
            key={engine}
            type="button"
            role="tab"
            aria-selected={active === engine}
            className={styles.header}
            data-engine={engine}
            onClick={() => onSelect(engine)}
          >
            {content}
          </button>
        ) : (
          <div key={engine} className={styles.header} data-engine={engine}>
            {content}
          </div>
        )
      })}
    </div>
  )
}

function Scoreboard({ turn }: { turn: ArenaTurn }) {
  const rows = scoreboard(turn.replies)
  return (
    <table className={styles.scoreboard}>
      <caption className={styles.caption}>
        {turn.firstDone ? `Terminó primero: ${ENGINE_NAMES[turn.firstDone]}` : 'Marcador'}
      </caption>
      <thead>
        <tr>
          <th scope="col" />
          {ENGINES.map((engine) => (
            <th key={engine} scope="col" data-engine={engine}>
              {ENGINE_NAMES[engine]}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.label}>
            <th scope="row" title={row.hint}>
              {row.label}
            </th>
            {ENGINES.map((engine) => (
              <td key={engine} data-best={row.best === engine} title={row.detail[engine] || undefined}>
                {row.values[engine]}
                {row.best === engine && <span className={styles.bestMark} aria-label="mejor"> ◀</span>}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function Turn({ turn, tabs, active }: { turn: ArenaTurn; tabs: boolean; active: Engine }) {
  return (
    <section className={styles.turn}>
      <div className={styles.userRow}>
        <div className={styles.user}>
          <span className={styles.userLabel}>TÚ · A LOS DOS MOTORES</span>
          <p className={styles.userText}>{turn.query}</p>
        </div>
      </div>
      <div className={styles.lanes}>
        {ENGINES.map((engine) => {
          // Kept mounted while hidden: a widget laid out with `display: none` measures 0.
          const hidden = tabs && engine !== active
          return (
            <div key={engine} className={styles.lane} data-engine={engine} data-hidden={hidden} inert={hidden}>
              <AssistantReply message={turn.replies[engine]} />
            </div>
          )
        })}
      </div>
      <Scoreboard turn={turn} />
    </section>
  )
}

function Intro() {
  return (
    <div className={styles.intro}>
      <h1 className={styles.introTitle}>PYTHON VS RUST</h1>
      <p>
        La misma pregunta va a los dos motores a la vez: Dexter sobre Strands para Python y Dexter sobre Strands para
        Rust. Mismo prompt, mismos modelos, mismas herramientas MCP.
      </p>
      <p>Cada carril es una conversación propia y el marcador compara cada turno.</p>
      <p className={styles.introNote}>
        El motor Rust todavía no tiene a Bill (la caja), ni los formularios de prompts: esos siguen en el chat normal.
      </p>
    </div>
  )
}

/** The arena ("VS"): one question, two engines, two replies streaming side by side. */
export default function ArenaView() {
  const turns = useArena((s) => s.turns)
  const inFlight = useArena((s) => s.inFlight)
  const reset = useArena((s) => s.reset)
  const tabs = useMediaQuery(TABS_QUERY)
  const [active, setActive] = useState<Engine>('python')
  const scrollRef = useRef<HTMLDivElement>(null)
  const stickRef = useRef(true)

  function onScroll() {
    const el = scrollRef.current
    if (!el) return
    stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < STICK_THRESHOLD_PX
  }

  // Any delta of either lane may grow the page.
  useEffect(() => {
    const el = scrollRef.current
    if (el && stickRef.current && turns.length > 0) el.scrollTop = el.scrollHeight
  })

  // A new question always jumps to the bottom.
  const lastTurnId = turns[turns.length - 1]?.id
  useEffect(() => {
    stickRef.current = true
  }, [lastTurnId])

  const actions = useMemo<ChatActions>(
    () => ({
      sendMessage: send,
      setFeedback: (messageId, value) => useArena.getState().setFeedback(messageId, value),
    }),
    [],
  )
  const target = useMemo<ComposerTarget>(
    () => ({
      onSend: send,
      onNew: reset,
      busy: inFlight,
      placeholder: 'Pregunta a los dos motores a la vez…',
      compactPlaceholder: 'Pregunta a ambos…',
      label: 'Mensaje para los dos motores',
    }),
    [inFlight, reset],
  )

  return (
    <ChatActionsContext.Provider value={actions}>
      <main className={styles.view}>
        <LaneHeaders tabs={tabs} active={active} onSelect={setActive} last={turns[turns.length - 1]} />
        <div ref={scrollRef} className={styles.scroll} onScroll={onScroll}>
          <div className={`${styles.column} ${turns.length === 0 ? styles.empty : ''}`}>
            {turns.length === 0 ? (
              <Intro />
            ) : (
              turns.map((turn) => <Turn key={turn.id} turn={turn} tabs={tabs} active={active} />)
            )}
          </div>
        </div>
        <Composer target={target} />
      </main>
    </ChatActionsContext.Provider>
  )
}
