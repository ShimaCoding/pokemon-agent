import { useEffect, useMemo, useRef, useState } from 'react'
import { sendChatMessage } from '../../hooks/useAgentStream'
import { fetchBox, type BoxContent } from '../../lib/box'
import { pokemonName, usePokemonIndex } from '../../lib/pokemonIndex'
import { useChat, useSettings } from '../../store/useStore'
import type { FormPart, FormValue, FormValues, PromptFormSchema, SentPrompt } from '../../types'
import { ChipToggle, ChoiceButtons } from './ChoiceButtons'
import PokemonPicker, { type PickerActions } from './PokemonPicker'
import TypeGrid from './TypeGrid'
import { sentence, sentenceText, toArguments } from './compose'
import {
  capacity,
  isPokemonField,
  isVisible,
  listValue,
  missing,
  pokemonSlugs,
  textValue,
  viewFields,
  withDefaults,
  type ViewField,
} from './fields'
import { randomPokemon } from './random'
import styles from './PromptForm.module.css'

/** A prompt form inside a Dexter message: open, sent or closed. */
export default function PromptForm({ part }: { part: FormPart }) {
  const prompts = useSettings((s) => s.prompts)
  const prompt = prompts.find((p) => p.name === part.prompt)
  const schema = prompt?.form
  const title = schema?.title ?? part.prompt

  if (part.status === 'sent') {
    return (
      <div className={styles.frame}>
        <div className={styles.closed}>
          <span className={styles.ok}>✓ Enviado</span> · {title}
        </div>
      </div>
    )
  }
  if (part.status === 'cancelled') return <ClosedForm part={part} title={title} />
  if (!schema) {
    return (
      <div className={styles.frame}>
        <div className={styles.closed}>{prompts.length ? 'Este prompt ya no está disponible en el servidor MCP.' : 'Cargando formulario…'}</div>
      </div>
    )
  }
  return <OpenForm part={part} schema={schema} />
}

function ClosedForm({ part, title }: { part: FormPart; title: string }) {
  const reopenForm = useChat((s) => s.reopenForm)
  return (
    <div className={styles.frame}>
      <div className={styles.closed}>
        Formulario cerrado · {title} ·{' '}
        <button type="button" className={styles.linkButton} onClick={() => reopenForm(part.id)}>
          volver a abrir
        </button>
      </div>
    </div>
  )
}

function OpenForm({ part, schema }: { part: FormPart; schema: PromptFormSchema }) {
  const updateForm = useChat((s) => s.updateForm)
  const setFormStatus = useChat((s) => s.setFormStatus)
  const focusFormId = useChat((s) => s.focusFormId)
  const clearFocusForm = useChat((s) => s.clearFocusForm)
  const blocked = useChat((s) => s.inFlight || s.rateLimitSeconds > 0)
  const index = usePokemonIndex()
  const [showCall, setShowCall] = useState(false)
  const [box, setBox] = useState<BoxContent | null>(null)
  const rootRef = useRef<HTMLDivElement>(null)
  const firstSearchRef = useRef<HTMLInputElement>(null)

  const fields = useMemo(() => viewFields(part.prompt, schema), [part.prompt, schema])
  const values = withDefaults(fields, part.values)
  const visible = fields.filter((f) => isVisible(f, values))
  const hasBox = fields.some((f) => f.box)

  // The box can change between forms (Bill stores Pokémon in chat), so read it on every open.
  useEffect(() => {
    if (!hasBox) return
    let live = true
    void fetchBox().then((b) => live && setBox(b))
    return () => {
      live = false
    }
  }, [hasBox])

  // Just opened: bring the form into view and put the cursor in its first search.
  useEffect(() => {
    if (focusFormId !== part.id) return
    rootRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' })
    // On touch screens focusing pops the keyboard over the form (same rule as the composer).
    if (!window.matchMedia('(pointer: coarse)').matches) firstSearchRef.current?.focus({ preventScroll: true })
    clearFocusForm()
  }, [focusFormId, part.id, clearFocusForm])

  const setValue = (name: string, value: FormValue) =>
    updateForm(part.id, (p) => ({ ...p, values: { ...p.values, [name]: value } }))

  const setPokemon = (name: string, value: string[], rolled: string[]) =>
    updateForm(part.id, (p) => ({
      ...p,
      values: { ...p.values, [name]: value },
      rolled: { ...p.rolled, [name]: rolled.filter((s) => value.includes(s)) },
    }))

  function pickerActions(field: ViewField): PickerActions {
    const value = listValue(values, field.name)
    const rolled = part.rolled?.[field.name] ?? []
    const single = field.control === 'pokemon'
    const others = () => pokemonSlugs(fields, values)
    return {
      add: (slug) => setPokemon(field.name, single ? [slug] : [...value, slug], single ? [] : rolled),
      remove: (slug) => setPokemon(field.name, value.filter((s) => s !== slug), rolled),
      clear: () => setPokemon(field.name, [], []),
      random: () => {
        if (single) {
          const picked = randomPokemon(index.list, others(), 1)
          setPokemon(field.name, picked, picked)
        } else {
          const picked = randomPokemon(index.list, others(), capacity(field) - value.length)
          setPokemon(field.name, [...value, ...picked], [...rolled, ...picked])
        }
      },
      reroll: (slug) => {
        const [next] = randomPokemon(index.list, others(), 1)
        if (!next) return
        setPokemon(field.name, value.map((s) => (s === slug ? next : s)), [...rolled.filter((s) => s !== slug), next])
      },
      fromBox: () => {
        if (!box) return
        const slugs = box.pokemon.map((p) => index.byId.get(p.id)?.slug ?? p.name)
        setPokemon(field.name, [...new Set(slugs)].slice(0, capacity(field)), [])
      },
    }
  }

  const nameOf = (slug: string) => pokemonName(index, slug)
  const lacking = missing(fields, values)
  const args = toArguments(schema, fields, values)
  const preview = lacking.length ? [] : sentence(part.prompt, schema, fields, values, nameOf)

  function run() {
    if (lacking.length || blocked) return
    const sent: SentPrompt = {
      name: part.prompt,
      title: schema.title,
      icon: schema.icon,
      arguments: args,
      values: storedValues(fields, values),
      pokemon: pokemonSlugs(fields, values),
    }
    void sendChatMessage(sentenceText(preview), { prompt: sent, formId: part.id })
  }

  function renderField(field: ViewField, first: boolean) {
    const count =
      field.control === 'team' || field.control === 'types'
        ? `${listValue(values, field.name).length}/${field.control === 'team' ? capacity(field) : (field.max ?? 18)}`
        : field.control === 'multi' && listValue(values, field.name).length
          ? `${listValue(values, field.name).length} elegidos`
          : ''
    return (
      <div key={field.name} className={styles.field}>
        <div className={styles.fieldHead}>
          <span className={styles.fieldLabel}>{field.label}</span>
          {field.required && <span className={styles.required}>obligatorio</span>}
          {count && <span className={styles.count}>{count}</span>}
        </div>
        {field.help && <p className={styles.help}>{field.help}</p>}
        {isPokemonField(field) ? (
          <PokemonPicker
            field={field}
            value={listValue(values, field.name)}
            rolled={part.rolled?.[field.name] ?? []}
            index={index}
            boxCount={field.box ? (box?.count ?? 0) : 0}
            actions={pickerActions(field)}
            inputRef={first ? firstSearchRef : undefined}
          />
        ) : field.control === 'type' || field.control === 'types' ? (
          <TypeGrid field={field} value={listValue(values, field.name)} onChange={(v) => setValue(field.name, field.control === 'type' ? (v[0] ?? '') : v)} />
        ) : field.control === 'choice' && field.options?.length ? (
          <ChoiceButtons field={field} value={textValue(values, field.name)} onChange={(v) => setValue(field.name, v)} />
        ) : field.control === 'multi' && field.options?.length ? (
          <ChipToggle field={field} value={listValue(values, field.name)} onChange={(v) => setValue(field.name, v)} />
        ) : (
          <input
            className={styles.textInput}
            value={textValue(values, field.name)}
            maxLength={field.max_length}
            placeholder={field.placeholder}
            aria-label={field.label}
            onChange={(e) => setValue(field.name, e.target.value)}
          />
        )}
      </div>
    )
  }

  // Two single-Pokémon fields side by side with "VS" (the duel).
  const duel = visible.filter((f) => f.control === 'pokemon')
  const firstPicker = visible.find(isPokemonField)
  const body: React.ReactNode[] = []
  for (const f of visible) {
    if (duel.length === 2 && f === duel[1]) continue
    if (duel.length === 2 && f === duel[0]) {
      body.push(
        <div key="vs" className={styles.vs}>
          <div>{renderField(duel[0], firstPicker === duel[0])}</div>
          <div className={styles.vsLabel} aria-hidden="true">VS</div>
          <div>{renderField(duel[1], false)}</div>
        </div>,
      )
    } else {
      body.push(renderField(f, f === firstPicker))
    }
  }

  return (
    <div ref={rootRef} className={`${styles.frame} ${styles.open}`} role="form" aria-label={schema.title}>
      <div className={styles.bar}>
        <span>{part.source === 'agent' ? 'propuesto por Dexter' : 'formulario · sin llamar al modelo'}</span>
        <span>{part.prompt}</span>
      </div>
      <div className={styles.head}>
        {schema.icon && <span className={styles.icon} aria-hidden="true">{schema.icon}</span>}
        <div className={styles.headText}>
          <div className={styles.title}>{schema.title}</div>
          <div className={styles.description}>{schema.description}</div>
        </div>
        <button type="button" className={styles.close} aria-label="Cerrar formulario" onClick={() => setFormStatus(part.id, 'cancelled')}>
          ×
        </button>
      </div>
      <div className={styles.body}>
        {body}
        {/* Outside the sticky footer, so it never covers the fields. */}
        {showCall && (
          <div>
            <div className={styles.previewLabel}>LLAMADA MCP</div>
            <pre className={styles.call}>{JSON.stringify({ prompt: part.prompt, arguments: args }, null, 2)}</pre>
          </div>
        )}
      </div>
      <div className={styles.footer}>
        <div className={styles.previewLabel}>SE ENVIARÁ A DEXTER</div>
        <div className={styles.preview}>
          {lacking.length ? (
            <span className={styles.previewEmpty}>Completa los campos obligatorios para ver el mensaje.</span>
          ) : (
            preview.map((s, i) => (s.strong ? <b key={i}>{s.text}</b> : <span key={i}>{s.text}</span>))
          )}
        </div>
        <div className={styles.actions}>
          <div className={styles.status}>
            {lacking.length ? (
              <span className={styles.missing}>Falta: {lacking.join(', ')}</span>
            ) : (
              <span className={styles.ready}>{blocked ? 'Espera a que Dexter termine…' : '✓ Listo'}</span>
            )}
            <button type="button" className={styles.linkButton} onClick={() => setShowCall((v) => !v)} aria-expanded={showCall}>
              {showCall ? 'Ocultar' : 'Ver'} llamada MCP
            </button>
          </div>
          <button type="button" className={styles.ghostButton} onClick={() => setFormStatus(part.id, 'cancelled')}>
            Cancelar
          </button>
          <button type="button" className={styles.primaryButton} disabled={lacking.length > 0 || blocked} onClick={run}>
            Ejecutar ▶
          </button>
        </div>
      </div>
    </div>
  )
}

/** The values worth keeping for "Editar y reenviar": visible fields only, defaults included. */
function storedValues(fields: ViewField[], values: FormValues): FormValues {
  return Object.fromEntries(fields.filter((f) => isVisible(f, values)).map((f) => [f.name, values[f.name]]))
}
