import { Bone, SkeletonRegion } from '../ui/Skeleton';

export function SkippedAnalysisSkeleton() {
  return (
    <SkeletonRegion label="Đang tải phân tích kèo Auto-Bet bỏ qua..." className="grid grid-cols-1 gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3 bg-panel px-4 py-3">
        <span className="flex flex-wrap gap-3">
          <Bone className="h-9 w-40" />
          <Bone className="h-9 w-44" />
          <Bone className="h-9 w-36" />
        </span>
        <Bone className="h-9 w-32" />
      </div>

      <div className="cut-corner-lg bg-panel p-6 max-md:p-4">
        <div className="grid grid-cols-5 gap-5 max-xl:grid-cols-3 max-sm:grid-cols-2">
          {Array.from({ length: 5 }, (_, i) => (
            <span key={i} className="grid gap-2">
              <Bone className="h-3 w-24" />
              <Bone className="h-9 w-28" />
              <Bone className="h-3 w-32" />
            </span>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        {Array.from({ length: 2 }, (_, i) => (
          <div key={i} className="grid gap-2 bg-panel p-4">
            <Bone className="h-5 w-48" />
            {Array.from({ length: 4 }, (_, j) => (
              <Bone key={j} className="h-9 w-full" />
            ))}
          </div>
        ))}
      </div>

      <div className="grid gap-1">
        <Bone className="mb-2 h-5 w-52" />
        {Array.from({ length: 5 }, (_, i) => (
          <span key={i} className="grid grid-cols-[80px_1fr_auto] items-center gap-4 bg-panel px-4 py-3">
            <Bone className="h-3 w-16" />
            <span className="grid gap-2">
              <Bone className="h-4 w-3/5" />
              <Bone className="h-3 w-2/5" />
            </span>
            <Bone className="h-5 w-16" />
          </span>
        ))}
      </div>
    </SkeletonRegion>
  );
}
