import { useEffect, useState } from 'react'
import { disablePush, enablePush, pushError, pushState, sendTest, type PushState } from '../../lib/push'

const LABEL: Record<PushState, string> = {
  on: 'On',
  off: 'Off',
  blocked: 'Blocked',
  unsupported: 'Not supported',
  install: 'Needs home-screen app',
}
const HINT: Partial<Record<PushState, string>> = {
  blocked: 'Allow notifications for V4ULT in the device settings.',
  install: 'In Safari, use Share, then Add to Home Screen, and open V4ULT from there.',
}

/** Reminder pushes on this device. */
export function Notifications() {
  const [state, setState] = useState<PushState>()
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const refresh = () =>
    pushState().then(setState, (error) => {
      setState('unsupported')
      console.error(error)
    })
  useEffect(() => {
    void refresh()
    // The permission may have changed in the device settings meanwhile.
    const front = () => document.visibilityState === 'visible' && void refresh()
    document.addEventListener('visibilitychange', front)
    return () => document.removeEventListener('visibilitychange', front)
  }, [])

  // `action` starts inside the tap: iOS shows the permission prompt only then.
  function run(action: () => Promise<string | void>) {
    setBusy(true)
    setMessage('')
    action()
      .then(
        (done) => setMessage(done ?? ''),
        (error) => setMessage(pushError(error)),
      )
      .then(refresh)
      .finally(() => setBusy(false))
  }

  return (
    <section className="group" aria-label="Notifications">
      <h2 className="group-label">Notifications</h2>
      <div className="glass card">
        <div className="push-row">
          <span className="row-title">{state ? LABEL[state] : 'Checking…'}</span>
          {state === 'off' && (
            <button type="button" className="primary" disabled={busy} onClick={() => run(() => enablePush())}>
              Enable
            </button>
          )}
          {state === 'on' && (
            <>
              <button type="button" className="ghost" disabled={busy} onClick={() => run(sendTest)}>
                Send test
              </button>
              <button type="button" className="ghost" disabled={busy} onClick={() => run(() => disablePush())}>
                Turn off
              </button>
            </>
          )}
        </div>
        {state && HINT[state] && <p className="push-note">{HINT[state]}</p>}
        {/* Always present, so a screen reader announces what appears in it. */}
        <div role="status">{message && <p className="push-note">{message}</p>}</div>
      </div>
    </section>
  )
}
