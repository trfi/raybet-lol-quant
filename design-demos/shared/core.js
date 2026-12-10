(function () {
  const data = window.DEMO_DATA;
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const fmt = {
    k: (n) => `${Number(n).toLocaleString('vi-VN', { maximumFractionDigits: 1 })}K`,
    signedK: (n) => `${n >= 0 ? '+' : '−'}${fmt.k(Math.abs(n))}`,
    pct: (p, d = 1) => (p == null ? 'n/a' : `${(p * 100).toFixed(d)}%`),
    pctPts: (v, d = 1) => `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(d)}%`,
    odds: (o) => o.toFixed(2),
    usd: (n) => `$${n.toFixed(2)}`,
    clock: (iso) => new Date(iso).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' }),
    date: (iso) => new Date(iso).toLocaleDateString('vi-VN', { day: '2-digit', month: '2-digit' }),
    until: (iso) => {
      const mins = Math.round((new Date(iso).getTime() - Date.now()) / 60000);
      if (mins < 0) return 'đã bắt đầu';
      if (mins < 60) return `còn ${mins}p`;
      const h = Math.floor(mins / 60);
      if (h >= 48) return `còn ${Math.floor(h / 24)} ngày`;
      return `còn ${h}g ${String(mins % 60).padStart(2, '0')}p`;
    },
    countdown: (ms) => {
      const s = Math.max(0, Math.floor(ms / 1000));
      return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
    },
    matchLabel: (s) => (s.bo_format === 'OUTRIGHT' ? s.team_a : `${s.team_a} vs ${s.team_b}`),
    reliability: (label) => ({ high: 'Cao', medium: 'Trung bình', low: 'Thấp' })[label] || label,
  };

  const QUICK_STAKES = [34, 50, 100];
  const NAV_TITLES = {
    signals: 'Signals',
    matches: 'Trận đấu',
    autobet: 'Auto-Bet',
    ledger: 'Ledger',
    settings: 'Settings',
  };

  const state = {
    view: 'signals',
    selectedId: data.signals[0].signal_id,
    stakeK: data.signals[0].kelly_stake_k,
    stakeKey: 'kelly',
    slipStep: 'edit',
    mode: 'dry_run',
    tiers: new Set(['S', 'A', 'B']),
    category: 'all',
    scanning: false,
    scanPct: 0,
    nextRunAt: new Date(data.scheduler.next_run_at).getTime(),
    returnFocusId: null,
  };

  const view = () => window.DEMO_VIEW;
  const selected = () => data.signals.find((s) => s.signal_id === state.selectedId) || null;
  const visibleSignals = () =>
    data.signals.filter(
      (s) => state.tiers.has(s.tier) && (state.category === 'all' || s.market_category === state.category),
    );

  const slip = () => {
    const s = selected();
    if (!s) return null;
    const payout = state.stakeK * s.decimal_odds;
    return {
      stakeK: state.stakeK,
      stakeKey: state.stakeKey,
      payoutK: payout,
      profitK: payout - state.stakeK,
      quickStakes: QUICK_STAKES,
      step: state.slipStep,
      overMax: state.stakeK > s.max_stake_k,
    };
  };

  const ctx = () => ({ state, fmt, data, slip: slip(), isLive: state.mode === 'live' });

  function toast(msg) {
    const el = $('[data-toast]');
    if (!el) return;
    el.textContent = msg;
    el.dataset.show = 'true';
    clearTimeout(toast.t);
    toast.t = setTimeout(() => (el.dataset.show = 'false'), 3800);
  }

  function renderList() {
    const items = visibleSignals();
    const list = $('[data-list]');
    list.innerHTML = items.length
      ? view().renderList(items, ctx())
      : view().renderEmpty
        ? view().renderEmpty(ctx())
        : '<p class="empty">Không có signal nào khớp bộ lọc. Thử bật thêm tier hoặc chọn "Tất cả".</p>';
    $$('[data-count]').forEach((el) => (el.textContent = String(items.length)));
    $$('[data-signal-id]').forEach((el) => {
      const on = el.dataset.signalId === state.selectedId && document.body.dataset.drawer === 'open';
      el.setAttribute('aria-current', on ? 'true' : 'false');
    });
  }

  function renderDrawer(focusSel) {
    const s = selected();
    const body = $('[data-drawer-body]');
    if (!s) {
      body.innerHTML = '';
      return;
    }
    body.innerHTML = view().renderDrawer(s, ctx());
    if (focusSel) $(focusSel, body)?.focus();
  }

  function renderAutobet() {
    $$('[data-autobet]').forEach((el) => (el.innerHTML = view().renderAutobet(data.autobet, ctx())));
  }

  function renderChrome() {
    document.body.dataset.mode = state.mode;
    $$('[data-balance]').forEach((el) => (el.textContent = fmt.k(data.account.balance_k)));
    $$('[data-ai-cost]').forEach((el) => (el.textContent = fmt.usd(data.ai_cost_usd)));
    $$('[data-providers]').forEach((el) => {
      el.innerHTML = data.providers
        .map(
          (p) =>
            `<span class="prov" data-status="${p.status}" title="${p.label}: ${p.status === 'ok' ? 'hoạt động' : 'chậm / lỗi một phần'}"><i aria-hidden="true"></i>${p.label}</span>`,
        )
        .join('');
    });
    $$('[data-mode-btn]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.modeBtn === state.mode)));
    $$('[data-tier]').forEach((b) => b.setAttribute('aria-pressed', String(state.tiers.has(b.dataset.tier))));
    $$('[data-category]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.category === state.category)));
    $$('[data-nav]').forEach((b) => {
      if (b.dataset.nav === state.view) b.setAttribute('aria-current', 'page');
      else b.removeAttribute('aria-current');
    });
    $$('[data-view-signals]').forEach((el) => (el.hidden = state.view !== 'signals'));
    $$('[data-view-placeholder]').forEach((el) => (el.hidden = state.view === 'signals'));
    $$('[data-placeholder-title]').forEach((el) => (el.textContent = NAV_TITLES[state.view] || state.view));
  }

  function renderAll() {
    renderChrome();
    renderList();
    renderDrawer();
    renderAutobet();
  }

  function openDrawer(id, fromEl) {
    const s = data.signals.find((x) => x.signal_id === id);
    if (!s) return;
    state.selectedId = id;
    state.stakeK = s.kelly_stake_k;
    state.stakeKey = 'kelly';
    state.slipStep = 'edit';
    state.returnFocusId = id;
    document.body.dataset.drawer = 'open';
    renderList();
    renderDrawer(fromEl ? '[data-drawer-focus]' : null);
  }

  function closeDrawer() {
    document.body.dataset.drawer = 'closed';
    renderList();
    const back = state.returnFocusId && $(`[data-signal-id="${state.returnFocusId}"]`);
    back?.focus();
  }

  function setMode(mode) {
    if (mode === state.mode) return;
    state.mode = mode;
    state.slipStep = 'edit';
    renderAll();
    toast(
      mode === 'live'
        ? 'Đang xem trước giao diện LIVE. Bản thật yêu cầu gõ LIVE để mở khóa và backend phải cho phép.'
        : 'Đã về DRY-RUN.',
    );
  }

  function runScan() {
    if (state.scanning) return;
    state.scanning = true;
    state.scanPct = 0;
    const stages = ['Lấy odds Raybet', 'Lấy stats LoL', 'Chạy Quant + Jev', 'Hỏi LLM', 'Xếp hạng signal'];
    const btn = $('[data-scan]');
    btn?.setAttribute('aria-busy', 'true');
    const tick = () => {
      state.scanPct = Math.min(100, state.scanPct + 4);
      document.documentElement.style.setProperty('--scan', `${state.scanPct}%`);
      const stage = stages[Math.min(stages.length - 1, Math.floor(state.scanPct / 20))];
      $$('[data-scan-label]').forEach((el) => (el.textContent = state.scanPct < 100 ? `${stage} · ${state.scanPct}%` : 'Xong'));
      if (state.scanPct < 100) {
        setTimeout(tick, 120);
        return;
      }
      state.scanning = false;
      btn?.removeAttribute('aria-busy');
      setTimeout(() => {
        document.documentElement.style.setProperty('--scan', '0%');
        $$('[data-scan-label]').forEach((el) => (el.textContent = ''));
      }, 900);
      toast('Quét mô phỏng xong. Demo không gọi backend.');
    };
    tick();
  }

  document.addEventListener('click', (e) => {
    const t = e.target.closest('button, a');
    if (!t) return;
    const d = t.dataset;
    if (d.signalId) return openDrawer(d.signalId, t);
    if ('closeDrawer' in d) return closeDrawer();
    if (d.modeBtn) return setMode(d.modeBtn);
    if (d.stake) {
      const s = selected();
      state.stakeKey = d.stake;
      state.stakeK = d.stake === 'kelly' ? s.kelly_stake_k : Number(d.stake);
      state.slipStep = 'edit';
      return renderDrawer(`[data-stake="${d.stake}"]`);
    }
    if ('slipReview' in d) {
      state.slipStep = 'review';
      return renderDrawer('[data-slip-confirm]');
    }
    if ('slipBack' in d) {
      state.slipStep = 'edit';
      return renderDrawer('[data-slip-review]');
    }
    if ('slipConfirm' in d) {
      const s = selected();
      s.already_placed = true;
      s.placed_modes = Array.from(new Set([...(s.placed_modes || []), state.mode]));
      state.slipStep = 'edit';
      renderList();
      renderDrawer('[data-slip-review]');
      return toast(`Demo: đơn ${fmt.k(state.stakeK)} cho "${s.selection_name_vi}" chỉ được ghi nhận giả lập, không gửi lệnh nào.`);
    }
    if (d.tier) {
      if (state.tiers.has(d.tier)) state.tiers.delete(d.tier);
      else state.tiers.add(d.tier);
      renderChrome();
      return renderList();
    }
    if (d.category) {
      state.category = d.category;
      renderChrome();
      return renderList();
    }
    if (d.nav) {
      e.preventDefault();
      state.view = d.nav;
      document.body.dataset.navOpen = 'false';
      return renderChrome();
    }
    if ('navToggle' in d) {
      document.body.dataset.navOpen = document.body.dataset.navOpen === 'true' ? 'false' : 'true';
      t.setAttribute('aria-expanded', document.body.dataset.navOpen);
      return;
    }
    if ('scan' in d) return runScan();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if (document.body.dataset.navOpen === 'true') {
      document.body.dataset.navOpen = 'false';
      $('[data-nav-toggle]')?.focus();
      return;
    }
    if (document.body.dataset.drawer === 'open') closeDrawer();
  });

  setInterval(() => {
    let left = state.nextRunAt - Date.now();
    if (left <= 0) {
      state.nextRunAt = Date.now() + data.scheduler.interval_minutes * 60000;
      left = state.nextRunAt - Date.now();
    }
    $$('[data-countdown]').forEach((el) => (el.textContent = fmt.countdown(left)));
  }, 1000);

  window.DEMO = { fmt, state, data, rerender: renderAll };

  document.addEventListener('DOMContentLoaded', () => {
    document.body.dataset.drawer = window.matchMedia('(min-width: 900px)').matches ? 'open' : 'closed';
    document.body.dataset.navOpen = 'false';
    $$('[data-countdown]').forEach((el) => (el.textContent = fmt.countdown(state.nextRunAt - Date.now())));
    renderAll();
  });
})();
