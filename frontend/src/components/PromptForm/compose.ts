import type { FormValues, PromptFormSchema } from '../../types'
import { typeLabel } from '../../lib/pokemonTypes'
import { composeRestrictions, ruleParts } from './teamBuilding'
import { isList, isVisible, listValue, optionLabel, textValue, type ViewField } from './fields'

// The query the chat shows (backend RunRequest.query, max 500).
export const SENTENCE_MAX = 500

/** The MCP arguments: slugs, lists joined with ",", enum values, trimmed text; empty ones left out. */
export function toArguments(schema: PromptFormSchema, fields: ViewField[], values: FormValues): Record<string, string> {
  const out: Record<string, string> = {}
  for (const f of fields) {
    if (f.virtual || !isVisible(f, values)) continue
    const value = isList(f.control) ? listValue(values, f.name).join(',') : textValue(values, f.name).trim()
    if (value) out[f.name] = value
  }
  // team-building: the virtual fields stand in for `restrictions` (teamBuilding.ts).
  const restrictions = schema.fields.find((f) => f.name === 'restrictions')
  if (restrictions && fields.some((f) => f.name === '_include')) {
    const value = composeRestrictions(values, fields, restrictions.max_length)
    if (value) out.restrictions = value
  }
  return out
}

/** A sentence piece; `strong` ones (names, types) are highlighted in the preview. */
export type Segment = { text: string; strong?: boolean }

type Template = (ctx: Context) => Array<Segment | string | false | null | undefined>

interface Context {
  values: FormValues
  /** Option label of a choice, lowercase. */
  label: (name: string) => string
  /** Option labels of a multi field, lowercase, comma-joined. */
  labels: (name: string) => string
  /** Display names of a Pokémon field, comma-joined. */
  names: (name: string) => string
  has: (name: string) => boolean
  type: (name: string) => string
}

const b = (text: string): Segment => ({ text, strong: true })

const TEMPLATES: Record<string, Template> = {
  'battle/team-preview': (c) => [
    'Analiza mi equipo: ',
    b(c.names('team')),
    c.has('analysis_depth') && ` — análisis ${c.label('analysis_depth')}`,
    c.has('focus_areas') && `, foco en ${c.labels('focus_areas')}`,
  ],
  'battle/strategy': (c) => [
    'Plan de batalla para ',
    b(c.names('user_team')),
    c.has('opponent_team') && ' contra ',
    c.has('opponent_team') && b(c.names('opponent_team')),
    c.has('battle_format') && ` — ${c.label('battle_format')}`,
    c.has('strategy_focus') && `, enfoque ${c.label('strategy_focus')}`,
  ],
  'battle/matchup-analysis': (c) => [
    'Duelo: ',
    b(c.names('pokemon1')),
    ' vs ',
    b(c.names('pokemon2')),
    c.has('scenario') && ` — ${c.label('scenario')}`,
    c.has('environment') && `, entorno ${c.label('environment')}`,
  ],
  'educational/pokemon-analysis': (c) => [
    'Analiza a ',
    b(c.names('pokemon_name')),
    c.has('analysis_type') && ` — enfoque ${c.label('analysis_type')}`,
    c.has('user_level') && `, nivel ${c.label('user_level')}`,
  ],
  'educational/team-building': (c) => {
    const themed = c.values.theme === 'type-specific' && c.has('_theme_type')
    const rules = ruleParts(c.values)
    return [
      'Ayúdame a armar un equipo ',
      b(themed ? `de tipo ${c.type('_theme_type')}` : c.has('theme') ? c.label('theme') : 'equilibrado'),
      c.has('format') && ` para formato ${c.label('format')}`,
      c.has('_include') && ', con ',
      c.has('_include') && b(c.names('_include')),
      rules.length > 0 && ` — ${rules.join(', ')}`,
    ]
  },
  'educational/type-effectiveness': (c) => [
    'Enséñame efectividad de tipos',
    c.has('scenario') && ` (${c.label('scenario')})`,
    c.has('attacking_type') && ': ataque ',
    c.has('attacking_type') && b(c.type('attacking_type')),
    c.has('defending_types') && ' contra ',
    c.has('defending_types') && b(listValue(c.values, 'defending_types').map(typeLabel).join('/')),
  ],
}

function clamp(segments: Segment[], max: number): Segment[] {
  const out: Segment[] = []
  let left = max
  for (const s of segments) {
    if (left <= 0) break
    if (s.text.length <= left) {
      out.push(s)
      left -= s.text.length
    } else {
      out.push({ ...s, text: `${s.text.slice(0, left - 1)}…` })
      left = 0
    }
  }
  return out
}

/**
 * The readable sentence of a filled form: per-prompt Spanish templates (the mockup's),
 * else "{title}: label valor; …". Clamped to the query's 500 characters.
 */
export function sentence(
  promptName: string,
  schema: PromptFormSchema,
  fields: ViewField[],
  values: FormValues,
  nameOf: (slug: string) => string,
): Segment[] {
  const field = (name: string) => fields.find((f) => f.name === name)
  const ctx: Context = {
    values,
    label: (name) => optionLabel(field(name), textValue(values, name)).toLowerCase(),
    labels: (name) => listValue(values, name).map((v) => optionLabel(field(name), v).toLowerCase()).join(', '),
    names: (name) => listValue(values, name).map(nameOf).join(', '),
    has: (name) => {
      const f = field(name)
      if (!f || !isVisible(f, values)) return false
      return isList(f.control) ? listValue(values, name).length > 0 : textValue(values, name).trim() !== ''
    },
    type: (name) => typeLabel(textValue(values, name)),
  }
  const template = TEMPLATES[promptName]
  let parts: Segment[]
  if (template) {
    parts = template(ctx)
      .filter((p): p is Segment | string => typeof p === 'string' || (!!p && typeof p === 'object'))
      .map((p) => (typeof p === 'string' ? { text: p } : p))
      .filter((p) => p.text)
  } else {
    parts = [{ text: `${schema.title}: ` }]
    fields
      .filter((f) => ctx.has(f.name))
      .forEach((f, i) => {
        const value =
          f.control === 'team' || f.control === 'pokemon'
            ? ctx.names(f.name)
            : f.control === 'type' || f.control === 'types'
              ? listValue(values, f.name).map(typeLabel).join('/')
              : f.control === 'text'
                ? textValue(values, f.name).trim()
                : f.control === 'multi'
                  ? ctx.labels(f.name)
                  : ctx.label(f.name)
        parts.push({ text: `${i ? '; ' : ''}${f.label.toLowerCase()} ` }, b(value))
      })
  }
  return clamp(parts, SENTENCE_MAX)
}

export function sentenceText(segments: Segment[]): string {
  return segments.map((s) => s.text).join('')
}
