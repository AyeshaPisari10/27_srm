import { useCallback, useRef, useState, type FormEvent } from 'react'
import axios from 'axios'

type ChatRole = 'user' | 'assistant'

const ASSISTANT_INTRO =
  "Hi — I'm your supply-chain risk assistant.\n\n" +
  'Ask in plain language about alerts, critical suppliers, alternates for a supplier ID (e.g. V001), portfolio summaries, pillar levels, spend/exposure, and risk trends. ' +
  'I answer from the same structured data as the dashboard; use supplier IDs when you mean a specific vendor.'

/** User-facing reply when the question is outside supported routes or the backend returns a capability error. */
function unsupportedCapabilityReply(): string {
  return (
    "I don't currently have the capability to answer that question.\n\n" +
    'This assistant is limited to structured topics such as critical-supplier counts aligned with overall CRITICAL risk (dashboard KPI), alternate sourcing for critical suppliers or by country (then pick a focal V###), portfolio summaries, pillar-level counts, critical-supplier lists, pillar methodology (weights, formulas, bands from config) when Azure is configured, spend-at-risk style metrics, and supported risk-trend views. ' +
    'Try rephrasing with a supplier ID or one of those topics, or explore the dashboards for broader analysis.'
  )
}

function isUnsupportedCapabilityError(err: string | undefined): boolean {
  if (!err) return false
  const e = err.trim().toLowerCase()
  if (e === 'no_matching_query' || e === 'message is required') return true
  if (e.includes('no query resolved')) return true
  if (e.includes('azure openai not configured')) return true
  return false
}

interface Msg {
  role: ChatRole
  text: string
}

export default function AssistantChatCore({ compact = false }: { compact?: boolean }) {
  const [input, setInput] = useState('')
  const [msgs, setMsgs] = useState<Msg[]>([{ role: 'assistant', text: ASSISTANT_INTRO }])
  const [busy, setBusy] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)

  const scrollEnd = () => queueMicrotask(() => endRef.current?.scrollIntoView({ behavior: 'smooth' }))

  const send = useCallback(
    async (message: string) => {
      const m = message.trim()
      if (!m || busy) return
      setBusy(true)
      setMsgs((x) => [...x, { role: 'user', text: m }])
      scrollEnd()
      try {
        const r = await axios.post<{
          summary_text?: string
          error?: string
          hint?: string
          query?: string
          result?: unknown
          source?: string
          orchestrator?: string
        }>('/api/chat/analytics', { message: m, use_llm_fallback: true }, { timeout: 120000 })
        if (r.data.error && !r.data.summary_text) {
          const raw = String(r.data.error)
          const text = isUnsupportedCapabilityError(raw) ? unsupportedCapabilityReply() : raw + (r.data.hint ? `\n\n${r.data.hint}` : '')
          setMsgs((x) => [...x, { role: 'assistant', text }])
        } else {
          const fromResult =
            r.data.result != null
              ? JSON.stringify(r.data.result, null, 2).slice(0, 14000)
              : ''
          const body =
            (r.data.summary_text ?? '').trim() ||
            fromResult ||
            (r.data.error ? String(r.data.error) : '') ||
            'No response.'
          const metaBits: string[] = []
          if (r.data.orchestrator === 'langgraph') metaBits.push('LangGraph')
          if (r.data.source) metaBits.push(`source: ${r.data.source}`)
          const meta = metaBits.length ? `\n\n— _${metaBits.join(' · ')}_` : ''
          setMsgs((x) => [...x, { role: 'assistant', text: body + meta }])
        }
      } catch (e: unknown) {
        const ax = e as { response?: { data?: { error?: string; hint?: string } } }
        const err = String(ax.response?.data?.error || (e instanceof Error ? e.message : 'Request failed'))
        const hint = ax.response?.data?.hint
        const text = isUnsupportedCapabilityError(err)
          ? unsupportedCapabilityReply()
          : err + (hint ? `\n\n${hint}` : '')
        setMsgs((x) => [...x, { role: 'assistant', text }])
      } finally {
        setBusy(false)
        scrollEnd()
      }
    },
    [busy],
  )

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    const t = input.trim()
    if (!t) return
    setInput('')
    void send(t)
  }

  const downloadReport = useCallback(() => {
    if (msgs.length < 2) return
    const lines = [
      'SUPPLY RISK MANAGEMENT — Chat Report',
      `Generated: ${new Date().toISOString()}`,
      '='.repeat(60),
      '',
    ]
    for (const m of msgs) {
      lines.push(`[${m.role.toUpperCase()}]`)
      lines.push(m.text)
      lines.push('')
      lines.push('-'.repeat(40))
      lines.push('')
    }
    const blob = new Blob([lines.join('\n')], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `SRM_Chat_Report_${new Date().toISOString().slice(0, 10)}.txt`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  }, [msgs])

  return (
    <div className={compact ? 'flex min-h-0 flex-1 flex-col' : 'mx-auto max-w-3xl px-4 py-8 sm:px-6'}>
      {!compact && (
        <h1 className="text-xl font-bold text-slate-900">Assistant</h1>
      )}

      <div
        className={
          compact
            ? 'mt-2 flex min-h-[280px] max-h-[min(60vh,540px)] flex-1 flex-col rounded-xl border border-slate-200 bg-white shadow-sm'
            : 'mt-4 flex max-h-[min(65vh,620px)] flex-col rounded-2xl border border-slate-200 bg-white shadow-sm'
        }
      >
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3 scrollbar-thin">
          {msgs.map((m, i) => (
            <div
              key={i}
              className={`rounded-xl px-3 py-2.5 text-sm leading-relaxed ${
                m.role === 'user' ? 'ml-8 bg-slate-900 text-white' : 'mr-6 bg-slate-100 text-slate-800'
              }`}
            >
              <p className="whitespace-pre-wrap">{m.text}</p>
            </div>
          ))}
          <div ref={endRef} />
        </div>
        <form onSubmit={onSubmit} className="flex gap-2 border-t border-slate-200 p-2.5 sm:p-3">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask about alerts, alternates, portfolio risk, critical suppliers, spend at risk, or trends…"
            disabled={busy}
            className="min-w-0 flex-1 rounded-xl border border-slate-200 px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500/30"
          />
          <button
            type="button"
            disabled={busy || msgs.length < 2}
            onClick={downloadReport}
            title="Download chat transcript"
            className="shrink-0 rounded-xl border border-slate-200 bg-white px-2.5 py-2.5 text-xs font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-40"
          >
            ↓
          </button>
          <button
            type="submit"
            disabled={busy || !input.trim()}
            className="shrink-0 rounded-xl bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-50"
          >
            {busy ? '…' : 'Send'}
          </button>
        </form>
      </div>
    </div>
  )
}
