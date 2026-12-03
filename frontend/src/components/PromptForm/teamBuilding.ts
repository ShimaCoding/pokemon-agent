import type { FormValues } from '../../types'
import { TYPES, typeLabel } from '../../lib/pokemonTypes'
import type { ViewField } from './fields'

// `educational/team-building` takes no Pokémon: only theme, format and a free-text
// `restrictions`. The form asks for its parts instead (type of the theme, Pokémon to
// include, rule chips, a free line) and composes them into `restrictions`, comma-separated
// as the backend's help says. The `restrictions` text field itself is not drawn.

export const RULES = [
  { value: 'sin-legendarios', label: 'Sin legendarios' },
  { value: 'gen-1', label: 'Solo 1ª generación' },
  { value: 'sin-tipos-repetidos', label: 'Sin tipos repetidos' },
  { value: 'sin-megas', label: 'Sin megas' },
]

const INCLUDE_MAX = 5
const RESTRICTIONS = 'restrictions'
// The server's limit for `restrictions` when the schema does not say.
const RESTRICTIONS_MAX = 300

const themeIsType = (v: FormValues) => v.theme === 'type-specific'

export function teamBuildingFields(fields: ViewField[]): ViewField[] {
  const restrictions = fields.find((f) => f.name === RESTRICTIONS)
  if (!restrictions || restrictions.control !== 'text') return fields
  const out: ViewField[] = []
  for (const f of fields) {
    if (f === restrictions) continue
    out.push(f)
    if (f.name === 'theme') {
      out.push({
        name: '_theme_type',
        label: '¿Qué tipo?',
        control: 'type',
        required: false,
        options: Object.entries(TYPES).map(([value, t]) => ({ value, label: t.label })),
        virtual: true,
        visible: themeIsType,
      })
    }
  }
  out.push(
    {
      name: '_include',
      label: 'Incluir a',
      control: 'team',
      required: false,
      max: INCLUDE_MAX,
      help: 'Opcional: Pokémon que sí o sí quieres; Dexter completa el resto.',
      virtual: true,
    },
    { name: '_rules', label: 'Restricciones', control: 'multi', required: false, options: RULES, virtual: true },
    {
      name: '_free',
      label: 'Otra regla',
      control: 'text',
      required: false,
      max_length: 120,
      placeholder: 'p. ej. que tenga un Pokémon con Intimidación',
      virtual: true,
    },
  )
  return out
}

function list(values: FormValues, name: string): string[] {
  const v = values[name]
  return Array.isArray(v) ? v : []
}

function text(values: FormValues, name: string): string {
  const v = values[name]
  return typeof v === 'string' ? v.trim() : ''
}

/** The parts of `restrictions`, readable: what the sentence lists after the dash. */
export function ruleParts(values: FormValues): string[] {
  const labels = list(values, '_rules').map((r) => (RULES.find((x) => x.value === r)?.label ?? r).toLowerCase())
  return [...labels, text(values, '_free')].filter(Boolean)
}

/** `restrictions` composed from the virtual fields, capped at the server's length. */
export function composeRestrictions(values: FormValues, fields: ViewField[], maxLength?: number): string {
  if (!fields.some((f) => f.name === '_include')) return text(values, RESTRICTIONS)
  const type = themeIsType(values) ? text(values, '_theme_type') : ''
  const include = list(values, '_include')
  const parts = [
    type ? `solo tipo ${typeLabel(type).toLowerCase()}` : '',
    include.length ? `incluir a ${include.join(' y ')}` : '',
    ...ruleParts(values),
  ].filter(Boolean)
  return parts.join(', ').slice(0, maxLength ?? RESTRICTIONS_MAX)
}
