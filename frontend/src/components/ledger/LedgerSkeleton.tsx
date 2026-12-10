import { Bone, SkeletonRegion } from '../ui/Skeleton';

export function LedgerSkeleton() {
  return (
    <SkeletonRegion label="Đang tải sổ lệnh..." className="grid gap-6">
      <div className="cut-corner-lg grid grid-cols-[1.4fr_repeat(5,1fr)] gap-5 bg-panel p-6 max-xl:grid-cols-3 max-md:p-4 max-sm:grid-cols-2">
        {Array.from({ length: 6 }, (_, i) => (
          <span key={i} className="grid gap-2">
            <Bone className="h-3 w-16" />
            <Bone className={i === 0 ? 'h-11 w-32' : 'h-8 w-20'} />
          </span>
        ))}
      </div>
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        {Array.from({ length: 2 }, (_, i) => (
          <div key={i} className="bg-panel p-4 max-md:p-3">
            <Bone className="mb-3 h-5 w-40" />
            <Bone className="h-52 w-full" />
          </div>
        ))}
      </div>
      <div className="grid gap-1">
        <Bone className="mb-2 h-5 w-36" />
        {Array.from({ length: 5 }, (_, i) => (
          <span key={i} className="grid grid-cols-[1fr_auto] items-center gap-4 bg-panel px-4 py-3">
            <span className="grid gap-2">
              <Bone className="h-4 w-1/2" />
              <Bone className="h-3 w-1/3" />
            </span>
            <Bone className="h-6 w-16" />
          </span>
        ))}
      </div>
    </SkeletonRegion>
  );
}
