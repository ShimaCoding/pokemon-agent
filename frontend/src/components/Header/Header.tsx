import { useArena } from '../../store/useArena'
import { useChat, useSettings } from '../../store/useStore'
import EngineSwitch from './EngineSwitch'
import McpBadgeDropdown from './McpBadgeDropdown'
import styles from './Header.module.css'

export default function Header() {
  const arena = useSettings((s) => s.view === 'arena')
  const setView = useSettings((s) => s.setView)
  const chatHasMessages = useChat((s) => s.messages.length > 0)
  const chatInFlight = useChat((s) => s.inFlight)
  const newChat = useChat((s) => s.newConversation)
  const arenaHasTurns = useArena((s) => s.turns.length > 0)
  const arenaInFlight = useArena((s) => s.inFlight)
  const resetArena = useArena((s) => s.reset)
  // "Nueva" starts over whatever is on screen: the chat, or both lanes of the arena.
  const hasMessages = arena ? arenaHasTurns : chatHasMessages
  const inFlight = arena ? arenaInFlight : chatInFlight
  const newConversation = arena ? resetArena : newChat
  const openChatForm = useChat((s) => s.openPromptForm)
  // Prompt forms live in the chat: choosing one from the arena goes back to it.
  const openPromptForm = (name: string) => {
    if (arena) setView('chat')
    openChatForm(name)
  }
  const apiKey = useSettings((s) => s.apiKey)
  const setSettingsOpen = useSettings((s) => s.setSettingsOpen)
  const mcpTools = useSettings((s) => s.mcpTools)
  const mcpResources = useSettings((s) => s.mcpResources)
  const prompts = useSettings((s) => s.prompts)
  const loaded = useSettings((s) => s.mcpLoaded)

  const mcpPrompts = prompts.filter((p) => p.isMcp)

  return (
    <header className={styles.titlebar}>
      <div className={styles.topRow}>
        <div className={styles.titleMain}>
          <img src="/favicon.svg" alt="" className={styles.titleLogo} />
          <span className={styles.mainTitle}>MCPokédex</span>
        </div>
        {hasMessages && (
          <button
            className={styles.newBtn}
            onClick={newConversation}
            disabled={inFlight}
            title="Empezar una conversación nueva (Dexter olvida la anterior)"
          >
            <span className={styles.newIcon} aria-hidden="true">✚</span> Nueva
          </button>
        )}
        <EngineSwitch />
        <div className={styles.githubLinks}>
          <img src="/github.svg" alt="GitHub" className={styles.githubIcon} />
          <a
            className={styles.githubLink}
            href="https://github.com/ShimaCoding/mcp-pokemon-server"
            target="_blank"
            rel="noopener noreferrer"
          >
            mcp-pokemon-server
          </a>
          <span className={styles.githubSep}>·</span>
          <a
            className={styles.githubLink}
            href="https://github.com/ShimaCoding/pokemon-agent"
            target="_blank"
            rel="noopener noreferrer"
          >
            pokemon-agent
          </a>
        </div>
        <div className={styles.actions}>
          <button
            className={`${styles.settingsBtn} ${apiKey ? styles.hasKey : ''}`}
            onClick={() => setSettingsOpen(true)}
            title={apiKey ? 'API key configurada' : 'Ajustes'}
            aria-label="Ajustes"
          >
            ⚙
          </button>
        </div>
      </div>
      <div className={styles.bottomRow}>
        <div className={styles.mcpBadges}>
          <McpBadgeDropdown kind="tool" items={mcpTools} loading={!loaded} />
          <McpBadgeDropdown kind="resource" items={mcpResources} loading={!loaded} />
          <McpBadgeDropdown kind="prompt" items={mcpPrompts} loading={!loaded} onSelectPrompt={(name) => openPromptForm(name)} />
        </div>
      </div>
    </header>
  )
}
