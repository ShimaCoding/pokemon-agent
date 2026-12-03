import { runAgentStream } from '../lib/agentStream'
import { applyEvent, failReply, finishReply } from '../lib/assistantMessage'
import { ENGINES, useArena } from '../store/useArena'
import { useChat } from '../store/useStore'
import type { AssistantMessage, DoneEvent, Engine } from '../types'
import { MAX_QUERY_LENGTH, rateLimitMessage, startRateLimitCountdown } from './useAgentStream'

// Module-level guard, as in the chat: blocks a second turn before React re-renders.
let running = false

/** One engine's answer to the turn, streamed into its lane. A lane fails on its own. */
async function runLane(turnId: string, engine: Engine, query: string, conversationId: string): Promise<void> {
  const update = (fn: (reply: AssistantMessage) => AssistantMessage) =>
    useArena.getState().updateReply(turnId, engine, fn)
  let done: DoneEvent | undefined
  try {
    // No trainer id: the arena never opens the visitor's box (only one engine could).
    const outcome = await runAgentStream({ query, conversationId, engine }, (event) => {
      if (event.type === 'done') done = event
      else update((reply) => applyEvent(reply, event))
    })
    if (outcome.kind === 'rate_limited') {
      startRateLimitCountdown(outcome.retryAfter)
      update((reply) => failReply(reply, rateLimitMessage(outcome.retryAfter)))
    }
  } catch (err) {
    update((reply) => failReply(reply, err instanceof Error ? err.message : 'Error de red.'))
  } finally {
    update((reply) => finishReply(reply, done))
    useArena.getState().laneFinished(turnId, engine)
  }
}

/** Send the same question to both engines at once and stream the two replies into the arena. */
export async function sendArenaMessage(rawQuery: string): Promise<void> {
  const query = rawQuery.trim()
  const arena = useArena.getState()
  if (!query || query.length > MAX_QUERY_LENGTH || running || useChat.getState().rateLimitSeconds > 0) return

  running = true
  arena.setInFlight(true)
  const turnId = arena.startTurn(query)
  try {
    await Promise.allSettled(
      ENGINES.map((engine) => runLane(turnId, engine, query, arena.conversations[engine])),
    )
  } finally {
    useArena.getState().setInFlight(false)
    running = false
  }
}
