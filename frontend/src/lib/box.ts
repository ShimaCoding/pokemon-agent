import { authHeaders } from './api'
import { trainerId } from './trainer'

/** `GET /api/box`: the trainer's box, read-only, oldest first. */
export interface BoxContent {
  count: number
  capacity: number
  pokemon: { name: string; id: number; types: string[] }[]
}

/**
 * Reads this browser's box for "Traer de la Caja de Bill". The trainer id goes in the
 * `X-Trainer-Id` header, never in the URL (access logs print URLs). Null when there is no
 * id or the read fails: the button just does not show.
 */
export async function fetchBox(): Promise<BoxContent | null> {
  const id = trainerId()
  if (!id) return null
  try {
    const res = await fetch('/api/box', { headers: { ...authHeaders(), 'X-Trainer-Id': id } })
    if (!res.ok) return null
    return (await res.json()) as BoxContent
  } catch {
    return null
  }
}
