interface ToastProps {
  message: string | null;
}

export function Toast({ message }: ToastProps) {
  return (
    <div role="status" aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-5 z-[60] flex justify-center px-4">
      {message && (
        <p className="m-0 max-w-[560px] animate-fade-in bg-fg px-4 py-3 text-[14px] font-semibold text-bg shadow-[0_8px_24px_rgb(0_0_0/0.5)]">
          {message}
        </p>
      )}
    </div>
  );
}
