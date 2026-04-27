import { memo, useMemo, useState } from 'react'
import type { LatLngExpression } from 'leaflet'
import { MapContainer, TileLayer, CircleMarker, Tooltip } from 'react-leaflet'
import type { CountryAggRow, MapMetricId, SupplierRow } from '../types/overview'
import { buildCountryAggregates } from './overview/insightDashboardUtils'

const COUNTRY_COORDS: Record<string, [number, number]> = {
  CHINA: [35.8, 104.1],
  VIETNAM: [14.0, 108.2],
  INDONESIA: [-0.7, 113.9],
  TAIWAN: [23.7, 121.0],
  KOREA: [37.5, 127.0],
  SOUTH_KOREA: [37.5, 127.0],
  THAILAND: [13.8, 100.5],
  JAPAN: [36.2, 138.3],
  INDIA: [20.6, 78.9],
  BRAZIL: [-14.2, -51.9],
  SWEDEN: [60.1, 18.6],
  USA: [37.1, -95.7],
  UK: [55.4, -3.4],
  UNITED_KINGDOM: [55.4, -3.4],
  GERMANY: [51.2, 10.5],
  FRANCE: [46.2, 2.2],
  ITALY: [42.6, 12.6],
  POLAND: [51.9, 19.1],
  NETHERLANDS: [52.1, 5.3],
  SPAIN: [40.2, -3.7],
  MEXICO: [23.6, -102.5],
  CANADA: [56.1, -106.3],
  AUSTRALIA: [-25.3, 133.8],
  SINGAPORE: [1.35, 103.8],
  MALAYSIA: [4.2, 101.9],
  PHILIPPINES: [12.9, 121.8],
  TURKEY: [39.0, 35.2],
  TÜRKİYE: [39.0, 35.2],
  UAE: [23.4, 53.8],
  SAUDI_ARABIA: [24.7, 46.7],
  EGYPT: [26.8, 30.8],
  SOUTH_AFRICA: [-30.6, 22.9],
  ARGENTINA: [-38.4, -63.6],
  CHILE: [-35.7, -71.5],
  COLOMBIA: [4.6, -74.3],
  CZECH_REPUBLIC: [49.8, 15.5],
  HUNGARY: [47.2, 19.5],
  ROMANIA: [45.9, 25.0],
  UKRAINE: [48.4, 31.2],
  IRELAND: [53.4, -8.2],
  BELGIUM: [50.5, 4.5],
  AUSTRIA: [47.5, 14.5],
  SWITZERLAND: [46.8, 8.2],
  PORTUGAL: [39.4, -8.2],
  GREECE: [39.1, 21.8],
  FINLAND: [61.9, 25.7],
  NORWAY: [60.5, 8.5],
  DENMARK: [56.3, 9.5],
  NEW_ZEALAND: [-40.9, 174.9],
  PAKISTAN: [30.4, 69.3],
  BANGLADESH: [23.7, 90.4],
  UNKNOWN: [15, 0],
}

function coordsForCountry(name: string): [number, number] | undefined {
  const k = name.toUpperCase().replace(/\s+/g, '_')
  if (COUNTRY_COORDS[k]) return COUNTRY_COORDS[k]
  const compact = k.replace(/[^A-Z0-9]/g, '_')
  if (COUNTRY_COORDS[compact]) return COUNTRY_COORDS[compact]
  return undefined
}

const METRIC_LABELS: Record<MapMetricId, string> = {
  overall: 'Overall risk',
  performance: 'Operational risk',
  financial: 'Financial risk',
  geopolitical: 'Geopolitical risk',
  dependency: 'Dependency risk',
}

const NO_DATA_COLOR = '#94a3b8'

/** Fallback level from score when batch level is missing — aligned with methodology bands per pillar. */
function riskLevelFromScore(score: number | null, mapMetric: MapMetricId): string {
  if (score == null || Number.isNaN(score)) return ''
  switch (mapMetric) {
    case 'geopolitical':
      if (score >= 80) return 'CRITICAL'
      if (score >= 70) return 'HIGH'
      if (score >= 50) return 'MEDIUM'
      return 'LOW'
    case 'financial':
      if (score >= 48) return 'CRITICAL'
      if (score >= 40) return 'HIGH'
      if (score >= 18) return 'MEDIUM'
      return 'LOW'
    case 'dependency':
      if (score >= 50) return 'CRITICAL'
      if (score >= 35) return 'HIGH'
      if (score >= 16) return 'MEDIUM'
      return 'LOW'
    default:
      if (score >= 55) return 'CRITICAL'
      if (score >= 35) return 'HIGH'
      if (score >= 15) return 'MEDIUM'
      return 'LOW'
  }
}

function riskColorForLevel(level: string): string {
  if (level === 'CRITICAL') return '#dc2626'
  if (level === 'HIGH') return '#ea580c'
  if (level === 'MEDIUM') return '#ca8a04'
  if (level === 'LOW') return '#16a34a'
  return NO_DATA_COLOR
}

function pickScore(m: CountryAggRow & { lat: number; lng: number }, mapMetric: MapMetricId): number | null {
  let v: number | null
  switch (mapMetric) {
    case 'overall': v = m.avgOverall; break
    case 'performance': v = m.avgPerf; break
    case 'financial': v = m.avgFinancial; break
    case 'geopolitical': v = m.avgGeo; break
    case 'dependency': v = m.avgDep; break
    default: v = m.avgPerf
  }
  if (v == null || Number.isNaN(Number(v))) return null
  return Number(v)
}

function pickLevel(
  m: CountryAggRow & { lat: number; lng: number },
  mapMetric: MapMetricId,
  score: number | null,
): string {
  let lv = ''
  switch (mapMetric) {
    case 'overall': lv = m.levelOverall; break
    case 'performance': lv = m.levelPerf; break
    case 'financial': lv = m.levelFinancial; break
    case 'geopolitical': lv = m.levelGeo; break
    case 'dependency': lv = m.levelDep; break
    default: lv = m.levelPerf
  }
  if (lv) return lv
  return score != null ? riskLevelFromScore(score, mapMetric) : ''
}

type MarkerRow = CountryAggRow & { lat: number; lng: number }

const DEFAULT_MAP_CENTER: LatLngExpression = [20, 80]

function RiskMapCore({
  data,
  highlight,
  mapMetric = 'overall',
  height = 400,
}: {
  data: CountryAggRow[]
  highlight: string
  mapMetric?: MapMetricId
  /** Pixel height of the map (default 400). */
  height?: number
}) {
  const [hovered, setHovered] = useState<string | null>(null)
  const label = METRIC_LABELS[mapMetric] ?? METRIC_LABELS.overall

  const markers = useMemo((): MarkerRow[] => {
    return data
      .map((d) => {
        const coords = coordsForCountry(d.country)
        if (!coords) return null
        return { ...d, lat: coords[0], lng: coords[1] }
      })
      .filter((x): x is MarkerRow => x != null)
  }, [data])

  return (
    <MapContainer
      center={DEFAULT_MAP_CENTER}
      zoom={2}
      minZoom={2}
      maxZoom={6}
      scrollWheelZoom
      style={{ height: `${height}px`, width: '100%', borderRadius: '12px' }}
      attributionControl={false}
    >
      <TileLayer url="https://{s}.basemaps.cartocdn.com/light_nolabels/{z}/{x}/{y}{r}.png" />
      {markers.map((m) => {
        const score = pickScore(m, mapMetric)
        const level = pickLevel(m, mapMetric, score)
        const isActive = highlight === m.country || hovered === m.country
        const r = Math.max(8, Math.min(28, m.suppliers * 3))
        const color = level ? riskColorForLevel(level.toUpperCase()) : NO_DATA_COLOR
        const hasData = score != null
        const position: LatLngExpression = [m.lat, m.lng]
        return (
          <CircleMarker
            key={m.country}
            center={position}
            radius={r}
            pathOptions={{
              fillColor: color,
              fillOpacity: hasData ? (isActive ? 0.88 : 0.62) : 0.35,
              color: isActive ? '#2563eb' : color,
              weight: isActive ? 3.5 : 1.5,
              opacity: isActive ? 1 : 0.85,
            }}
            eventHandlers={{
              mouseover: () => setHovered(m.country),
              mouseout: () => setHovered(null),
            }}
          >
            <Tooltip direction="top" offset={[0, -r]} opacity={1} className="!bg-white !text-gray-800 !border !border-blue-200 !shadow-lg !rounded-lg !px-3 !py-2">
              <div className="font-bold text-[#0a1a3a] text-sm">{m.country}</div>
              <div className="text-xs text-gray-600 mt-1">
                <span className="text-blue-700 font-semibold">{label}:</span>{' '}
                <b>{hasData ? score.toFixed(1) : '—'}</b>
                {level ? <span className="text-gray-500"> ({level})</span> : null}
              </div>
              <div className="text-[11px] text-gray-500 mt-0.5">Suppliers in view: {m.suppliers}</div>
              {!hasData && (
                <div className="text-[10px] text-amber-700 mt-1">No batch score — run analytics or pick another metric.</div>
              )}
            </Tooltip>
          </CircleMarker>
        )
      })}
    </MapContainer>
  )
}

const RiskMap = memo(RiskMapCore)
export default RiskMap

/** Analysis tab: aggregate suppliers by country, then render the same map. */
export function SupplierRiskMap({
  rows,
  mapMetric,
  height = 380,
  highlightSupplierId,
  cornerLegend,
}: {
  rows: SupplierRow[]
  mapMetric: MapMetricId
  height?: number
  highlightSupplierId?: string
  cornerLegend?: boolean
}) {
  const data = useMemo(() => buildCountryAggregates(rows), [rows])
  const highlight = useMemo(() => {
    const id = String(highlightSupplierId || '').trim()
    if (!id) return ''
    const row = rows.find((r) => String(r.supplier_id || '').trim() === id)
    return (row?.country || '').trim() || ''
  }, [rows, highlightSupplierId])

  return (
    <div className="relative w-full">
      <RiskMap data={data} highlight={highlight} mapMetric={mapMetric} height={height} />
      {cornerLegend ? (
        <div className="pointer-events-none absolute bottom-3 left-3 rounded-lg border border-slate-200/90 bg-white/95 px-2.5 py-2 text-[9px] font-semibold text-slate-600 shadow-sm backdrop-blur-sm">
          <p className="mb-1.5 text-[8px] uppercase tracking-wider text-slate-400">Risk scale</p>
          <div className="flex flex-col gap-1">
            {(
              [
                ['LOW', riskColorForLevel('LOW')],
                ['MEDIUM', riskColorForLevel('MEDIUM')],
                ['HIGH', riskColorForLevel('HIGH')],
                ['CRITICAL', riskColorForLevel('CRITICAL')],
              ] as const
            ).map(([lv, color]) => (
              <div key={lv} className="flex items-center gap-2">
                <span className="h-2.5 w-2.5 shrink-0 rounded-full border border-slate-300/80" style={{ backgroundColor: color }} />
                <span>{lv}</span>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  )
}
