import { useState } from 'react';
import type { BetLedgerBreakdowns, LedgerBreakdownRow } from '../../types/api';
import { formatClv, formatK, formatPct, formatSignedK, formatSignedPct, signedTextClass } from '../../utils/format';
import { Segmented } from '../ui/Segmented';

type TabKey = keyof BetLedgerBreakdowns;

const TABS: { value: TabKey; label: string }[] = [
  { value: 'by_tier', label: 'Tier' },
  { value: 'by_category', label: 'Nhóm kèo' },
  { value: 'by_market_type', label: 'Loại kèo' },
  { value: 'by_tournament', label: 'Giải đấu' },
  { value: 'by_source', label: 'Nguồn' },
];

const th = 'py-2 font-normal text-muted';
const td = 'num py-2 text-right';

export function LedgerBreakdownPanel({ breakdowns }: { breakdowns: BetLedgerBreakdowns | undefined }) {
  const [tab, setTab] = useState<TabKey>('by_tier');
  const rows: LedgerBreakdownRow[] = breakdowns?.[tab] ?? [];

  return (
    <section aria-labelledby="breakdown-h" className="bg-panel p-4 max-md:p-3">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <h2 id="breakdown-h" className="m-0 font-display text-lg font-bold">
          Hiệu suất theo nhóm
        </h2>
        <Segmented ariaLabel="Nhóm theo" value={tab} onChange={setTab} options={TABS} />
      </div>
      {rows.length === 0 ? (
        <p className="m-0 py-4 text-[13.5px] text-muted">Chưa có dữ liệu cho nhóm này.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-left text-[14px]">
            <thead>
              <tr className="border-b border-line-2">
                <th className={th}>Nhóm</th>
                <th className={`${th} text-right`}>Đơn</th>
                <th className={`${th} text-right`}>W / L</th>
                <th className={`${th} text-right`}>Hit rate</th>
                <th className={`${th} text-right`}>Vốn</th>
                <th className={`${th} text-right`}>Lãi / lỗ</th>
                <th className={`${th} text-right`}>ROI</th>
                <th className={`${th} text-right`}>CLV TB</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map((r) => (
                <tr key={r.key}>
                  <td className="py-2 font-semibold">{r.label || r.key}</td>
                  <td className={td}>{r.bets}</td>
                  <td className={`${td} text-muted`}>
                    {r.won} / {r.lost}
                  </td>
                  <td className={td}>{formatPct(r.hit_rate, 1)}</td>
                  <td className={`${td} text-muted`}>{formatK(r.staked_k)}</td>
                  <td className={`${td} font-semibold ${signedTextClass(r.profit_k)}`}>{formatSignedK(r.profit_k, 1)}</td>
                  <td className={`${td} ${signedTextClass(r.roi_pct)}`}>{formatSignedPct(r.roi_pct, 1)}</td>
                  <td className={`${td} ${signedTextClass(r.avg_clv_pct)}`}>{formatClv(r.avg_clv_pct)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
