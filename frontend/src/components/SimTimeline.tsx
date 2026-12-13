import { useEffect, useRef, useState } from 'react'
import { fmtClock } from '../lib/simRender'
import { fmtHa } from '../lib/style'

interface Props {
  minutes: number // run length
  t: number
  setT: (t: number | ((t: number) => number)) => void
  start: string // ISO start time
  burned: { t_min: number[]; scenario: number[]; baseline?: number[] } | null
  label?: string
  autoplay?: number // change this to rewind to ignition and start playing (e.g. after each run)
}

/**
 * Playback speed as a multiple of real time, like fast forward on a film: 1× is one simulated
 * minute per real minute, 10× is ten. Rewind and fast forward step through this list.
 */
const SPEEDS = [1, 2, 5, 10, 20, 30, 60, 120, 300, 600, 1200] as const
const DEFAULT_SPEED = SPEEDS.indexOf(10)

const Icon = ({ d }: { d: string }) => (
  <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" fill="currentColor"><path d={d} /></svg>
)
const ICONS = {
  start: 'M3 2.5h2v11H3zM13 2.5v11L6 8z',
  slower: 'M8 3v10L1.5 8zM14.5 3v10L8 8z',
  play: 'M4.5 2.5v11l9-5.5z',
  pause: 'M4 2.5h3v11H4zM9 2.5h3v11H9z',
  faster: 'M1.5 3v10L8 8zM8 3v10l6.5-5z',
}

const fmtWall = (sec: number) => {
  const s = Math.max(0, Math.round(sec))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const ss = String(s % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`
}

const fmtRate = (minPerSec: number) =>
  minPerSec < 1 ? `1 s = ${Math.round(minPerSec * 60)} s simulated` : `1 s = ${minPerSec < 10 ? +minPerSec.toFixed(1) : Math.round(minPerSec)} min simulated`

/** Simulation clock: play, pause and scrub through simulated time. */
export function SimTimeline({ minutes, t, setT, start, burned, label, autoplay }: Props) {
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(DEFAULT_SPEED)
  const trackRef = useRef<HTMLDivElement>(null)
  const rate = SPEEDS[speed] / 60 // simulated minutes per real second
  const slower = () => setSpeed((i) => Math.max(0, i - 1))
  const faster = () => setSpeed((i) => Math.min(SPEEDS.length - 1, i + 1))

  // A new run (new autoplay key): play from ignition. Parent has already rewound t to 0.
  const [seenAutoplay, setSeenAutoplay] = useState(autoplay)
  if (autoplay !== seenAutoplay) {
    setSeenAutoplay(autoplay)
    if (autoplay) setPlaying(true)
  }

  useEffect(() => {
    if (!playing) return
    let last = performance.now()
    let raf = 0
    const step = (now: number) => {
      const dt = (now - last) / 1000
      last = now
      setT((v) => {
        const next = v + dt * rate
        if (next >= minutes) { setPlaying(false); return minutes }
        return next
      })
      raf = requestAnimationFrame(step)
    }
    raf = requestAnimationFrame(step)
    return () => cancelAnimationFrame(raf)
  }, [playing, rate, minutes, setT])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input, select, textarea')) return
      if (e.key === ' ') { e.preventDefault(); toggle() }
      if (e.key === 'ArrowRight') setT((v) => Math.min(minutes, v + 10))
      if (e.key === 'ArrowLeft') setT((v) => Math.max(0, v - 10))
      if (e.key === '>' || e.key === '.') faster()
      if (e.key === '<' || e.key === ',') slower()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  function toggle() {
    if (!playing && t >= minutes) setT(0)
    setPlaying(!playing)
  }

  const tAt = (clientX: number) => {
    const r = trackRef.current!.getBoundingClientRect()
    return Math.max(0, Math.min(minutes, ((clientX - r.left) / r.width) * minutes))
  }

  if (!burned || minutes <= 0) {
    return <footer className="timeline"><span className="muted">{label ?? 'Run a simulation to see it unfold here.'}</span></footer>
  }
  const maxA = Math.max(1, ...burned.scenario, ...(burned.baseline ?? []))
  const path = (vals: number[]) => vals.map((v, i) => `${i ? 'L' : 'M'}${(burned.t_min[i] / minutes) * 1000},${100 - (v / maxA) * 94}`).join(' ')
  const clock = fmtClock(t, start)
  const idx = Math.min(burned.t_min.length - 1, Math.floor(t / (burned.t_min[1] - burned.t_min[0] || 10))) // same rule as the analytics panel
  const hours = Array.from({ length: Math.floor(minutes / 60) + 1 }, (_, h) => h)
  const tickEvery = minutes > 24 * 60 ? 6 : minutes > 12 * 60 ? 3 : 1

  return (
    <footer className="timeline">
      <div className="tl-controls">
        <button onClick={() => { setPlaying(false); setT(0) }} aria-label="Back to ignition" title="Back to ignition"><Icon d={ICONS.start} /></button>
        <button onClick={slower} disabled={speed === 0} aria-label="Slower" title="Slower ( , )"><Icon d={ICONS.slower} /></button>
        <button className="play" onClick={toggle} aria-label={playing ? 'Pause' : 'Play'} title="Play / pause (space)"><Icon d={playing ? ICONS.pause : ICONS.play} /></button>
        <button onClick={faster} disabled={speed === SPEEDS.length - 1} aria-label="Faster" title="Faster ( . )"><Icon d={ICONS.faster} /></button>
        <span className="tl-speed" title={fmtRate(rate)} aria-live="polite">{SPEEDS[speed]}×</span>
        <span className="prov simulated">simulated</span>
        <div className="tl-readout">
          <span className="tl-date">{clock.rel}</span>
          <span className="muted">{clock.abs}{clock.day ? ` (day ${clock.day + 1})` : ''} · burned {fmtHa(burned.scenario[idx] ?? 0)}
            {burned.baseline ? ` · without interventions ${fmtHa(burned.baseline[idx] ?? 0)}` : ''}
            {' · '}{fmtRate(rate)}{t < minutes ? ` · ${fmtWall((minutes - t) / rate)} left` : ''}</span>
        </div>
      </div>
      <div
        className="tl-track" ref={trackRef}
        onPointerDown={(e) => { setPlaying(false); trackRef.current!.setPointerCapture(e.pointerId); setT(tAt(e.clientX)) }}
        onPointerMove={(e) => { if (e.buttons === 1) setT(tAt(e.clientX)) }}
        role="slider" aria-valuemin={0} aria-valuemax={minutes} aria-valuenow={Math.round(t)} aria-valuetext={clock.rel} tabIndex={0}
      >
        <svg viewBox="0 0 1000 100" preserveAspectRatio="none" className="tl-bars">
          {burned.baseline && <path d={path(burned.baseline)} className="spark baseline" />}
          <path d={`${path(burned.scenario)} L1000,100 L0,100 Z`} className="spark-fill" />
          <path d={path(burned.scenario)} className="spark scenario" />
        </svg>
        <div className="tl-cursor" style={{ left: `${(t / minutes) * 100}%` }} />
        {hours.filter((h) => h % tickEvery === 0).map((h) => (
          <div key={h} className="tl-year" style={{ left: `${((h * 60) / minutes) * 100}%` }}>{h}h</div>
        ))}
      </div>
    </footer>
  )
}
