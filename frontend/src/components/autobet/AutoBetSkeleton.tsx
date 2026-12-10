import { Bone, SkeletonRegion } from '../ui/Skeleton';

export function AutoBetSkeleton() {
  return (
    <SkeletonRegion label="Đang tải trạng thái Auto-Bet..." className="grid grid-cols-1 gap-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="m-0 font-display text-[34px] font-extrabold italic leading-none">Auto-Bet</h1>
          <Bone className="mt-2.5 h-4 w-48" />
        </div>
        <span className="flex gap-2">
          <Bone className="h-11 w-32" />
          <Bone className="h-11 w-28" />
        </span>
      </header>
      <div className="cut-corner-lg grid gap-5 bg-panel p-6 max-md:p-4">
        <div className="grid grid-cols-4 gap-5 max-lg:grid-cols-2">
          {Array.from({ length: 4 }, (_, i) => (
            <span key={i} className="grid gap-2">
              <Bone className="h-3 w-20" />
              <Bone className="h-10 w-28" />
            </span>
          ))}
        </div>
        <Bone className="h-1.5 w-full" />
      </div>
      <div>
        <Bone className="mb-3 h-5 w-40" />
        <div className="grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-2">
          {Array.from({ length: 5 }, (_, i) => (
            <span key={i} className="grid gap-2 bg-panel p-3">
              <Bone className="h-3 w-20" />
              <Bone className="h-4 w-32" />
            </span>
          ))}
        </div>
      </div>
      <div className="grid gap-1">
        <Bone className="mb-2 h-5 w-48" />
        {Array.from({ length: 5 }, (_, i) => (
          <span key={i} className="grid grid-cols-[80px_1fr_auto] items-center gap-4 bg-panel px-4 py-3">
            <Bone className="h-3 w-16" />
            <span className="grid gap-2">
              <Bone className="h-4 w-3/5" />
              <Bone className="h-3 w-2/5" />
            </span>
            <Bone className="h-5 w-14" />
          </span>
        ))}
      </div>
    </SkeletonRegion>
  );
}
