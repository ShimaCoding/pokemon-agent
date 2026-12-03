import { runAgentStream } from '../lib/agentStream'
import { trainerId } from '../lib/trainer'
import { useChat } from '../store/useStore'
import type { DoneEvent, SentPrompt } from '../types'

export const MAX_QUERY_LENGTH = 500

// Module-level guard: blocks a second run even before React re-renders with inFlight=true.
let running = false
let rateLimitTimer: ReturnType<typeof setInterval> | null = null

/** The backend's rate limit is per visitor, so the countdown blocks the chat and the arena alike. */
export function startRateLimitCountdown(seconds: number) {
  const chat = useChat.getState()
  chat.setRateLimitSeconds(seconds)
  if (rateLimitTimer) clearInterval(rateLimitTimer)
  rateLimitTimer = setInterval(() => {
    useChat.getState().setRateLimitSeconds((s) => {
      if (s <= 1 && rateLimitTimer) {
        clearInterval(rateLimitTimer)
        rateLimitTimer = null
      }
      return Math.max(0, s - 1)
    })
  }, 1000)
}

export function rateLimitMessage(retryAfter: number): string {
  return `Demasiadas consultas seguidas. Espera ${retryAfter} s y vuelve a intentarlo.`
}

interface SendOptions {
  /** A prompt form's structured prompt: sent as `prompt`, the query stays the readable sentence. */
  prompt?: SentPrompt
  /** The form that sent it: marked "sent" once the message actually goes out. */
  formId?: string
}

/**
 * Send a message in the current conversation and stream the reply into the
 * chat store. Also used by widgets (`app.sendMessage`) and prompt forms.
 */
export async function sendChatMessage(rawQuery: string, { prompt, formId }: SendOptions = {}): Promise<void> {
  const query = rawQuery.trim()
  const chat = useChat.getState()
  if (!query || query.length > MAX_QUERY_LENGTH || running || chat.rateLimitSeconds > 0) return

  running = true
  chat.setInFlight(true)
  if (formId) chat.setFormStatus(formId, 'sent')
  chat.addUserMessage(query, prompt)
  const id = chat.startAssistant()
  let done: DoneEvent | undefined

  try {
    const outcome = await runAgentStream(
      { query, conversationId: chat.conversationId, trainerId: trainerId(), prompt, engine: chat.engine },
      (evt) => {
        const c = useChat.getState()
        switch (evt.type) {
          case 'text':
            c.appendText(id, evt.delta)
            break
          case 'ui_resource':
            c.addWidget(id, evt)
            break
          case 'agent_init':
          case 'llm_call':
          case 'model_attempt':
          case 'tool_call':
          case 'tool_result':
            c.addTrace(id, evt)
            break
          case 'error':
            c.failAssistant(id, evt.message ?? 'Error del agente.')
            break
          case 'done':
            done = evt
            break
        }
      },
    )
    if (outcome.kind === 'rate_limited') {
      startRateLimitCountdown(outcome.retryAfter)
      chat.failAssistant(id, rateLimitMessage(outcome.retryAfter))
    }
  } catch (err) {
    useChat.getState().failAssistant(id, err instanceof Error ? err.message : 'Error de red.')
  } finally {
    const c = useChat.getState()
    c.finishAssistant(id, done)
    c.setInFlight(false)
    running = false
  }
}
