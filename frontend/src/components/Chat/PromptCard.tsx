import { usePokemonIndex } from '../../lib/pokemonIndex'
import { useChat } from '../../store/useStore'
import type { UserMessage } from '../../types'
import { Sprite } from '../PromptForm/Sprite'
import styles from './PromptCard.module.css'

/** The user's message when it came from a prompt form: title, sentence, sprites, "Editar y reenviar". */
export default function PromptCard({ message }: { message: UserMessage & { prompt: NonNullable<UserMessage['prompt']> } }) {
  const { prompt } = message
  const index = usePokemonIndex()
  const openPromptForm = useChat((s) => s.openPromptForm)
  const inFlight = useChat((s) => s.inFlight)

  return (
    <div className={styles.row}>
      <div className={styles.card}>
        <div className={styles.head}>
          {prompt.icon && <span className={styles.icon} aria-hidden="true">{prompt.icon}</span>}
          <span className={styles.title}>{prompt.title}</span>
          <span className={styles.tag}>{prompt.name}</span>
        </div>
        <p className={styles.query}>{message.text}</p>
        {prompt.pokemon.length > 0 && (
          <div className={styles.team}>
            {prompt.pokemon.map((slug) => (
              <span key={slug} title={index.bySlug.get(slug)?.name ?? slug}>
                <Sprite entry={index.bySlug.get(slug)} size="xs" />
              </span>
            ))}
          </div>
        )}
        <button type="button" className={styles.edit} disabled={inFlight} onClick={() => openPromptForm(prompt.name, prompt.values)}>
          ✎ Editar y reenviar
        </button>
      </div>
    </div>
  )
}
