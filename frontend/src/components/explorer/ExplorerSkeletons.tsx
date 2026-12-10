import { Bone, SkeletonRegion } from '../ui/Skeleton';

export function MatchListSkeleton() {
  return (
    <SkeletonRegion label="Đang tải trận...">
      <Bone className="mb-2 h-5 w-36" />
      <ul className="m-0 grid list-none grid-cols-1 gap-1 p-0">
        {Array.from({ length: 6 }, (_, i) => (
          <li key={i} className="grid gap-2 bg-panel px-3 py-2.5">
            <span className="flex justify-between gap-2">
              <Bone className="h-3 w-32" />
              <Bone className="h-3 w-8" />
            </span>
            <span className="flex justify-between gap-2">
              <Bone className="h-4 w-28" />
              <Bone className="h-4 w-9" />
            </span>
            <span className="flex justify-between gap-2">
              <Bone className="h-4 w-24" />
              <Bone className="h-4 w-9" />
            </span>
          </li>
        ))}
      </ul>
    </SkeletonRegion>
  );
}

export function MatchDetailSkeleton() {
  return (
    <SkeletonRegion label="Đang tải kèo và dữ liệu lịch sử...">
      <div className="cut-corner-lg mb-4 grid gap-3 bg-panel px-6 pb-4 pt-5 max-md:px-4">
        <Bone className="h-3.5 w-72 max-w-full" />
        <span className="grid grid-cols-[1fr_auto_1fr] items-end gap-3">
          <Bone className="h-[clamp(30px,4.5vw,52px)] w-4/5" />
          <Bone className="h-5 w-6" />
          <Bone className="h-[clamp(30px,4.5vw,52px)] w-4/5 justify-self-end" />
        </span>
        <span className="flex justify-between">
          <Bone className="h-5 w-12" />
          <Bone className="h-5 w-12" />
        </span>
        <span className="mt-1 flex gap-2">
          {Array.from({ length: 4 }, (_, i) => (
            <Bone key={i} className="h-9 w-20" />
          ))}
        </span>
      </div>
      <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
        {Array.from({ length: 6 }, (_, i) => (
          <div key={i} className="grid gap-2 bg-panel p-4">
            <Bone className="h-4 w-1/2" />
            <span className="flex justify-between gap-3">
              <Bone className="h-6 w-2/5" />
              <Bone className="h-6 w-2/5" />
            </span>
          </div>
        ))}
      </div>
    </SkeletonRegion>
  );
}
