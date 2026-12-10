(function () {
  const now = Date.now();
  const at = (minutes) => new Date(now + minutes * 60000).toISOString();

  window.DEMO_DATA = {
    account: { username: 'demo_user', balance_k: 2480 },
    scheduler: { enabled: true, interval_minutes: 5, next_run_at: at(3.4), last_run_summary: '41 kèo phân tích, 8 signal đạt chuẩn' },
    providers: [
      { key: 'raybet', label: 'Raybet', status: 'ok' },
      { key: 'stats', label: 'LoL Stats', status: 'ok' },
      { key: 'jev', label: 'Jev', status: 'ok' },
      { key: 'llm', label: 'LLM', status: 'degraded' },
    ],
    ai_cost_usd: 0.4127,
    autobet: {
      enabled: true,
      mode: 'dry_run',
      paused_reason: null,
      today_auto_bets_count: 4,
      active_locks: {
        daily_max_stake_k: 400,
        today_staked_k: 184,
        daily_cap_remaining_k: 216,
        daily_stop_loss_k: 250,
        today_realized_pnl_k: 37.5,
        allowed_tiers: ['S', 'A'],
      },
      recent: [
        { time: at(-42), label: 'GEN vs T1 · Thắng trận', action: 'placed', stake_k: 50 },
        { time: at(-40), label: 'GEN vs T1 · Tổng kill Tài 26.5', action: 'skipped', reason: 'Correlation haircut' },
        { time: at(-18), label: 'BLG vs TES · Rồng đầu', action: 'placed', stake_k: 34 },
      ],
    },
    signals: [
      {
        signal_id: 's1', match_id: 'm1', tournament: 'LCK Mùa Hè', bo_format: 'Bo3', team_a: 'GEN', team_b: 'T1',
        start_time: at(96), round_label: 'Toàn trận', market_category: 'main', market_name_vi: 'Thắng trận',
        selection_name_vi: 'GEN thắng', decimal_odds: 1.92, win_prob: 0.612, implied_prob_devig: 0.503,
        ev_pct: 17.5, edge_pct: 10.9, tier: 'S', kelly_stake_k: 62, min_stake_k: 10, max_stake_k: 500,
        stat_prob: 0.598, jev_prob: 0.634, llm_prob: 0.6, data_reliability: 0.91, data_reliability_label: 'high',
        reasoning_vi: 'GEN thắng 9/11 trận gần nhất trên patch hiện tại, chênh lệch vàng 15 phút trung bình +1.4K. T1 đổi người đi rừng tuần này.',
        warnings: [], already_placed: false,
      },
      {
        signal_id: 's2', match_id: 'm2', tournament: 'LPL Mùa Hè', bo_format: 'Bo3', team_a: 'BLG', team_b: 'TES',
        start_time: at(158), round_label: 'R1', market_category: 'prop', market_name_vi: 'Rồng đầu tiên',
        selection_name_vi: 'BLG lấy rồng đầu', decimal_odds: 1.78, win_prob: 0.641, implied_prob_devig: 0.541,
        ev_pct: 14.1, edge_pct: 10.0, tier: 'S', kelly_stake_k: 48, min_stake_k: 10, max_stake_k: 300,
        stat_prob: 0.655, jev_prob: 0.62, llm_prob: null, data_reliability: 0.82, data_reliability_label: 'high',
        reasoning_vi: 'BLG lấy rồng đầu 71% ở phe xanh mùa này, TES ưu tiên đường trên sớm. LLM bỏ qua vì thiếu ngữ cảnh mới.',
        warnings: [], already_placed: true, placed_modes: ['dry_run'],
      },
      {
        signal_id: 's3', match_id: 'm3', tournament: 'VCS Mùa Hè', bo_format: 'Bo3', team_a: 'GAM', team_b: 'TSW',
        start_time: at(41), round_label: 'Toàn trận', market_category: 'main', market_name_vi: 'Kèo chấp map',
        selection_name_vi: 'GAM -1.5', decimal_odds: 2.35, win_prob: 0.487, implied_prob_devig: 0.409,
        ev_pct: 14.4, edge_pct: 7.8, tier: 'A', kelly_stake_k: 29, min_stake_k: 10, max_stake_k: 200,
        stat_prob: 0.47, jev_prob: 0.51, llm_prob: 0.48, data_reliability: 0.64, data_reliability_label: 'medium',
        reasoning_vi: 'GAM thắng trắng 2-0 ở 5/8 trận Bo3 gần nhất. Dữ liệu VCS ít hơn LCK nên độ tin cậy trung bình.',
        warnings: ['Ít hơn 10 trận cùng patch cho TSW'], already_placed: false,
      },
      {
        signal_id: 's4', match_id: 'm1', tournament: 'LCK Mùa Hè', bo_format: 'Bo3', team_a: 'GEN', team_b: 'T1',
        start_time: at(96), round_label: 'R1', market_category: 'prop', market_name_vi: 'Tổng số kill',
        selection_name_vi: 'Xỉu 27.5', decimal_odds: 1.85, win_prob: 0.588, implied_prob_devig: 0.522,
        ev_pct: 8.8, edge_pct: 6.6, tier: 'A', kelly_stake_k: 31, min_stake_k: 10, max_stake_k: 300,
        stat_prob: 0.6, jev_prob: 0.57, llm_prob: 0.59, data_reliability: 0.77, data_reliability_label: 'medium',
        reasoning_vi: 'Hai đội đều xếp dưới trung vị giải về kill/phút. Trung bình 24.1 kill trong 6 lần gặp gần nhất.',
        warnings: [], already_placed: false,
      },
      {
        signal_id: 's5', match_id: 'm4', tournament: 'LEC Mùa Hè', bo_format: 'Bo1', team_a: 'G2', team_b: 'FNC',
        start_time: at(312), round_label: 'Toàn trận', market_category: 'main', market_name_vi: 'Thắng trận',
        selection_name_vi: 'FNC thắng', decimal_odds: 2.6, win_prob: 0.43, implied_prob_devig: 0.372,
        ev_pct: 11.8, edge_pct: 5.8, tier: 'B', kelly_stake_k: 17, min_stake_k: 10, max_stake_k: 200,
        stat_prob: 0.41, jev_prob: 0.45, llm_prob: 0.44, data_reliability: 0.58, data_reliability_label: 'medium',
        reasoning_vi: 'Bo1 có phương sai cao. FNC thắng 3 Bo1 gần nhất trước G2 nhờ draft sớm.',
        warnings: ['Bo1: phương sai cao'], already_placed: false,
      },
      {
        signal_id: 's6', match_id: 'm5', tournament: 'LPL Mùa Hè', bo_format: 'OUTRIGHT', team_a: 'BLG', team_b: '',
        start_time: at(9000), round_label: 'Chung cuộc', market_category: 'main', market_name_vi: 'Vô địch giải',
        selection_name_vi: 'BLG vô địch', decimal_odds: 4.2, win_prob: 0.29, implied_prob_devig: 0.226,
        ev_pct: 21.8, edge_pct: 6.4, tier: 'B', kelly_stake_k: 12, min_stake_k: 10, max_stake_k: 100,
        stat_prob: 0.28, jev_prob: 0.3, llm_prob: null, data_reliability: 0.49, data_reliability_label: 'low',
        reasoning_vi: 'BLG đứng đầu Elo LPL nhưng còn 6 tuần thi đấu, vốn bị khóa lâu.',
        warnings: ['Vốn bị khóa tới cuối giải', 'Độ tin cậy dữ liệu thấp'], already_placed: false,
      },
    ],
  };
})();
