import { useState } from 'react';
import type { AutoBetDecision } from '../../types/api';
import { formatK, formatOdds, formatTimeVi, tierTextClass } from '../../utils/format';
import { Segmented } from '../ui/Segmented';
import { OUTCOME_LABEL } from './autoBetState';

type Filter = 'all' | AutoBetDecision['outcome'];

const WIDE_COLS =
  '2xl:grid-cols-[88px_minmax(0,1fr)_minmax(0,1.2fr)_minmax(0,1.2fr)_84px_72px_72px] 2xl:gap-x-5';

const OUTCOME_CLASS: Record<AutoBetDecision['outcome'], string> = {
  placed: 'text-fg shadow-[inset_0_-2px_0_var(--color-cobalt-text)]',
  skipped: 'text-muted',
  blocked: 'text-neg',
};

export function DecisionLog({ decisions }: { decisions: AutoBetDecision[] }) {
  const [filter, setFilter] = useState<Filter>('all');
  const count = (o: AutoBetDecision['outcome']) => decisions.filter((d) => d.outcome === o).length;
  const rows = filter === 'all' ? decisions : decisions.filter((d) => d.outcome === filter);

  return (
    <section aria-labelledby="ab-log-h">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-5 gap-y-2">
        <h2 id="ab-log-h" className="m-0 font-display text-xl font-bold">
          Quyết định gần đây <span className="num text-muted">({decisions.length})</span>
        </h2>
        <Segmented
          ariaLabel="Lọc theo kết quả"
          value={filter}
          onChange={setFilter}
          options={[
            { value: 'all', label: 'Tất cả' },
            { value: 'placed', label: `Đã đặt (${count('placed')})` },
            { value: 'skipped', label: `Bỏ qua (${count('skipped')})` },
            { value: 'blocked', label: `Bị chặn (${count('blocked')})` },
          ]}
        />
      </div>
      {rows.length === 0 ? (
        <p className="m-0 bg-panel p-5 text-[13.5px] text-muted">
          {decisions.length === 0
            ? 'Chưa có quyết định nào. Auto-Bet chấm kèo sau mỗi lượt quét khi đang bật.'
            : 'Không có quyết định nào thuộc nhóm này.'}
        </p>
      ) : (
        <ul className="m-0 grid list-none gap-1 p-0">
          <li aria-hidden="true" className={`hidden px-4 pb-1 text-[12.5px] text-dim 2xl:grid ${WIDE_COLS}`}>
            <span>Thời gian</span>
            <span>Trận</span>
            <span>Kèo</span>
            <span>Lý do</span>
            <span className="text-right">Odds</span>
            <span className="text-right">Stake</span>
            <span className="text-right">Kết quả</span>
          </li>
          {rows.map((d, idx) => (
            <li
              key={`${d.timestamp}-${idx}`}
              className={`grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1 bg-panel px-4 py-3 md:grid-cols-[110px_minmax(0,1fr)_150px_110px] 2xl:items-baseline 2xl:py-2.5 ${WIDE_COLS}`}
            >
              <span className="num text-[13px] text-muted max-md:col-span-2">{formatTimeVi(d.timestamp)}</span>
              <span className="min-w-0 2xl:contents">
                <b title={d.match_name} className="block truncate font-display text-[17px] font-bold 2xl:text-[16px]">
                  {d.match_name}
                </b>
                <span className="text-[13.5px] text-muted 2xl:min-w-0 2xl:break-words">{d.selection_label}</span>
                <span className="mt-0.5 block text-[13.5px] text-[#dcdce4] 2xl:mt-0 2xl:min-w-0 2xl:break-words">{d.reason_vi}</span>
              </span>
              <span className="num text-right text-[14px] 2xl:contents">
                <span className="block 2xl:text-right">
                  <b className={`font-display text-[17px] ${tierTextClass(d.tier)}`}>{d.tier}</b> @{formatOdds(d.odds)}
                </span>
                <span className="block text-muted 2xl:text-right">
                  {formatK(d.stake_k)}
                  {d.mode === 'live' ? ' · LIVE' : ''}
                </span>
              </span>
              <span className="max-md:col-span-2 md:text-right">
                <span className={`inline-block font-display text-[15px] font-bold ${OUTCOME_CLASS[d.outcome]}`}>{OUTCOME_LABEL[d.outcome]}</span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
