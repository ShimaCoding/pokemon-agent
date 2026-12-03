import { useEffect } from 'react'
import { authHeaders } from '../lib/api'
import { useSettings } from '../store/useStore'
import type { McpPrompt, SlashPrompt } from '../types'

// Shown only when the MCP prompt list cannot be read: plain questions pasted into the box.
const FALLBACK_PROMPTS: SlashPrompt[] = [
  { group: 'Ejemplos', name: 'Info de Pokémon',   title: 'Info de Pokémon',   icon: null, desc: 'Datos técnicos y stats', template: 'Dame información de Mewtwo' },
  { group: 'Ejemplos', name: 'Análisis de stats', title: 'Análisis de stats', icon: null, desc: 'Potencial de combate',   template: 'Analiza las estadísticas de Shuckle' },
  { group: 'Ejemplos', name: 'Ventaja de tipo',   title: 'Ventaja de tipo',   icon: null, desc: 'Fortalezas elementales', template: 'Contra qué tipos es fuerte el tipo Agua?' },
  { group: 'Ejemplos', name: 'Comparativa',       title: 'Comparativa',       icon: null, desc: 'Stats superpuestos',     template: 'Compara a Arcanine, Gyarados y Dragonite' },
]

// Groups in this order; anything else ("Otros") after them.
const GROUP_ORDER = ['Batalla', 'Aprender']

function groupRank(group: string): number {
  const i = GROUP_ORDER.indexOf(group)
  return i === -1 ? GROUP_ORDER.length : i
}

/** The MCP prompts with their forms (`GET /api/prompts`, backend/prompt_forms.py). */
export function usePrompts() {
  const apiKey = useSettings((s) => s.apiKey)
  const setPrompts = useSettings((s) => s.setPrompts)

  useEffect(() => {
    async function load() {
      try {
        const resp = await fetch('/api/prompts', { headers: authHeaders() })
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`)

        const data = (await resp.json()) as McpPrompt[]
        if (!Array.isArray(data) || data.length === 0) {
          setPrompts(FALLBACK_PROMPTS)
          return
        }
        const mapped: SlashPrompt[] = data.map((p) => ({
          group: p.form?.group ?? 'Otros',
          name: p.name,
          title: p.form?.title ?? p.name,
          icon: p.form?.icon ?? null,
          desc: p.form?.description || p.description || 'Prompt MCP',
          isMcp: true,
          form: p.form,
        }))
        // Stable sort: the server's order within each group.
        mapped.sort((a, b) => groupRank(a.group) - groupRank(b.group))
        setPrompts(mapped)
      } catch {
        setPrompts(FALLBACK_PROMPTS)
      }
    }
    void load()
  }, [apiKey, setPrompts])
}
