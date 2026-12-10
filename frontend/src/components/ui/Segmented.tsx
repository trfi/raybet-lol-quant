interface SegmentedOption<T extends string> {
  value: T;
  label: string;
}

interface SegmentedProps<T extends string> {
  options: SegmentedOption<T>[];
  value: T | T[];
  onChange: (value: T) => void;
  ariaLabel: string;
  variant?: 'tabs' | 'solid';
  className?: string;
}

export function Segmented<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  variant = 'tabs',
  className = '',
}: SegmentedProps<T>) {
  const isOn = (v: T) => (Array.isArray(value) ? value.includes(v) : value === v);
  return (
    <div role="group" aria-label={ariaLabel} className={`inline-flex flex-wrap ${variant === 'tabs' ? 'gap-0.5' : 'gap-1'} ${className}`}>
      {options.map((opt) => (
        <button
          key={opt.value}
          type="button"
          aria-pressed={isOn(opt.value)}
          onClick={() => onChange(opt.value)}
          className={
            variant === 'tabs'
              ? 'min-h-9 border-b-2 border-transparent px-3 font-display text-base font-semibold text-muted transition hover:text-fg aria-pressed:border-cobalt-text aria-pressed:text-fg max-md:min-h-11'
              : 'slant min-h-9 bg-raise px-3.5 font-display text-base font-semibold text-muted transition hover:text-fg aria-pressed:bg-fg aria-pressed:text-bg max-md:min-h-11'
          }
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}
