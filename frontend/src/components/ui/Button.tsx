import type { ButtonHTMLAttributes } from 'react';

type Variant = 'primary' | 'danger' | 'ghost' | 'outline' | 'light';
type Size = 'sm' | 'md' | 'lg';

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
}

const VARIANT: Record<Variant, string> = {
  primary: 'slant bg-cobalt text-white hover:brightness-125 active:brightness-90',
  danger: 'slant bg-live text-white hover:brightness-110 active:brightness-90',
  light: 'slant bg-fg text-bg hover:bg-[#d8d8e0] active:bg-[#c4c4cc]',
  ghost: 'bg-raise text-fg hover:bg-line-2 active:bg-line',
  outline: 'border border-line-2 text-fg hover:border-muted active:bg-raise',
};

const SIZE: Record<Size, string> = {
  sm: 'min-h-9 px-3 text-[15px] max-md:min-h-11',
  md: 'min-h-11 px-4 text-base',
  lg: 'min-h-[50px] px-5 text-lg',
};

export function Button({ variant = 'ghost', size = 'md', className = '', type = 'button', ...rest }: ButtonProps) {
  return (
    <button
      type={type}
      className={`inline-flex items-center justify-center gap-2 font-display font-bold transition disabled:opacity-50 disabled:hover:brightness-100 ${VARIANT[variant]} ${SIZE[size]} ${className}`}
      {...rest}
    />
  );
}
