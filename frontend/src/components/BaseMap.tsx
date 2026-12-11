import { forwardRef, type ReactNode } from 'react'
import Map, { NavigationControl, ScaleControl, useControl, type MapLayerMouseEvent, type MapRef } from 'react-map-gl/maplibre'
import { MapboxOverlay, type MapboxOverlayProps } from '@deck.gl/mapbox'
import type { Layer, PickingInfo } from '@deck.gl/core'
import 'maplibre-gl/dist/maplibre-gl.css'

import { BASEMAPS } from '../lib/style'

function DeckGLOverlay(props: MapboxOverlayProps) {
  const overlay = useControl<MapboxOverlay>(() => new MapboxOverlay(props))
  overlay.setProps(props)
  return null
}

interface Props {
  basemap: string
  layers: (Layer | false | null | undefined)[]
  onMapClick?: (lngLat: [number, number], e: MapLayerMouseEvent) => void
  onMapDblClick?: (lngLat: [number, number]) => void
  getTooltip?: (info: PickingInfo) => { html: string; className?: string } | null
  onPick?: (info: PickingInfo) => void
  cursor?: string
  initialView?: { longitude: number; latitude: number; zoom: number }
  children?: ReactNode
}

/** MapLibre basemap with a deck.gl overlay; used by the Drivers, Simulator and Validation views. */
export const BaseMap = forwardRef<MapRef, Props>(function BaseMap(
  { basemap, layers, onMapClick, onMapDblClick, getTooltip, onPick, cursor, initialView, children }, ref,
) {
  return (
    <div className="map-wrap" style={cursor ? { cursor } : undefined}>
      <Map
        ref={ref}
        initialViewState={initialView ?? { longitude: 20.05, latitude: 41.15, zoom: 7 }}
        mapStyle={BASEMAPS[basemap].style}
        minZoom={5}
        doubleClickZoom={!onMapDblClick}
        cursor={cursor}
        onClick={(e) => onMapClick?.([e.lngLat.lng, e.lngLat.lat], e)}
        onDblClick={(e) => onMapDblClick?.([e.lngLat.lng, e.lngLat.lat])}
      >
        <DeckGLOverlay
          layers={layers.filter(Boolean) as Layer[]}
          getTooltip={getTooltip as never}
          onClick={onPick}
          {...(cursor ? { getCursor: () => cursor } : {})}
        />
        <NavigationControl position="bottom-right" showCompass={false} />
        <ScaleControl position="bottom-right" unit="metric" />
      </Map>
      {children}
    </div>
  )
})
