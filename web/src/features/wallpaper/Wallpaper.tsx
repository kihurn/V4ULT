import { useEffect, useState } from 'react'
import { bends, startLenses } from '../../components/lens'
import { WALLPAPERS, setWallpaper, useWallpaper, type Wallpaper as Picture } from './wallpapers'
import './wallpaper.css'

const style = (w: Picture) => ({ backgroundImage: `url("${w.src}")`, '--at': w.x }) as React.CSSProperties

/** Behind everything. A new picture fades in over the old one once it has loaded. */
export function Wallpaper() {
  const wanted = useWallpaper()
  const [shown, setShown] = useState<{ under?: Picture; top?: Picture }>({})
  useEffect(() => {
    let stale = false
    const picture = new Image()
    picture.onload = () => {
      if (!stale) setShown(({ top }) => (top === wanted ? { top } : { under: top, top: wanted }))
    }
    picture.src = wanted.src
    return () => {
      stale = true
    }
  }, [wanted])
  useEffect(() => (bends ? startLenses() : undefined), [])
  return (
    <div className="wallpaper" aria-hidden="true" style={{ '--dim': (shown.top ?? wanted).dim } as React.CSSProperties}>
      {shown.under && <div style={style(shown.under)} />}
      {shown.top && <div key={shown.top.id} className="wallpaper-in" style={style(shown.top)} />}
    </div>
  )
}

export function WallpaperPicker() {
  const current = useWallpaper()
  return (
    <section className="group" aria-label="Wallpaper">
      <h2 className="group-label">Wallpaper</h2>
      <div className="glass card">
        <fieldset className="wallpapers">
          <legend className="sr-only">Wallpaper on this device</legend>
          {WALLPAPERS.map((w) => (
            <label key={w.id}>
              <input type="radio" name="wallpaper" className="sr-only" checked={w === current} onChange={() => setWallpaper(w.id)} />
              <img src={w.small} alt="" width={400} height={225} loading="lazy" />
              {w.name}
            </label>
          ))}
        </fieldset>
      </div>
    </section>
  )
}
