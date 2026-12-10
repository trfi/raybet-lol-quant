import type { ReactNode } from 'react';
import { Button } from './Button';

interface StateViewProps {
  kind: 'loading' | 'empty' | 'error';
  title: string;
  detail?: ReactNode;
  onRetry?: () => void;
  compact?: boolean;
}

export function StateView({ kind, title, detail, onRetry, compact = false }: StateViewProps) {
  return (
    <div
      role={kind === 'error' ? 'alert' : 'status'}
      aria-busy={kind === 'loading'}
      className={`flex flex-col items-start gap-2 ${compact ? 'py-4' : 'bg-panel px-5 py-8'}`}
    >
      <p className={`m-0 font-display text-lg font-bold ${kind === 'error' ? 'text-live-text' : 'text-fg'}`}>
        {kind === 'loading' && <span className="mr-2 inline-block h-2 w-2 animate-pulse bg-cobalt-text align-middle" aria-hidden="true" />}
        {title}
      </p>
      {detail && <div className="max-w-xl text-[13.5px] text-muted">{detail}</div>}
      {onRetry && (
        <Button variant="outline" size="sm" onClick={onRetry}>
          Thử lại
        </Button>
      )}
    </div>
  );
}
