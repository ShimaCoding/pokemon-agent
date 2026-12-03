import { create } from 'zustand'
import { createJSONStorage, persist } from 'zustand/middleware'
import { emptyReply, interrupted } from '../lib/assistantMessage'
import type { AssistantMessage, Engine, FeedbackValue } from '../types'

/** The lanes of the arena, in the order they are drawn. */
export const ENGINES: readonly Engine[] = ['python', 'rust']

// Each turn holds two whole replies (widgets included), so fewer survive a reload than in the chat.
const MAX_PERSISTED_TURNS = 6

/** One question and what each engine answered. */
export interface ArenaTurn {
  id: string
  query: string
  replies: Record<Engine, AssistantMessage>
  /** The engine whose stream ended first without failing. */
  firstDone?: Engine
}

interface ArenaState {
  /** One backend session per engine: each lane is a conversation of its own. */
  conversations: Record<Engine, string>
  turns: ArenaTurn[]
  inFlight: boolean

  /** Both lanes start a new conversation. */
  reset: () => void
  /** Adds a turn with two empty replies and returns its id. */
  startTurn: (query: string) => string
  updateReply: (turnId: string, engine: Engine, fn: (reply: AssistantMessage) => AssistantMessage) => void
  /** A lane's stream ended. */
  laneFinished: (turnId: string, engine: Engine) => void
  setFeedback: (messageId: string, value: FeedbackValue | undefined) => void
  setInFlight: (inFlight: boolean) => void
}

function newConversations(): Record<Engine, string> {
  return { python: crypto.randomUUID(), rust: crypto.randomUUID() }
}

function mapTurn(turns: ArenaTurn[], turnId: string, fn: (turn: ArenaTurn) => ArenaTurn): ArenaTurn[] {
  return turns.map((turn) => (turn.id === turnId ? fn(turn) : turn))
}

function mapReplies(turn: ArenaTurn, fn: (reply: AssistantMessage) => AssistantMessage): ArenaTurn {
  return { ...turn, replies: { python: fn(turn.replies.python), rust: fn(turn.replies.rust) } }
}

/**
 * The arena ("VS"): the same question to both engines, two replies side by side. Apart
 * from the chat store: a turn is one question with two answers, the two lanes never share
 * a session, and the single chat stays as it was when the visitor comes back to it.
 */
export const useArena = create<ArenaState>()(
  persist(
    (set) => ({
      conversations: newConversations(),
      turns: [],
      inFlight: false,

      reset: () => set((s) => (s.inFlight ? {} : { conversations: newConversations(), turns: [] })),

      startTurn: (query) => {
        const id = crypto.randomUUID()
        const replies = { python: emptyReply(crypto.randomUUID()), rust: emptyReply(crypto.randomUUID()) }
        set((s) => ({ turns: [...s.turns, { id, query, replies }] }))
        return id
      },

      updateReply: (turnId, engine, fn) =>
        set((s) => ({
          turns: mapTurn(s.turns, turnId, (turn) => ({
            ...turn,
            replies: { ...turn.replies, [engine]: fn(turn.replies[engine]) },
          })),
        })),

      laneFinished: (turnId, engine) =>
        set((s) => ({
          turns: mapTurn(s.turns, turnId, (turn) =>
            turn.firstDone || turn.replies[engine].status !== 'done' ? turn : { ...turn, firstDone: engine },
          ),
        })),

      setFeedback: (messageId, feedback) =>
        set((s) => ({
          turns: s.turns.map((turn) => mapReplies(turn, (r) => (r.id === messageId ? { ...r, feedback } : r))),
        })),

      setInFlight: (inFlight) => set({ inFlight }),
    }),
    {
      name: 'mcpokedex-arena',
      storage: createJSONStorage(() => localStorage),
      version: 1,
      partialize: (s) => ({
        conversations: s.conversations,
        turns: s.turns.slice(-MAX_PERSISTED_TURNS).map((turn) => mapReplies(turn, interrupted)),
      }),
    },
  ),
)
