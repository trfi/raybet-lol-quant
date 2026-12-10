import type { ReactNode } from 'react';

interface BoneProps {
  className?: string;
  onRaise?: boolean;
}

export function Bone({ className = '', onRaise = false }: BoneProps) {
  return <span aria-hidden="true" className={`block animate-pulse ${onRaise ? 'bg-line-2' : 'bg-line'} ${className}`} />;
}

interface SkeletonRegionProps {
  label: string;
  className?: string;
  children: ReactNode;
}

export function SkeletonRegion({ label, className = '', children }: SkeletonRegionProps) {
  return (
    <div role="status" aria-busy="true" className={className}>
      <span className="sr-only">{label}</span>
      {children}
    </div>
  );
}
