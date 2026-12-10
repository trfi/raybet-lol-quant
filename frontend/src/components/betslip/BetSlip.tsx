import { useEffect, useState } from 'react';
import { api } from '../../api/client';
import type { BetMode, BetPlaceResponse, BetPreviewResponse, BetTarget } from '../../types/api';
import { formatK, formatOdds, formatSignedPct } from '../../utils/format';
import { Button } from '../ui/Button';
import { StakePicker } from './StakePicker';

interface BetSlipProps {
  target: BetTarget;
  betMode: BetMode;
  maxOddsDriftPct: number;
  onPlaced: (result: BetPlaceResponse) => void;
  onBusyChange: (busy: boolean) => void;
  onDone: () => void;
}

type Step = 'edit' | 'review' | 'placed';

const QUICK_STAKES = [34, 50, 100];

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error ? err.message : fallback;
}

export function BetSlip({ target, betMode, maxOddsDriftPct, onPlaced, onBusyChange, onDone }: BetSlipProps) {
  const isLive = betMode === 'live';
  const modeWord = isLive ? 'LIVE' : 'Dry-Run';
  const kellyQuick = Math.max(target.min_stake_k || 10, Math.round(target.kelly_stake_k || 34));
  const [stakeK, setStakeK] = useState(kellyQuick);
  const [step, setStep] = useState<Step>('edit');
  const [preview, setPreview] = useState<BetPreviewResponse | null>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [placed, setPlaced] = useState<BetPlaceResponse | null>(null);

  useEffect(() => {
    setStep((s) => (s === 'review' ? 'edit' : s));
    setPreview(null);
  }, [betMode]);

  useEffect(() => {
    onBusyChange(submitting && isLive);
  }, [submitting, isLive, onBusyChange]);

  const openReview = async () => {
    setStep('review');
    setLoadingPreview(true);
    setPreview(null);
    setError(null);
    try {
      const res = await api.previewBet({
        match_id: target.match_id,
        market_id: target.market_id,
        selection_id: target.selection_id,
        expected_odds: target.decimal_odds,
        stake_k: stakeK,
        signal_id: target.signal_id,
      });
      setPreview(res);
    } catch (err) {
      setError(errorMessage(err, 'Không kiểm tra được odds hiện tại'));
    } finally {
      setLoadingPreview(false);
    }
  };

  const confirm = async () => {
    if (!preview) return;
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.placeBet({
        match_id: target.match_id,
        market_id: target.market_id,
        selection_id: target.selection_id,
        signal_id: target.signal_id,
        stake_k: stakeK,
        expected_odds: preview.live_odds,
        max_odds_drift_pct: maxOddsDriftPct,
        mode: betMode,
        dry_run: !isLive,
        confirm_live: isLive,
      });
      setPlaced(res);
      setStep('placed');
      onPlaced(res);
    } catch (err) {
      setError(errorMessage(err, 'Đặt đơn thất bại'));
    } finally {
      setSubmitting(false);
    }
  };

  const minStake = preview?.min_stake_k ?? target.min_stake_k;
  const maxStake = preview?.max_stake_k ?? target.max_stake_k;
  const outOfRange = stakeK < minStake || stakeK > maxStake;
  const shell = `cut-corner grid gap-3.5 p-4 ${isLive ? 'bg-live-deep' : 'bg-bg'}`;
  const title = (text: string) => (
    <h3 className="m-0 flex items-baseline justify-between font-display text-xl font-bold">
      {text}
      <span className={`text-[15px] ${isLive ? 'text-live-text' : 'text-muted'}`}>{modeWord}</span>
    </h3>
  );

  if (step === 'placed' && placed) {
    return (
      <section aria-label="Kết quả đặt đơn" className={shell}>
        {title('Đã đặt đơn')}
        <p role="status" className="m-0 text-[14px] text-pos">{placed.message}</p>
        <p className="num m-0 text-[13px] text-muted">
          Mã {placed.bet_id} · {formatK(placed.stake_k)} @ {formatOdds(placed.executed_odds)} · trả về {formatK(placed.potential_payout_k, 1)}
        </p>
        <Button variant="ghost" onClick={onDone}>
          Xong
        </Button>
      </section>
    );
  }

  if (step === 'review') {
    const liveOdds = preview?.live_odds ?? target.decimal_odds;
    return (
      <section aria-label="Xác nhận đơn" className={shell} aria-busy={loadingPreview}>
        {title('Xác nhận đơn')}
        {loadingPreview && <p className="m-0 text-[14px] text-muted">Đang kiểm tra odds hiện tại trên Raybet...</p>}
        {preview && (
          <>
            <dl className="m-0 grid gap-1.5 text-[14px]">
              {[
                ['Kèo', target.selection_name_vi],
                ['Odds hiện tại', `@${formatOdds(liveOdds)}`],
                ['Stake', formatK(stakeK)],
                ['Trả về nếu thắng', formatK(preview.potential_payout_k, 1)],
                ['Lãi nếu thắng', `+${formatK(preview.potential_profit_k, 1)}`],
                ['EV cập nhật', formatSignedPct(preview.updated_ev_pct ?? target.ev_pct, 1)],
                ['Số dư', formatK(preview.account_balance_k)],
              ].map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3">
                  <dt className="text-muted">{k}</dt>
                  <dd className="num m-0 text-right font-display text-[17px] font-bold">{v}</dd>
                </div>
              ))}
            </dl>
            {preview.odds_changed && (
              <p className="m-0 border-l-2 border-fg pl-3 text-[13.5px]">
                Odds đã đổi {formatSignedPct(preview.odds_drift_pct, 2)} so với lúc phân tích (@{formatOdds(preview.expected_odds)}).
              </p>
            )}
            {preview.is_suspended && (
              <p className="m-0 border-l-2 border-live-text pl-3 text-[13.5px] text-live-text">Kèo đang bị khóa trên Raybet, chưa thể đặt.</p>
            )}
            {!preview.can_place && !preview.is_suspended && (
              <p className="m-0 border-l-2 border-live-text pl-3 text-[13.5px] text-live-text">Backend báo chưa thể đặt đơn này, xem cảnh báo bên dưới.</p>
            )}
            {preview.warnings.map((w) => (
              <p key={w} className="m-0 border-l-2 border-line-2 pl-3 text-[13.5px] text-muted">
                {w}
              </p>
            ))}
          </>
        )}
        <p className="m-0 text-[12.5px] text-dim">
          Odds được kiểm tra lại khi gửi. Lệch quá {maxOddsDriftPct}% hoặc kèo bị khóa thì đơn bị chặn.
        </p>
        {isLive && <p className="m-0 font-semibold text-live-text">Đơn LIVE trừ tiền thật trong tài khoản Raybet.</p>}
        {error && (
          <p role="alert" className="m-0 text-[13.5px] text-live-text">
            {error}
          </p>
        )}
        <div className="flex gap-1.5">
          <Button variant="ghost" size="lg" disabled={submitting} onClick={() => setStep('edit')}>
            Sửa lại
          </Button>
          <Button
            variant={isLive ? 'danger' : 'primary'}
            size="lg"
            className="flex-1"
            disabled={!preview || submitting || preview.is_suspended || !preview.can_place}
            onClick={confirm}
          >
            {submitting ? 'Đang gửi...' : `Đặt ${formatK(stakeK)} ${modeWord}`}
          </Button>
        </div>
      </section>
    );
  }

  return (
    <section aria-label="Bet slip" className={shell}>
      {title('Bet slip')}
      <StakePicker
        stakeK={stakeK}
        quickStakes={QUICK_STAKES}
        kellyK={kellyQuick}
        minK={minStake}
        maxK={maxStake}
        onChange={setStakeK}
      />
      <dl className="m-0 grid gap-1 text-[14px]">
        <div className="flex justify-between">
          <dt className="text-muted">Trả về (odds lúc phân tích)</dt>
          <dd className="num m-0 font-display text-[17px] font-bold">{formatK(stakeK * target.decimal_odds, 1)}</dd>
        </div>
        <div className="flex justify-between">
          <dt className="text-muted">Lãi nếu thắng</dt>
          <dd className="num m-0 font-display text-[17px] font-bold">+{formatK(stakeK * (target.decimal_odds - 1), 1)}</dd>
        </div>
      </dl>
      {outOfRange && (
        <p className="m-0 text-[13.5px] text-live-text">
          Stake phải từ {formatK(minStake)} đến {formatK(maxStake)}.
        </p>
      )}
      <Button variant={isLive ? 'danger' : 'primary'} size="lg" disabled={stakeK <= 0 || outOfRange} onClick={openReview}>
        Xem lại đơn {modeWord}
      </Button>
    </section>
  );
}
