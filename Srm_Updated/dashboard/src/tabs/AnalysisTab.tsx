import { useState, useMemo, useEffect, useCallback, lazy, Suspense } from 'react'
import { useSearchParams } from 'react-router-dom'
import axios from 'axios'
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import RiskBarChart from '../components/RiskBarChart'
import KpiPanel from '../components/KpiPanel'
import MethodologyPanel from '../components/MethodologyPanel'
import OverallWeightsPanel from '../components/OverallWeightsPanel'
import {
  TOP_SUPPLIER_SUBKPI_BY_PILLAR,
  type TopSupplierSubKpiSpec,
} from '../components/overview/OverviewRiskColumns'

const SupplierRiskMap = lazy(async () => {
  const m = await import('../components/RiskMap')
  return { default: m.SupplierRiskMap }
})
import type {
  CascadeResponse,
  KpiComponentRow,
  LiveRiskResult,
  OverviewResponse,
  RiskDist,
  SupplierRow,
} from '../types/overview'

type RiskTypeId = 'overall' | 'performance' | 'financial' | 'geopolitical' | 'dependency'

const RISK_TYPES: { id: RiskTypeId; label: string; color: string }[] = [
  { id: 'overall', label: 'Overall risk', color: '#0f172a' },
  { id: 'performance', label: 'Operational risk', color: '#2563eb' },
  { id: 'financial', label: 'Financial risk', color: '#7c3aed' },
  { id: 'geopolitical', label: 'Geopolitical risk', color: '#d97706' },
  { id: 'dependency', label: 'Dependency risk', color: '#dc2626' },
]

const LEVEL_FIELD: Record<RiskTypeId, keyof SupplierRow> = {
  overall: 'overall_risk_level',
  performance: 'performance_risk_level',
  financial: 'financial_risk_level',
  geopolitical: 'geopolitical_risk_level',
  dependency: 'dependency_risk_level',
}

const METH_KEY: Record<RiskTypeId, string> = {
  overall: 'overall',
  performance: 'performance',
  financial: 'financial',
  geopolitical: 'geopolitical',
  dependency: 'dependency',
}

const SORT_SCORE_FIELD: Record<RiskTypeId, keyof SupplierRow> = {
  overall: 'overall_risk_score',
  performance: 'performance_risk_score',
  financial: 'financial_risk_score',
  geopolitical: 'geopolitical_risk_score',
  dependency: 'dependency_risk_score',
}

/** Short “what this page measures” blurbs under each pillar title. */
const PILLAR_EXPLAINER: Record<RiskTypeId, string> = {
  overall:
    'The blended 0–100 score per supplier: operational PO behavior, financial health, country disruption signals, and spend concentration—combined with fixed pillar weights (missing pillars share their weight with the others).',
  performance:
    'How reliably suppliers execute on purchase orders: lateness, quality, fill rate, and rejections from your PO history—higher means worse operational delivery risk.',
  financial:
    'Stress from proxy-listed fundamentals (leverage, liquidity, margins, price volatility, trend) plus optional company news when live pulls run—higher means weaker or noisier financial position.',
  geopolitical:
    'Country-level exposure from live or batch signals: severe weather, earthquakes, disaster alerts, and conflict-related news—higher means more external disruption risk where the supplier sits.',
  dependency:
    'How exposed your portfolio is to each supplier: spend share, single-source materials, geographic concentration, spend volatility, and lead times—higher means harder substitution or concentration risk.',
}

function normalizeLevel(raw: unknown): string {
  if (raw == null || raw === '') return ''
  const s = String(raw).trim().toUpperCase()
  if (['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'].includes(s)) return s
  return ''
}

function numOrNull(v: unknown): number | null {
  if (v == null || Number.isNaN(Number(v))) return null
  return parseFloat(Number(v).toFixed(1))
}

const MAP_COLOR_METRICS: { id: RiskTypeId; label: string }[] = [
  { id: 'overall', label: 'Overall' },
  { id: 'performance', label: 'Operational' },
  { id: 'financial', label: 'Financial' },
  { id: 'geopolitical', label: 'Geopolitical' },
  { id: 'dependency', label: 'Dependency' },
]

function MapLegendBar({ metricLabel }: { metricLabel: string }) {
  const items: { l: string; c: string }[] = [
    { l: 'CRITICAL', c: '#dc2626' },
    { l: 'HIGH', c: '#ea580c' },
    { l: 'MEDIUM', c: '#ca8a04' },
    { l: 'LOW', c: '#16a34a' },
  ]
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-indigo-100 bg-gradient-to-r from-violet-50/90 via-white to-sky-50/80 px-3 py-2 shadow-sm">
      <span className="text-[10px] font-bold uppercase tracking-wider text-indigo-900/80">
        COLORS · {metricLabel}
      </span>
      {items.map((x) => (
        <span key={x.l} className="flex items-center gap-1.5 text-[10px] font-semibold text-slate-700">
          <span className="inline-block h-3 w-3 shrink-0 rounded-full shadow ring-1 ring-white" style={{ backgroundColor: x.c }} />
          {x.l}
        </span>
      ))}
    </div>
  )
}

function topCountryByAvg(rows: SupplierRow[], scoreKey: keyof SupplierRow): { country: string; avg: number; n: number } | null {
  const m = new Map<string, { sum: number; n: number }>()
  for (const r of rows) {
    const co = String(r.country || 'Unknown').trim() || 'Unknown'
    const v = r[scoreKey]
    if (typeof v !== 'number' || Number.isNaN(v)) continue
    const o = m.get(co) || { sum: 0, n: 0 }
    o.sum += v
    o.n += 1
    m.set(co, o)
  }
  let best: { country: string; avg: number; n: number } | null = null
  for (const [co, { sum, n }] of m) {
    if (n === 0) continue
    const avg = sum / n
    if (!best || avg > best.avg) best = { country: co, avg, n }
  }
  return best
}

function countryFlagEmoji(country: string): string {
  const c = String(country || '').toUpperCase().replace(/\s+/g, '_')
  const m: Record<string, string> = {
    CHINA: '🇨🇳', VIETNAM: '🇻🇳', INDONESIA: '🇮🇩', TAIWAN: '🇹🇼', KOREA: '🇰🇷', SOUTH_KOREA: '🇰🇷',
    USA: '🇺🇸', INDIA: '🇮🇳', JAPAN: '🇯🇵', THAILAND: '🇹🇭', SWEDEN: '🇸🇪', UK: '🇬🇧',
    UNITED_KINGDOM: '🇬🇧', BRAZIL: '🇧🇷', GERMANY: '🇩🇪', FRANCE: '🇫🇷', MEXICO: '🇲🇽', CANADA: '🇨🇦',
  }
  return m[c] ?? '🌍'
}

function OverallRiskMapExplorer({
  filteredRows,
  selSupplier,
  onSelectSupplier,
  overviewGeneratedAt,
}: {
  filteredRows: SupplierRow[]
  selSupplier: string
  onSelectSupplier: (supplierId: string) => void
  overviewGeneratedAt?: string
}) {
  const [mapMetric, setMapMetric] = useState<RiskTypeId>('overall')
  const [band, setBand] = useState('')
  const [matCode, setMatCode] = useState('')
  const [matClass, setMatClass] = useState('')
  const [matSubclass, setMatSubclass] = useState('')
  const [mapSupplier, setMapSupplier] = useState('')
  const [showAllHot, setShowAllHot] = useState(false)
  const [showAllCalm, setShowAllCalm] = useState(false)

  const materialCodes = useMemo(() => {
    const s = new Set<string>()
    for (const r of filteredRows) {
      for (const c of r.material_codes || []) {
        if (c) s.add(String(c))
      }
    }
    return Array.from(s).sort()
  }, [filteredRows])
  const classes = useMemo(() => {
    const s = new Set<string>()
    for (const r of filteredRows) {
      for (const c of r.material_classes || []) if (c) s.add(String(c))
    }
    return Array.from(s).sort()
  }, [filteredRows])
  const subclasses = useMemo(() => {
    const s = new Set<string>()
    for (const r of filteredRows) {
      for (const c of r.material_subclasses || []) if (c) s.add(String(c))
    }
    return Array.from(s).sort()
  }, [filteredRows])

  const mapRows = useMemo(() => {
    let rows = filteredRows
    if (band) {
      const lk = LEVEL_FIELD[mapMetric]
      rows = rows.filter((r) => normalizeLevel(r[lk]) === band)
    }
    if (matCode) rows = rows.filter((r) => r.material_codes?.includes(matCode))
    if (matClass) rows = rows.filter((r) => r.material_classes?.includes(matClass))
    if (matSubclass) rows = rows.filter((r) => r.material_subclasses?.includes(matSubclass))
    if (mapSupplier) {
      const ms = String(mapSupplier).trim()
      rows = rows.filter((r) => String(r.supplier_id || '').trim() === ms)
    }
    return rows
  }, [filteredRows, band, mapMetric, matCode, matClass, matSubclass, mapSupplier])

  useEffect(() => {
    setMapSupplier(selSupplier ? String(selSupplier).trim() : '')
  }, [selSupplier])

  const metricLabel = MAP_COLOR_METRICS.find((x) => x.id === mapMetric)?.label ?? 'Overall'

  const kpiCounts = useMemo(() => {
    const d = { total: mapRows.length, CRITICAL: 0, HIGH: 0, MEDIUM: 0, LOW: 0 }
    for (const r of mapRows) {
      const lv = normalizeLevel(r.overall_risk_level)
      if (lv === 'CRITICAL') d.CRITICAL++
      else if (lv === 'HIGH') d.HIGH++
      else if (lv === 'MEDIUM') d.MEDIUM++
      else if (lv === 'LOW') d.LOW++
    }
    return d
  }, [mapRows])

  const regionCards = useMemo(() => {
    type Agg = {
      country: string
      n: number
      sumOv: number
      crit: number
      high: number
    }
    const by = new Map<string, Agg>()
    for (const r of mapRows) {
      const c = String(r.country || 'Unknown').trim() || 'Unknown'
      let a = by.get(c)
      if (!a) {
        a = { country: c, n: 0, sumOv: 0, crit: 0, high: 0 }
        by.set(c, a)
      }
      a.n += 1
      const ov = r.overall_risk_score
      if (typeof ov === 'number' && !Number.isNaN(ov)) a.sumOv += ov
      const lv = normalizeLevel(r.overall_risk_level)
      if (lv === 'CRITICAL') a.crit += 1
      if (lv === 'HIGH') a.high += 1
    }
    const list = Array.from(by.values()).filter((x) => x.n > 0)
    const hotSorted = [...list].sort(
      (a, b) => b.crit + b.high - (a.crit + a.high) || b.sumOv / b.n - a.sumOv / a.n,
    )
    const calmSorted = [...list].sort((a, b) => a.sumOv / a.n - b.sumOv / b.n)
    const hot = hotSorted.slice(0, 4)
    const calm = calmSorted.slice(0, 4)
    const finHot = topCountryByAvg(mapRows, 'financial_risk_score')
    const depHot = topCountryByAvg(mapRows, 'dependency_risk_score')
    const perfHot = topCountryByAvg(mapRows, 'performance_risk_score')
    const geoHot = topCountryByAvg(mapRows, 'geopolitical_risk_score')
    return {
      hot,
      calm,
      hotSorted,
      calmSorted,
      finHot,
      depHot,
      perfHot,
      geoHot,
      countryCount: list.length,
    }
  }, [mapRows])

  const selCls =
    'bg-white border border-slate-200 rounded-xl px-3 py-2 text-xs text-slate-800 shadow-sm focus:ring-2 focus:ring-blue-500 focus:outline-none'

  const hotShow = showAllHot ? regionCards.hotSorted : regionCards.hot
  const calmShow = showAllCalm ? regionCards.calmSorted : regionCards.calm

  return (
    <div className="bg-white border border-slate-200/90 rounded-2xl p-6 shadow-[0_4px_24px_rgba(15,23,42,0.06)] space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <h2 className="text-lg font-bold tracking-tight text-slate-900">Supplier Risk Map</h2>
        <div className="flex flex-wrap items-center gap-3">
          {overviewGeneratedAt ? (
            <p className="text-[11px] text-slate-500 tabular-nums">
              Last updated:{' '}
              <span className="font-medium text-slate-700">
                {new Date(overviewGeneratedAt).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}
              </span>
            </p>
          ) : null}
        </div>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
        <div className="rounded-xl border border-blue-100 bg-gradient-to-br from-blue-50 to-white p-3 text-center">
          <p className="text-[9px] font-bold uppercase tracking-wider text-blue-800">Total suppliers</p>
          <p className="text-2xl font-bold tabular-nums text-blue-950">{kpiCounts.total}</p>
        </div>
        <div className="rounded-xl border border-rose-100 bg-gradient-to-br from-rose-50 to-white p-3 text-center">
          <p className="text-[9px] font-bold uppercase tracking-wider text-rose-800">Critical</p>
          <p className="text-2xl font-bold tabular-nums text-rose-700">{kpiCounts.CRITICAL}</p>
        </div>
        <div className="rounded-xl border border-orange-100 bg-gradient-to-br from-orange-50 to-white p-3 text-center">
          <p className="text-[9px] font-bold uppercase tracking-wider text-orange-900">High</p>
          <p className="text-2xl font-bold tabular-nums text-orange-700">{kpiCounts.HIGH}</p>
        </div>
        <div className="rounded-xl border border-amber-100 bg-gradient-to-br from-amber-50 to-white p-3 text-center">
          <p className="text-[9px] font-bold uppercase tracking-wider text-amber-900">Medium</p>
          <p className="text-2xl font-bold tabular-nums text-amber-800">{kpiCounts.MEDIUM}</p>
        </div>
        <div className="rounded-xl border border-emerald-100 bg-gradient-to-br from-emerald-50 to-white p-3 text-center col-span-2 sm:col-span-1">
          <p className="text-[9px] font-bold uppercase tracking-wider text-emerald-800">Low</p>
          <p className="text-2xl font-bold tabular-nums text-emerald-800">{kpiCounts.LOW}</p>
        </div>
      </div>

      <div className="rounded-xl border border-slate-100 bg-slate-50/50 px-3 py-2">
        <MapLegendBar metricLabel={metricLabel.toUpperCase()} />
      </div>

      <div className="flex flex-nowrap gap-2 items-end overflow-x-auto pb-1 -mx-1 px-1">
        <div className="flex flex-col gap-0.5 min-w-[118px] shrink-0">
          <span className="text-[9px] font-bold uppercase text-slate-500">Color by pillar</span>
          <select value={mapMetric} onChange={(e) => setMapMetric(e.target.value as RiskTypeId)} className={selCls}>
            {MAP_COLOR_METRICS.map((o) => (
              <option key={o.id} value={o.id}>{o.label}</option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-0.5 min-w-[108px] shrink-0">
          <span className="text-[9px] font-bold uppercase text-slate-500">Risk band</span>
          <select value={band} onChange={(e) => setBand(e.target.value)} className={selCls}>
            <option value="">All levels</option>
            {['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'].map((lv) => (
              <option key={lv} value={lv}>{lv}</option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-0.5 min-w-[160px] shrink-0">
          <span className="text-[9px] font-bold uppercase text-slate-500">Supplier</span>
          <select
            value={mapSupplier}
            onChange={(e) => {
              const v = e.target.value
              setMapSupplier(v)
              onSelectSupplier(v)
            }}
            className={selCls}
          >
            <option value="">All suppliers</option>
            {filteredRows.map((r) => (
              <option key={r.supplier_id} value={r.supplier_id}>
                {r.supplier_id} — {r.supplier_name ?? ''}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-0.5 min-w-[118px] shrink-0">
          <span className="text-[9px] font-bold uppercase text-slate-500">Material code</span>
          <select value={matCode} onChange={(e) => setMatCode(e.target.value)} className={selCls}>
            <option value="">All materials</option>
            {materialCodes.map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-0.5 min-w-[118px] shrink-0">
          <span className="text-[9px] font-bold uppercase text-slate-500">Material class</span>
          <select value={matClass} onChange={(e) => { setMatClass(e.target.value); setMatSubclass('') }} className={selCls}>
            <option value="">All classes</option>
            {classes.map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-0.5 min-w-[118px] shrink-0">
          <span className="text-[9px] font-bold uppercase text-slate-500">Subclass</span>
          <select value={matSubclass} onChange={(e) => setMatSubclass(e.target.value)} className={selCls}>
            <option value="">All subclasses</option>
            {subclasses.map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
        </div>
        {(band || matCode || matClass || matSubclass || mapSupplier) ? (
          <button
            type="button"
            onClick={() => {
              setBand('')
              setMatCode('')
              setMatClass('')
              setMatSubclass('')
              setMapSupplier('')
              onSelectSupplier('')
            }}
            className="shrink-0 text-xs text-blue-600 hover:underline font-semibold mb-0.5 whitespace-nowrap px-1"
          >
            Reset map filters
          </button>
        ) : null}
      </div>

      {regionCards.countryCount > 0 ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="rounded-2xl border border-rose-100 bg-gradient-to-br from-rose-50 via-white to-orange-50/40 p-4 shadow-sm">
            <p className="text-[10px] font-bold uppercase tracking-wider text-rose-800 mb-1 flex items-center gap-1.5">
              <span aria-hidden>☀️</span> Most affected regions
            </p>
            <p className="text-[10px] text-rose-900/85 mb-3">By count of overall HIGH + CRITICAL suppliers in the current map set.</p>
            <ul className="space-y-2 text-[12px] text-slate-800">
              {hotShow.map((h) => (
                <li key={h.country} className="flex gap-2">
                  <span className="text-base leading-none">{countryFlagEmoji(h.country)}</span>
                  <span>
                    <span className="font-semibold">{h.country}</span>
                    {' '}
                    <span className="text-rose-700 tabular-nums">
                      {h.crit} CRIT, {h.high} HIGH ({h.n} suppliers)
                    </span>
                  </span>
                </li>
              ))}
            </ul>
            {regionCards.hotSorted.length > 4 ? (
              <button
                type="button"
                onClick={() => setShowAllHot(!showAllHot)}
                className="mt-3 text-[11px] font-semibold text-rose-700 hover:underline"
              >
                {showAllHot ? 'Show less' : 'View full list →'}
              </button>
            ) : null}
          </div>
          <div className="rounded-2xl border border-emerald-100 bg-gradient-to-br from-emerald-50 via-white to-teal-50/40 p-4 shadow-sm">
            <p className="text-[10px] font-bold uppercase tracking-wider text-emerald-900 mb-1 flex items-center gap-1.5">
              <span aria-hidden>🌿</span> Relatively calmer regions
            </p>
            <p className="text-[10px] text-emerald-900/85 mb-3">Lowest average overall risk among countries with suppliers on the map.</p>
            <ul className="space-y-2 text-[12px] text-slate-800">
              {calmShow.map((h) => (
                <li key={h.country} className="flex gap-2">
                  <span className="text-base leading-none">{countryFlagEmoji(h.country)}</span>
                  <span>
                    <span className="font-semibold">{h.country}</span>
                    {' '}
                    <span className="text-emerald-800 tabular-nums">
                      Avg overall {h.n ? (h.sumOv / h.n).toFixed(1) : '—'} (n={h.n})
                    </span>
                  </span>
                </li>
              ))}
            </ul>
            {regionCards.calmSorted.length > 4 ? (
              <button
                type="button"
                onClick={() => setShowAllCalm(!showAllCalm)}
                className="mt-3 text-[11px] font-semibold text-emerald-800 hover:underline"
              >
                {showAllCalm ? 'Show less' : 'View full list →'}
              </button>
            ) : null}
          </div>
          <div className="md:col-span-2 rounded-2xl border border-violet-100 bg-gradient-to-r from-violet-50/90 to-indigo-50/60 p-4 shadow-sm">
            <p className="text-[10px] font-bold uppercase tracking-wider text-violet-950 mb-2 flex items-center gap-1.5">
              <span aria-hidden>🎯</span> Pillar hotspots (highest country average)
            </p>
            <div className="flex flex-wrap gap-2 text-[10px]">
              {regionCards.perfHot ? (
                <span className="rounded-full bg-blue-100 px-3 py-1.5 font-semibold text-blue-950 shadow-sm">
                  Operational: {regionCards.perfHot.country} ({regionCards.perfHot.avg.toFixed(1)})
                </span>
              ) : null}
              {regionCards.finHot ? (
                <span className="rounded-full bg-purple-100 px-3 py-1.5 font-semibold text-purple-950 shadow-sm">
                  Financial: {regionCards.finHot.country} ({regionCards.finHot.avg.toFixed(1)})
                </span>
              ) : null}
              {regionCards.depHot ? (
                <span className="rounded-full bg-red-100 px-3 py-1.5 font-semibold text-red-950 shadow-sm">
                  Dependency: {regionCards.depHot.country} ({regionCards.depHot.avg.toFixed(1)})
                </span>
              ) : null}
              {regionCards.geoHot ? (
                <span className="rounded-full bg-amber-100 px-3 py-1.5 font-semibold text-amber-950 shadow-sm">
                  Geopolitical: {regionCards.geoHot.country} ({regionCards.geoHot.avg.toFixed(1)})
                </span>
              ) : null}
            </div>
          </div>
        </div>
      ) : (
        <p className="text-xs text-slate-400">No rows match the current map filters.</p>
      )}

      <Suspense
        fallback={
          <div className="flex h-[380px] items-center justify-center rounded-xl bg-slate-50 text-sm text-slate-500">
            Loading map…
          </div>
        }
      >
        <SupplierRiskMap
          rows={mapRows}
          mapMetric={mapMetric}
          height={380}
          highlightSupplierId={selSupplier || mapSupplier}
          cornerLegend
        />
      </Suspense>
    </div>
  )
}

/* kpiHelpText removed — verbose descriptions cleared from UI */

export default function AnalysisTab({
  overview,
  onReloadOverview,
  onLiveDataRefresh,
  liveRefreshing = false,
  snapshotRevision,
  alertsRefreshKey = 0,
}: {
  overview: OverviewResponse | null
  onReloadOverview?: () => Promise<unknown>
  /** Same as overview “Refresh data” — live fin/geo + alert scan (from App). */
  onLiveDataRefresh?: () => void
  liveRefreshing?: boolean
  snapshotRevision?: string
  alertsRefreshKey?: number
}) {
  const [searchParams] = useSearchParams()
  const [riskType, setRiskType] = useState<RiskTypeId>('performance')
  const [selSupplier, setSelSupplier] = useState('')
  const [selCountry, setSelCountry] = useState('')
  const [selMaterialClass, setSelMaterialClass] = useState('')
  const [selMaterialSubclass, setSelMaterialSubclass] = useState('')
  const [cascadeOpts, setCascadeOpts] = useState<CascadeResponse | null>(null)
  const [liveResult, setLiveResult] = useState<LiveRiskResult | null>(null)
  const [liveFetching, setLiveFetching] = useState(false)
  const [methodology, setMethodology] = useState<Record<string, unknown> | null>(null)
  const [syncing, setSyncing] = useState(false)
  const [levelFilter, setLevelFilter] = useState<string>('')

  useEffect(() => {
    const p = (searchParams.get('pillar') || searchParams.get('risk') || '').toLowerCase()
    const map: Record<string, RiskTypeId> = {
      geopolitical: 'geopolitical',
      geo: 'geopolitical',
      operational: 'performance',
      performance: 'performance',
      dependency: 'dependency',
      financial: 'financial',
      overall: 'overall',
    }
    if (p && map[p]) queueMicrotask(() => setRiskType(map[p]))
  }, [searchParams])

  useEffect(() => {
    const sid = (searchParams.get('supplier_id') || searchParams.get('supplier') || '').trim()
    if (sid) queueMicrotask(() => setSelSupplier(sid))
  }, [searchParams])

  useEffect(() => {
    axios.get<Record<string, unknown>>('/api/methodology').then((r) => setMethodology(r.data)).catch(() => {})
  }, [])

  useEffect(() => {
    const body: Record<string, string> = {}
    if (selSupplier) body.supplier_id = selSupplier
    if (selCountry) body.country = selCountry
    if (selMaterialClass) body.material_class = selMaterialClass
    if (selMaterialSubclass) body.material_subclass = selMaterialSubclass
    axios.post<CascadeResponse>('/api/filters/cascade', body).then((r) => setCascadeOpts(r.data)).catch(() => {})
  }, [selSupplier, selCountry, selMaterialClass, selMaterialSubclass])

  const handleSync = useCallback(() => {
    if (!onReloadOverview || syncing) return
    setSyncing(true)
    Promise.resolve(onReloadOverview())
      .catch(() => {})
      .finally(() => setSyncing(false))
  }, [onReloadOverview, syncing])

  const suppliers = cascadeOpts?.suppliers ?? overview?.suppliers?.map((s) => ({
    supplier_id: s.supplier_id, supplier_name: s.supplier_name, country: s.country,
  })) ?? []
  const countriesOpts = cascadeOpts?.countries ?? overview?.summary?.countries ?? []
  const classOpts = cascadeOpts?.material_classes?.length
    ? cascadeOpts.material_classes
    : (overview?.summary?.material_classes ?? [])
  const subclassOpts = cascadeOpts?.material_subclasses ?? []

  const filteredRows = useMemo(() => {
    let rows = overview?.suppliers ?? []
    if (selSupplier) rows = rows.filter((r) => strEq(r.supplier_id, selSupplier))
    if (selCountry) rows = rows.filter((r) => r.country === selCountry)
    if (selMaterialClass) rows = rows.filter((r) => r.material_classes?.includes(selMaterialClass))
    if (selMaterialSubclass) rows = rows.filter((r) => r.material_subclasses?.includes(selMaterialSubclass))
    return rows
  }, [overview, selSupplier, selCountry, selMaterialClass, selMaterialSubclass])

  const levelField = LEVEL_FIELD[riskType]

  const pillarElevatedRows = useMemo(() => {
    return filteredRows.filter((r) => {
      const lv = normalizeLevel(r[levelField])
      return lv === 'HIGH' || lv === 'CRITICAL'
    })
  }, [filteredRows, levelField])

  const distribution = useMemo(() => {
    const dist: RiskDist = { LOW: 0, MEDIUM: 0, HIGH: 0, CRITICAL: 0 }
    for (const r of filteredRows) {
      const lv = normalizeLevel(r[levelField])
      if (lv === 'LOW' || lv === 'MEDIUM' || lv === 'HIGH' || lv === 'CRITICAL') dist[lv]++
    }
    return dist
  }, [filteredRows, levelField])

  const kpiComponents = useMemo((): KpiComponentRow[] | null => {
    if (riskType === 'performance') {
      return extractAgg(filteredRows, 'perf_components', [
        { key: 'delivery_risk', label: 'Delivery risk' },
        { key: 'quality_risk', label: 'Quality risk' },
        { key: 'fill_rate_risk', label: 'Fill rate risk' },
        { key: 'rejection_risk', label: 'Rejection risk' },
      ])
    }
    if (riskType === 'dependency') {
      return extractAgg(filteredRows, 'dep_components', [
        { key: 'spend_concentration_risk', label: 'Spend concentration' },
        { key: 'material_single_source_risk', label: 'Single source' },
        { key: 'geographic_concentration_risk', label: 'Geo concentration' },
        { key: 'spend_volatility_risk', label: 'Spend volatility' },
        { key: 'lead_time_risk', label: 'Lead time' },
      ])
    }
    if (riskType === 'overall') {
      return [
        { key: 'op', label: 'Operational (avg)', value: numOrNull(avgNum(filteredRows, 'performance_risk_score')) },
        { key: 'fin', label: 'Financial (avg)', value: numOrNull(avgNum(filteredRows, 'financial_risk_score')) },
        { key: 'geo', label: 'Geopolitical (avg)', value: numOrNull(avgNum(filteredRows, 'geopolitical_risk_score')) },
        { key: 'dep', label: 'Dependency (avg)', value: numOrNull(avgNum(filteredRows, 'dependency_risk_score')) },
      ]
    }
    if (riskType === 'financial') {
      return extractAgg(filteredRows, 'fin_components', [
        { key: 'debt_risk', label: 'Debt risk' },
        { key: 'liquidity_risk', label: 'Liquidity risk' },
        { key: 'profitability_risk', label: 'Profitability risk' },
        { key: 'volatility_risk', label: 'Volatility risk' },
        { key: 'market_trend_risk', label: 'Market trend risk' },
        { key: 'news_sentiment_risk', label: 'News sentiment risk' },
      ])
    }
    if (riskType === 'geopolitical') {
      return extractAgg(filteredRows, 'geo_components', [
        { key: 'weather_severity_risk', label: 'Weather severity' },
        { key: 'earthquake_risk', label: 'Earthquake risk' },
        { key: 'disaster_alert_risk', label: 'Disaster alert risk' },
        { key: 'news_sentiment_risk', label: 'Conflict (news)' },
      ])
    }
    return null
  }, [filteredRows, riskType])

  const fetchLive = () => {
    if (riskType === 'overall' || riskType === 'financial') {
      if (!selSupplier) return
    }
    if (riskType === 'geopolitical' && !selSupplier && !selCountry) return

    setLiveFetching(true)
    setLiveResult(null)
    const body: Record<string, string> = { risk_type: riskType === 'overall' ? 'overall' : riskType }
    if (selSupplier) body.supplier_id = selSupplier
    if (selCountry) body.country = selCountry
    axios.post<LiveRiskResult>('/api/risk', body)
      .then((r) => { setLiveResult(r.data); setLiveFetching(false) })
      .catch((e: { response?: { data?: { error?: string } } }) => {
        setLiveResult({ error: e.response?.data?.error ?? 'Failed' })
        setLiveFetching(false)
      })
  }

  const liveComponents = useMemo((): Record<string, number | undefined> | null => {
    if (!liveResult || liveResult.error) return null
    if (riskType === 'overall') {
      return {
        Performance: liveResult.performance?.performance_risk_score,
        Financial: liveResult.financial?.financial_risk_score,
        Geopolitical: liveResult.geopolitical?.geopolitical_risk_score,
        Dependency: liveResult.dependency?.dependency_risk_score,
      }
    }
    const raw = liveResult.components ?? liveResult.financial_components
    if (!raw) return null
    const out: Record<string, number | undefined> = {}
    for (const [k, v] of Object.entries(raw)) {
      if (typeof v === 'number' && !Number.isNaN(v)) out[k] = v
      else if (v != null && !Number.isNaN(Number(v))) out[k] = Number(v)
    }
    return out
  }, [liveResult, riskType])

  const showFetchBtn = riskType === 'financial' || riskType === 'geopolitical' || riskType === 'overall'
  const fetchDisabled = liveFetching || (
    riskType === 'geopolitical' ? (!selSupplier && !selCountry) : !selSupplier
  )

  const totalInDist = Object.values(distribution).reduce((a, b) => a + b, 0)
  const chartDistribution = totalInDist > 0 ? distribution : null

  const dominantLevel = chartDistribution
    ? topLevel(chartDistribution)
    : (typeof liveResult?.overall_risk_level === 'string' ? liveResult.overall_risk_level
      : typeof liveResult?.risk_level === 'string' ? liveResult.risk_level : '—')

  const activeRiskMeta = RISK_TYPES.find((r) => r.id === riskType) ?? RISK_TYPES[0]

  return (
    <div className="max-w-[1400px] mx-auto px-6 py-8 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="h-10 w-1.5 rounded-full" style={{ backgroundColor: activeRiskMeta.color }} />
          <div>
            <h1 className="text-xl font-bold text-slate-900">{activeRiskMeta.label}</h1>
            <p className="mt-1.5 max-w-3xl text-xs leading-relaxed text-slate-600">{PILLAR_EXPLAINER[riskType]}</p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {onLiveDataRefresh ? (
            <button
              type="button"
              onClick={() => onLiveDataRefresh()}
              disabled={liveRefreshing}
              className="text-xs font-semibold px-4 py-2 rounded-lg bg-emerald-600 text-white hover:bg-emerald-500 disabled:opacity-50 shrink-0"
            >
              {liveRefreshing ? 'Refreshing…' : 'Refresh data'}
            </button>
          ) : null}
          {onReloadOverview ? (
            <button
              type="button"
              onClick={handleSync}
              disabled={syncing}
              className="text-xs font-semibold px-4 py-2 rounded-lg bg-blue-600 text-white hover:bg-blue-500 disabled:opacity-50 shrink-0"
            >
              {syncing ? 'Syncing…' : 'Sync batch scores'}
            </button>
          ) : null}
        </div>
      </div>
      {snapshotRevision ? (
        <p className="text-[10px] text-slate-500 -mt-2">
          Last overview snapshot:{' '}
          <span className="font-mono tabular-nums">{new Date(snapshotRevision).toLocaleString()}</span>
        </p>
      ) : null}

      {riskType === 'overall' && (
        <OverallWeightsPanel methodologyOverall={methodology?.overall as { components?: Array<{ id?: string; weight?: number; label?: string }> } | undefined} />
      )}

      <div className="flex items-center gap-3 flex-wrap bg-white border border-gray-200 rounded-xl p-3 shadow-sm">
        <Select
          value={selCountry}
          onChange={(v) => {
            setSelCountry(v)
            setSelSupplier('')
            setSelMaterialClass('')
            setSelMaterialSubclass('')
            setLiveResult(null)
          }}
          placeholder="All countries"
          options={countriesOpts.map((c) => ({ v: c, l: c }))}
        />
        <Select
          value={selSupplier}
          onChange={(v) => { setSelSupplier(v); setLiveResult(null) }}
          placeholder="All suppliers"
          options={suppliers.map((s) => ({ v: s.supplier_id, l: `${s.supplier_id} — ${s.supplier_name ?? ''}` }))}
          wide
        />
        <Select
          value={selMaterialClass}
          onChange={(v) => { setSelMaterialClass(v); setSelMaterialSubclass(''); setLiveResult(null) }}
          placeholder="All material classes"
          options={classOpts.map((c) => ({ v: c, l: c }))}
          wide
        />
        <Select
          value={selMaterialSubclass}
          onChange={(v) => { setSelMaterialSubclass(v); setLiveResult(null) }}
          placeholder="All material subclasses"
          options={subclassOpts.map((c) => ({ v: c, l: c }))}
          wide
        />
        {(selCountry || selSupplier || selMaterialClass || selMaterialSubclass) && (
          <button
            type="button"
            onClick={() => {
              setSelCountry('')
              setSelSupplier('')
              setSelMaterialClass('')
              setSelMaterialSubclass('')
              setLiveResult(null)
            }}
            className="text-xs text-blue-600 hover:underline font-medium ml-auto"
          >
            Clear all
          </button>
        )}
        {showFetchBtn && (
          <button
            type="button"
            onClick={fetchLive}
            disabled={fetchDisabled}
            className="ml-auto px-5 py-2 rounded-lg text-sm font-semibold bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-40 disabled:cursor-not-allowed transition-colors shadow-sm"
          >
            {liveFetching ? 'Fetching…' : (
              riskType === 'overall' ? 'Fetch live overall (all pillars)' : `Fetch live ${riskType === 'financial' ? 'financial' : 'geopolitical'}`
            )}
          </button>
        )}
      </div>

      {riskType === 'overall' && (
        <OverallRiskMapExplorer
          filteredRows={filteredRows}
          selSupplier={selSupplier}
          onSelectSupplier={(id) => { setSelSupplier(id); setLiveResult(null) }}
          overviewGeneratedAt={overview?.meta?.overview_generated_at}
        />
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        <Stat label="Suppliers matching filters" value={filteredRows.length} />
        <Stat
          label={`Elevated (${RISK_TYPES.find((r) => r.id === riskType)?.label ?? 'pillar'} HIGH/CRITICAL)`}
          value={pillarElevatedRows.length}
        />
        <Stat label="Countries" value={new Set(filteredRows.map((r) => r.country)).size} />
        <Stat label="Dominant level" value={dominantLevel} level={typeof dominantLevel === 'string' && dominantLevel !== '—' ? dominantLevel : undefined} />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-5 gap-6">
        <div className="lg:col-span-3 bg-white border border-gray-200 rounded-2xl p-5 shadow-sm">
          <h3 className="text-sm font-semibold text-gray-500 mb-4 uppercase tracking-wider">
            {RISK_TYPES.find((r) => r.id === riskType)?.label} distribution
          </h3>
          {chartDistribution ? (
            <RiskBarChart
              distribution={chartDistribution}
              color={RISK_TYPES.find((r) => r.id === riskType)?.color}
              activeLevel={levelFilter}
              onBarClick={(lv) => setLevelFilter(lv)}
            />
          ) : liveComponents && Object.values(liveComponents).some((v) => v != null && typeof v === 'number') ? (
            <RiskBarChart components={liveComponents} color={RISK_TYPES.find((r) => r.id === riskType)?.color} />
          ) : (
            <div className="h-64 flex flex-col items-center justify-center text-gray-400 text-sm text-center px-6 gap-2">
              <p>No level data for the current filters.</p>
              {riskType === 'overall' && (
                <p className="text-xs text-gray-500 max-w-md">
                  Click <strong>Sync batch scores</strong> after running{' '}
                  <code className="bg-gray-100 px-1 rounded text-[11px]">python3 -m analytics.run_analytics</code>, or restart the Flask app.
                </p>
              )}
              {showFetchBtn && riskType !== 'overall' && (
                <p className="text-xs">Try narrowing filters or use Fetch live.</p>
              )}
            </div>
          )}
        </div>
        <div className="lg:col-span-2 bg-white border border-gray-200 rounded-2xl p-5 shadow-sm">
          <h3 className="text-sm font-semibold text-gray-500 mb-4 uppercase tracking-wider">KPI components</h3>
          {kpiComponents && kpiComponents.length > 0 ? (
            <KpiPanel components={kpiComponents} />
          ) : liveComponents ? (
            <KpiPanel components={Object.entries(liveComponents).map(([k, v]) => ({
              key: k,
              label: k,
              value: typeof v === 'number' && !Number.isNaN(v) ? v : null,
            }))} />
          ) : (
            <div className="h-48 flex items-center justify-center text-gray-400 text-sm">
              {showFetchBtn ? 'Fetch live for full component breakdown where APIs apply.' : 'No KPI rows for this view.'}
            </div>
          )}
          <div className="mt-2" />
          {null}
        </div>
      </div>

      {liveResult && !liveResult.error && riskType === 'overall' && (
        <div className="bg-white border border-gray-200 rounded-2xl p-5 shadow-sm">
          <h3 className="text-sm font-semibold text-gray-500 mb-3">
            Live overall result
            <span className="ml-2 text-xs text-gray-400 font-normal">{typeof liveResult.fetched_at === 'string' ? liveResult.fetched_at : ''}</span>
          </h3>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <Mini label="Overall score" value={liveResult.overall_risk_score != null ? String(liveResult.overall_risk_score) : '—'} />
            <Mini label="Overall level" value={typeof liveResult.overall_risk_level === 'string' ? liveResult.overall_risk_level : '—'} />
            <Mini label="Country" value={typeof liveResult.country === 'string' ? liveResult.country : '—'} />
            <Mini label="Supplier" value={typeof liveResult.supplier_id === 'string' ? liveResult.supplier_id : '—'} />
          </div>
        </div>
      )}

      {liveResult && !liveResult.error && riskType !== 'overall' && (
        <div className="bg-white border border-gray-200 rounded-2xl p-5 shadow-sm">
          <h3 className="text-sm font-semibold text-gray-500 mb-3">
            Live fetch result
            <span className="ml-2 text-xs text-gray-400 font-normal">{typeof liveResult.fetched_at === 'string' ? liveResult.fetched_at : new Date().toISOString()}</span>
          </h3>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            {liveResult.composite_score != null && typeof liveResult.composite_score === 'number' && (
              <Mini label="Composite score" value={liveResult.composite_score.toFixed(1)} />
            )}
            {typeof liveResult.risk_level === 'string' && <Mini label="Risk level" value={liveResult.risk_level} />}
            {typeof liveResult.ticker === 'string' && <Mini label="Ticker" value={liveResult.ticker} />}
            {typeof liveResult.country === 'string' && <Mini label="Country" value={liveResult.country} />}
          </div>
        </div>
      )}
      {liveResult?.error && (
        <div className="bg-red-50 border border-red-200 rounded-xl p-4 text-red-700 text-sm">{liveResult.error}</div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="lg:col-span-2">
          <SupplierRiskTable
            rows={
              levelFilter
                ? filteredRows.filter((r) => normalizeLevel(r[levelField]) === levelFilter)
                : filteredRows
            }
            riskType={riskType}
            riskLabel={RISK_TYPES.find((r) => r.id === riskType)?.label ?? ''}
            filterTotalCount={filteredRows.length}
            levelFilter={levelFilter}
            onClearLevel={() => setLevelFilter('')}
          />
        </div>
        <div className="space-y-4">
          <PillarKpiTrend
            riskType={riskType}
            snapshotRevision={snapshotRevision}
            alertsRefreshKey={alertsRefreshKey}
            supplierRowsForTrendFallback={filteredRows}
          />
          {methodology && (
            <MethodologyPanel methodology={methodology} activeRisk={METH_KEY[riskType]} />
          )}
        </div>
      </div>
    </div>
  )
}

const PILLAR_TREND_KEYS: Record<RiskTypeId, { key: string; label: string; color: string }[]> = {
  overall: [
    { key: 'avg_overall', label: 'Overall', color: '#0f172a' },
    { key: 'avg_performance', label: 'Operational', color: '#2563eb' },
    { key: 'avg_financial', label: 'Financial', color: '#7c3aed' },
    { key: 'avg_geo', label: 'Geopolitical', color: '#d97706' },
    { key: 'avg_dependency', label: 'Dependency', color: '#dc2626' },
  ],
  performance: [
    { key: 'avg_performance', label: 'Operational', color: '#2563eb' },
    { key: 'avg_overall', label: 'Overall', color: '#94a3b8' },
  ],
  financial: [
    { key: 'avg_financial', label: 'Financial', color: '#7c3aed' },
    { key: 'avg_overall', label: 'Overall', color: '#94a3b8' },
  ],
  geopolitical: [
    { key: 'avg_geo', label: 'Geopolitical', color: '#d97706' },
    { key: 'avg_overall', label: 'Overall', color: '#94a3b8' },
  ],
  dependency: [
    { key: 'avg_dependency', label: 'Dependency', color: '#dc2626' },
    { key: 'avg_overall', label: 'Overall', color: '#94a3b8' },
  ],
}

type SubKpiDef = { key: string; label: string; compField: string; color: string }

const PILLAR_SUB_KPIS: Record<RiskTypeId, SubKpiDef[]> = {
  overall: [],
  performance: [
    { key: 'delivery_risk', label: 'Delivery', compField: 'perf_components', color: '#2563eb' },
    { key: 'quality_risk', label: 'Quality', compField: 'perf_components', color: '#0891b2' },
    { key: 'fill_rate_risk', label: 'Fill Rate', compField: 'perf_components', color: '#059669' },
    { key: 'rejection_risk', label: 'Rejection', compField: 'perf_components', color: '#dc2626' },
  ],
  financial: [
    { key: 'debt_risk', label: 'Debt', compField: 'fin_components', color: '#7c3aed' },
    { key: 'liquidity_risk', label: 'Liquidity', compField: 'fin_components', color: '#2563eb' },
    { key: 'profitability_risk', label: 'Profitability', compField: 'fin_components', color: '#059669' },
    { key: 'volatility_risk', label: 'Volatility', compField: 'fin_components', color: '#d97706' },
    { key: 'market_trend_risk', label: 'Market trend', compField: 'fin_components', color: '#ea580c' },
    { key: 'news_sentiment_risk', label: 'News', compField: 'fin_components', color: '#0891b2' },
  ],
  geopolitical: [
    { key: 'weather_severity_risk', label: 'Weather', compField: 'geo_components', color: '#d97706' },
    { key: 'earthquake_risk', label: 'Earthquake', compField: 'geo_components', color: '#dc2626' },
    { key: 'disaster_alert_risk', label: 'Disasters', compField: 'geo_components', color: '#9333ea' },
    { key: 'news_sentiment_risk', label: 'Conflict (news)', compField: 'geo_components', color: '#0891b2' },
  ],
  dependency: [
    { key: 'spend_concentration_risk', label: 'Spend Conc.', compField: 'dep_components', color: '#dc2626' },
    { key: 'material_single_source_risk', label: 'Single Src.', compField: 'dep_components', color: '#d97706' },
    { key: 'geographic_concentration_risk', label: 'Geo Conc.', compField: 'dep_components', color: '#2563eb' },
    { key: 'spend_volatility_risk', label: 'Volatility', compField: 'dep_components', color: '#7c3aed' },
    { key: 'lead_time_risk', label: 'Lead time', compField: 'dep_components', color: '#0d9488' },
  ],
}

const COMP_FIELD_FOR_TREND: Record<RiskTypeId, keyof SupplierRow | null> = {
  overall: null,
  performance: 'perf_components',
  financial: 'fin_components',
  geopolitical: 'geo_components',
  dependency: 'dep_components',
}

function buildPillarTrendPointFromRows(rows: SupplierRow[], capturedAt: string): Record<string, unknown> {
  const avg = (field: keyof SupplierRow): number | null => {
    const vals: number[] = []
    for (const r of rows) {
      const v = r[field]
      if (typeof v === 'number' && !Number.isNaN(v)) vals.push(v)
    }
    if (!vals.length) return null
    return vals.reduce((a, b) => a + b, 0) / vals.length
  }
  return {
    captured_at: capturedAt,
    avg_overall: avg('overall_risk_score'),
    avg_performance: avg('performance_risk_score'),
    avg_financial: avg('financial_risk_score'),
    avg_geo: avg('geopolitical_risk_score'),
    avg_dependency: avg('dependency_risk_score'),
  }
}

const NO_TREND_FALLBACK_ROWS: SupplierRow[] = []

function buildKpiTrendPointFromRows(
  rows: SupplierRow[],
  compField: keyof SupplierRow,
  defs: { key: string }[],
  capturedAt: string,
): Record<string, unknown> {
  const sums: Record<string, number> = {}
  const counts: Record<string, number> = {}
  for (const d of defs) {
    sums[d.key] = 0
    counts[d.key] = 0
  }
  let n = 0
  for (const row of rows) {
    const comp = row[compField] as Record<string, unknown> | undefined
    if (!comp || typeof comp !== 'object') continue
    n += 1
    for (const d of defs) {
      const v = comp[d.key]
      if (typeof v === 'number' && !Number.isNaN(v)) {
        sums[d.key] += v
        counts[d.key] += 1
      }
    }
  }
  const out: Record<string, unknown> = { captured_at: capturedAt, supplier_count: n }
  for (const d of defs) {
    const c = counts[d.key]
    out[`avg_${d.key}`] = c > 0 ? Math.round((sums[d.key] / c) * 10000) / 10000 : null
  }
  return out
}

/** Average numeric snapshot fields by calendar day (UTC date prefix of captured_at). */
function aggregateNumericSeriesByDay(
  points: Record<string, unknown>[],
  keys: string[],
): Record<string, unknown>[] {
  type Agg = { sums: Record<string, number>; counts: Record<string, number> }
  const byDay = new Map<string, Agg>()
  for (const pt of points) {
    const ca = String(pt.captured_at || '')
    const day = ca.slice(0, 10)
    if (day.length < 10 || day[4] !== '-') continue
    let agg = byDay.get(day)
    if (!agg) {
      agg = { sums: {}, counts: {} }
      byDay.set(day, agg)
    }
    for (const key of keys) {
      const v = pt[key]
      if (typeof v === 'number' && !Number.isNaN(v)) {
        agg.sums[key] = (agg.sums[key] || 0) + v
        agg.counts[key] = (agg.counts[key] || 0) + 1
      }
    }
  }
  return Array.from(byDay.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([day, agg]) => {
      const row: Record<string, unknown> = { t: day, day }
      for (const key of keys) {
        const c = agg.counts[key] || 0
        row[key] = c > 0 ? Math.round((agg.sums[key] / c) * 1000) / 1000 : null
      }
      return row
    })
}

function PillarKpiTrend({
  riskType,
  snapshotRevision,
  alertsRefreshKey = 0,
  supplierRowsForTrendFallback,
}: {
  riskType: RiskTypeId
  rows?: SupplierRow[]
  snapshotRevision?: string
  alertsRefreshKey?: number
  /** When SQLite has no snapshot batches yet, derive one trend point from these rows (current overview). */
  supplierRowsForTrendFallback?: SupplierRow[]
}) {
  const trendFallbackRows = supplierRowsForTrendFallback ?? NO_TREND_FALLBACK_ROWS
  const [pillarData, setPillarData] = useState<Record<string, unknown>[]>([])
  const [kpiData, setKpiData] = useState<Record<string, unknown>[]>([])
  const [trendNote, setTrendNote] = useState<string | null>(null)
  const [pillarView, setPillarView] = useState<'snapshot' | 'daily'>('snapshot')
  const [kpiView, setKpiView] = useState<'snapshot' | 'daily'>('snapshot')

  const kpiKeys = PILLAR_TREND_KEYS[riskType]
  const subKpiDefs = PILLAR_SUB_KPIS[riskType]

  const COMP_GROUP_MAP: Record<RiskTypeId, string> = {
    overall: '',
    performance: 'perf_components',
    financial: 'fin_components',
    geopolitical: 'geo_components',
    dependency: 'dep_components',
  }

  useEffect(() => {
    let cancel = false
    setTrendNote(null)
    const group = COMP_GROUP_MAP[riskType]
    const compField = COMP_FIELD_FOR_TREND[riskType]
    const capIso = snapshotRevision || new Date().toISOString()
    const subDefs = PILLAR_SUB_KPIS[riskType]

    const pTrend = axios
      .get<{ points: Record<string, unknown>[] }>('/api/store/snapshots/trend', { timeout: 30_000 })
      .then((r) => r.data.points ?? [])
      .catch(() => [] as Record<string, unknown>[])

    const kTrend = group
      ? axios
          .get<{ points: Record<string, unknown>[] }>(
            `/api/store/snapshots/trend/kpis?component_group=${encodeURIComponent(group)}`,
            { timeout: 30_000 },
          )
          .then((r) => r.data.points ?? [])
          .catch(() => [] as Record<string, unknown>[])
      : Promise.resolve([] as Record<string, unknown>[])

    Promise.all([pTrend, kTrend]).then(([pillarPtsRaw, kpiPtsRaw]) => {
      if (cancel) return
      let p = [...pillarPtsRaw].reverse()
      let k = [...kpiPtsRaw].reverse()

      if (p.length === 0 && trendFallbackRows.length > 0) {
        p = [buildPillarTrendPointFromRows(trendFallbackRows, capIso)]
        setTrendNote(
          'Showing current overview averages. Use Refresh data on the main page to build multi-point history over time.',
        )
      }

      if (
        compField &&
        k.length === 0 &&
        trendFallbackRows.length > 0 &&
        subDefs.length > 0
      ) {
        k = [buildKpiTrendPointFromRows(trendFallbackRows, compField, subDefs, capIso)]
      }

      if (!group) {
        k = []
      }

      setPillarData(p)
      setKpiData(k)
    })
  }, [riskType, snapshotRevision, alertsRefreshKey, trendFallbackRows])

  useEffect(() => {
    setPillarView('snapshot')
    setKpiView('snapshot')
  }, [riskType])

  const hasPillarData = pillarData.length > 0 && pillarData.some((pt) =>
    kpiKeys.some((k) => {
      const v = pt[k.key]
      return v != null && typeof v === 'number' && !Number.isNaN(v)
    })
  )

  const hasKpiData = kpiData.length > 0 && subKpiDefs.length > 0 && kpiData.some((pt) =>
    subKpiDefs.some((d) => {
      const v = pt[`avg_${d.key}`]
      return v != null && typeof v === 'number' && !Number.isNaN(v)
    })
  )

  if (!hasPillarData && !hasKpiData) {
    return (
      <div className="bg-white border border-gray-200 rounded-2xl p-5 shadow-sm">
        <h3 className="text-sm font-semibold text-gray-500 mb-2 uppercase tracking-wider">KPI Trend</h3>
        <p className="text-xs text-slate-400 text-center py-4">
          {trendFallbackRows.length === 0
            ? 'Load the overview (open the app or use Refresh data), then pick filters to see trends.'
            : 'No chartable scores for the current filters. Use Refresh data after suppliers have pillar scores.'}
        </p>
      </div>
    )
  }

  const pillarChartData = pillarData.map((pt) => {
    const t = String(pt.captured_at || '').slice(0, 16).replace('T', ' ')
    const entry: Record<string, unknown> = { t }
    for (const k of kpiKeys) {
      entry[k.key] = typeof pt[k.key] === 'number' ? Number((pt[k.key] as number).toFixed(1)) : null
    }
    return entry
  })

  const pillarKeysForDay = kpiKeys.map((k) => k.key)
  const pillarByDay = aggregateNumericSeriesByDay(pillarData, pillarKeysForDay)
  const pillarDayChartData = pillarByDay.map((row) => {
    const entry: Record<string, unknown> = { t: String(row.t || '').slice(5) }
    for (const k of kpiKeys) {
      entry[k.key] = typeof row[k.key] === 'number' ? Number((row[k.key] as number).toFixed(2)) : null
    }
    return entry
  })
  const showDailyPillar = pillarByDay.length > 0 && pillarData.length >= 2

  const kpiChartData = kpiData.map((pt) => {
    const t = String(pt.captured_at || '').slice(0, 16).replace('T', ' ')
    const entry: Record<string, unknown> = { t }
    for (const d of subKpiDefs) {
      const ak = `avg_${d.key}`
      entry[ak] = typeof pt[ak] === 'number' ? Number((pt[ak] as number).toFixed(1)) : null
    }
    return entry
  })

  const kpiAvgKeys = subKpiDefs.map((d) => `avg_${d.key}`)
  const kpiByDay = aggregateNumericSeriesByDay(kpiData, kpiAvgKeys)
  const kpiDayChartData = kpiByDay.map((row) => {
    const entry: Record<string, unknown> = { t: String(row.t || '').slice(5) }
    for (const d of subKpiDefs) {
      const ak = `avg_${d.key}`
      entry[ak] = typeof row[ak] === 'number' ? Number((row[ak] as number).toFixed(2)) : null
    }
    return entry
  })
  const showDailyKpi = subKpiDefs.length > 0 && kpiByDay.length > 0 && kpiData.length >= 2

  const pillarChartMode: 'snapshot' | 'daily' = showDailyPillar && pillarView === 'daily' ? 'daily' : 'snapshot'
  const pillarSeriesData = pillarChartMode === 'daily' ? pillarDayChartData : pillarChartData
  const kpiChartMode: 'snapshot' | 'daily' = showDailyKpi && kpiView === 'daily' ? 'daily' : 'snapshot'
  const kpiSeriesData = kpiChartMode === 'daily' ? kpiDayChartData : kpiChartData

  return (
    <div className="bg-white border border-gray-200 rounded-2xl p-5 shadow-sm space-y-4">
      <div>
        <div className="flex flex-wrap items-start justify-between gap-2 mb-1">
          <h3 className="text-sm font-semibold text-gray-500 uppercase tracking-wider">Pillar Score Trend</h3>
          {showDailyPillar ? (
            <label className="flex items-center gap-2 text-[10px] text-slate-600">
              <span className="font-bold uppercase tracking-wider text-slate-500">View</span>
              <select
                value={pillarView}
                onChange={(e) => setPillarView(e.target.value as 'snapshot' | 'daily')}
                className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-800 shadow-sm"
              >
                <option value="snapshot">Time-based (each batch)</option>
                <option value="daily">Daily average</option>
              </select>
            </label>
          ) : null}
        </div>
        {trendNote ? (
          <p className="text-[10px] text-amber-900/85 mb-2 leading-snug">{trendNote}</p>
        ) : null}
        <p className="text-[10px] text-slate-400 mb-2">
          {pillarChartMode === 'daily'
            ? `Daily average — ${pillarByDay.length} day(s) (mm-dd UTC). When several batches ran the same day, values are the mean of those batch averages.`
            : pillarData.length === 1
              ? 'Today\u2019s snapshot'
              : `${pillarData.length} snapshots`}
        </p>
        <div className="flex flex-wrap gap-x-3 gap-y-1 mb-2">
          {kpiKeys.map((k) => (
            <span key={k.key} className="flex items-center gap-1 text-[10px] text-slate-600">
              <span className="inline-block h-2 w-2 rounded-full" style={{ backgroundColor: k.color }} />
              {k.label}
            </span>
          ))}
        </div>
        {hasPillarData && pillarData.length >= 1 ? (
          <ResponsiveContainer width="100%" height={180}>
            <LineChart data={pillarSeriesData} margin={{ top: 4, right: 12, bottom: 4, left: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis
                dataKey="t"
                tick={{ fontSize: 9 }}
                tickFormatter={(v: string) =>
                  pillarChartMode === 'daily' ? String(v || '').trim() : (v ? v.slice(5, 11).trim() : '')}
              />
              <YAxis tick={{ fontSize: 9 }} domain={[0, 'auto']} width={28} />
              <Tooltip contentStyle={{ fontSize: 11, borderRadius: 8, border: '1px solid #e2e8f0' }} />
              {kpiKeys.map((k) => (
                <Line
                  key={pillarChartMode === 'daily' ? `d-${k.key}` : k.key}
                  dataKey={k.key}
                  name={k.label}
                  stroke={k.color}
                  strokeWidth={2}
                  strokeDasharray={pillarChartMode === 'daily' ? '6 3' : undefined}
                  dot={pillarChartMode === 'daily' ? pillarByDay.length <= 14 : pillarData.length <= 10}
                  connectNulls
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        ) : null}
      </div>

      {subKpiDefs.length > 0 && (
        <div className="border-t border-slate-100 pt-3">
          <div className="flex flex-wrap items-start justify-between gap-2 mb-1">
            <h3 className="text-sm font-semibold text-gray-500 uppercase tracking-wider">Sub-KPI Trend</h3>
            {showDailyKpi ? (
              <label className="flex items-center gap-2 text-[10px] text-slate-600">
                <span className="font-bold uppercase tracking-wider text-slate-500">View</span>
                <select
                  value={kpiView}
                  onChange={(e) => setKpiView(e.target.value as 'snapshot' | 'daily')}
                  className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-800 shadow-sm"
                >
                  <option value="snapshot">Time-based (each batch)</option>
                  <option value="daily">Daily average</option>
                </select>
              </label>
            ) : null}
          </div>
          <p className="text-[10px] text-slate-400 mb-2">
            {kpiChartMode === 'daily'
              ? 'Mean of stored sub-KPI averages per calendar day (mm-dd UTC).'
              : 'Individual risk factors stored per snapshot'}
          </p>
          <div className="flex flex-wrap gap-x-3 gap-y-1 mb-2">
            {subKpiDefs.map((d) => (
              <span key={d.key} className="flex items-center gap-1 text-[10px] text-slate-600">
                <span className="inline-block h-2 w-2 rounded-full" style={{ backgroundColor: d.color }} />
                {d.label}
              </span>
            ))}
          </div>
          {hasKpiData && kpiData.length >= 1 ? (
            <ResponsiveContainer width="100%" height={180}>
              <LineChart data={kpiSeriesData} margin={{ top: 4, right: 12, bottom: 4, left: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis
                  dataKey="t"
                  tick={{ fontSize: 9 }}
                  tickFormatter={(v: string) =>
                    kpiChartMode === 'daily' ? String(v || '').trim() : (v ? v.slice(5, 11).trim() : '')}
                />
                <YAxis tick={{ fontSize: 9 }} domain={[0, 'auto']} width={28} />
                <Tooltip contentStyle={{ fontSize: 11, borderRadius: 8, border: '1px solid #e2e8f0' }} />
                {subKpiDefs.map((d) => (
                  <Line
                    key={kpiChartMode === 'daily' ? `kd-${d.key}` : d.key}
                    dataKey={`avg_${d.key}`}
                    name={d.label}
                    stroke={d.color}
                    strokeWidth={2}
                    strokeDasharray={kpiChartMode === 'daily' ? '6 3' : undefined}
                    dot={kpiChartMode === 'daily' ? kpiByDay.length <= 14 : kpiData.length <= 10}
                    connectNulls
                  />
                ))}
              </LineChart>
            </ResponsiveContainer>
          ) : hasKpiData ? (
            <div className="grid grid-cols-2 gap-2">
              {subKpiDefs.map((d) => {
                const v = kpiData[0]?.[`avg_${d.key}`]
                const num = typeof v === 'number' ? (v as number).toFixed(1) : '—'
                return (
                  <div key={d.key} className="rounded-lg border border-slate-100 bg-slate-50/80 p-2">
                    <p className="text-[10px] text-slate-500">{d.label}</p>
                    <p className="text-base font-bold tabular-nums" style={{ color: d.color }}>{num}</p>
                  </div>
                )
              })}
            </div>
          ) : (
            <p className="text-[10px] text-slate-400 text-center py-3">Sub-KPI data will appear after the next &quot;Refresh data&quot; run.</p>
          )}
        </div>
      )}
    </div>
  )
}

function strEq(a: string | undefined, b: string): boolean {
  return String(a).trim() === String(b).trim()
}

function Select({
  value,
  onChange,
  placeholder,
  options,
  wide,
}: {
  value: string
  onChange: (v: string) => void
  placeholder: string
  options: { v: string; l: string }[]
  wide?: boolean
}) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className={`bg-gray-50 border border-gray-200 rounded-lg px-3 py-2 text-sm text-gray-700 focus:ring-2 focus:ring-blue-500 focus:outline-none ${wide ? 'min-w-[200px]' : ''}`}
    >
      <option value="">{placeholder}</option>
      {options.map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
    </select>
  )
}

function Stat({ label, value, level }: { label: string; value: string | number; level?: string }) {
  const levelColors: Record<string, string> = {
    LOW: 'text-green-600',
    MEDIUM: 'text-yellow-600',
    HIGH: 'text-orange-600',
    CRITICAL: 'text-red-600',
  }
  return (
    <div className="bg-white border border-gray-200 rounded-xl p-4 shadow-sm">
      <p className="text-xs text-gray-400 mb-1 font-medium">{label}</p>
      <p className={`text-xl font-bold ${level ? (levelColors[level] ?? 'text-gray-800') : 'text-gray-800'}`}>{value}</p>
    </div>
  )
}

function Mini({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-gray-50 rounded-lg p-3">
      <p className="text-xs text-gray-400">{label}</p>
      <p className="text-sm font-semibold text-gray-800">{value}</p>
    </div>
  )
}

function extractAgg(
  rows: SupplierRow[],
  compField: 'perf_components' | 'dep_components' | 'fin_components' | 'geo_components',
  defs: { key: string; label: string }[],
): KpiComponentRow[] {
  const sums: Record<string, number> = {}
  let n = 0
  for (const r of rows) {
    const comp = r[compField]
    if (!comp || typeof comp !== 'object') continue
    const hasAny = defs.some((d) => {
      const x = comp[d.key]
      return x != null && !Number.isNaN(Number(x))
    })
    if (!hasAny) continue
    n++
    for (const d of defs) {
      const x = comp[d.key]
      sums[d.key] = (sums[d.key] || 0) + (x != null && !Number.isNaN(Number(x)) ? Number(x) : 0)
    }
  }
  if (n === 0) return []
  return defs.map((d) => ({ ...d, value: parseFloat(((sums[d.key] || 0) / n).toFixed(1)) }))
}

function scoreFieldNum(row: SupplierRow, field: keyof SupplierRow): number | null {
  const v = row[field]
  if (typeof v === 'number' && !Number.isNaN(v)) return v
  if (v != null && v !== '' && typeof v !== 'object' && !Number.isNaN(Number(v))) return Number(v)
  return null
}

function avgNum(rows: SupplierRow[], field: keyof SupplierRow): number | null {
  const vals: number[] = []
  for (const r of rows) {
    const n = scoreFieldNum(r, field)
    if (n != null) vals.push(n)
  }
  if (!vals.length) return null
  return vals.reduce((a, b) => a + b, 0) / vals.length
}

function topLevel(dist: RiskDist): string {
  if (dist.CRITICAL > 0) return 'CRITICAL'
  if (dist.HIGH > dist.MEDIUM && dist.HIGH > dist.LOW) return 'HIGH'
  if (dist.MEDIUM > 0) return 'MEDIUM'
  return 'LOW'
}

function levelTone(lv: string | undefined | null): string {
  const s = String(lv || '').toUpperCase()
  if (s === 'CRITICAL') return 'text-red-700 bg-red-50'
  if (s === 'HIGH') return 'text-orange-800 bg-orange-50'
  if (s === 'MEDIUM') return 'text-amber-800 bg-amber-50'
  if (s === 'LOW') return 'text-emerald-800 bg-emerald-50'
  return 'text-gray-600 bg-gray-50'
}

function csvCell(v: unknown): string {
  const t = String(v ?? '')
  if (/[",\n\r]/.test(t)) return `"${t.replace(/"/g, '""')}"`
  return t
}

const SUBKPI_SPEC_BY_PAGE: Record<Exclude<RiskTypeId, 'overall'>, TopSupplierSubKpiSpec> = {
  performance: TOP_SUPPLIER_SUBKPI_BY_PILLAR.operational,
  financial: TOP_SUPPLIER_SUBKPI_BY_PILLAR.financial,
  geopolitical: TOP_SUPPLIER_SUBKPI_BY_PILLAR.geopolitical,
  dependency: TOP_SUPPLIER_SUBKPI_BY_PILLAR.dependency,
}

type SubKpiCol = { id: string; header: string; comp: keyof SupplierRow; fieldKey: string }

/** Full display names for consolidated table column headers (not the short card labels). */
const SUBKPI_FIELD_TITLE: Record<string, string> = {
  delivery_risk: 'Delivery risk',
  quality_risk: 'Quality risk',
  fill_rate_risk: 'Fill rate risk',
  rejection_risk: 'Rejection risk',
  debt_risk: 'Debt risk',
  liquidity_risk: 'Liquidity risk',
  profitability_risk: 'Profitability risk',
  volatility_risk: 'Volatility risk',
  market_trend_risk: 'Market trend risk',
  news_sentiment_risk: 'News sentiment risk',
  weather_severity_risk: 'Weather severity risk',
  earthquake_risk: 'Earthquake risk',
  disaster_alert_risk: 'Disaster alert risk',
  spend_concentration_risk: 'Spend concentration risk',
  material_single_source_risk: 'Single-source material risk',
  geographic_concentration_risk: 'Geographic concentration risk',
  spend_volatility_risk: 'Spend volatility risk',
  lead_time_risk: 'Lead time risk',
}

const SUBKPI_PILLAR_TITLE: Record<string, string> = {
  O: 'Operational',
  F: 'Financial',
  G: 'Geopolitical',
  D: 'Dependency',
}

function subKpiFullHeader(letter: string, fieldKey: string, usePillarPrefix: boolean): string {
  const metric = SUBKPI_FIELD_TITLE[fieldKey] ?? fieldKey.replace(/_/g, ' ')
  if (!usePillarPrefix) return metric
  const pillar = SUBKPI_PILLAR_TITLE[letter] ?? letter
  return `${pillar} — ${metric}`
}

function buildSubKpiColumns(riskType: RiskTypeId): SubKpiCol[] {
  const out: SubKpiCol[] = []
  const pushSpec = (letter: string, spec: TopSupplierSubKpiSpec, usePillarPrefix: boolean) => {
    for (const { key } of spec.keys) {
      out.push({
        id: `${letter}_${key}`,
        header: subKpiFullHeader(letter, key, usePillarPrefix),
        comp: spec.comp,
        fieldKey: key,
      })
    }
  }
  if (riskType === 'overall') {
    pushSpec('O', TOP_SUPPLIER_SUBKPI_BY_PILLAR.operational, true)
    pushSpec('F', TOP_SUPPLIER_SUBKPI_BY_PILLAR.financial, true)
    pushSpec('G', TOP_SUPPLIER_SUBKPI_BY_PILLAR.geopolitical, true)
    pushSpec('D', TOP_SUPPLIER_SUBKPI_BY_PILLAR.dependency, true)
    return out
  }
  const spec = SUBKPI_SPEC_BY_PAGE[riskType]
  const letter = riskType === 'performance' ? 'O' : riskType === 'financial' ? 'F' : riskType === 'geopolitical' ? 'G' : 'D'
  pushSpec(letter, spec, false)
  return out
}

function subKpiScalar(row: SupplierRow, col: SubKpiCol): number | null {
  const comp = row[col.comp] as Record<string, unknown> | undefined
  if (!comp || typeof comp !== 'object') return null
  const v = comp[col.fieldKey]
  if (v == null || typeof v !== 'number' || Number.isNaN(v)) return null
  return v
}

function subKpiCsvHeaders(riskType: RiskTypeId): string[] {
  const h: string[] = []
  const add = (pfx: string, spec: TopSupplierSubKpiSpec) => {
    for (const { key } of spec.keys) h.push(`${pfx}_${key}`)
  }
  if (riskType === 'overall') {
    add('op', TOP_SUPPLIER_SUBKPI_BY_PILLAR.operational)
    add('fin', TOP_SUPPLIER_SUBKPI_BY_PILLAR.financial)
    add('geo', TOP_SUPPLIER_SUBKPI_BY_PILLAR.geopolitical)
    add('dep', TOP_SUPPLIER_SUBKPI_BY_PILLAR.dependency)
    return h
  }
  const pfx =
    riskType === 'performance'
      ? 'op'
      : riskType === 'financial'
        ? 'fin'
        : riskType === 'geopolitical'
          ? 'geo'
          : 'dep'
  add(pfx, SUBKPI_SPEC_BY_PAGE[riskType])
  return h
}

function subKpiCsvValues(r: SupplierRow, riskType: RiskTypeId): string[] {
  const scoreBlank = (v: unknown) =>
    v != null && typeof v === 'number' && !Number.isNaN(v) ? Number(v).toFixed(1) : ''
  const add = (spec: TopSupplierSubKpiSpec) => {
    const comp = r[spec.comp] as Record<string, unknown> | undefined
    const parts: string[] = []
    for (const { key } of spec.keys) {
      const v = comp && typeof comp === 'object' ? comp[key] : undefined
      parts.push(scoreBlank(v))
    }
    return parts
  }
  if (riskType === 'overall') {
    return [
      ...add(TOP_SUPPLIER_SUBKPI_BY_PILLAR.operational),
      ...add(TOP_SUPPLIER_SUBKPI_BY_PILLAR.financial),
      ...add(TOP_SUPPLIER_SUBKPI_BY_PILLAR.geopolitical),
      ...add(TOP_SUPPLIER_SUBKPI_BY_PILLAR.dependency),
    ]
  }
  return add(SUBKPI_SPEC_BY_PAGE[riskType])
}

function SupplierRiskTable({
  rows,
  riskType,
  riskLabel,
  filterTotalCount,
  levelFilter,
  onClearLevel,
}: {
  rows: SupplierRow[]
  riskType: RiskTypeId
  riskLabel: string
  filterTotalCount?: number
  levelFilter?: string
  onClearLevel?: () => void
}) {
  const sortKey = SORT_SCORE_FIELD[riskType]
  const allSubKpiCols = useMemo(() => buildSubKpiColumns(riskType), [riskType])
  const [subKpiVisible, setSubKpiVisible] = useState<Record<string, boolean>>({})

  useEffect(() => {
    setSubKpiVisible((prev) => {
      const next: Record<string, boolean> = {}
      for (const c of allSubKpiCols) {
        next[c.id] = prev[c.id] !== false
      }
      return next
    })
  }, [allSubKpiCols])

  const visibleSubKpiCols = useMemo(
    () => allSubKpiCols.filter((c) => subKpiVisible[c.id] !== false),
    [allSubKpiCols, subKpiVisible],
  )

  const sorted = useMemo(() => {
    return [...rows].sort((a, b) => {
      const sa = scoreFieldNum(a, sortKey)
      const sb = scoreFieldNum(b, sortKey)
      if (sa != null && sb != null && sa !== sb) return sb - sa
      if (sa != null && sb == null) return -1
      if (sa == null && sb != null) return 1
      return String(a.supplier_id).localeCompare(String(b.supplier_id))
    })
  }, [rows, sortKey])

  const score = (n: number | null | undefined) =>
    n != null && !Number.isNaN(Number(n)) ? Number(n).toFixed(1) : '—'

  const downloadCsv = () => {
    const cols = PILLAR_COLS[riskType]
    const headers = [
      'supplier_id',
      'supplier_name',
      'country',
      'material_classes',
      'material_subclasses',
      ...cols.flatMap((c) => [`${c.header}_score`, `${c.header}_level`]),
      ...subKpiCsvHeaders(riskType),
      'material_codes',
    ]
    const lines = [headers.join(',')]
    for (const r of sorted) {
      const cells = [
        r.supplier_id,
        r.supplier_name ?? '',
        r.country ?? '',
        (r.material_classes ?? []).join('; '),
        (r.material_subclasses ?? []).join('; '),
        ...cols.flatMap((c) => {
          const v = r[c.scoreKey]
          const lv = r[c.levelKey]
          return [score(typeof v === 'number' ? v : null), typeof lv === 'string' ? lv : '']
        }),
        ...subKpiCsvValues(r, riskType),
        (r.material_codes ?? []).join('; '),
      ].map(csvCell)
      lines.push(cells.join(','))
    }
    const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = `suppliers_${riskType}_${new Date().toISOString().slice(0, 10)}.csv`
    a.click()
    URL.revokeObjectURL(a.href)
  }

  return (
    <div className="bg-white border border-gray-200 rounded-2xl p-5 shadow-sm overflow-hidden">
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between mb-3">
        <div className="flex flex-wrap items-center gap-3">
          <h3 className="text-sm font-semibold text-gray-500 uppercase tracking-wider">Consolidated supplier table</h3>
          {levelFilter ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-blue-100 px-2.5 py-0.5 text-[11px] font-semibold text-blue-800">
              Level: {levelFilter}
              <button type="button" onClick={onClearLevel} className="ml-1 text-blue-600 hover:text-blue-800">
                ×
              </button>
            </span>
          ) : null}
        </div>
        <button
          type="button"
          onClick={downloadCsv}
          disabled={sorted.length === 0}
          className="rounded-lg border border-gray-200 bg-gray-50 px-3 py-1.5 text-[11px] font-semibold text-gray-800 hover:bg-gray-100 disabled:cursor-not-allowed disabled:opacity-50"
        >
          Download CSV
        </button>
      </div>
      <p className="text-xs text-gray-500 mb-2">
        <strong className="text-gray-700">{sorted.length}</strong> row(s) shown
        {levelFilter ? ` · ${riskLabel} level = ${levelFilter}` : ` · all levels`}
        {filterTotalCount != null ? ` · ${filterTotalCount} supplier(s) match page filters` : null}. Sorted by{' '}
        <strong className="text-gray-700">{riskLabel}</strong> score (highest first). Each sub-KPI is its own column
        (0–100). Click a distribution bar to focus one level; × clears the level filter.
      </p>
      <div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-gray-100 bg-gray-50/80 px-3 py-2">
        <span className="text-[10px] font-bold uppercase tracking-wider text-gray-500">Sub-KPI columns</span>
        {allSubKpiCols.map((c) => (
          <label key={c.id} className="inline-flex items-center gap-1 text-[10px] text-gray-700 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={subKpiVisible[c.id] !== false}
              onChange={(e) => setSubKpiVisible((prev) => ({ ...prev, [c.id]: e.target.checked }))}
              className="rounded border-gray-300 text-blue-600 focus:ring-blue-500"
            />
            <span title={c.id}>{c.header}</span>
          </label>
        ))}
      </div>
      <div className="max-h-[min(70vh,560px)] overflow-auto rounded-lg border border-gray-100">
        <PillarTable rows={sorted} riskType={riskType} score={score} subKpiCols={visibleSubKpiCols} />
      </div>
    </div>
  )
}

type ColDef = { header: string; scoreKey: keyof SupplierRow; levelKey: keyof SupplierRow }

const PILLAR_COLS: Record<RiskTypeId, ColDef[]> = {
  overall: [
    { header: 'Overall', scoreKey: 'overall_risk_score', levelKey: 'overall_risk_level' },
    { header: 'Operational', scoreKey: 'performance_risk_score', levelKey: 'performance_risk_level' },
    { header: 'Financial', scoreKey: 'financial_risk_score', levelKey: 'financial_risk_level' },
    { header: 'Geopolitical', scoreKey: 'geopolitical_risk_score', levelKey: 'geopolitical_risk_level' },
    { header: 'Dependency', scoreKey: 'dependency_risk_score', levelKey: 'dependency_risk_level' },
  ],
  performance: [
    { header: 'Operational', scoreKey: 'performance_risk_score', levelKey: 'performance_risk_level' },
    { header: 'Overall', scoreKey: 'overall_risk_score', levelKey: 'overall_risk_level' },
  ],
  financial: [
    { header: 'Financial', scoreKey: 'financial_risk_score', levelKey: 'financial_risk_level' },
    { header: 'Overall', scoreKey: 'overall_risk_score', levelKey: 'overall_risk_level' },
  ],
  geopolitical: [
    { header: 'Geopolitical', scoreKey: 'geopolitical_risk_score', levelKey: 'geopolitical_risk_level' },
    { header: 'Overall', scoreKey: 'overall_risk_score', levelKey: 'overall_risk_level' },
  ],
  dependency: [
    { header: 'Dependency', scoreKey: 'dependency_risk_score', levelKey: 'dependency_risk_level' },
    { header: 'Overall', scoreKey: 'overall_risk_score', levelKey: 'overall_risk_level' },
  ],
}

function PillarTable({
  rows,
  riskType,
  score,
  subKpiCols,
}: {
  rows: SupplierRow[]
  riskType: RiskTypeId
  score: (n: number | null | undefined) => string
  subKpiCols: SubKpiCol[]
}) {
  const cols = PILLAR_COLS[riskType]
  const colSpan = 5 + cols.length * 2 + subKpiCols.length + 1
  return (
    <table className="w-full min-w-[960px] text-left text-xs">
      <thead className="sticky top-0 z-20 bg-gray-50 text-[10px] font-bold uppercase tracking-wider text-gray-500 shadow-sm">
        <tr>
          <th className="px-3 py-2 sticky left-0 bg-gray-50 z-30 border-r border-gray-100">Supplier</th>
          <th className="px-3 py-2 min-w-[120px]">Name</th>
          <th className="px-3 py-2">Country</th>
          <th className="px-3 py-2 min-w-[100px]">Mat. class</th>
          <th className="px-3 py-2 min-w-[100px]">Mat. subclass</th>
          {cols.map((c, i) => (
            <th key={c.scoreKey} colSpan={2} className={`px-3 py-2 ${i === 0 ? 'bg-blue-50/90 ring-1 ring-blue-200/80' : ''}`}>
              {c.header}
            </th>
          ))}
          {subKpiCols.map((sk) => (
            <th
              key={sk.id}
              className="px-2 py-2 min-w-[7.5rem] max-w-[10rem] whitespace-normal leading-tight bg-gray-50/90 border-l border-gray-100"
              title={`${sk.header} (0–100)`}
            >
              {sk.header}
            </th>
          ))}
          <th className="px-3 py-2 min-w-[180px]">Material codes</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-gray-100">
        {rows.length === 0 ? (
          <tr>
            <td colSpan={colSpan} className="px-3 py-10 text-center text-sm text-gray-500">
              No suppliers match this filter. Try widening filters or another risk category.
            </td>
          </tr>
        ) : null}
        {rows.map((r) => (
          <tr key={r.supplier_id} className="hover:bg-gray-50/80">
            <td className="px-3 py-2 font-mono font-semibold text-gray-900 sticky left-0 z-[1] border-r border-gray-100 bg-white">
              {r.supplier_id}
            </td>
            <td className="px-3 py-2 text-gray-800 max-w-[200px] whitespace-normal break-words" title={r.supplier_name}>
              {r.supplier_name ?? '\u2014'}
            </td>
            <td className="px-3 py-2 text-gray-700 whitespace-nowrap">{r.country ?? '\u2014'}</td>
            <td className="px-3 py-2 text-gray-600 max-w-[200px] whitespace-normal break-words text-[11px]">
              {(r.material_classes ?? []).length ? (r.material_classes ?? []).join(', ') : '\u2014'}
            </td>
            <td className="px-3 py-2 text-gray-600 max-w-[200px] whitespace-normal break-words text-[11px]">
              {(r.material_subclasses ?? []).length ? (r.material_subclasses ?? []).join(', ') : '\u2014'}
            </td>
            {cols.map((c, i) => {
              const v = r[c.scoreKey]
              const lv = r[c.levelKey]
              const primary = i === 0
              return (
                <td key={c.scoreKey} colSpan={2} className={`px-3 py-2 whitespace-nowrap ${primary ? 'bg-blue-50/60' : ''}`}>
                  <span className="tabular-nums font-medium mr-2">{score(typeof v === 'number' ? v : null)}</span>
                  {typeof lv === 'string' && lv ? (
                    <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${levelTone(lv)}`}>{lv}</span>
                  ) : null}
                </td>
              )
            })}
            {subKpiCols.map((sk) => {
              const n = subKpiScalar(r, sk)
              return (
                <td
                  key={sk.id}
                  className="px-2 py-2 text-[10px] tabular-nums text-gray-800 text-right border-l border-gray-100 bg-gray-50/30"
                  title={`${sk.id} (0–100)`}
                >
                  {n != null ? n.toFixed(1) : '\u2014'}
                </td>
              )
            })}
            <td className="px-3 py-2 text-gray-600 max-w-[320px] whitespace-normal break-words text-[11px]">
              {(r.material_codes ?? []).length ? (r.material_codes ?? []).join(', ') : '\u2014'}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
