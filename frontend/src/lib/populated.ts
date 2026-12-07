// Le backend renvoie une référence MongoDB soit sous forme d'identifiant,
// soit sous forme de document peuplé (populate). Ces fonctions lisent les deux cas sans `any`.

export interface PopulatedUser {
  _id?: string
  email?: string
  firstName?: string
  lastName?: string
}

function asObject(ref: unknown): Record<string, unknown> | null {
  return ref !== null && typeof ref === "object" ? (ref as Record<string, unknown>) : null
}

/** Identifiant d'une référence, qu'elle soit peuplée ou non. */
export function refId(ref: unknown): string | undefined {
  if (typeof ref === "string") return ref
  const id = asObject(ref)?._id
  return typeof id === "string" ? id : undefined
}

/** Utilisateur peuplé, ou null si la référence n'est qu'un identifiant. */
export function populatedUser(ref: unknown): PopulatedUser | null {
  return asObject(ref) as PopulatedUser | null
}

/** Titre d'une référence peuplée (sprint, projet…). */
export function populatedTitle(ref: unknown): string | undefined {
  const title = asObject(ref)?.title
  return typeof title === "string" ? title : undefined
}
