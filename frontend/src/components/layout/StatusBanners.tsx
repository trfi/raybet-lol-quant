interface StatusBannersProps {
  isLive: boolean;
  sessionExpired: boolean;
}

export function StatusBanners({ isLive, sessionExpired }: StatusBannersProps) {
  return (
    <>
      {sessionExpired && (
        <div role="alert" className="flex shrink-0 flex-wrap items-center justify-center gap-x-4 gap-y-1 bg-live px-4 py-2 text-[14px] font-semibold text-white">
          <span>Phiên Raybet đã hết hạn. Quét kèo và đặt lệnh thật đang tạm dừng.</span>
          <a href="#/settings/telegram" className="font-display text-base font-bold text-white underline underline-offset-4">
            Cập nhật token
          </a>
        </div>
      )}
      {isLive && (
        <div
          role="status"
          className="flex shrink-0 justify-center bg-[repeating-linear-gradient(-45deg,#4a0c0c_0_14px,#5c1010_14px_28px)] px-4 py-2 text-center font-display text-[17px] font-bold text-white"
        >
          LIVE ĐANG BẬT · ĐƠN XÁC NHẬN SẼ TRỪ TIỀN THẬT TRÊN RAYBET
        </div>
      )}
    </>
  );
}
