import { useId, type ReactNode } from 'react';

export const inputCls =
  'min-h-11 w-full border border-line-2 bg-bg px-3 text-[15px] text-fg disabled:opacity-50 placeholder:text-dim';

export function SettingsBlock({
  title,
  description,
  actions,
  children,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="bg-panel p-5 max-md:p-4">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 max-w-2xl">
          <h2 className="m-0 font-display text-xl font-bold leading-tight">{title}</h2>
          {description && <p className="m-0 mt-1 text-[13.5px] text-muted">{description}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {children}
    </section>
  );
}

export function FieldGrid({ children }: { children: ReactNode }) {
  return <div className="grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-x-5 gap-y-4">{children}</div>;
}

interface NumberFieldProps {
  label: string;
  value: number;
  min?: number;
  max?: number;
  step?: number;
  hint?: ReactNode;
  disabled?: boolean;
  onChange: (value: number) => void;
}

export function NumberField({ label, value, min, max, step, hint, disabled, onChange }: NumberFieldProps) {
  const id = useId();
  return (
    <div className="grid content-start gap-1.5">
      <label htmlFor={id} className="text-[13.5px] text-muted">
        {label}
      </label>
      <input
        id={id}
        type="number"
        inputMode="decimal"
        min={min}
        max={max}
        step={step}
        disabled={disabled}
        value={Number.isFinite(value) ? value : ''}
        onChange={(e) => onChange(Number(e.target.value))}
        className={`num ${inputCls}`}
      />
      {hint && <p className="m-0 text-[12.5px] text-dim">{hint}</p>}
    </div>
  );
}

interface TextFieldProps {
  label: string;
  value: string;
  type?: 'text' | 'password';
  placeholder?: string;
  hint?: ReactNode;
  disabled?: boolean;
  onChange: (value: string) => void;
}

export function TextField({ label, value, type = 'text', placeholder, hint, disabled, onChange }: TextFieldProps) {
  const id = useId();
  return (
    <div className="grid content-start gap-1.5">
      <label htmlFor={id} className="text-[13.5px] text-muted">
        {label}
      </label>
      <input
        id={id}
        type={type}
        autoComplete="off"
        spellCheck={false}
        placeholder={placeholder}
        disabled={disabled}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={inputCls}
      />
      {hint && <p className="m-0 text-[12.5px] text-dim">{hint}</p>}
    </div>
  );
}

interface CheckRowProps {
  label: ReactNode;
  checked: boolean;
  hint?: ReactNode;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
}

export function CheckRow({ label, checked, hint, disabled, onChange }: CheckRowProps) {
  const hasHint = Boolean(hint);
  return (
    <label className={`flex min-h-11 gap-3 py-2 ${hasHint ? 'items-start' : 'items-center'} ${disabled ? 'opacity-50' : ''}`}>
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
        className={`h-5 w-5 shrink-0 accent-cobalt-text ${hasHint ? 'mt-0.5' : ''}`}
      />
      <span className="min-w-0">
        <span className="block text-[15px]">{label}</span>
        {hasHint && <span className="mt-0.5 block text-[13px] text-muted">{hint}</span>}
      </span>
    </label>
  );
}

export interface InlineNotice {
  ok: boolean;
  text: string;
  detail?: string;
}

export function NoticeLine({ notice }: { notice: InlineNotice | null }) {
  if (!notice) return null;
  return (
    <div role={notice.ok ? 'status' : 'alert'} className={`mb-3 text-[14px] ${notice.ok ? 'text-pos' : 'text-live-text'}`}>
      <p className="m-0">{notice.text}</p>
      {notice.detail && <p className="m-0 mt-0.5 text-[13px] text-muted">{notice.detail}</p>}
    </div>
  );
}
