interface SegmentBarProps {
  ratio: number;
  label: string;
  segments?: number;
  tone?: 'fg' | 'neg' | 'accent';
}

const TONE = { fg: 'bg-fg', neg: 'bg-neg', accent: 'bg-cobalt' };

export function SegmentBar({ ratio, label, segments = 10, tone = 'fg' }: SegmentBarProps) {
  const clamped = Math.max(0, Math.min(1, Number.isFinite(ratio) ? ratio : 0));
  const on = Math.round(clamped * segments);
  return (
    <div role="img" aria-label={label} className="grid gap-[3px]" style={{ gridTemplateColumns: `repeat(${segments}, 1fr)` }}>
      {Array.from({ length: segments }, (_, i) => (
        <i key={i} className={`h-2 -skew-x-[18deg] ${i < on ? TONE[tone] : 'bg-line-2'}`} />
      ))}
    </div>
  );
}
