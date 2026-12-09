import { AlertOctagon, Filter, Lock, ShieldCheck } from 'lucide-react';
import type { AppConfig, AutoBetStatusResponse } from '../../types/api';
import { formatK } from '../../utils/format';

interface AutoBetLocksGridProps {
  config: AppConfig;
  status: AutoBetStatusResponse | null;
  onChange: (patch: Partial<AppConfig>) => void;
}

export function AutoBetLocksGrid({ config, status, onChange }: AutoBetLocksGridProps) {
  const locks = status?.active_locks;
  const stakedK = locks?.today_staked_k ?? 0;
  const capK = config.daily_max_stake_k || 1;
  const stakePct = Math.min(100, Math.max(0, (stakedK / capK) * 100));

  const realizedPnl = locks?.today_realized_pnl_k ?? 0;
  const lossAmount = Math.max(0, -realizedPnl);
  const stopLossK = config.daily_stop_loss_k || 1;
  const lossPct = Math.min(100, Math.max(0, (lossAmount / stopLossK) * 100));

  const toggleTier = (tier: 'S' | 'A' | 'B') => {
    const cur = config.auto_bet_allowed_tiers ?? ['S', 'A'];
    const next = cur.includes(tier) ? (cur.length > 1 ? cur.filter((t) => t !== tier) : cur) : [...cur, tier];
    onChange({ auto_bet_allowed_tiers: next });
  };

  const haircutEnabled = locks?.correlation_haircut_enabled ?? config.correlation_haircut_enabled ?? true;
  const haircutFactor = locks?.correlation_haircut_factor ?? config.correlation_haircut_factor ?? 0.7;
  const minMins = locks?.time_window_min_mins ?? config.auto_bet_min_mins_before_start ?? 0;
  const maxHours = locks?.time_window_max_hours ?? config.auto_bet_max_hours_before_start ?? 0;

  return (
    <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
      <div className="rounded-xl border border-cyan-500/30 bg-[#0a1019] p-3.5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-xs font-bold text-cyan-300">
            <Lock className="h-3.5 w-3.5" />
            <span>Khóa 1: Chống Trùng &amp; Co Kelly</span>
          </div>
          <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-bold text-emerald-300">
            LUÔN BẬT
          </span>
        </div>
        <p className="mt-2 text-[11px] leading-relaxed text-slate-300">
          Chặn tuyệt đối vào trùng cùng <strong>kèo/lựa chọn</strong> trong ngày. Không giới hạn số đơn/trận — vào hết
          kèo phụ thơm, chỉ co nhẹ Kelly khi trùng nhóm thắng/thua cùng trận.
        </p>
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-[10.5px]">
          <span
            className={`rounded border px-2 py-0.5 font-mono-num font-bold ${
              haircutEnabled
                ? 'border-cyan-500/40 bg-cyan-500/15 text-cyan-200'
                : 'border-slate-700 bg-slate-900 text-slate-400'
            }`}
          >
            Co Kelly nhóm trùng: {haircutEnabled ? `BẬT (×${haircutFactor.toFixed(2)})` : 'TẮT'}
          </span>
          {(minMins > 0 || maxHours > 0) && (
            <span className="rounded border border-indigo-500/40 bg-indigo-500/15 px-2 py-0.5 font-mono-num font-semibold text-indigo-200">
              Cửa sổ: {minMins > 0 ? `≥${minMins}p` : '0p'} – {maxHours > 0 ? `≤${maxHours}h` : '∞'}
            </span>
          )}
        </div>
        <div className="mt-2.5 rounded-lg border border-slate-800 bg-slate-950/70 px-2.5 py-2 text-[11px] text-slate-400">
          Hôm nay ({status?.today_date_vn ?? 'UTC+7'}):{' '}
          <strong className="font-mono-num text-white">{status?.today_auto_bets_count ?? 0}</strong> đơn Auto-Bet đã
          vào.
        </div>
      </div>

      <div
        className={`rounded-xl border p-3.5 ${
          locks?.stop_loss_tripped
            ? 'border-rose-500/70 bg-rose-950/25'
            : 'border-amber-500/30 bg-[#0a1019]'
        }`}
      >
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-xs font-bold text-amber-300">
            <AlertOctagon className="h-3.5 w-3.5" />
            <span>Khóa 2: Trần Vốn &amp; Stop-Loss Ngày</span>
          </div>
          {locks?.stop_loss_tripped && (
            <span className="rounded bg-rose-500 px-1.5 py-0.5 text-[10px] font-bold text-white">STOP-LOSS DỪNG</span>
          )}
        </div>

        <div className="mt-2.5 grid grid-cols-2 gap-2 text-[11px]">
          <label className="space-y-1">
            <span className="text-slate-400">Trần tổng cược/ngày (K)</span>
            <input
              type="number"
              min={0}
              step={10}
              value={config.daily_max_stake_k}
              onChange={(e) => onChange({ daily_max_stake_k: Math.max(0, Number(e.target.value)) })}
              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono-num text-xs text-white"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Daily Stop-Loss (K)</span>
            <input
              type="number"
              min={0}
              step={10}
              value={config.daily_stop_loss_k}
              onChange={(e) => onChange({ daily_stop_loss_k: Math.max(0, Number(e.target.value)) })}
              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono-num text-xs text-white"
            />
          </label>
        </div>

        <div className="mt-3 space-y-2 text-[11px]">
          <div>
            <div className="flex justify-between font-mono-num text-slate-300">
              <span>Đã cược hôm nay</span>
              <span>
                {formatK(stakedK, 1)} / {formatK(config.daily_max_stake_k, 0)}
              </span>
            </div>
            <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-800">
              <div
                className={`h-full rounded-full ${locks?.daily_cap_reached ? 'bg-rose-500' : 'bg-cyan-400'}`}
                style={{ width: `${stakePct}%` }}
              />
            </div>
          </div>

          <div>
            <div className="flex justify-between font-mono-num text-slate-300">
              <span>Lãi/Lỗ đã chốt hôm nay</span>
              <span className={realizedPnl < 0 ? 'text-rose-300' : 'text-emerald-300'}>
                {realizedPnl >= 0 ? '+' : ''}
                {formatK(realizedPnl, 1)} / -{formatK(config.daily_stop_loss_k, 0)}
              </span>
            </div>
            <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-800">
              <div
                className={`h-full rounded-full ${locks?.stop_loss_tripped ? 'bg-rose-500' : 'bg-amber-400'}`}
                style={{ width: `${lossPct}%` }}
              />
            </div>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-emerald-500/30 bg-[#0a1019] p-3.5">
        <div className="flex items-center gap-1.5 text-xs font-bold text-emerald-300">
          <Filter className="h-3.5 w-3.5" />
          <span>Khóa 3: Chất Lượng Tier &amp; Độ Tin Cậy</span>
        </div>

        <div className="mt-2.5 flex items-center gap-1.5">
          {(['S', 'A', 'B'] as const).map((tier) => {
            const active = (config.auto_bet_allowed_tiers ?? ['S', 'A']).includes(tier);
            return (
              <button
                key={tier}
                type="button"
                onClick={() => toggleTier(tier)}
                className={`rounded-md border px-2.5 py-1 text-xs font-bold transition ${
                  active
                    ? 'border-emerald-400/60 bg-emerald-500/20 text-emerald-200'
                    : 'border-slate-700 bg-slate-900 text-slate-500 hover:text-slate-300'
                }`}
              >
                Tier {tier}
              </button>
            );
          })}
        </div>

        <div className="mt-2.5 grid grid-cols-2 gap-2 text-[11px]">
          <label className="space-y-1">
            <span className="text-slate-400">Min Winrate</span>
            <input
              type="number"
              min={0.5}
              max={0.95}
              step={0.01}
              value={config.auto_bet_min_win_prob}
              onChange={(e) => onChange({ auto_bet_min_win_prob: Number(e.target.value) })}
              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono-num text-xs text-white"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Min EV%</span>
            <input
              type="number"
              min={0}
              max={50}
              step={0.5}
              value={config.auto_bet_min_ev_pct}
              onChange={(e) => onChange({ auto_bet_min_ev_pct: Number(e.target.value) })}
              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono-num text-xs text-white"
            />
          </label>
        </div>

        <div className="mt-2.5 flex items-center justify-between gap-2 text-[11px]">
          <label className="flex items-center gap-1.5 text-slate-200">
            <input
              type="checkbox"
              checked={config.auto_bet_skip_low_reliability}
              onChange={(e) => onChange({ auto_bet_skip_low_reliability: e.target.checked })}
              className="accent-emerald-400"
            />
            <span>Bỏ qua trận dữ liệu mỏng</span>
          </label>
          <div className="flex items-center gap-1 font-mono-num text-slate-400">
            <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
            <input
              type="number"
              min={0}
              max={1}
              step={0.05}
              value={config.auto_bet_min_reliability}
              onChange={(e) => onChange({ auto_bet_min_reliability: Number(e.target.value) })}
              className="w-14 rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 text-right text-xs text-white"
              title="Độ tin cậy dữ liệu tối thiểu (0.40 = 40%)"
            />
          </div>
        </div>
      </div>
    </div>
  );
}
