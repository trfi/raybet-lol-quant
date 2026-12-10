export function LogoMark({ size = 32 }: { size?: number }) {
  return (
    <svg width={(size * 36) / 28} height={size} viewBox="0 0 36 28" aria-hidden="true" focusable="false">
      <path d="M8 0h12l-8 28H0z" fill="#f4f4f6" />
      <path d="M21 0h6l-8 28h-6z" fill="#0047ab" />
      <path d="M30 0h6l-8 28h-6z" fill="#6e9de6" />
    </svg>
  );
}

export function Logo({ wordmarkClassName = '' }: { wordmarkClassName?: string }) {
  return (
    <span className="flex items-center gap-2.5">
      <LogoMark size={26} />
      <span className={`whitespace-nowrap leading-none ${wordmarkClassName}`}>
        <span className="block font-display text-[21px] font-extrabold italic">RAYBET</span>
        <span className="block text-xs text-muted">Quant Desk</span>
      </span>
    </span>
  );
}
