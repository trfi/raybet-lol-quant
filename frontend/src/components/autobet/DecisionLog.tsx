import { useState } from 'react';
import type { AutoBetDecision } from '../../types/api';
import { formatK, formatOdds, formatTimeVi, tierTextClass } from '../../utils/format';
import { Segmented } from '../ui/Segmented';
import { OUTCOME_LABEL } from './autoBetState';

type Filter = 'all' | AutoBetDecision['outcome'];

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
          {rows.map((d, idx) => (
            <li
              key={`${d.timestamp}-${idx}`}
              className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1 bg-panel px-4 py-3 md:grid-cols-[110px_minmax(0,1fr)_150px_110px]"
            >
              <span className="num text-[13px] text-muted max-md:col-span-2">{formatTimeVi(d.timestamp)}</span>
              <span className="min-w-0">
                <b className="block truncate font-display text-[17px] font-bold">{d.match_name}</b>
                <span className="text-[13.5px] text-muted">{d.selection_label}</span>
                <span className="mt-0.5 block text-[13.5px] text-[#dcdce4]">{d.reason_vi}</span>
              </span>
              <span className="num text-right text-[14px]">
                <b className={`font-display text-[17px] ${tierTextClass(d.tier)}`}>{d.tier}</b> @{formatOdds(d.odds)}
                <span className="block text-muted">{formatK(d.stake_k)}{d.mode === 'live' ? ' · LIVE' : ''}</span>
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
