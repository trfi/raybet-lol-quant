import { useEffect, useRef, type ReactNode } from 'react';
import { CloseIcon } from './icons';

interface DrawerProps {
  open: boolean;
  onClose: () => void;
  label: string;
  live?: boolean;
  children: ReactNode;
}

export function Drawer({ open, onClose, label, live = false, children }: DrawerProps) {
  const ref = useRef<HTMLElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return;
    returnFocusRef.current = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLElement>('[data-drawer-focus]')?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (document.querySelector('[role="dialog"][aria-modal="true"]')) return;
      onCloseRef.current();
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      const back = returnFocusRef.current;
      if (back && document.contains(back)) back.focus();
    };
  }, [open]);

  if (!open) return null;

  return (
    <aside
      ref={ref}
      aria-label={label}
      className={`relative min-w-0 animate-drawer-in overflow-y-auto bg-panel max-lg:fixed max-lg:inset-0 max-lg:z-40 lg:border-l ${
        live ? 'lg:border-l-[3px] lg:border-live' : 'lg:border-line'
      }`}
    >
      <button
        type="button"
        onClick={onClose}
        aria-label="Đóng chi tiết"
        className="absolute right-4 top-4 z-10 grid h-11 w-11 place-items-center bg-raise text-fg transition hover:bg-line-2"
      >
        <CloseIcon size={18} />
      </button>
      {children}
    </aside>
  );
}
