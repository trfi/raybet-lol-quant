import { Check, ShieldAlert, ShieldCheck, X, XCircle } from 'lucide-react';
import type { BetLedgerItem } from '../../types/api';
import { clvTextClass, formatClv, formatK, formatOdds, formatPct, formatSignedPct, formatTimeVi } from '../../utils/format';

interface BetHistoryTableProps {
  items: BetLedgerItem[];
  loading: boolean;
  busyBetId: string | null;
  onCancelBet: (bet: BetLedgerItem) => void;
  onSettleBet: (bet: BetLedgerItem, status: 'won' | 'lost') => void;
}

function statusPill(status: string) {
  switch (status) {
    case 'won':
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35';
    case 'lost':
      return 'bg-rose-500/15 text-rose-300 border-rose-500/35';
    case 'cancelled':
      return 'bg-amber-500/15 text-amber-300 border-amber-500/35';
    case 'void':
      return 'bg-slate-700/40 text-slate-300 border-slate-600/40';
    default:
      return 'bg-cyan-500/15 text-cyan-300 border-cyan-500/35';
  }
}

function statusLabelVi(status: string): string {
  switch (status) {
    case 'won':
      return 'Thắng';
    case 'lost':
      return 'Thua';
    case 'cancelled':
      return 'Đã hủy';
    case 'void':
      return 'Hòa / Hoàn';
    case 'pending':
    case 'placed_dry_run':
      return 'Chờ kết quả';
    default:
      return status;
  }
}

export function BetHistoryTable({ items, loading, busyBetId, onCancelBet, onSettleBet }: BetHistoryTableProps) {
  return (
    <div className="rounded-xl border border-slate-800/90 bg-[#0e1622] p-4">
      <h3 className="mb-3 text-xs font-bold uppercase tracking-wider text-slate-300">
        Sổ Lệnh Cược ({items.length} đơn)
      </h3>
      {loading ? (
        <div className="py-10 text-center text-xs text-slate-400">Đang tải lịch sử đơn...</div>
      ) : items.length === 0 ? (
        <div className="py-10 text-center text-xs text-slate-400">
          Chưa có đơn nào trong sổ lệnh. Bấm &quot;Vào Đơn&quot; ở Tab Tín Hiệu để tạo đơn Dry-Run đầu tiên.
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[1160px] text-left text-xs">
            <thead>
              <tr className="border-b border-slate-800 text-[11px] uppercase text-slate-400">
                <th className="py-2">Chế Độ</th>
                <th className="py-2">Nguồn</th>
                <th className="py-2">Thời Gian</th>
                <th className="py-2">Trận &amp; Kèo</th>
                <th className="py-2 text-right">Odds</th>
                <th className="py-2 text-right">Vốn</th>
                <th className="py-2 text-right">Win / EV Lúc Vào</th>
                <th className="py-2 text-right">CLV%</th>
                <th className="py-2 text-right">Lãi / Lỗ</th>
                <th className="py-2 text-right">Trạng Thái</th>
                <th className="py-2 text-right">Hành Động</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60">
              {items.map((bet) => {
                const isPending = bet.status === 'pending' || bet.status === 'placed_dry_run';
                const isBusy = busyBetId === bet.bet_id;
                const canSimulateSettle = isPending && bet.mode === 'dry_run';
                const isAuto = bet.source === 'auto_bet';
                return (
                  <tr key={bet.bet_id} className="hover:bg-slate-900/50">
                    <td className="py-2.5">
                      <span
                        className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[10px] font-bold ${
                          bet.mode === 'live'
                            ? 'bg-rose-500/20 text-rose-300'
                            : 'bg-emerald-500/15 text-emerald-300'
                        }`}
                      >
                        {bet.mode === 'live' ? <ShieldAlert className="h-3 w-3" /> : <ShieldCheck className="h-3 w-3" />}
                        {bet.mode === 'live' ? 'LIVE' : 'DRY-RUN'}
                      </span>
                    </td>
                    <td className="py-2.5">
                      <span
                        className={`inline-flex rounded border px-1.5 py-0.5 text-[10px] font-bold ${
                          isAuto
                            ? 'border-cyan-500/40 bg-cyan-500/15 text-cyan-200'
                            : 'border-slate-700 bg-slate-900 text-slate-300'
                        }`}
                      >
                        {isAuto ? 'AUTO' : '1-CLICK'}
                      </span>
                    </td>
                    <td className="py-2.5 font-mono-num text-[11px] text-slate-400">{formatTimeVi(bet.placed_at)}</td>
                    <td className="py-2.5">
                      <div className="font-semibold text-white">
                        {bet.match_label}{' '}
                        <span className="rounded bg-slate-800 px-1 py-0.5 text-[10px] text-cyan-300">
                          {bet.round_label}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-400">
                        {bet.market_name_vi}: <strong className="text-slate-200">{bet.selection_name_vi}</strong>
                      </div>
                    </td>
                    <td className="py-2.5 text-right font-mono-num font-bold text-cyan-300">
                      @{formatOdds(bet.executed_odds)}
                    </td>
                    <td className="py-2.5 text-right font-mono-num font-semibold text-amber-300">
                      {formatK(bet.stake_k)}
                    </td>
                    <td className="py-2.5 text-right font-mono-num text-[11px] text-slate-300">
                      {formatPct(bet.win_prob_at_bet, 1)} / {formatSignedPct(bet.ev_pct_at_bet, 1)}
                    </td>
                    <td
                      className={`py-2.5 text-right font-mono-num font-semibold ${clvTextClass(bet.clv_pct)}`}
                      title={bet.closing_odds ? `Odds đóng cửa: @${formatOdds(bet.closing_odds)}` : undefined}
                    >
                      {bet.clv_pct === null || bet.clv_pct === undefined ? '—' : formatClv(bet.clv_pct)}
                    </td>
                    <td
                      className={`py-2.5 text-right font-mono-num font-bold ${
                        bet.profit_k > 0
                          ? 'text-emerald-300'
                          : bet.profit_k < 0
                            ? 'text-rose-400'
                            : 'text-slate-400'
                      }`}
                    >
                      {bet.profit_k > 0 ? '+' : ''}
                      {formatK(bet.profit_k, 1)}
                    </td>
                    <td className="py-2.5 text-right">
                      <span className={`rounded border px-2 py-0.5 text-[10px] font-bold ${statusPill(bet.status)}`}>
                        {statusLabelVi(bet.status)}
                      </span>
                    </td>
                    <td className="py-2.5 text-right">
                      {isPending ? (
                        <div className="inline-flex items-center justify-end gap-1">
                          {canSimulateSettle && (
                            <>
                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() => onSettleBet(bet, 'won')}
                                title="Giả lập đơn Dry-Run Thắng"
                                className="inline-flex items-center gap-0.5 rounded border border-emerald-500/40 bg-emerald-500/10 px-1.5 py-1 text-[10.5px] font-semibold text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-50"
                              >
                                <Check className="h-3 w-3" />
                                <span>Thắng</span>
                              </button>
                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() => onSettleBet(bet, 'lost')}
                                title="Giả lập đơn Dry-Run Thua (kiểm tra Daily Stop-Loss)"
                                className="inline-flex items-center gap-0.5 rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-1 text-[10.5px] font-semibold text-amber-300 hover:bg-amber-500/20 disabled:opacity-50"
                              >
                                <X className="h-3 w-3" />
                                <span>Thua</span>
                              </button>
                            </>
                          )}
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => onCancelBet(bet)}
                            className="inline-flex items-center gap-1 rounded border border-rose-500/40 bg-rose-500/10 px-2 py-1 text-[10.5px] font-semibold text-rose-300 hover:bg-rose-500/20 disabled:opacity-50"
                          >
                            <XCircle className="h-3 w-3" />
                            <span>Hủy lệnh</span>
                          </button>
                        </div>
                      ) : (
                        <span className="text-[11px] text-slate-600">—</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
