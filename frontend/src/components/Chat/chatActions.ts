import { createContext, useContext } from 'react'
import { sendChatMessage } from '../../hooks/useAgentStream'
import { useChat } from '../../store/useStore'
import type { FeedbackValue } from '../../types'

/**
 * What a reply's parts may ask of the conversation that holds them: a widget sends a
 * message (`app.sendMessage`), the 👍/👎 buttons store a vote. The chat is the default;
 * the arena provides its own, so the same components work in both.
 */
export interface ChatActions {
  sendMessage: (text: string) => void
  setFeedback: (messageId: string, value: FeedbackValue | undefined) => void
}

const chatActions: ChatActions = {
  sendMessage: (text) => void sendChatMessage(text),
  setFeedback: (messageId, value) => useChat.getState().setFeedback(messageId, value),
}

export const ChatActionsContext = createContext<ChatActions>(chatActions)

export function useChatActions(): ChatActions {
  return useContext(ChatActionsContext)
}
