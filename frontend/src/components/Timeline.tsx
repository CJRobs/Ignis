import { useEffect, useRef, useState } from 'react'
import type { TimelineMode } from '../lib/types'
import { fmt, fmtHa, monthLabel } from '../lib/style'

interface Props {
  months: string[] // YYYY-MM, continuous
  monthly: Map<string, { fires: number; area: number }>
  index: number
  setIndex: (i: number | ((i: number) => number)) => void
  mode: TimelineMode
  setMode: (m: TimelineMode) => void
  visible: { fires: number; area: number }
}

const SPEEDS = [{ label: '1×', ms: 600 }, { label: '2×', ms: 300 }, { label: '4×', ms: 150 }]

/** Bottom timeline: monthly burned-area strip with a scrubbable cursor and playback. */
export function Timeline({ months, monthly, index, setIndex, mode, setMode, visible }: Props) {
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)
  const [hover, setHover] = useState<number | null>(null)
  const trackRef = useRef<HTMLDivElement>(null)
  const n = months.length
  const last = n - 1

  useEffect(() => {
    if (!playing) return
    const t = setInterval(() => {
      setIndex((i) => {
        if (i >= last) { setPlaying(false); return i }
        return i + 1
      })
    }, SPEEDS[speed].ms)
    return () => clearInterval(t)
  }, [playing, speed, last, setIndex])

  // Keyboard: space = play/pause, arrows = step.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest('input, select, textarea')) return
      if (e.key === ' ') { e.preventDefault(); togglePlay() }
      if (e.key === 'ArrowRight') setIndex((i) => Math.min(last, i + 1))
      if (e.key === 'ArrowLeft') setIndex((i) => Math.max(0, i - 1))
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  function togglePlay() {
    if (!playing && index >= last) setIndex(0)
    setPlaying(!playing)
  }

  const indexAt = (clientX: number) => {
    const r = trackRef.current!.getBoundingClientRect()
    return Math.max(0, Math.min(last, Math.floor(((clientX - r.left) / r.width) * n)))
  }

  const maxArea = Math.max(1, ...months.map((m) => monthly.get(m)?.area ?? 0))
  const yearStarts = months.map((m, i) => [m, i] as const).filter(([m]) => m.endsWith('-01'))
  const hovered = hover !== null ? months[hover] : null

  if (n === 0) return <footer className="timeline"><span className="muted">No fires in selection.</span></footer>

  return (
    <footer className="timeline">
      <div className="tl-controls">
        <button className="play" onClick={togglePlay} aria-label={playing ? 'Pause' : 'Play'}>{playing ? '❚❚' : '▶'}</button>
        <button onClick={() => { setPlaying(false); setIndex(Math.max(0, index - 1)) }} aria-label="Previous month">◀︎</button>
        <button onClick={() => { setPlaying(false); setIndex(Math.min(last, index + 1)) }} aria-label="Next month">▶︎</button>
        <div className="segmented small">
          {SPEEDS.map((s, i) => <button key={s.label} className={speed === i ? 'on' : ''} onClick={() => setSpeed(i)}>{s.label}</button>)}
        </div>
        <div className="segmented small">
          <button className={mode === 'cumulative' ? 'on' : ''} onClick={() => setMode('cumulative')}>Cumulative</button>
          <button className={mode === 'month' ? 'on' : ''} onClick={() => setMode('month')}>Single month</button>
        </div>
        <div className="tl-readout">
          <span className="tl-date">{monthLabel(months[index])}</span>
          <span className="muted">
            {mode === 'cumulative' ? 'all fires up to this month' : 'fires this month'}: {fmt.format(visible.fires)} fires · {fmtHa(visible.area)}
          </span>
        </div>
      </div>

      <div
        className="tl-track"
        ref={trackRef}
        onPointerDown={(e) => { setPlaying(false); trackRef.current!.setPointerCapture(e.pointerId); setIndex(indexAt(e.clientX)) }}
        onPointerMove={(e) => {
          setHover(indexAt(e.clientX))
          if (e.buttons === 1) setIndex(indexAt(e.clientX))
        }}
        onPointerLeave={() => setHover(null)}
        role="slider" aria-valuemin={0} aria-valuemax={last} aria-valuenow={index}
        aria-valuetext={monthLabel(months[index])} tabIndex={0}
      >
        <svg viewBox={`0 0 ${n} 100`} preserveAspectRatio="none" className="tl-bars">
          {months.map((m, i) => {
            const a = monthly.get(m)?.area ?? 0
            if (!a) return null
            const h = Math.max(3, (a / maxArea) * 96)
            const active = mode === 'cumulative' ? i <= index : i === index
            return <rect key={m} x={i + 0.12} width={0.76} y={100 - h} height={h} rx={0.3}
              className={active ? 'bar on' : 'bar'} />
          })}
        </svg>
        <div className="tl-cursor" style={{ left: `${((index + 0.5) / n) * 100}%` }} />
        {yearStarts.map(([m, i]) => (
          <div key={m} className="tl-year" style={{ left: `${(i / n) * 100}%` }}>{m.slice(0, 4)}</div>
        ))}
        {hovered && (
          <div className="tl-tip" style={{ left: `${((hover! + 0.5) / n) * 100}%` }}>
            <b>{monthLabel(hovered)}</b><br />
            {fmt.format(monthly.get(hovered)?.fires ?? 0)} fires · {fmtHa(monthly.get(hovered)?.area ?? 0)}
          </div>
        )}
      </div>
    </footer>
  )
}
