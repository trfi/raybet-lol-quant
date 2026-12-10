import { Bone, SkeletonRegion } from '../ui/Skeleton';

export function SettingsSkeleton({ title }: { title: string }) {
  return (
    <SkeletonRegion label="Đang tải cấu hình..." className="grid grid-cols-1 gap-4 pb-4">
      <header>
        <p className="m-0 text-[13px] text-muted">Cài đặt</p>
        <h1 className="m-0 font-display text-[34px] font-extrabold italic leading-none">{title}</h1>
      </header>
      {[4, 3].map((rows, b) => (
        <div key={b} className="bg-panel p-5 max-md:p-4">
          <Bone className="h-5 w-48" />
          <Bone className="mt-2 h-3.5 w-80 max-w-full" />
          <div className="mt-5 grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-4">
            {Array.from({ length: rows }, (_, i) => (
              <span key={i} className="grid gap-2">
                <Bone className="h-3 w-28" />
                <Bone className="h-10 w-full" />
              </span>
            ))}
          </div>
        </div>
      ))}
    </SkeletonRegion>
  );
}

export function ProviderRowsSkeleton() {
  return (
    <SkeletonRegion label="Đang tải trạng thái kết nối..." className="grid gap-1">
      {Array.from({ length: 4 }, (_, i) => (
        <span key={i} className="flex items-center justify-between gap-4 bg-raise px-3 py-2.5">
          <span className="grid flex-1 gap-2">
            <Bone className="h-4 w-32" onRaise />
            <Bone className="h-3 w-3/5" onRaise />
          </span>
          <Bone className="h-9 w-20" onRaise />
        </span>
      ))}
    </SkeletonRegion>
  );
}
