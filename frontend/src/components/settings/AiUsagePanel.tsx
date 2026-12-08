import { Coins, Cpu, RefreshCw, Sparkles } from 'lucide-react';
import type { AiUsageResponse } from '../../types/api';
import { formatTimeVi, formatTokens, formatUsd } from '../../utils/format';

interface AiUsagePanelProps {
  usage: AiUsageResponse | null;
  loading: boolean;
  onRefresh: () => void;
}

export function AiUsagePanel({ usage, loading, onRefresh }: AiUsagePanelProps) {
  const llm = usage?.by_provider.llm;
  const jev = usage?.by_provider.jev;

  return (
    <section className="space-y-4 rounded-xl border border-slate-800/90 bg-[#0e1622] p-5">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
        <div className="flex items-center gap-2">
          <Coins className="h-4 w-4 text-amber-400" />
          <h2 className="text-sm font-bold text-white">AI Token &amp; Chi Phí (LLM + TypeSafe Jev)</h2>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          className="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-semibold text-slate-200 hover:bg-slate-800 disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
          <span>Làm Mới Chi Phí</span>
        </button>
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div className="rounded-lg border border-slate-800 bg-[#0a1019] p-3">
          <div className="text-[11px] text-slate-400">Tổng Chi Phí AI (USD)</div>
          <div className="mt-1 font-mono-num text-xl font-bold text-amber-300">
            {formatUsd(usage?.total_cost_usd ?? 0, 4)}
          </div>
          <div className="text-[11px] text-slate-400">24h qua: {formatUsd(usage?.last_24h_cost_usd ?? 0, 4)}</div>
        </div>

        <div className="rounded-lg border border-slate-800 bg-[#0a1019] p-3">
          <div className="text-[11px] text-slate-400">Tổng Token &amp; Lượt Gọi</div>
          <div className="mt-1 font-mono-num text-xl font-bold text-cyan-300">
            {formatTokens(usage?.total_tokens ?? 0)}
          </div>
          <div className="text-[11px] text-slate-400">{usage?.total_calls ?? 0} lượt gọi API</div>
        </div>

        <div className="rounded-lg border border-slate-800 bg-[#0a1019] p-3">
          <div className="flex items-center justify-between text-[11px] text-slate-400">
            <span>LLM Reasoning</span>
            <Sparkles className="h-3.5 w-3.5 text-amber-400" />
          </div>
          <div className="mt-1 font-mono-num text-lg font-bold text-white">{formatUsd(llm?.cost_usd ?? 0, 4)}</div>
          <div className="font-mono-num text-[10.5px] text-slate-400">
            {llm?.calls ?? 0} calls • {formatTokens(llm?.input_tokens ?? 0)} in / {formatTokens(llm?.output_tokens ?? 0)} out
          </div>
        </div>

        <div className="rounded-lg border border-slate-800 bg-[#0a1019] p-3">
          <div className="flex items-center justify-between text-[11px] text-slate-400">
            <span>TypeSafe Jev</span>
            <Cpu className="h-3.5 w-3.5 text-violet-400" />
          </div>
          <div className="mt-1 font-mono-num text-lg font-bold text-violet-300">{formatUsd(jev?.cost_usd ?? 0, 4)}</div>
          <div className="font-mono-num text-[10.5px] text-slate-400">
            {jev?.calls ?? 0} calls • {jev?.question_count ?? 0} câu hỏi • {formatTokens(jev?.total_tokens ?? 0)} tok
          </div>
        </div>
      </div>

      {usage && usage.by_model.length > 0 && (
        <div>
          <h3 className="mb-2 text-xs font-bold uppercase tracking-wider text-slate-400">Chi Tiết Theo Model</h3>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[11px] text-slate-400">
                  <th className="py-1.5">Provider</th>
                  <th className="py-1.5">Model</th>
                  <th className="py-1.5 text-right">Calls</th>
                  <th className="py-1.5 text-right">In / Out Tokens</th>
                  <th className="py-1.5 text-right">Câu Hỏi</th>
                  <th className="py-1.5 text-right">Chi Phí (USD)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 font-mono-num">
                {usage.by_model.map((m) => (
                  <tr key={`${m.provider}-${m.model}`}>
                    <td className="py-1.5 font-sans font-bold uppercase text-cyan-300">{m.provider}</td>
                    <td className="py-1.5 text-white">{m.model}</td>
                    <td className="py-1.5 text-right text-slate-300">{m.calls}</td>
                    <td className="py-1.5 text-right text-slate-300">
                      {formatTokens(m.input_tokens)} / {formatTokens(m.output_tokens)}
                    </td>
                    <td className="py-1.5 text-right text-violet-300">{m.question_count || '—'}</td>
                    <td className="py-1.5 text-right font-bold text-amber-300">{formatUsd(m.cost_usd, 4)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div>
        <h3 className="mb-2 text-xs font-bold uppercase tracking-wider text-slate-400">
          Nhật Ký Gọi API Gần Đây ({usage?.recent_logs.length ?? 0})
        </h3>
        {!usage || usage.recent_logs.length === 0 ? (
          <div className="rounded-lg border border-slate-800 bg-[#0a1019] py-6 text-center text-xs text-slate-500">
            Chưa có lượt gọi LLM / Jev nào được ghi nhận. Hãy bấm &quot;Quét &amp; Phân Tích Ngay&quot;.
          </div>
        ) : (
          <div className="max-h-64 overflow-auto rounded-lg border border-slate-800 bg-[#0a1019]">
            <table className="w-full min-w-[720px] text-left text-[11px]">
              <thead className="sticky top-0 bg-[#0d1522] text-slate-400">
                <tr className="border-b border-slate-800">
                  <th className="px-2.5 py-2">Thời Gian</th>
                  <th className="px-2.5 py-2">Provider / Model</th>
                  <th className="px-2.5 py-2">Loại / Trận</th>
                  <th className="px-2.5 py-2 text-right">Tokens / Qs</th>
                  <th className="px-2.5 py-2 text-right">Latency</th>
                  <th className="px-2.5 py-2 text-right">Chi Phí</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/50 font-mono-num">
                {usage.recent_logs.map((log) => (
                  <tr key={log.id} className="hover:bg-slate-900/50">
                    <td className="px-2.5 py-1.5 text-slate-400">{formatTimeVi(log.created_at)}</td>
                    <td className="px-2.5 py-1.5">
                      <span className="font-sans font-bold uppercase text-cyan-300">{log.provider}</span>{' '}
                      <span className="text-slate-200">{log.model}</span>
                    </td>
                    <td className="px-2.5 py-1.5 text-slate-300">
                      {log.call_type}
                      {log.match_id ? ` #${log.match_id}` : ''}
                    </td>
                    <td className="px-2.5 py-1.5 text-right text-slate-300">
                      {log.total_tokens > 0
                        ? `${formatTokens(log.input_tokens)}/${formatTokens(log.output_tokens)}`
                        : `${log.question_count} Q`}
                    </td>
                    <td className="px-2.5 py-1.5 text-right text-slate-400">
                      {log.latency_ms != null ? `${log.latency_ms}ms` : '—'}
                    </td>
                    <td className="px-2.5 py-1.5 text-right font-semibold text-amber-300">
                      {formatUsd(log.cost_usd, 5)}
                      <span className="ml-1 font-sans text-[10px] text-slate-500">({log.cost_source})</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
