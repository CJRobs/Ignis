import { useEffect, useRef, useState } from 'react'
import { fmtHa } from '../lib/style'
import { Prov } from './controls'

interface Frame { date: string; cloud_pct: number; scene: string; phase: 'before' | 'during' | 'after' }
interface Manifest {
  fire_id: string; fire_date: string; final_date: string; area_ha: number; width: number; height: number
  resolution_m: number; outline: string; frames: Frame[]; default_pair: [string | null, string | null]
  scenes_considered: number; attribution: string
}
type Look = 'true' | 'swir'
const SPEEDS = [{ label: 'slow', ms: 1400 }, { label: 'medium', ms: 800 }, { label: 'fast', ms: 350 }]

/** Sentinel-2 before/after swipe and time-lapse for one fire (observed imagery). */
export function ImageryViewer({ fireId, onClose }: { fireId: string; onClose: () => void }) {
  const [m, setM] = useState<Manifest | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [look, setLook] = useState<Look>('true')
  const [mode, setMode] = useState<'compare' | 'timelapse'>('compare')
  const [left, setLeft] = useState<string | null>(null)
  const [right, setRight] = useState<string | null>(null)
  const [split, setSplit] = useState(0.5)
  const [frame, setFrame] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)
  const [outline, setOutline] = useState(true)
  const boxRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let live = true
    fetch(`/api/imagery/${fireId}`)
      .then(async (r) => { if (!r.ok) throw new Error((await r.json()).detail ?? r.statusText); return r.json() })
      .then((d: Manifest) => { if (!live) return; setM(d); setLeft(d.default_pair[0]); setRight(d.default_pair[1]) })
      .catch((e) => live && setError(e.message))
    return () => { live = false }
  }, [fireId])

  useEffect(() => {
    if (!playing || !m) return
    const t = setInterval(() => setFrame((f) => (f + 1) % m.frames.length), SPEEDS[speed].ms)
    return () => clearInterval(t)
  }, [playing, speed, m])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
      if (!m) return
      if (mode === 'compare' && e.key === 'ArrowLeft') setSplit((s) => Math.max(0, s - 0.05))
      if (mode === 'compare' && e.key === 'ArrowRight') setSplit((s) => Math.min(1, s + 0.05))
      if (mode === 'timelapse' && e.key === 'ArrowRight') setFrame((f) => Math.min(m.frames.length - 1, f + 1))
      if (mode === 'timelapse' && e.key === 'ArrowLeft') setFrame((f) => Math.max(0, f - 1))
      if (mode === 'timelapse' && e.key === ' ') { e.preventDefault(); setPlaying((p) => !p) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [m, mode, onClose])

  const src = (date: string | null) => (date ? `/api/imagery/${fireId}/${date}_${look}.jpg` : '')
  const setFromPointer = (clientX: number) => {
    const r = boxRef.current!.getBoundingClientRect()
    setSplit(Math.max(0, Math.min(1, (clientX - r.left) / r.width)))
  }
  const label = (f: Frame) => `${f.date} · ${f.phase} · ${f.cloud_pct}% cloud`

  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal imagery" onClick={(e) => e.stopPropagation()}>
        <button className="close" onClick={onClose} aria-label="Close">×</button>
        <h2>Satellite before / after <Prov kind="observed" /></h2>
        {!m && !error && <p className="muted">Finding clear Sentinel-2 scenes and rendering them. The first time takes about a minute; after that it is instant.</p>}
        {error && <p className="error">{error}</p>}
        {m && m.frames.length === 0 && <p className="muted">No scene was clear enough over this fire ({m.scenes_considered} considered).</p>}
        {m && m.frames.length > 0 && (
          <>
            <p className="small muted">{fmtHa(m.area_ha)} fire, mapped {m.fire_date} to {m.final_date}. {m.frames.length} clear scenes
              of {m.scenes_considered} in the window, {m.resolution_m} m pixels.</p>
            <div className="imagery-bar">
              <div className="segmented small">
                <button className={mode === 'compare' ? 'on' : ''} onClick={() => { setMode('compare'); setPlaying(false) }}>Before / after</button>
                <button className={mode === 'timelapse' ? 'on' : ''} onClick={() => setMode('timelapse')}>Time-lapse</button>
              </div>
              <div className="segmented small">
                <button className={look === 'true' ? 'on' : ''} onClick={() => setLook('true')}>True colour</button>
                <button className={look === 'swir' ? 'on' : ''} onClick={() => setLook('swir')} title="Bands 12, 8A, 4: burn scars red-brown, vegetation green, sees through smoke">SWIR (burn scars)</button>
              </div>
              <label className="check"><input type="checkbox" checked={outline} onChange={(e) => setOutline(e.target.checked)} />EFFIS outline</label>
            </div>

            {mode === 'compare' ? (
              <>
                <div className="imagery-bar">
                  <label>Left <select value={left ?? ''} onChange={(e) => setLeft(e.target.value)}>{m.frames.map((f) => <option key={f.date} value={f.date}>{label(f)}</option>)}</select></label>
                  <label>Right <select value={right ?? ''} onChange={(e) => setRight(e.target.value)}>{m.frames.map((f) => <option key={f.date} value={f.date}>{label(f)}</option>)}</select></label>
                  <button className="link" onClick={() => { setLeft(m.default_pair[0]); setRight(m.default_pair[1]); setSplit(0.5) }}>↺ default</button>
                </div>
                <div className="imagery-stage" ref={boxRef} style={{ aspectRatio: `${m.width} / ${m.height}` }}
                  onPointerDown={(e) => { boxRef.current!.setPointerCapture(e.pointerId); setFromPointer(e.clientX) }}
                  onPointerMove={(e) => { if (e.buttons === 1) setFromPointer(e.clientX) }}>
                  <img src={src(left)} alt={`Sentinel-2 ${left}`} draggable={false} />
                  <img src={src(right)} alt={`Sentinel-2 ${right}`} draggable={false} style={{ clipPath: `inset(0 0 0 ${split * 100}%)` }} />
                  {outline && <svg viewBox={`0 0 ${m.width} ${m.height}`} className="imagery-outline"><path d={m.outline} /></svg>}
                  <div className="swipe" style={{ left: `${split * 100}%` }}><span>⟷</span></div>
                  <span className="stamp left">{left}</span><span className="stamp right">{right}</span>
                </div>
              </>
            ) : (
              <>
                <div className="imagery-bar">
                  <button className="btn" onClick={() => setPlaying(!playing)}>{playing ? '❚❚ pause' : '▶ play'}</button>
                  <div className="segmented small">{SPEEDS.map((s, i) => <button key={s.label} className={speed === i ? 'on' : ''} onClick={() => setSpeed(i)}>{s.label}</button>)}</div>
                  <span className="tl-date">{m.frames[frame].date}</span>
                  <span className={`phase ${m.frames[frame].phase}`}>{m.frames[frame].phase} the fire</span>
                </div>
                <div className="imagery-stage" style={{ aspectRatio: `${m.width} / ${m.height}` }}>
                  {/* all frames stay mounted so playback never waits for a download */}
                  {m.frames.map((f, i) => <img key={f.date + look} src={src(f.date)} alt={`Sentinel-2 ${f.date}`} style={{ opacity: i === frame ? 1 : 0 }} draggable={false} />)}
                  {outline && <svg viewBox={`0 0 ${m.width} ${m.height}`} className="imagery-outline"><path d={m.outline} /></svg>}
                </div>
                <div className="frame-strip">
                  {m.frames.map((f, i) => (
                    <button key={f.date} className={`${i === frame ? 'on' : ''} ${f.phase}`} onClick={() => { setPlaying(false); setFrame(i) }} title={label(f)}>
                      {f.date.slice(5)}
                    </button>
                  ))}
                </div>
              </>
            )}
            <p className="small muted" style={{ marginTop: 8 }}>{m.attribution} Cloud % is measured over this view from the scene classification layer.</p>
          </>
        )}
      </div>
    </div>
  )
}
