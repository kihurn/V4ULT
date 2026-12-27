import { ApiError, ConflictError } from '../../lib/api'

/** Sent on `window` after a change made here, so the bar asks the hub again at once. */
export const TIMERS_CHANGED = 'v4ult:timers-changed'

/** What follows "timer" in the search box, '' for the word alone, or null for an ordinary search. */
export function timerCommand(query: string): string | null {
  const found = /^timer(?:\s+(.*))?$/is.exec(query.trim())
  if (!found) return null
  const rest = found[1]?.trim() ?? ''
  return rest === '' || /\d/.test(rest) ? rest : null
}

/** `7:42`, or `1:02:05`. */
export function countdown(seconds: number): string {
  const left = Math.max(0, Math.ceil(seconds))
  const two = (n: number) => String(n).padStart(2, '0')
  const [h, m, s] = [Math.floor(left / 3600), Math.floor(left / 60) % 60, left % 60]
  return h ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`
}

/** Why a change did not happen: the hub's own words where it gave any. */
export function refusal(error: unknown): string {
  const name = (error as Error)?.name
  const status = error instanceof ApiError ? error.status : 0
  if (navigator.onLine === false || ['TypeError', 'TimeoutError', 'AbortError'].includes(name) || [502, 503, 504].includes(status))
    return 'Timers need a connection.'
  return ((error instanceof ApiError || error instanceof ConflictError) && error.detail) || 'That did not work.'
}

let audio: AudioContext | undefined
/** Call on a tap or key press: a browser starts sound only from one. */
export function primeAudio() {
  try {
    audio ??= new AudioContext()
    if (audio.state === 'suspended') void audio.resume().catch(() => {})
  } catch {
    // no sound here
  }
}

/** Two short tones. Silent when the browser has not allowed sound: tones queued then would play at a later tap. */
export function chime() {
  try {
    primeAudio()
    if (audio?.state !== 'running') return
    for (const [i, pitch] of [880, 1318.5].entries()) {
      const at = audio.currentTime + i * 0.18
      const tone = audio.createOscillator()
      const volume = audio.createGain()
      tone.frequency.value = pitch
      volume.gain.setValueAtTime(0, at)
      volume.gain.linearRampToValueAtTime(0.18, at + 0.02)
      volume.gain.exponentialRampToValueAtTime(0.001, at + 0.45)
      tone.connect(volume).connect(audio.destination)
      tone.start(at)
      tone.stop(at + 0.5)
    }
  } catch {
    // no sound here
  }
}
