import { useEffect, useMemo, useState } from 'react'
import axios from 'axios'
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import type { SupplierRow } from '../../types/overview'

type SnapPoint = {
  captured_at?: string
  overall_score?: number | null
  performance_score?: number | null
  financial_score?: number | null
  geo_score?: number | null
  dependency_score?: number | null
  components?: Partial<Record<'performance' | 'financial' | 'geopolitical' | 'dependency', Record<string, number>>>
}

const PILLAR_COLORS = {
  overall: '#0f172a',
  performance: '#2563eb',
  financial: '#7c3aed',
  geo: '#ea580c',
  dependency: '#db2777',
} as const

type PillarId = 'performance' | 'financial' | 'geopolitical' | 'dependency'

function roundScore1(v: number | null | undefined): number | null {
  if (v == null || Number.isNaN(Number(v))) return null
  return Math.round(Number(v) * 10) / 10
}

function rowComponents(
  row: SupplierRow | undefined,
  pillar: PillarId,
): Record<string, number> | null {
  if (!row) return null
  const m: Record<PillarId, Record<string, number | null | undefined> | undefined> = {
    performance: row.perf_components,
    financial: row.fin_components,
    geopolitical: row.geo_components,
    dependency: row.dep_components,
  }
  const raw = m[pillar]
  if (!raw || typeof raw !== 'object') return null
  const out: Record<string, number> = {}
  for (const [k, v] of Object.entries(raw)) {
    if (typeof v === 'number' && !Number.isNaN(v)) out[k] = v
  }
  return Object.keys(out).length ? out : null
}

export default function AlertSupplierTrendCharts({
  supplierId,
  supplierRow,
}: {
  supplierId: string
  supplierRow?: SupplierRow
}) {
  const [points, setPoints] = useState<SnapPoint[]>([])
  const [loading, setLoading] = useState(true)
  const [grain, setGrain] = useState<'batch' | 'day'>('batch')
  const [pillar, setPillar] = useState<PillarId>('performance')
  const [subKeys, setSubKeys] = useState<Set<string>>(new Set())

  useEffect(() => {
    const sid = String(supplierId || '').trim()
    if (!sid) {
      setPoints([])
      setLoading(false)
      return
    }
    let cancel = false
    setLoading(true)
    axios
      .post<{ result?: { points?: SnapPoint[] } }>('/api/metrics/query', {
        query: 'supplier_snapshot_series',
        params: { supplier_id: sid, limit: 200, expand_components: 1 },
      })
      .then((r) => {
        if (!cancel) setPoints(r.data.result?.points ?? [])
      })
      .catch(() => {
        if (!cancel) setPoints([])
      })
      .finally(() => {
        if (!cancel) setLoading(false)
      })
    return () => {
      cancel = true
    }
  }, [supplierId])

  const pillarSeries = useMemo(() => {
    const chrono = [...points].reverse()
    if (grain === 'batch') {
      return chrono.map((p) => ({
        label: (p.captured_at || '').slice(5, 16).replace('T', ' '),
        captured_at: p.captured_at,
        overall: roundScore1(p.overall_score ?? null),
        performance: roundScore1(p.performance_score ?? null),
        financial: roundScore1(p.financial_score ?? null),
        geo: roundScore1(p.geo_score ?? null),
        dependency: roundScore1(p.dependency_score ?? null),
        components: p.components,
      }))
    }
    const byDay = new Map<string, SnapPoint[]>()
    for (const p of chrono) {
      const d = (p.captured_at || '').slice(0, 10)
      if (!d) continue
      if (!byDay.has(d)) byDay.set(d, [])
      byDay.get(d)!.push(p)
    }
    const keys = [...byDay.keys()].sort()
    return keys.map((d) => {
      const pts = byDay.get(d)!
      const mean = (fn: (x: SnapPoint) => number | null | undefined) => {
        const vals = pts.map(fn).filter((v): v is number => typeof v === 'number' && !Number.isNaN(v))
        if (!vals.length) return null
        return vals.reduce((a, b) => a + b, 0) / vals.length
      }
      const last = pts[pts.length - 1]
      return {
        label: d.slice(5),
        captured_at: d,
        overall: roundScore1(mean((x) => x.overall_score ?? null)),
        performance: roundScore1(mean((x) => x.performance_score ?? null)),
        financial: roundScore1(mean((x) => x.financial_score ?? null)),
        geo: roundScore1(mean((x) => x.geo_score ?? null)),
        dependency: roundScore1(mean((x) => x.dependency_score ?? null)),
        components: last?.components,
      }
    })
  }, [points, grain])

  const availableSubKeys = useMemo(() => {
    const found = new Set<string>()
    for (const row of pillarSeries) {
      const block = row.components?.[pillar]
      if (!block) continue
      Object.keys(block).forEach((k) => found.add(k))
    }
    return [...found].sort()
  }, [pillarSeries, pillar])

  useEffect(() => {
    setSubKeys(new Set(availableSubKeys.slice(0, 4)))
  }, [pillar, availableSubKeys.join('|')])

  const subChartData = useMemo(() => {
    return pillarSeries.map((row) => {
      const out: Record<string, string | number | null> = {
        label: row.label,
      }
      const block = row.components?.[pillar]
      for (const k of subKeys) {
        const v = block?.[k]
        out[k] = typeof v === 'number' && !Number.isNaN(v) ? Math.round(v * 10) / 10 : null
      }
      return out
    })
  }, [pillarSeries, pillar, subKeys])

  const hasMainTrend = pillarSeries.some(
    (r) =>
      r.overall != null ||
      r.performance != null ||
      r.financial != null ||
      r.geo != null ||
      r.dependency != null,
  )

  const liveBar = rowComponents(supplierRow, pillar)
  const hasSubHistory = availableSubKeys.length > 0
  const hasSubChart = subKeys.size > 0 && subChartData.some((r) => [...subKeys].some((k) => r[k] != null))

  if (!String(supplierId || '').trim()) return null

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[10px] font-bold uppercase tracking-wider text-slate-500">Risk trend</span>
        <select
          value={grain}
          onChange={(e) => setGrain(e.target.value as 'batch' | 'day')}
          className="h-8 rounded-lg border border-slate-200 bg-white px-2 text-[11px] font-medium text-slate-800"
        >
          <option value="batch">By snapshot (time of refresh)</option>
          <option value="day">By calendar day (mean)</option>
        </select>
      </div>

      <div className="h-[220px] w-full rounded-lg border border-slate-100 bg-white p-2">
        {loading ? (
          <div className="flex h-full items-center justify-center text-[11px] text-slate-400">Loading snapshot history…</div>
        ) : !hasMainTrend ? (
          <div className="flex h-full items-center justify-center px-4 text-center text-[11px] text-slate-500">
            No stored snapshots yet for this supplier. Refresh the portfolio a few times to build history.
          </div>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={pillarSeries} margin={{ top: 4, right: 8, left: -12, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="label" tick={{ fontSize: 9 }} interval="preserveStartEnd" />
              <YAxis domain={[0, 100]} tick={{ fontSize: 9 }} width={32} />
              <Tooltip
                formatter={(value) =>
                  typeof value === 'number' && !Number.isNaN(value)
                    ? value.toFixed(1)
                    : value != null
                      ? String(value)
                      : ''
                }
              />
              <Legend wrapperStyle={{ fontSize: 10 }} />
              <Line type="monotone" dataKey="overall" name="Overall" stroke={PILLAR_COLORS.overall} strokeWidth={2} dot={false} connectNulls />
              <Line type="monotone" dataKey="performance" name="Operational" stroke={PILLAR_COLORS.performance} strokeWidth={1.5} dot={false} connectNulls />
              <Line type="monotone" dataKey="financial" name="Financial" stroke={PILLAR_COLORS.financial} strokeWidth={1.5} dot={false} connectNulls />
              <Line type="monotone" dataKey="geo" name="Geopolitical" stroke={PILLAR_COLORS.geo} strokeWidth={1.5} dot={false} connectNulls />
              <Line type="monotone" dataKey="dependency" name="Dependency" stroke={PILLAR_COLORS.dependency} strokeWidth={1.5} dot={false} connectNulls />
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>

      <div>
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <span className="text-[10px] font-bold uppercase tracking-wider text-slate-500">Sub-KPIs (0–100)</span>
          <select
            value={pillar}
            onChange={(e) => setPillar(e.target.value as PillarId)}
            className="h-8 rounded-lg border border-slate-200 bg-white px-2 text-[11px] font-medium text-slate-800"
          >
            <option value="performance">Operational</option>
            <option value="financial">Financial</option>
            <option value="geopolitical">Geopolitical</option>
            <option value="dependency">Dependency</option>
          </select>
        </div>
        {liveBar && !hasSubHistory ? (
          <div className="rounded-lg border border-amber-100 bg-amber-50/40 px-3 py-2 text-[11px] text-amber-950">
            Historical sub-KPI series is not in snapshots yet. Current refresh values for <strong>{pillar}</strong>:
            <ul className="mt-1 list-inside list-disc text-slate-800">
              {Object.entries(liveBar).map(([k, v]) => (
                <li key={k} className="tabular-nums">
                  {k.replace(/_/g, ' ')}: {v.toFixed(1)}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {hasSubHistory ? (
          <div className="mb-2 flex flex-wrap gap-2">
            {availableSubKeys.map((k) => (
              <label key={k} className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[10px] font-medium text-slate-700">
                <input
                  type="checkbox"
                  checked={subKeys.has(k)}
                  onChange={() => {
                    setSubKeys((prev) => {
                      const n = new Set(prev)
                      if (n.has(k)) n.delete(k)
                      else n.add(k)
                      return n
                    })
                  }}
                  className="rounded border-slate-300"
                />
                {k.replace(/_/g, ' ')}
              </label>
            ))}
          </div>
        ) : null}
        <div className="h-[200px] w-full rounded-lg border border-slate-100 bg-white p-2">
          {!hasSubHistory ? (
            <div className="flex h-full items-center justify-center text-[11px] text-slate-400">
              No sub-KPI history in snapshots for this pillar.
            </div>
          ) : !hasSubChart ? (
            <div className="flex h-full items-center justify-center text-[11px] text-slate-400">
              Select at least one sub-KPI above.
            </div>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={subChartData} margin={{ top: 4, right: 8, left: -12, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="label" tick={{ fontSize: 9 }} interval="preserveStartEnd" />
                <YAxis domain={[0, 100]} tick={{ fontSize: 9 }} width={32} />
                <Tooltip
                  formatter={(value) =>
                    typeof value === 'number' && !Number.isNaN(value)
                      ? value.toFixed(1)
                      : value != null
                        ? String(value)
                        : ''
                  }
                />
                <Legend wrapperStyle={{ fontSize: 9 }} />
                {[...subKeys].map((k, i) => (
                  <Line
                    key={k}
                    type="monotone"
                    dataKey={k}
                    name={k.replace(/_/g, ' ')}
                    stroke={['#0ea5e9', '#a855f7', '#f97316', '#14b8a6', '#64748b'][i % 5]}
                    strokeWidth={1.5}
                    dot={false}
                    connectNulls
                  />
                ))}
              </LineChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>
    </div>
  )
}
