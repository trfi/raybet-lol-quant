import { useState } from 'react';
import { AlertTriangle, Bot, Play, RefreshCw, Save, ShieldAlert, ShieldCheck } from 'lucide-react';
import { api } from '../../api/client';
import type { AppConfig, AutoBetStatusResponse } from '../../types/api';
import { formatK, formatOdds, formatTimeVi } from '../../utils/format';
import { AutoBetAdvancedGuards } from './AutoBetAdvancedGuards';
import { AutoBetLocksGrid } from './AutoBetLocksGrid';

interface AutoBetPanelProps {
  config: AppConfig;
  autoBetStatus: AutoBetStatusResponse | null;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
  onSaveAutoBet: () => Promise<void>;
  onRefreshStatus: () => void;
}

function outcomeBadge(outcome: string): string {
  switch (outcome) {
    case 'placed':
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35';
    case 'blocked':
      return 'bg-rose-500/15 text-rose-300 border-rose-500/35';
    default:
      return 'bg-slate-700/50 text-slate-300 border-slate-600/40';
  }
}

export function AutoBetPanel({
  config,
  autoBetStatus,
  onConfigPatch,
  onSaveAutoBet,
  onRefreshStatus,
}: AutoBetPanelProps) {
  const [running, setRunning] = useState(false);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const handleRunNow = async () => {
    setRunning(true);
    setMsg(null);
    try {
      const res = await api.runAutoBet();
      onRefreshStatus();
      setMsg(
        res.paused_reason
          ? `Auto-Bet đang tạm dừng: ${res.paused_reason}`
          : `Đã chạy đánh giá Auto-Bet (${res.recent_decisions.length} quyết định gần đây).`,
      );
    } catch (err) {
      setMsg(err instanceof Error ? err.message : 'Chạy Auto-Bet thất bại');
    } finally {
      setRunning(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    setMsg(null);
    try {
      await onSaveAutoBet();
      setMsg('Đã lưu cấu hình Auto-Bet & 3 Khóa An Toàn Vốn.');
    } finally {
      setSaving(false);
    }
  };

  const liveDisabled = !config.allow_live_execution;

  return (
    <section id="autobet-panel" className="space-y-4 rounded-xl border border-slate-800/90 bg-[#0e1622] p-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
        <div className="flex items-center gap-2">
          <Bot className="h-4 w-4 text-cyan-400" />
          <div>
            <h2 className="text-sm font-bold text-white">Auto-Bet 24/7 &amp; 3 Khóa An Toàn Vốn</h2>
            <p className="text-[11px] text-slate-400">
              Tự động lọc kèo sau mỗi lượt quét theo 3 lớp bảo vệ độc lập (Chống trùng • Stop-Loss/Trần ngày • Tier &amp; Độ tin cậy)
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs font-bold">
            <input
              type="checkbox"
              checked={config.auto_bet_enabled}
              onChange={(e) => onConfigPatch({ auto_bet_enabled: e.target.checked })}
              className="accent-emerald-400"
            />
            <span className={config.auto_bet_enabled ? 'text-emerald-300' : 'text-slate-400'}>
              {config.auto_bet_enabled ? 'AUTO-BET: BẬT' : 'AUTO-BET: TẮT'}
            </span>
          </label>

          <div className="flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-xs">
            <button
              type="button"
              onClick={() => onConfigPatch({ auto_bet_mode: 'dry_run' })}
              className={`flex items-center gap-1 rounded px-2.5 py-1 font-bold ${
                config.auto_bet_mode === 'dry_run'
                  ? 'bg-emerald-500 text-slate-950'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              <span>DRY-RUN</span>
            </button>
            <button
              type="button"
              disabled={liveDisabled}
              title={
                liveDisabled
                  ? 'Cần bật "Cho phép Backend thực thi lệnh LIVE" trước khi chọn Auto-Bet LIVE'
                  : 'Tự động vào đơn tiền thật trên Raybet'
              }
              onClick={() => onConfigPatch({ auto_bet_mode: 'live' })}
              className={`flex items-center gap-1 rounded px-2.5 py-1 font-bold disabled:cursor-not-allowed disabled:opacity-40 ${
                config.auto_bet_mode === 'live'
                  ? 'bg-rose-600 text-white'
                  : 'text-rose-300/80 hover:text-rose-200'
              }`}
            >
              <ShieldAlert className="h-3.5 w-3.5" />
              <span>LIVE</span>
            </button>
          </div>

          <button
            type="button"
            onClick={handleSave}
            disabled={saving}
            className="flex items-center gap-1 rounded-lg bg-cyan-500 px-3 py-1.5 text-xs font-bold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
          >
            <Save className="h-3.5 w-3.5" />
            <span>{saving ? 'Đang lưu...' : 'Lưu Auto-Bet'}</span>
          </button>

          <button
            type="button"
            onClick={handleRunNow}
            disabled={running}
            className="flex items-center gap-1 rounded-lg border border-cyan-500/40 bg-cyan-500/15 px-3 py-1.5 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/25 disabled:opacity-50"
          >
            {running ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            <span>Chạy Auto-Bet Ngay</span>
          </button>
        </div>
      </div>

      {autoBetStatus?.paused_reason && (
        <div className="flex items-center gap-2 rounded-lg border border-rose-500/50 bg-rose-950/35 px-3 py-2 text-xs text-rose-200">
          <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400" />
          <span>
            <strong>Auto-Bet đang tạm dừng:</strong> {autoBetStatus.paused_reason}
          </span>
        </div>
      )}

      {msg && (
        <div className="rounded-lg border border-cyan-500/40 bg-cyan-950/30 px-3 py-2 text-xs text-cyan-200">{msg}</div>
      )}

      <AutoBetLocksGrid config={config} status={autoBetStatus} onChange={onConfigPatch} />

      <AutoBetAdvancedGuards config={config} onChange={onConfigPatch} />

      <div>
        <h3 className="mb-2 text-xs font-bold uppercase tracking-wider text-slate-400">
          Nhật Ký Quyết Định Auto-Bet Gần Đây ({autoBetStatus?.recent_decisions.length ?? 0})
        </h3>
        {!autoBetStatus || autoBetStatus.recent_decisions.length === 0 ? (
          <div className="rounded-lg border border-slate-800 bg-[#0a1019] py-5 text-center text-xs text-slate-500">
            Chưa có quyết định Auto-Bet nào. Bấm &quot;Chạy Auto-Bet Ngay&quot; để kiểm tra luật lọc trên kèo hiện tại.
          </div>
        ) : (
          <div className="max-h-52 overflow-auto rounded-lg border border-slate-800 bg-[#0a1019]">
            <table className="w-full min-w-[740px] text-left text-[11px]">
              <thead className="sticky top-0 bg-[#0d1522] text-slate-400">
                <tr className="border-b border-slate-800">
                  <th className="px-2.5 py-2">Thời Gian</th>
                  <th className="px-2.5 py-2">Trận &amp; Kèo</th>
                  <th className="px-2.5 py-2 text-right">Tier / Odds</th>
                  <th className="px-2.5 py-2 text-right">Vốn</th>
                  <th className="px-2.5 py-2 text-center">Kết Quả</th>
                  <th className="px-2.5 py-2">Lý Do</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/50">
                {autoBetStatus.recent_decisions.map((d, idx) => (
                  <tr key={`${d.timestamp}-${idx}`} className="hover:bg-slate-900/50">
                    <td className="px-2.5 py-1.5 font-mono-num text-slate-400">{formatTimeVi(d.timestamp)}</td>
                    <td className="px-2.5 py-1.5">
                      <div className="font-semibold text-white">{d.match_name}</div>
                      <div className="text-slate-400">{d.selection_label}</div>
                    </td>
                    <td className="px-2.5 py-1.5 text-right font-mono-num text-cyan-300">
                      {d.tier} • @{formatOdds(d.odds)}
                    </td>
                    <td className="px-2.5 py-1.5 text-right font-mono-num text-amber-300">{formatK(d.stake_k)}</td>
                    <td className="px-2.5 py-1.5 text-center">
                      <span className={`rounded border px-1.5 py-0.5 text-[10px] font-bold uppercase ${outcomeBadge(d.outcome)}`}>
                        {d.outcome}
                      </span>
                    </td>
                    <td className="px-2.5 py-1.5 text-slate-300">{d.reason_vi}</td>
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
