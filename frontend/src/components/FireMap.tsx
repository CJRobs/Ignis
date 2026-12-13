import { forwardRef, useMemo, useState } from 'react'
import Map, { NavigationControl, ScaleControl, useControl, type MapRef } from 'react-map-gl/maplibre'
import { MapboxOverlay, type MapboxOverlayProps } from '@deck.gl/mapbox'
import { BitmapLayer, GeoJsonLayer } from '@deck.gl/layers'
import { HeatmapLayer } from '@deck.gl/aggregation-layers'
import { H3HexagonLayer } from '@deck.gl/geo-layers'
import type { PickingInfo } from '@deck.gl/core'
import 'maplibre-gl/dist/maplibre-gl.css'

import type { FeatureCollection, FireFeature, LayerToggles, RasterLayer, RasterMeta } from '../lib/types'
import { api } from '../lib/api'
import { Prov } from './controls'
import { BASEMAPS, CN, PROB_RAMP, RASTER_LABELS, SIZE_CLASSES, SIZE_COLORS, YEAR_RAMP, fmt, fmtHa, hexToRgb } from '../lib/style'
import { METRIC_LABELS, binFires, firesInHex, hexAreaKm2, hexResForZoom, metricValue, type HexBin, type HexMetric } from '../lib/hexbins'
import { HexCard } from './HexCard'

function DeckGLOverlay(props: MapboxOverlayProps) {
  const overlay = useControl<MapboxOverlay>(() => new MapboxOverlay(props))
  overlay.setProps(props)
  return null
}

interface Props {
  basemap: string
  layers: LayerToggles
  fires: FireFeature[]
  highlightMonth: string | null
  adm1: FeatureCollection<unknown> | null
  adm2: FeatureCollection<unknown> | null
  selectedId: string | null
  onSelect: (id: string | null) => void
  raster: RasterLayer
  rasterMeta: RasterMeta | null
  severity: { url: string; bounds: [number, number, number, number] } | null
}

const HEAT_RANGE: [number, number, number][] = PROB_RAMP.slice(1)
  .map((h) => hexToRgb(h).slice(0, 3) as [number, number, number])

const POINTS_MAX_ZOOM = 9.5
// Below this zoom most perimeters are a pixel or two, so with hexagons on they only add noise.
const PERIMETERS_MIN_ZOOM = 8.6
const HEX_RAMP = PROB_RAMP.slice(1)
const rampColor = (ramp: readonly string[], t: number, alpha: number) =>
  hexToRgb(ramp[Math.min(ramp.length - 1, Math.max(0, Math.floor(t * ramp.length)))], alpha)

const SEVERITY_LEGEND: [string, string][] = [
  ['rgba(120,120,120,0.6)', 'Unburned (< 0.10)'], ['#ffe0b2', 'Low (0.10–0.27)'], ['#ffa726', 'Moderate-low (0.27–0.44)'],
  ['#e65100', 'Moderate-high (0.44–0.66)'], ['#7f0000', 'High (≥ 0.66)'],
]

function legendValue(m: HexMetric, v: number): string {
  if (m === 'area') return fmtHa(Math.max(0, 10 ** v - 1))
  if (m === 'fires') return `${fmt.format(Math.round(10 ** v))} fire${Math.round(10 ** v) === 1 ? '' : 's'}`
  if (m === 'years') return `${Math.round(v)} yr`
  return String(Math.floor(v))
}

const sizeColor = (f: FireFeature, alpha: number) => hexToRgb(SIZE_COLORS[f.properties.size_class] ?? SIZE_COLORS['<30 ha'], alpha)
const isHighlighted = (f: FireFeature, month: string | null) => month !== null && f.properties.fire_date.startsWith(month)

export const FireMap = forwardRef<MapRef, Props>(function FireMap(
  { basemap, layers, fires, highlightMonth, adm1, adm2, selectedId, onSelect, raster, rasterMeta, severity }, ref,
) {
  // Hexagons summarise where fires cluster at country scale, where most perimeters are too small
  // to see, but hide the real perimeters once zoomed in. Switch them off past this zoom when
  // perimeters are shown.
  const [zoom, setZoom] = useState(7)
  const zoomedIn = zoom >= POINTS_MAX_ZOOM
  const res = hexResForZoom(zoom)
  const showHexes = layers.hexes && !(layers.perimeters && zoomedIn)
  const showPerimeters = layers.perimeters && !(showHexes && zoom < PERIMETERS_MIN_ZOOM)
  const [metric, setMetric] = useState<HexMetric>('area')
  const [hexSel, setHexSel] = useState<string | null>(null)

  const bins = useMemo(() => (layers.hexes ? binFires(fires, res, highlightMonth) : []), [fires, res, highlightMonth, layers.hexes])
  const range = useMemo((): [number, number] => {
    if (!bins.length) return [0, 1]
    let lo = Infinity, hi = -Infinity
    for (const b of bins) { const v = metricValue(b, metric); if (v < lo) lo = v; if (v > hi) hi = v }
    return [lo, hi > lo ? hi : lo + 1]
  }, [bins, metric])
  const hexFires = useMemo(() => (hexSel ? firesInHex(fires, hexSel) : []), [fires, hexSel])

  const deckLayers = useMemo(() => {
    const collection = { type: 'FeatureCollection', features: fires } as never
    return [
      raster !== 'none' && rasterMeta && new BitmapLayer({
        id: `raster-${raster}`, image: api.rasterUrl(raster), bounds: rasterMeta.bounds, opacity: raster === 'hillshade' ? 1 : 0.8,
        textureParameters: raster === 'risk' ? undefined : { minFilter: 'nearest', magFilter: 'nearest' },
      }),
      layers.heatmap && new HeatmapLayer<FireFeature>({
        id: 'heat', data: fires,
        getPosition: (f) => [f.properties.lon, f.properties.lat],
        getWeight: (f) => f.properties.area_ha_reported,
        radiusPixels: 45, intensity: 1, threshold: 0.03, colorRange: HEAT_RANGE, aggregation: 'SUM',
      }),
      layers.districts && adm2 && new GeoJsonLayer({
        id: 'adm2', data: adm2 as never, filled: false, stroked: true,
        getLineColor: hexToRgb(CN.textMuted, 60), lineWidthMinPixels: 0.6,
      }),
      layers.counties && adm1 && new GeoJsonLayer({
        id: 'adm1', data: adm1 as never, filled: false, stroked: true,
        getLineColor: hexToRgb(CN.textMuted, 140), lineWidthMinPixels: 1.2,
      }),
      showHexes && new H3HexagonLayer<HexBin>({
        id: 'hexes', data: bins, getHexagon: (b) => b.h, extruded: false, highPrecision: false,
        pickable: true, autoHighlight: true, highlightColor: hexToRgb(CN.selection, 60),
        getFillColor: (b) => {
          const t = (metricValue(b, metric) - range[0]) / (range[1] - range[0])
          return rampColor(metric === 'last' ? YEAR_RAMP : HEX_RAMP, t, 215)
        },
        stroked: true, lineWidthUnits: 'pixels',
        getLineColor: (b) => (b.h === hexSel ? hexToRgb(CN.selection) : b.highlighted ? hexToRgb(CN.front) : hexToRgb(CN.surfaceApp, 120)),
        getLineWidth: (b) => (b.h === hexSel ? 2.5 : b.highlighted ? 2 : 0.5),
        updateTriggers: { getFillColor: [metric, range], getLineColor: [hexSel], getLineWidth: [hexSel] },
      }),
      showPerimeters && new GeoJsonLayer<FireFeature['properties']>({
        id: 'perimeters', data: collection, pickable: true, autoHighlight: true,
        highlightColor: hexToRgb(CN.selection, 80),
        getFillColor: (f) => sizeColor(f as unknown as FireFeature, 170),
        getLineColor: (f) => {
          const fire = f as unknown as FireFeature
          if (fire.properties.fire_id === selectedId) return hexToRgb(CN.selection)
          if (isHighlighted(fire, highlightMonth)) return hexToRgb(CN.front)
          return sizeColor(fire, 255)
        },
        getLineWidth: (f) => {
          const fire = f as unknown as FireFeature
          return fire.properties.fire_id === selectedId || isHighlighted(fire, highlightMonth) ? 2.5 : 0.8
        },
        lineWidthUnits: 'pixels',
        updateTriggers: { getLineColor: [selectedId, highlightMonth], getLineWidth: [selectedId, highlightMonth] },
      }),
      severity && new BitmapLayer({ id: 'severity', image: severity.url, bounds: severity.bounds }),
    ].filter(Boolean)
  }, [fires, layers, showHexes, showPerimeters, bins, metric, range, hexSel, adm1, adm2, selectedId, highlightMonth, raster, rasterMeta, severity])

  const getTooltip = ({ object, layer }: PickingInfo) => {
    if (layer?.id === 'hexes' && object) {
      const b = object as HexBin
      return {
        html: `<b>${fmt.format(b.fires)} fire${b.fires === 1 ? '' : 's'}</b> · ${fmtHa(b.area)}<br/>`
          + `${b.years} year${b.years === 1 ? '' : 's'} with a fire · last ${b.last}<br/><span class="muted">Click for the hexagon's history</span>`,
        className: 'map-tooltip',
      }
    }
    const p = (object as FireFeature | undefined)?.properties
    if (!p) return null
    return {
      html: `<b>${fmtHa(p.area_ha_reported)}</b> · ${p.fire_date}<br/>${p.district ?? '?'}, ${p.county ?? 'outside Albania'}`,
      className: 'map-tooltip',
    }
  }

  return (
    <div className="map-wrap">
      <Map
        ref={ref}
        initialViewState={{ longitude: 20.05, latitude: 41.15, zoom: 7 }}
        mapStyle={BASEMAPS[basemap].style}
        minZoom={5}
        onZoom={(e) => {
          // Only the zoom bands matter, so re-render when a band changes, not on every frame.
          const z = e.viewState.zoom
          if (hexResForZoom(z) !== res || (z >= POINTS_MAX_ZOOM) !== zoomedIn || (z >= PERIMETERS_MIN_ZOOM) !== (zoom >= PERIMETERS_MIN_ZOOM)) setZoom(z)
        }}
      >
        <DeckGLOverlay
          layers={deckLayers}
          getTooltip={getTooltip}
          onClick={(info) => {
            if (info.layer?.id === 'hexes' && info.object) { setHexSel((info.object as HexBin).h); return }
            onSelect((info.object as FireFeature | undefined)?.properties.fire_id ?? null)
            if (!info.object) setHexSel(null)
          }}
        />
        <NavigationControl position="bottom-right" showCompass={false} />
        <ScaleControl position="bottom-right" unit="metric" />
      </Map>
      {hexSel && hexFires.length > 0 && (
        <HexCard h={hexSel} areaKm2={hexAreaKm2(hexSel)} fires={hexFires} allFires={fires}
          onSelect={(id) => onSelect(id)} onClose={() => setHexSel(null)} />
      )}
      <div className="map-legend" aria-label="Map legend">
        {showHexes && (
          <>
            <div className="legend-title">{METRIC_LABELS[metric].legend} <Prov kind="derived" /></div>
            <div className="segmented small legend-seg" role="group" aria-label="Colour hexagons by">
              {(Object.keys(METRIC_LABELS) as HexMetric[]).map((m) => (
                <button key={m} className={metric === m ? 'on' : ''} onClick={() => setMetric(m)}>{METRIC_LABELS[m].short}</button>
              ))}
            </div>
            <div className="legend-ramp">
              <div className="ramp" style={{ background: `linear-gradient(90deg, ${(metric === 'last' ? YEAR_RAMP : HEX_RAMP).join(',')})` }} />
              <div className="ramp-labels"><span>{legendValue(metric, range[0])}</span><span>{legendValue(metric, range[1])}</span></div>
            </div>
            <div className="muted small legend-note">H3 cells of about {fmt.format(Math.round(bins[0] ? hexAreaKm2(bins[0].h) : 36))} km². {METRIC_LABELS[metric].note}{layers.perimeters && !showPerimeters ? ' Zoom in for the mapped perimeters.' : ''}</div>
          </>
        )}
        {showPerimeters && (!showHexes || zoomedIn) && (
          <>
            <div className="legend-title">Burned area per fire <Prov kind="observed" /></div>
            {SIZE_CLASSES.map((c) => (
              <div key={c} className="legend-row">
                <span className="swatch" style={{ background: SIZE_COLORS[c] }} />
                {c}
              </div>
            ))}
          </>
        )}
        {highlightMonth && (
          <div className="legend-row"><span className="swatch ring" />Timeline month</div>
        )}
        {raster !== 'none' && rasterMeta && (
          <>
            <div className="legend-title" style={{ marginTop: 8 }}>{RASTER_LABELS[raster]} <Prov kind={rasterMeta.legend.provenance as 'observed'} /></div>
            {rasterMeta.legend.items?.map((it) => (
              <div key={it.label} className="legend-row"><span className="swatch" style={{ background: `rgba(${it.color.join(',')})` }} />{it.label}</div>
            ))}
            {rasterMeta.legend.colors && (
              <div className="legend-ramp">
                <div className="ramp" style={{ background: `linear-gradient(90deg, ${rasterMeta.legend.colors.join(',')})` }} />
                <div className="ramp-labels"><span>{rasterMeta.legend.min}</span><span>{rasterMeta.legend.max}</span></div>
              </div>
            )}
            {rasterMeta.legend.note && <div className="muted small legend-note">{rasterMeta.legend.note}</div>}
          </>
        )}
        {severity && (
          <>
            <div className="legend-title" style={{ marginTop: 8 }}>Burn severity, dNBR <Prov kind="derived" /></div>
            {SEVERITY_LEGEND.map(([c, l]) => <div key={l} className="legend-row"><span className="swatch" style={{ background: c }} />{l}</div>)}
          </>
        )}
      </div>
    </div>
  )
})
