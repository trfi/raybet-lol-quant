import { Bone, SkeletonRegion } from '../ui/Skeleton';

export function SignalsSkeleton() {
  return (
    <SkeletonRegion label="Đang tải signal...">
      <div className="cut-corner-lg mb-3.5 grid grid-cols-[1fr_auto_1fr] items-center gap-y-3 bg-panel px-6 pb-5 pt-4 max-md:px-4">
        <Bone className="col-span-3 h-3.5 w-64 max-w-full" />
        <Bone className="h-[clamp(22px,5vw,64px)] w-4/5" />
        <Bone className="mx-4 h-5 w-8 max-md:mx-2" />
        <Bone className="h-[clamp(22px,5vw,64px)] w-4/5 justify-self-end" />
        <Bone className="col-span-3 mt-1 h-2.5 w-full" />
        <span className="col-span-3 flex flex-wrap gap-6">
          <Bone className="h-6 w-28" />
          <Bone className="h-6 w-16" />
          <Bone className="h-6 w-16" />
          <Bone className="h-6 w-20" />
        </span>
      </div>
      <ul className="m-0 grid list-none grid-cols-1 gap-2.5 p-0 2xl:grid-cols-2">
        {Array.from({ length: 4 }, (_, i) => (
          <li key={i} className="grid grid-cols-[30px_1fr_auto] items-center gap-x-3.5 gap-y-2 bg-panel py-3 pl-3 pr-4">
            <Bone className="row-span-2 h-7 w-6" />
            <Bone className="h-4 w-3/5" />
            <Bone className="row-span-2 h-7 w-12" />
            <Bone className="h-3 w-2/5" />
          </li>
        ))}
      </ul>
    </SkeletonRegion>
  );
}
