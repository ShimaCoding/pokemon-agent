import type { FormValue, FormValues, PromptControl, PromptField, PromptFormSchema } from '../../types'
import { teamBuildingFields } from './teamBuilding'

const CONTROLS = new Set<PromptControl>(['team', 'pokemon', 'type', 'types', 'choice', 'multi', 'text'])
const LIST_CONTROLS = new Set<PromptControl>(['team', 'pokemon', 'types', 'multi'])

/** A field as the form draws it: the server's, or a virtual one the form composes into another. */
export interface ViewField extends PromptField {
  /** Not an argument of the prompt: the form folds it into one (`teamBuilding.ts`). */
  virtual?: boolean
  /** Shown (and sent) only when this holds. */
  visible?: (values: FormValues) => boolean
  placeholder?: string
  /** "Traer de la Caja de Bill" fills this field. */
  box?: boolean
}

export function isList(control: PromptControl): boolean {
  return LIST_CONTROLS.has(control)
}

export function isPokemonField(field: ViewField): boolean {
  return field.control === 'team' || field.control === 'pokemon'
}

/** Most Pokémon a picker holds. */
export function capacity(field: ViewField): number {
  return field.control === 'pokemon' ? 1 : (field.max ?? 6)
}

/** The fields of a prompt's form, in the server's order; an unknown control becomes `text`. */
export function viewFields(promptName: string, schema: PromptFormSchema): ViewField[] {
  let fields: ViewField[] = schema.fields.map((f) => (CONTROLS.has(f.control) ? f : { ...f, control: 'text' }))
  if (promptName === 'educational/team-building') fields = teamBuildingFields(fields)
  const boxField = fields.find((f) => f.control === 'team' && !f.virtual)
  return fields.map((f) => (f === boxField ? { ...f, box: true } : f))
}

export function isVisible(field: ViewField, values: FormValues): boolean {
  return !field.visible || field.visible(values)
}

function emptyValue(field: ViewField): FormValue {
  return isList(field.control) ? [] : ''
}

/** The stored values with each untouched field's default (or empty) filled in. */
export function withDefaults(fields: ViewField[], values: FormValues): FormValues {
  const out: FormValues = {}
  for (const f of fields) {
    const stored = values[f.name]
    if (stored !== undefined) {
      // A list field read back as a string (or the reverse) is a schema change: start empty.
      out[f.name] = Array.isArray(stored) === isList(f.control) ? stored : emptyValue(f)
    } else if (f.default !== undefined) {
      out[f.name] = isList(f.control) ? [f.default].flat() : [f.default].flat()[0] ?? ''
    } else {
      out[f.name] = emptyValue(f)
    }
  }
  return out
}

export function listValue(values: FormValues, name: string): string[] {
  const v = values[name]
  return Array.isArray(v) ? v : v ? [v] : []
}

export function textValue(values: FormValues, name: string): string {
  const v = values[name]
  return Array.isArray(v) ? v.join(',') : (v ?? '')
}

export function isEmpty(value: FormValue | undefined): boolean {
  return Array.isArray(value) ? value.length === 0 : !value?.trim()
}

/** Labels of the required fields still empty. */
export function missing(fields: ViewField[], values: FormValues): string[] {
  return fields.filter((f) => f.required && isVisible(f, values) && isEmpty(values[f.name])).map((f) => f.label)
}

/** Every Pokémon slug the form holds, in field order (the card's sprites, the random exclusions). */
export function pokemonSlugs(fields: ViewField[], values: FormValues): string[] {
  return fields.filter((f) => isPokemonField(f) && isVisible(f, values)).flatMap((f) => listValue(values, f.name))
}

export function optionLabel(field: ViewField | undefined, value: string): string {
  return field?.options?.find((o) => o.value === value)?.label ?? value
}
