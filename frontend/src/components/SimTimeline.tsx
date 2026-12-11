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
}

// Simulated minutes advanced per real second.
const SPEEDS = [{ label: '10 min/s', rate: 10 }, { label: '30 min/s', rate: 30 }, { label: '1 h/s', rate: 60 }, { label: '3 h/s', rate: 180 }]

/** Simulation clock: play, pause and scrub through simulated time. */
export function SimTimeline({ minutes, t, setT, start, burned, label }: Props) {
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)
  const trackRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!playing) return
    let last = performance.now()
    let raf = 0
    const step = (now: number) => {
      const dt = (now - last) / 1000
      last = now
      setT((v) => {
        const next = v + dt * SPEEDS[speed].rate
        if (next >= minutes) { setPlaying(false); return minutes }
        return next
      })
      raf = requestAnimationFrame(step)
    }
    raf = requestAnimationFrame(step)
    return () => cancelAnimationFrame(raf)
  }, [playing, speed, minutes, setT])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input, select, textarea')) return
      if (e.key === ' ') { e.preventDefault(); toggle() }
      if (e.key === 'ArrowRight') setT((v) => Math.min(minutes, v + 10))
      if (e.key === 'ArrowLeft') setT((v) => Math.max(0, v - 10))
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
  const idx = Math.min(burned.t_min.length - 1, Math.round(t / (burned.t_min[1] - burned.t_min[0] || 10)))
  const hours = Array.from({ length: Math.floor(minutes / 60) + 1 }, (_, h) => h)
  const tickEvery = minutes > 24 * 60 ? 6 : minutes > 12 * 60 ? 3 : 1

  return (
    <footer className="timeline">
      <div className="tl-controls">
        <button className="play" onClick={toggle} aria-label={playing ? 'Pause' : 'Play'}>{playing ? '❚❚' : '▶'}</button>
        <button onClick={() => { setPlaying(false); setT(0) }} aria-label="Back to ignition">⏮</button>
        <div className="segmented small">
          {SPEEDS.map((s, i) => <button key={s.label} className={speed === i ? 'on' : ''} onClick={() => setSpeed(i)}>{s.label}</button>)}
        </div>
        <span className="prov simulated">simulated</span>
        <div className="tl-readout">
          <span className="tl-date">{clock.rel}</span>
          <span className="muted">{clock.abs}{clock.day ? ' (next day)' : ''} · burned {fmtHa(burned.scenario[idx] ?? 0)}
            {burned.baseline ? ` · without interventions ${fmtHa(burned.baseline[idx] ?? 0)}` : ''}</span>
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
