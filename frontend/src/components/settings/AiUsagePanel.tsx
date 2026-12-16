import type { AiUsageResponse } from '../../types/api';
import { formatTimeVi, formatTokens, formatUsd } from '../../utils/format';
import { Button } from '../ui/Button';
import { Stat } from '../ui/Stat';
import { SettingsBlock } from './fields';

interface AiUsagePanelProps {
  usage: AiUsageResponse | null;
  loading: boolean;
  onRefresh: () => void;
}

const th = 'py-2 font-normal text-muted';

export function AiUsagePanel({ usage, loading, onRefresh }: AiUsagePanelProps) {
  const llm = usage?.by_provider.llm;
  const jev = usage?.by_provider.jev;

  return (
    <SettingsBlock
      title="Token và chi phí AI"
      actions={
        <Button variant="outline" size="sm" disabled={loading} onClick={onRefresh}>
          {loading ? 'Đang tải...' : 'Làm mới'}
        </Button>
      }
    >
      <dl className="m-0 grid grid-cols-4 gap-5 max-lg:grid-cols-2">
        <Stat label="Tổng chi phí" value={formatUsd(usage?.total_cost_usd ?? 0, 4)} hint={`24 giờ qua ${formatUsd(usage?.last_24h_cost_usd ?? 0, 4)}`} size="lg" />
        <Stat label="Tổng token" value={formatTokens(usage?.total_tokens ?? 0)} hint={`${usage?.total_calls ?? 0} lượt gọi`} size="lg" />
        <Stat
          label="LLM"
          value={formatUsd(llm?.cost_usd ?? 0, 4)}
          hint={`${llm?.calls ?? 0} lượt · ${formatTokens(llm?.input_tokens ?? 0)} in / ${formatTokens(llm?.output_tokens ?? 0)} out`}
        />
        <Stat
          label="Gemini Decision 2 (ước lượng)"
          value={formatUsd(jev?.cost_usd ?? 0, 4)}
          hint={`${jev?.calls ?? 0} lượt · ${jev?.question_count ?? 0} câu hỏi · ${formatTokens(jev?.total_tokens ?? 0)} token`}
        />
      </dl>

      {usage && usage.by_model.length > 0 && (
        <div className="mt-6 overflow-x-auto">
          <h3 className="m-0 mb-2 text-[15px] font-semibold">Theo model</h3>
          <table className="w-full min-w-[560px] text-left text-[14px]">
            <thead>
              <tr className="border-b border-line-2">
                <th className={th}>Provider</th>
                <th className={th}>Model</th>
                <th className={`${th} text-right`}>Lượt</th>
                <th className={`${th} text-right`}>In / out</th>
                <th className={`${th} text-right`}>Câu hỏi</th>
                <th className={`${th} text-right`}>Chi phí</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {usage.by_model.map((m) => (
                <tr key={`${m.provider}-${m.model}`}>
                  <td className="py-2 uppercase text-muted">{m.provider}</td>
                  <td className="py-2 break-all">{m.model}</td>
                  <td className="num py-2 text-right">{m.calls}</td>
                  <td className="num py-2 text-right">
                    {formatTokens(m.input_tokens)} / {formatTokens(m.output_tokens)}
                  </td>
                  <td className="num py-2 text-right">{m.question_count || 0}</td>
                  <td className="num py-2 text-right font-semibold">{formatUsd(m.cost_usd, 4)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="mt-6">
        <h3 className="m-0 mb-2 text-[15px] font-semibold">Lượt gọi gần đây ({usage?.recent_logs.length ?? 0})</h3>
        {!usage || usage.recent_logs.length === 0 ? (
          <p className="m-0 text-[13.5px] text-muted">Chưa có lượt gọi LLM hoặc Gemini Decision 2 nào. Chúng xuất hiện sau lượt quét đầu tiên.</p>
        ) : (
          <div className="max-h-80 overflow-auto">
            <table className="w-full min-w-[680px] text-left text-[13.5px]">
              <thead className="sticky top-0 bg-panel">
                <tr className="border-b border-line-2">
                  <th className={th}>Thời gian</th>
                  <th className={th}>Provider, model</th>
                  <th className={th}>Loại, trận</th>
                  <th className={`${th} text-right`}>Token / câu hỏi</th>
                  <th className={`${th} text-right`}>Độ trễ</th>
                  <th className={`${th} text-right`}>Chi phí</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {usage.recent_logs.map((log) => (
                  <tr key={log.id}>
                    <td className="num py-1.5 text-muted">{formatTimeVi(log.created_at)}</td>
                    <td className="py-1.5">
                      <span className="uppercase text-muted">{log.provider}</span> {log.model}
                    </td>
                    <td className="py-1.5 text-muted">
                      {log.call_type}
                      {log.match_id ? ` #${log.match_id}` : ''}
                    </td>
                    <td className="num py-1.5 text-right">
                      {log.total_tokens > 0 ? `${formatTokens(log.input_tokens)}/${formatTokens(log.output_tokens)}` : `${log.question_count} câu`}
                    </td>
                    <td className="num py-1.5 text-right text-muted">{log.latency_ms != null ? `${log.latency_ms}ms` : 'N/A'}</td>
                    <td className="num py-1.5 text-right">
                      {formatUsd(log.cost_usd, 5)} <span className="text-[12px] text-dim">{log.cost_source}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </SettingsBlock>
  );
}
