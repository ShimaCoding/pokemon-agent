import type { AssistantMessage, DoneEvent, Engine } from '../../types'
import { formatMs } from '../Trace/steps'

/** One line of the scoreboard: the same measure for each engine, and who did better. */
export interface MetricRow {
  label: string
  hint: string
  values: Record<Engine, string>
  detail: Record<Engine, string>
  /** The engine with the lower value; absent on a tie or while one is missing. */
  best?: Engine
}

interface Metric {
  label: string
  hint: string
  read: (done: DoneEvent) => number | null | undefined
  format: (value: number) => string
  detail?: (done: DoneEvent) => string
  /** Lower is better and worth marking (a count of tools is not a race). */
  ranked: boolean
}

const count = (value: number) => value.toLocaleString('es')

const METRICS: Metric[] = [
  {
    label: '1er token',
    hint: 'Tiempo hasta la primera palabra de la respuesta, medido en el servidor desde que llegó la consulta',
    read: (d) => d.ttft_ms,
    format: formatMs,
    ranked: true,
  },
  {
    label: 'Total',
    hint: 'Tiempo hasta terminar la respuesta, medido en el servidor desde que llegó la consulta',
    read: (d) => d.elapsed_ms,
    format: formatMs,
    ranked: true,
  },
  {
    label: 'Tokens',
    hint: 'Tokens de toda la consulta (entrada + salida)',
    read: (d) => d.total_tokens,
    format: count,
    detail: (d) =>
      [
        `↑${count(d.input_tokens ?? 0)} entrada`,
        d.cached_tokens ? `⚡${count(d.cached_tokens)} desde caché` : null,
        `↓${count(d.output_tokens ?? 0)} salida`,
      ]
        .filter(Boolean)
        .join(' · '),
    ranked: true,
  },
  {
    label: 'Llamadas LLM',
    hint: 'Llamadas al modelo (reintentos y fallbacks incluidos)',
    read: (d) => d.llm_calls,
    format: count,
    ranked: false,
  },
  {
    label: 'Tools',
    hint: 'Llamadas a herramientas',
    read: (d) => d.total_tool_calls,
    format: count,
    ranked: false,
  },
]

/** `groq/openai/gpt-oss-120b` → `gpt-oss-120b`; a fallback shows every model tried, in order. */
export function modelLabel(done: DoneEvent): string {
  const names = done.models_tried.map((model) => model.split('/').pop() ?? model)
  return names.length ? names.join(' → ') : '—'
}

const PENDING = '…'
const MISSING = '—'

/** The scoreboard of a turn: a value per engine as each reply finishes. */
export function scoreboard(replies: Record<Engine, AssistantMessage>): MetricRow[] {
  const cell = (engine: Engine, read: (done: DoneEvent) => string): string => {
    const reply = replies[engine]
    if (reply.status === 'streaming') return PENDING
    return reply.done ? read(reply.done) : MISSING
  }
  const rows = METRICS.map((metric): MetricRow => {
    const number = (engine: Engine) => {
      const reply = replies[engine]
      // A failed reply did not win anything.
      return reply.status === 'done' && reply.done ? metric.read(reply.done) : null
    }
    const [python, rust] = [number('python'), number('rust')]
    const best =
      metric.ranked && python != null && rust != null && python !== rust
        ? python < rust
          ? 'python'
          : 'rust'
        : undefined
    const value = (engine: Engine) =>
      cell(engine, (done) => {
        const read = metric.read(done)
        return read == null ? MISSING : metric.format(read)
      })
    const detail = (engine: Engine) => (replies[engine].done && metric.detail ? metric.detail(replies[engine].done!) : '')
    return {
      label: metric.label,
      hint: metric.hint,
      values: { python: value('python'), rust: value('rust') },
      detail: { python: detail('python'), rust: detail('rust') },
      best,
    }
  })
  rows.push({
    label: 'Modelo',
    hint: 'Modelo que respondió; con fallback, los que se probaron en orden',
    values: { python: cell('python', modelLabel), rust: cell('rust', modelLabel) },
    detail: { python: '', rust: '' },
  })
  return rows
}

/** What a lane is doing, for its header. */
export function laneStatus(reply: AssistantMessage | undefined): { text: string; tone: 'idle' | 'live' | 'done' | 'error' } {
  if (!reply) return { text: 'en espera', tone: 'idle' }
  if (reply.status === 'streaming') {
    return { text: reply.parts.some((p) => p.kind === 'text') ? 'escribiendo…' : 'pensando…', tone: 'live' }
  }
  if (reply.status === 'error') return { text: 'falló', tone: 'error' }
  return { text: reply.done ? formatMs(reply.done.elapsed_ms) : 'listo', tone: 'done' }
}
