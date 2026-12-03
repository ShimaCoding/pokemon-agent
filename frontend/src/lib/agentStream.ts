import type { Engine, SentPrompt, SseEvent } from '../types'
import { authHeaders } from './api'

/** One run of the agent: what `POST /api/agent/run` takes. */
export interface RunRequest {
  query: string
  conversationId: string
  trainerId?: string
  prompt?: Pick<SentPrompt, 'name' | 'arguments'>
  /** Absent or `python`: the backend's own engine. */
  engine?: Engine
}

export type RunOutcome = { kind: 'finished' } | { kind: 'rate_limited'; retryAfter: number }

/** Parse an SSE body (`data: <json>\n\n` frames) into events. */
async function* readEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<SseEvent> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const frames = buffer.split('\n\n')
    buffer = frames.pop() ?? ''
    for (const frame of frames) {
      const line = frame.trim()
      if (!line.startsWith('data:')) continue
      try {
        yield JSON.parse(line.slice(5).trim()) as SseEvent
      } catch {
        /* skip malformed frame */
      }
    }
  }
}

/**
 * Run the agent once and hand each SSE event to `onEvent`, in order. Knows no store, so
 * the chat and both lanes of the arena stream through it. Throws on an HTTP or network
 * failure (the message is the backend's `detail` when it sent one); a 429 is an outcome.
 */
export async function runAgentStream(request: RunRequest, onEvent: (event: SseEvent) => void): Promise<RunOutcome> {
  const { prompt, engine } = request
  const res = await fetch('/api/agent/run', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify({
      query: request.query,
      conversation_id: request.conversationId,
      ...(request.trainerId ? { trainer_id: request.trainerId } : {}),
      ...(prompt ? { prompt: { name: prompt.name, arguments: prompt.arguments } } : {}),
      // Only a non-default engine is named, so the request stays what an older backend accepts.
      ...(engine && engine !== 'python' ? { engine } : {}),
    }),
  })

  if (res.status === 429) {
    return { kind: 'rate_limited', retryAfter: Number(res.headers.get('Retry-After')) || 60 }
  }
  if (!res.ok || !res.body) {
    let detail = `HTTP ${res.status}`
    try {
      const body = (await res.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') detail = body.detail
    } catch {
      /* not JSON */
    }
    throw new Error(detail)
  }
  for await (const event of readEvents(res.body)) onEvent(event)
  return { kind: 'finished' }
}
