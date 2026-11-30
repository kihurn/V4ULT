import { DotText } from '../../components/DotText'

export function Cleanup() {
  return (
    <div className="screen">
      <header className="screen-head">
        <h1 className="screen-title">
          <DotText text="Cleanup" />
        </h1>
        <p className="screen-sub">Suggestions from the nightly vault check, to tick and apply.</p>
      </header>
      <p className="glass empty">Coming with the nightly check.</p>
    </div>
  )
}
