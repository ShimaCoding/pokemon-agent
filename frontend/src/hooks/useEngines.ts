import { useEffect } from 'react'
import { authHeaders } from '../lib/api'
import { useChat, useSettings } from '../store/useStore'
import type { EngineInfo } from '../types'

/**
 * Loads the agent engines this visitor may use (`/api/engines`) and keeps the UI on one of
 * them. It depends on the API key (the Rust engine may be open only with it), so it loads
 * again when the key changes.
 */
export function useEngines() {
  const apiKey = useSettings((s) => s.apiKey)
  const setEngines = useSettings((s) => s.setEngines)

  useEffect(() => {
    let cancelled = false
    async function load() {
      let engines: EngineInfo[]
      try {
        const res = await fetch('/api/engines', { headers: authHeaders() })
        if (!res.ok) return
        engines = ((await res.json()) as { engines?: EngineInfo[] }).engines ?? []
      } catch {
        // A failed load says nothing about what is allowed: the current choice stays.
        return
      }
      if (cancelled) return
      setEngines(engines)
      // The list is the truth: an engine or a view it no longer allows falls back to Python.
      const allowed = new Set(engines.map((e) => e.id))
      if (!allowed.has(useChat.getState().engine)) useChat.getState().setEngine('python')
      if (engines.length < 2 && useSettings.getState().view === 'arena') useSettings.getState().setView('chat')
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [apiKey, setEngines])
}
