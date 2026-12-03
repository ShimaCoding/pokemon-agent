import { lazy, Suspense } from 'react'
import { useEngines } from './hooks/useEngines'
import { usePrompts } from './hooks/usePrompts'
import { useMcpCapabilities } from './hooks/useMcpCapabilities'
import ChatView from './components/Chat/ChatView'
import Header from './components/Header/Header'
import SettingsModal from './components/SettingsModal/SettingsModal'
import UndoToast from './components/Chat/UndoToast'
import { useSettings } from './store/useStore'

// Only visitors who may use both engines ever open the arena.
const ArenaView = lazy(() => import('./components/Arena/ArenaView'))

export default function App() {
  usePrompts()
  useMcpCapabilities()
  useEngines()
  // The arena needs both engines: until the list says so (or if it stops saying so), the chat.
  const arena = useSettings((s) => s.view === 'arena' && s.engines.length > 1)
  return (
    <>
      <Header />
      {arena ? (
        <Suspense fallback={<main style={{ flex: 1 }} />}>
          <ArenaView />
        </Suspense>
      ) : (
        <ChatView />
      )}
      <SettingsModal />
      <UndoToast />
    </>
  )
}
