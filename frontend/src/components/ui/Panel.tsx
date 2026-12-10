import type { ReactNode } from 'react';

interface PanelProps {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  id?: string;
  className?: string;
  children: ReactNode;
}

export function Panel({ title, description, actions, id, className = '', children }: PanelProps) {
  return (
    <section id={id} className={`cut-corner bg-panel p-5 max-md:p-4 ${className}`}>
      {(title || actions) && (
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            {title && <h2 className="font-display text-xl font-bold leading-tight">{title}</h2>}
            {description && <p className="mt-0.5 text-[13.5px] text-muted">{description}</p>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  );
}
