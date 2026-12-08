import { useEffect, useState } from 'react';
import { AlertTriangle, CheckCircle2, RefreshCw, ShieldAlert, ShieldCheck, X } from 'lucide-react';
import { api, ApiError } from '../../api/client';
import type { BetMode, BetPlaceResponse, BetPreviewResponse, BetTarget } from '../../types/api';
import { formatK, formatOdds, formatPct, formatSignedPct, tierBadgeClass } from '../../utils/format';
import { BetStakeControls } from './BetStakeControls';

interface BetConfirmModalProps {
  target: BetTarget | null;
  betMode: BetMode;
  balanceK: number;
  maxOddsDriftPct: number;
  onClose: () => void;
  onPlaced: (result: BetPlaceResponse) => void;
}

export function BetConfirmModal({
  target,
  betMode,
  balanceK,
  maxOddsDriftPct,
  onClose,
  onPlaced,
}: BetConfirmModalProps) {
  const [stakeK, setStakeK] = useState<number>(34);
  const [preview, setPreview] = useState<BetPreviewResponse | null>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [placedResult, setPlacedResult] = useState<BetPlaceResponse | null>(null);

  useEffect(() => {
    if (!target) return;
    setStakeK(Math.max(target.min_stake_k || 10, Math.round(target.kelly_stake_k || 34)));
    setError(null);
    setPlacedResult(null);
  }, [target]);

  useEffect(() => {
    if (!target) return;
    let active = true;
    setLoadingPreview(true);
    setError(null);
    api
      .previewBet({
        match_id: target.match_id,
        market_id: target.market_id,
        selection_id: target.selection_id,
        expected_odds: target.decimal_odds,
        stake_k: stakeK,
        signal_id: target.signal_id,
      })
      .then((res) => {
        if (active) setPreview(res);
      })
      .catch((err) => {
        if (active) {
          setPreview(null);
          setError(err instanceof Error ? err.message : 'Không thể kiểm tra live odds');
        }
      })
      .finally(() => {
        if (active) setLoadingPreview(false);
      });
    return () => {
      active = false;
    };
  }, [target, stakeK]);

  const isLive = betMode === 'live';
  const blockClose = submitting && isLive;

  const handleClose = () => {
    if (blockClose) return;
    onClose();
  };

  useEffect(() => {
    if (!target) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !blockClose) {
        onClose();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [target, blockClose, onClose]);

  if (!target) return null;

  const liveOdds = preview?.live_odds ?? target.decimal_odds;
  const payoutK = preview?.potential_payout_k ?? Number((stakeK * liveOdds).toFixed(2));
  const profitK = preview?.potential_profit_k ?? Number((payoutK - stakeK).toFixed(2));
  const kellyQuick = Math.max(10, Math.round(target.kelly_stake_k || 34));

  const handleConfirm = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.placeBet({
        match_id: target.match_id,
        market_id: target.market_id,
        selection_id: target.selection_id,
        signal_id: target.signal_id,
        stake_k: stakeK,
        expected_odds: liveOdds,
        max_odds_drift_pct: maxOddsDriftPct,
        mode: betMode,
        dry_run: !isLive,
        confirm_live: isLive,
      });
      setPlacedResult(res);
      onPlaced(res);
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : 'Đặt đơn thất bại');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      onClick={handleClose}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className={`w-full max-w-lg rounded-xl border p-5 shadow-2xl ${
          isLive ? 'border-rose-500/60 bg-[#130c12]' : 'border-emerald-500/40 bg-[#0d1520]'
        }`}
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <span className={`rounded border px-1.5 py-0.5 text-[10px] font-bold ${tierBadgeClass(target.tier)}`}>
                Tier {target.tier}
              </span>
              <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-300">
                {target.round_label}
              </span>
              <span
                className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[10px] font-bold ${
                  isLive ? 'bg-rose-500 text-white' : 'bg-emerald-500/20 text-emerald-300'
                }`}
              >
                {isLive ? <ShieldAlert className="h-3 w-3" /> : <ShieldCheck className="h-3 w-3" />}
                {isLive ? 'ĐẶT CƯỢC THẬT (LIVE)' : 'CHẾ ĐỘ DRY-RUN (AN TOÀN)'}
              </span>
            </div>
            <h3 className="mt-2 text-base font-bold text-white">{target.match_label}</h3>
            <p className="text-xs text-slate-400">{target.tournament}</p>
          </div>
          <button
            type="button"
            disabled={blockClose}
            onClick={handleClose}
            aria-label="Đóng hộp thoại"
            className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-white disabled:opacity-40"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 rounded-lg border border-slate-800 bg-[#091019] p-3">
          <div className="flex items-center justify-between gap-2">
            <div>
              <div className="text-[11px] text-slate-400">{target.market_name_vi}</div>
              <div className="text-sm font-bold text-white">{target.selection_name_vi}</div>
            </div>
            <div className="text-right">
              <div className="text-[10px] uppercase text-slate-400">Live Odds</div>
              <div className="flex items-center justify-end gap-1.5 font-mono-num text-xl font-black text-cyan-300">
                {loadingPreview && <RefreshCw className="h-3.5 w-3.5 animate-spin text-slate-400" />}
                <span>@{formatOdds(liveOdds)}</span>
              </div>
              {preview?.odds_changed && (
                <div className="text-[10px] font-semibold text-amber-300">
                  Biến động {formatSignedPct(preview.odds_drift_pct, 2)} (trước: @{formatOdds(preview.expected_odds)})
                </div>
              )}
            </div>
          </div>

          <div className="mt-2.5 grid grid-cols-3 gap-2 border-t border-slate-800 pt-2.5 text-center text-xs">
            <div>
              <div className="text-[10px] text-slate-400">Win Prob</div>
              <div className="font-mono-num font-bold text-emerald-300">{formatPct(target.win_prob, 1)}</div>
            </div>
            <div>
              <div className="text-[10px] text-slate-400">EV% Cập Nhật</div>
              <div className="font-mono-num font-bold text-cyan-300">{formatSignedPct(preview?.updated_ev_pct ?? target.ev_pct, 1)}</div>
            </div>
            <div>
              <div className="text-[10px] text-slate-400">Số Dư Hiện Tại</div>
              <div className="font-mono-num font-bold text-amber-300">{formatK(preview?.account_balance_k ?? balanceK)}</div>
            </div>
          </div>
        </div>

        <BetStakeControls
          stakeK={stakeK}
          minStakeK={preview?.min_stake_k ?? target.min_stake_k}
          maxStakeK={preview?.max_stake_k ?? target.max_stake_k}
          kellyQuick={kellyQuick}
          payoutK={payoutK}
          profitK={profitK}
          onStakeChange={setStakeK}
        />

        <div
          className={`mt-3 flex items-start gap-2 rounded-lg border p-2.5 text-xs ${
            isLive ? 'border-rose-500/50 bg-rose-950/40 text-rose-200' : 'border-emerald-500/30 bg-emerald-950/25 text-emerald-200'
          }`}
        >
          {isLive ? <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" /> : <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />}
          <span>
            {isLive
              ? 'CẢNH BÁO LIVE: Lệnh thật sẽ gửi tới Raybet và trừ tiền trong tài khoản.'
              : 'CHẾ ĐỘ DRY-RUN: Đơn lưu vào sổ Paper Trading để kiểm chứng, KHÔNG trừ tiền thật.'}
          </span>
        </div>

        {error && <div className="mt-2.5 rounded-lg border border-rose-500/40 bg-rose-950/50 px-3 py-2 text-xs text-rose-200">{error}</div>}
        {placedResult && (
          <div className="mt-2.5 flex items-start gap-2 rounded-lg border border-emerald-500/50 bg-emerald-950/40 px-3 py-2.5 text-xs text-emerald-200">
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
            <div>
              <div className="font-bold">{placedResult.message}</div>
              <div className="font-mono-num text-[11px] text-emerald-300/80">
                Mã đơn: {placedResult.bet_id} • {formatK(placedResult.stake_k)} @ {formatOdds(placedResult.executed_odds)}
              </div>
            </div>
          </div>
        )}

        <div className="mt-5 flex items-center justify-end gap-2">
          <button
            type="button"
            disabled={blockClose}
            onClick={handleClose}
            className="rounded-lg border border-slate-700 bg-slate-900 px-4 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-800 disabled:opacity-40"
          >
            {placedResult ? 'Đóng' : 'Hủy'}
          </button>
          {!placedResult && (
            <button
              type="button"
              disabled={submitting || loadingPreview || stakeK <= 0 || preview?.is_suspended}
              onClick={handleConfirm}
              className={`rounded-lg px-5 py-2 text-xs font-bold transition disabled:cursor-not-allowed disabled:opacity-50 ${
                isLive ? 'bg-rose-600 text-white hover:bg-rose-500' : 'bg-emerald-500 text-slate-950 hover:bg-emerald-400'
              }`}
            >
              {submitting ? 'Đang xử lý...' : isLive ? `Xác Nhận Đặt Cược Thật (${formatK(stakeK)})` : `Xác Nhận Dry-Run (${formatK(stakeK)})`}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
