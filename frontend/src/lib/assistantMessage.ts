import type { AssistantMessage, DoneEvent, Engine, SseEvent, TraceEvent, UiResourceEvent } from '../types'

/**
 * How a reply grows while it streams. Pure functions over one message, shared by the chat
 * store and the arena store (two replies to the same question, one per engine).
 */

export function emptyReply(id: string, engine?: Engine): AssistantMessage {
  return { id, role: 'assistant', parts: [], traces: [], status: 'streaming', ...(engine ? { engine } : {}) }
}

export function appendText(m: AssistantMessage, delta: string): AssistantMessage {
  const last = m.parts[m.parts.length - 1]
  const parts =
    last?.kind === 'text'
      ? [...m.parts.slice(0, -1), { kind: 'text' as const, text: last.text + delta }]
      : [...m.parts, { kind: 'text' as const, text: delta }]
  return { ...m, parts }
}

export function addWidget(m: AssistantMessage, event: UiResourceEvent): AssistantMessage {
  return { ...m, parts: [...m.parts, { kind: 'widget', event }] }
}

export function addTrace(m: AssistantMessage, event: TraceEvent): AssistantMessage {
  return { ...m, traces: [...m.traces, event] }
}

export function failReply(m: AssistantMessage, error: string): AssistantMessage {
  return { ...m, status: 'error', error }
}

/** The stream ended: a reply that failed stays failed. */
export function finishReply(m: AssistantMessage, done: DoneEvent | undefined): AssistantMessage {
  return { ...m, status: m.status === 'error' ? 'error' : 'done', done: done ?? m.done }
}

/** A reply cut by a reload cannot resume; it is kept as an error. */
export function interrupted(m: AssistantMessage): AssistantMessage {
  return m.status === 'streaming' ? failReply(m, 'Respuesta interrumpida.') : m
}

/** One SSE event applied to the reply it belongs to (`done` is kept for `finishReply`). */
export function applyEvent(m: AssistantMessage, event: SseEvent): AssistantMessage {
  switch (event.type) {
    case 'text':
      return appendText(m, event.delta)
    case 'ui_resource':
      return addWidget(m, event)
    case 'agent_init':
    case 'llm_call':
    case 'model_attempt':
    case 'tool_call':
    case 'tool_result':
      return addTrace(m, event)
    case 'error':
      return failReply(m, event.message ?? 'Error del agente.')
    default:
      return m
  }
}
