import type { ReactNode } from 'react'
import { CN } from '../lib/style'

export function Slider({ label, value, min, max, step = 1, unit, onChange, hint }: {
  label: string; value: number; min: number; max: number; step?: number; unit?: string
  onChange: (v: number) => void; hint?: ReactNode
}) {
  return (
    <label className="slider">
      <span className="slider-head"><span>{label}</span><b>{value}{unit ? ` ${unit}` : ''}</b></span>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(+e.target.value)} />
      {hint && <span className="muted small">{hint}</span>}
    </label>
  )
}

export function Prov({ kind }: { kind: 'observed' | 'derived' | 'estimated' | 'simulated' }) {
  const title = {
    observed: 'From a source dataset',
    derived: 'Computed by this platform from observed data',
    estimated: 'Model or reanalysis output, or an assumption',
    simulated: 'Output of the fire-spread simulator',
  }[kind]
  return <span className={`prov ${kind}`} title={title}>{kind}</span>
}

export function Kpi({ value, label, sub }: { value: ReactNode; label: ReactNode; sub?: ReactNode }) {
  return (
    <div className="kpi">
      <div className="kpi-label">{label}</div>
      <div className="kpi-value">{value}</div>
      {sub && <div className="kpi-sub">{sub}</div>}
    </div>
  )
}

/** Small wind arrow pointing where the wind blows TO. */
export function WindArrow({ fromDeg, size = 22 }: { fromDeg: number; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="-12 -12 24 24" aria-hidden>
      <circle r="11" fill="none" stroke={CN.borderStrong} />
      <g transform={`rotate(${fromDeg + 180})`}>
        <path d="M0,-8 L4,2 L0,0 L-4,2 Z" fill={CN.text} />
        <line x1="0" y1="0" x2="0" y2="8" stroke={CN.text} strokeWidth="1.5" />
      </g>
    </svg>
  )
}
