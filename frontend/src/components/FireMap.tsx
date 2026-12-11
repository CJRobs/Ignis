import { forwardRef, useMemo, useState } from 'react'
import Map, { NavigationControl, ScaleControl, useControl, type MapRef } from 'react-map-gl/maplibre'
import { MapboxOverlay, type MapboxOverlayProps } from '@deck.gl/mapbox'
import { BitmapLayer, GeoJsonLayer, ScatterplotLayer } from '@deck.gl/layers'
import { HeatmapLayer } from '@deck.gl/aggregation-layers'
import type { PickingInfo } from '@deck.gl/core'
import 'maplibre-gl/dist/maplibre-gl.css'

import type { FeatureCollection, FireFeature, LayerToggles, RasterLayer, RasterMeta } from '../lib/types'
import { api } from '../lib/api'
import { Prov } from './controls'
import { BASEMAPS, CN, PROB_RAMP, RASTER_LABELS, SIZE_CLASSES, SIZE_COLORS, fmtHa, hexToRgb } from '../lib/style'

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

const SEVERITY_LEGEND: [string, string][] = [
  ['rgba(120,120,120,0.6)', 'Unburned (< 0.10)'], ['#ffe0b2', 'Low (0.10–0.27)'], ['#ffa726', 'Moderate-low (0.27–0.44)'],
  ['#e65100', 'Moderate-high (0.44–0.66)'], ['#7f0000', 'High (≥ 0.66)'],
]

const sizeColor = (f: FireFeature, alpha: number) => hexToRgb(SIZE_COLORS[f.properties.size_class] ?? SIZE_COLORS['<30 ha'], alpha)
const isHighlighted = (f: FireFeature, month: string | null) => month !== null && f.properties.fire_date.startsWith(month)

export const FireMap = forwardRef<MapRef, Props>(function FireMap(
  { basemap, layers, fires, highlightMonth, adm1, adm2, selectedId, onSelect, raster, rasterMeta, severity }, ref,
) {
  // Area-sized markers make small fires visible at country scale, but hide the real perimeters
  // once zoomed in. Switch them off past this zoom when perimeters are shown.
  const [zoomedIn, setZoomedIn] = useState(false)
  const showPoints = layers.points && !(layers.perimeters && zoomedIn)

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
      layers.perimeters && new GeoJsonLayer<FireFeature['properties']>({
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
      showPoints && new ScatterplotLayer<FireFeature>({
        id: 'points', data: fires, pickable: true, autoHighlight: true, highlightColor: hexToRgb(CN.selection, 120),
        getPosition: (f) => [f.properties.lon, f.properties.lat],
        // Radius of a circle with the fire's burned area: size on the map matches real size.
        getRadius: (f) => Math.sqrt((Math.max(f.properties.area_ha_reported, 1) * 1e4) / Math.PI),
        radiusUnits: 'meters', radiusMinPixels: 2.5, radiusMaxPixels: 60,
        getFillColor: (f) => sizeColor(f, isHighlighted(f, highlightMonth) ? 255 : 200),
        stroked: true, lineWidthUnits: 'pixels',
        getLineColor: (f) => (f.properties.fire_id === selectedId ? hexToRgb(CN.selection)
          : isHighlighted(f, highlightMonth) ? hexToRgb(CN.front) : hexToRgb(CN.surfaceApp, 220)),
        getLineWidth: (f) => (f.properties.fire_id === selectedId || isHighlighted(f, highlightMonth) ? 2 : 1),
        updateTriggers: { getFillColor: [highlightMonth], getLineColor: [selectedId, highlightMonth], getLineWidth: [selectedId, highlightMonth] },
      }),
      severity && new BitmapLayer({ id: 'severity', image: severity.url, bounds: severity.bounds }),
    ].filter(Boolean)
  }, [fires, layers, showPoints, adm1, adm2, selectedId, highlightMonth, raster, rasterMeta, severity])

  const getTooltip = ({ object }: PickingInfo) => {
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
        onZoom={(e) => setZoomedIn(e.viewState.zoom >= POINTS_MAX_ZOOM)}
      >
        <DeckGLOverlay
          layers={deckLayers}
          getTooltip={getTooltip}
          onClick={(info) => onSelect((info.object as FireFeature | undefined)?.properties.fire_id ?? null)}
        />
        <NavigationControl position="bottom-right" showCompass={false} />
        <ScaleControl position="bottom-right" unit="metric" />
      </Map>
      <div className="map-legend" aria-label="Fire size legend">
        <div className="legend-title">Burned area per fire <Prov kind="observed" /></div>
        {SIZE_CLASSES.map((c) => (
          <div key={c} className="legend-row">
            <span className="swatch" style={{ background: SIZE_COLORS[c] }} />
            {c}
          </div>
        ))}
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
