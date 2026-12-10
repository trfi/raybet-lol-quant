import type { ReactNode } from 'react';

interface StatProps {
  label: ReactNode;
  value: ReactNode;
  hint?: ReactNode;
  size?: 'md' | 'lg';
  tone?: 'default' | 'neg' | 'accent';
  valueClass?: string;
}

const TONE = { default: 'text-fg', neg: 'text-neg', accent: 'text-cobalt-text' };

export function Stat({ label, value, hint, size = 'md', tone = 'default', valueClass }: StatProps) {
  return (
    <div className="min-w-0">
      <dt className="text-[13px] text-muted">{label}</dt>
      <dd className={`num m-0 font-display font-bold leading-tight ${size === 'lg' ? 'text-[30px]' : 'text-[22px]'} ${valueClass ?? TONE[tone]}`}>
        {value}
      </dd>
      {hint && <dd className="m-0 text-[12.5px] text-muted">{hint}</dd>}
    </div>
  );
}
