import { useState } from 'react'
import { spriteUrl, type PokemonEntry } from '../../lib/pokemonIndex'
import { typeColor, typeLabel } from '../../lib/pokemonTypes'
import styles from './PromptForm.module.css'

type Size = 'md' | 'sm' | 'xs'

/** PokeAPI's sprite; a circle in the first type's colour when it cannot load (or the entry is unknown). */
export function Sprite({ entry, size = 'md', dark = false }: { entry: PokemonEntry | undefined; size?: Size; dark?: boolean }) {
  const [failed, setFailed] = useState(false)
  const cls = `${styles.sprite} ${styles[`sprite_${size}`]} ${dark ? styles.spriteDark : ''}`
  if (!entry || failed) {
    return (
      <span className={`${cls} ${styles.spriteFallback}`} style={{ '--c': typeColor(entry?.types[0]) } as React.CSSProperties} aria-hidden="true">
        {entry && size !== 'xs' ? `#${entry.dex}` : ''}
      </span>
    )
  }
  return <img className={cls} src={spriteUrl(entry.id)} alt="" loading="lazy" onError={() => setFailed(true)} />
}

export function TypeBadge({ type }: { type: string }) {
  return (
    <span className={styles.typeBadge} style={{ '--c': typeColor(type) } as React.CSSProperties}>
      {typeLabel(type)}
    </span>
  )
}
