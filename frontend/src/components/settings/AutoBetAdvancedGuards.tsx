import { Activity, Clock, Layers } from 'lucide-react';
import type { AppConfig } from '../../types/api';

interface AutoBetAdvancedGuardsProps {
  config: AppConfig;
  onChange: (patch: Partial<AppConfig>) => void;
}

export function AutoBetAdvancedGuards({ config, onChange }: AutoBetAdvancedGuardsProps) {
  const haircutEnabled = config.correlation_haircut_enabled ?? true;
  const haircutFactor = config.correlation_haircut_factor ?? 0.7;
  const minMins = config.auto_bet_min_mins_before_start ?? 0;
  const maxHours = config.auto_bet_max_hours_before_start ?? 0;
  const steamBlock = config.steam_block_adverse_autobet ?? true;
  const steamThreshold = config.steam_move_threshold_pct ?? 5.0;
  const steamWindow = config.steam_move_window_min ?? 30;

  return (
    <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
      <div className="rounded-xl border border-cyan-500/25 bg-[#0a1019] p-3.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-xs font-bold text-cyan-300">
            <Layers className="h-3.5 w-3.5" />
            <span>Phương Án 1: Co Nhẹ Kelly Nhóm Trùng</span>
          </div>
          <label className="flex cursor-pointer items-center gap-1.5 text-[11px] font-semibold text-slate-200">
            <input
              type="checkbox"
              checked={haircutEnabled}
              onChange={(e) => onChange({ correlation_haircut_enabled: e.target.checked })}
              className="accent-cyan-400"
            />
            <span>{haircutEnabled ? 'BẬT' : 'TẮT'}</span>
          </label>
        </div>

        <p className="mt-2 text-[11px] leading-relaxed text-slate-400">
          Không giới hạn số đơn/trận — vào hết kèo phụ thơm, chỉ co nhẹ mức cược khi trùng nhóm thắng/thua cùng trận.
        </p>

        <label className="mt-2.5 flex items-center justify-between gap-2 text-[11px]">
          <span className="text-slate-300">Hệ số co Kelly (0.20 – 1.00)</span>
          <input
            type="number"
            min={0.2}
            max={1.0}
            step={0.05}
            disabled={!haircutEnabled}
            value={haircutFactor}
            onChange={(e) =>
              onChange({ correlation_haircut_factor: Math.min(1, Math.max(0.2, Number(e.target.value))) })
            }
            className="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-right font-mono-num text-xs text-white disabled:opacity-45"
          />
        </label>
      </div>

      <div className="rounded-xl border border-indigo-500/25 bg-[#0a1019] p-3.5">
        <div className="flex items-center gap-1.5 text-xs font-bold text-indigo-300">
          <Clock className="h-3.5 w-3.5" />
          <span>Cửa Sổ Thời Gian Trước Trận</span>
        </div>
        <p className="mt-2 text-[11px] leading-relaxed text-slate-400">
          Chỉ vào Auto-Bet trong khoảng thời gian trước giờ thi đấu (đặt <code className="text-slate-300">0</code> để
          tắt giới hạn).
        </p>
        <div className="mt-2.5 grid grid-cols-2 gap-2 text-[11px]">
          <label className="space-y-1">
            <span className="text-slate-400">Tối thiểu (phút)</span>
            <input
              type="number"
              min={0}
              max={1440}
              step={5}
              value={minMins}
              onChange={(e) => onChange({ auto_bet_min_mins_before_start: Math.max(0, Math.round(Number(e.target.value))) })}
              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono-num text-xs text-white"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Tối đa (giờ)</span>
            <input
              type="number"
              min={0}
              max={168}
              step={0.5}
              value={maxHours}
              onChange={(e) => onChange({ auto_bet_max_hours_before_start: Math.max(0, Number(e.target.value)) })}
              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono-num text-xs text-white"
            />
          </label>
        </div>
      </div>

      <div className="rounded-xl border border-amber-500/25 bg-[#0a1019] p-3.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-xs font-bold text-amber-300">
            <Activity className="h-3.5 w-3.5" />
            <span>Chống Steam Move Ngược Chiều</span>
          </div>
          <label className="flex cursor-pointer items-center gap-1.5 text-[11px] font-semibold text-slate-200">
            <input
              type="checkbox"
              checked={steamBlock}
              onChange={(e) => onChange({ steam_block_adverse_autobet: e.target.checked })}
              className="accent-amber-400"
            />
            <span>{steamBlock ? 'CHẶN' : 'TẮT'}</span>
          </label>
        </div>
        <p className="mt-2 text-[11px] leading-relaxed text-slate-400">
          Bỏ qua Auto-Bet khi thị trường biến động mạnh ngược chiều dự báo trong thời gian ngắn.
        </p>
        <div className="mt-2.5 grid grid-cols-2 gap-2 text-[11px]">
          <label className="space-y-1">
            <span className="text-slate-400">Ngưỡng biến động (%)</span>
            <input
              type="number"
              min={1}
              max={30}
              step={0.5}
              value={steamThreshold}
              onChange={(e) => onChange({ steam_move_threshold_pct: Math.max(0.5, Number(e.target.value)) })}
              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono-num text-xs text-white"
            />
          </label>
          <label className="space-y-1">
            <span className="text-slate-400">Cửa sổ (phút)</span>
            <input
              type="number"
              min={5}
              max={180}
              step={5}
              value={steamWindow}
              onChange={(e) => onChange({ steam_move_window_min: Math.max(5, Math.round(Number(e.target.value))) })}
              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono-num text-xs text-white"
            />
          </label>
        </div>
      </div>
    </div>
  );
}
