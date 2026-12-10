(function () {
  const closeIcon =
    '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M3.5 3.5l9 9m0-9l-9 9" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>';

  function closeButton() {
    return `<button type="button" class="d-close" data-close-drawer aria-label="Đóng chi tiết">${closeIcon}</button>`;
  }

  function probRows(s) {
    return [
      { key: 'book', label: 'Raybet (khử biên)', value: s.implied_prob_devig },
      { key: 'stat', label: 'Quant', value: s.stat_prob },
      { key: 'jev', label: 'Jev', value: s.jev_prob },
      { key: 'llm', label: 'LLM', value: s.llm_prob },
      { key: 'ens', label: 'Ensemble', value: s.win_prob },
    ];
  }

  function slip(s, c) {
    const { fmt } = c;
    const sl = c.slip;
    const modeWord = c.isLive ? 'LIVE' : 'Dry-Run';
    const stakeBtn = (key, label) =>
      `<button type="button" class="stake" data-stake="${key}" aria-pressed="${sl.stakeKey === key}">${label}</button>`;

    const placed = s.already_placed
      ? `<p class="slip-placed">Đã có đơn cho kèo này (${(s.placed_modes || []).map((m) => (m === 'live' ? 'LIVE' : 'Dry-Run')).join(', ')}).</p>`
      : '';

    if (sl.step === 'review') {
      return `
      <section class="slip" data-step="review" aria-label="Xác nhận đơn">
        <h3 class="slip-title">Xác nhận đơn ${modeWord}</h3>
        <dl class="slip-review">
          <div><dt>Kèo</dt><dd>${s.selection_name_vi}</dd></div>
          <div><dt>Odds</dt><dd class="num">@${fmt.odds(s.decimal_odds)}</dd></div>
          <div><dt>Stake</dt><dd class="num">${fmt.k(sl.stakeK)}</dd></div>
          <div><dt>Trả về nếu thắng</dt><dd class="num">${fmt.k(sl.payoutK)}</dd></div>
        </dl>
        <p class="slip-note">Odds được kiểm tra lại lúc gửi. Lệch quá 3% hoặc kèo bị khóa thì đơn bị chặn.</p>
        ${c.isLive ? '<p class="slip-live-warn">Đơn LIVE trừ tiền thật trong tài khoản Raybet.</p>' : ''}
        <div class="slip-actions">
          <button type="button" class="btn-ghost" data-slip-back>Sửa lại</button>
          <button type="button" class="btn-primary" data-slip-confirm>Đặt ${fmt.k(sl.stakeK)} ${modeWord}</button>
        </div>
      </section>`;
    }

    return `
    <section class="slip" data-step="edit" aria-label="Bet slip">
      <h3 class="slip-title">Bet slip <span class="slip-mode">${modeWord}</span></h3>
      ${placed}
      <div class="slip-stakes" role="group" aria-label="Chọn stake">
        ${sl.quickStakes.map((v) => stakeBtn(String(v), fmt.k(v))).join('')}
        ${stakeBtn('kelly', `Kelly ${fmt.k(s.kelly_stake_k)}`)}
      </div>
      <dl class="slip-out">
        <div><dt>Stake</dt><dd class="num">${fmt.k(sl.stakeK)}</dd></div>
        <div><dt>Trả về</dt><dd class="num">${fmt.k(sl.payoutK)}</dd></div>
        <div><dt>Lãi nếu thắng</dt><dd class="num pos">${fmt.signedK(sl.profitK)}</dd></div>
      </dl>
      <p class="slip-note">Giới hạn kèo ${fmt.k(s.min_stake_k)} đến ${fmt.k(s.max_stake_k)}.</p>
      <div class="slip-actions">
        <button type="button" class="btn-primary" data-slip-review>Xem lại đơn ${modeWord}</button>
      </div>
    </section>`;
  }

  function warnings(s) {
    if (!s.warnings.length) return '';
    return `<ul class="warns">${s.warnings.map((w) => `<li>${w}</li>`).join('')}</ul>`;
  }

  window.DEMO_PARTS = { closeButton, probRows, slip, warnings };
})();
