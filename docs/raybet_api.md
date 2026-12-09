# Raybet (rbvn6.com) Reverse-Engineered API & Provider Architecture

## Dual-Service Architecture

Raybet's Vietnamese portal (`https://www.rbvn6.com`) separates account/wallet operations from the RB-Esports sportsbook engine across independent API clusters with built-in backup mirrors:

1. **Merchant Portal Cluster** (`https://vncfapi.365raylines.com`, failover `https://vnimpvapi.vn365raylinks.com`):
   - Handles user authentication, wallet, CAPTCHA configuration (`GET /register/info`), profile (`GET /user/userInfo`), and sportsbook token minting (`GET /user/gameUrl`).
   - Appends `platform=1`, `platformName=1`, and `deviceId=<rb.deviceId>` to requests with header `Content-Language: vi-VN`.
   - Returns JSON envelopes with `result == 0` on success and `result == 401` on expired merchant sessions.

2. **RB-Esports Sportsbook Engine** (`https://vncfgameinfo.365raylines.com/v2`, failover `https://vncfgameinfo.365raylinks.com/v2`):
   - Serves game catalog (`GET /v2/game`), currency exchange rates (`GET /v2/currency`), localized market dictionary (`GET /v2/i18n?lang=vi_VN`), match lists (`GET /v2/match`), full match odds (`GET /v2/odds`), user balance/limits (`GET /v2/user`), bet history (`GET /v2/order`, `GET /v2/detail`), and order submission (`POST /v2/order`).
   - Public market endpoints require only header `lang: vi_VN`. Authenticated endpoints (`/user`, `/order`, `/detail`) add `Authorization: Bearer <userToken.JWT>` and `Pragma: no-cache`.
   - Returns JSON envelopes with `code == 200` and payload in `result`.

3. **Opt-In Real-Time SocketCluster Push** (wss://vncfsocket.365raylines.com:443/socketcluster/):
   - Public channels match.list and match.<match_id> stream incremental odds deltas (last_update epoch comparisons).
   - Private channel R.<user_id> (authenticated via #handshake and user.login with JWT) pushes settlement notifications (guess.win, guess.refund).
   - Pre-match scanning relies on scheduled HTTP polling plus pre-bet live /v2/odds verification backed by ProxyPoolManager multi-proxy failover (supporting static residential, rotating, or backup proxies in http/socks5 or host:port:user:pass format) to avoid persistent WebSocket odds drift across proxy failovers. When socketcluster_enabled is turned on in runtime settings and websockets is installed, RaybetSocketListener (backend/providers/raybet/socket_listener.py) maintains a resilient private R.<user_id> listener with #1/#2 keepalive and exponential backoff to trigger immediate settlement via settle_single_bet_by_order_id / auto_settle_pending_bets.

## Authentication Lifecycle, Dokploy Env Fallback & Hot Token Updater

Fresh password login (`POST /user/login`) is gated behind Cloudflare Turnstile (`siteKey: 0x4AAAAAAF1_cJ7iH0pA3LDy`) and GeeTest (`GET /register/info` returns `enable: true`). Per strict engineering and compliance constraints, `backend/providers/raybet/auth.py` never attempts to solve or bypass any CAPTCHA challenge.

### Credential Resolution Priority (`backend/providers/raybet/credentials.py`)

To support stateless Dokploy VPS container startup alongside zero-downtime hot session updates from the dashboard without SSH access, `load_session_from_disk` loads credentials in strict priority order:

1. **Dokploy Environment Baseline**: Reads `RAYBET_LOCALSTORAGE_JSON` or individual `RAYBET_USER_TOKEN`, `RAYBET_JWT`, `RAYBET_DEVICE_ID`, and `RAYBET_SOCKET_AUTH_TOKEN` environment variables when `data/localStorage.json` is absent on a fresh container deployment.
2. **Runtime Persisted Override (`data/localStorage.json`)**: Whenever `data/localStorage.json` exists on the mounted `/app/data` volume, its tokens take precedence over initial startup environment variables so hot token updates survive scheduled scans and container restarts immediately.

### Session Validation & Hot Update (`backend/providers/raybet/auth.py`)

- **Primary Game JWT & CAPTCHA-Free Refresh**: `RaybetAuthManager.ensure_authenticated` validates `userToken.JWT` against `GET /v2/user`. If rejected (`code: 401` or `desc: "invalid signature"`), `refresh_jwt_via_merchant_token` exchanges the outer `userToken.token` UUID via `GET /user/gameUrl?gameCode=esports&platName=esports&token=<uuid>` (`payload=<JWT>`) without triggering CAPTCHA.
- **Structured Expiry Diagnostics**: When both `JWT` and `userToken` expire, `check_session_health` catches `CaptchaRequiredError` and `RaybetAuthError` and returns `session_valid: false`, `user_token_expired: true`, `captcha_required: true|false`, and `token_expires_in_sec: 0`. This ensures the TopBar red alert banner and Telegram `SESSION_EXPIRED` alerts fire immediately instead of masking expired credentials behind cached state.
- **Atomic Hot Token Updater**: `update_raybet_credentials` parses pasted `localStorage.json` (or explicit `user_token` / `jwt` / `device_id`), validates live against `GET /v2/user` (auto-minting a fresh game `JWT` via `/user/gameUrl` if only `userToken` was provided), and atomically writes `data/localStorage.json` via temporary file replacement only after live verification succeeds. Returned status payloads never contain raw tokens or secrets.

## Pre-Match LOL Discovery & Market Normalization

### Game & Match Type Filtering

- League of Legends has `game_id = 70` in `GET /v2/game` (distinct from `LOL:WILD RIFT` at `37360538`).
- Because `/v2/match` ignores server-side `game_id` query filtering, `RaybetClient.get_matches` filters `game_id == 70` client-side, matching Raybet's own Vuex `filteredTodayMatchList` selector.
- Match list tabs map to `RaybetMatchListType`: `PENDING_LIVE = 0`, `LIVE = 1`, `TODAY = 2` (`date=YYYY-MM-DD&tz=420`), `UPCOMING = 3` (`page=1..N`), `FINISHED = 4` (`date=YYYY-MM-DD&tz=420`), and `OUTRIGHT = 5`.
- `RaybetClient.get_prematch_lol_matches` unions and deduplicates `TODAY`, `PENDING_LIVE`, and paginated `UPCOMING` matches where `status == 1` (`RaybetMatchStatus.PRE_MATCH`), then concurrently fetches full `GET /v2/odds?match_id=<id>` details.

### Critical Normalization Decisions in `backend/providers/raybet/market_normalizer.py`

1. **UTC+8 to UTC+7 Timezone Alignment**: Raw `start_time` strings from `/v2/match` and `/v2/odds` are formatted without offsets in `UTC+8`. `parse_raybet_time` attaches `+08:00` and converts to Vietnam `+07:00` (`17:00` raw -> `16:00+07:00`).
2. **Authoritative `pos` Team Ordering**: Raw `team` arrays are not guaranteed to appear in `[pos=1, pos=2]` order. `normalize_match_detail` assigns `pos == 1` to `team_a` (`$T1`) and `pos == 2` to `team_b` (`$T2`), sorting 2-way team selections (`A` before `B`) so serializers and de-vigging models never invert home/away odds.
3. **Active Status Filtering & Multi-Line Splitting**: `_normalize_markets` retains visible pre-match/live statuses (`status in {1, 2}`) and splits any `ou` or `hdp` group containing multiple active line values into distinct `RaybetMarket` instances (`mkt_<odds_group_id>_<line>`), guaranteeing every market passed to `backend/engine/devig.py` is a mutually-exclusive probability partition.
4. **Vietnamese Localization & Classifier Hints**: `RaybetClient.get_i18n` caches the 987-entry dictionary from `GET /v2/i18n?lang=vi_VN` (backed by `FALLBACK_VI_NAMES` in `backend/providers/raybet/i18n_catalog.py`), substitutes `$T1`/`$T2`, and populates canonical `market_type` and `raw_market_type` slugs for `backend/engine/market_classifier.py`.

## Stake Limits, Bet Placement & Automatic Settlement

### Exact Stake Limit Formula (`34 K` to `3333 K`)

Raybet stores raw market `bet_limit` tuples in base RMB/CNY units (`[10, 1000]` on props, `[10, 2000]` on match/map winners) while `GET /v2/currency` defines `VND(K)` with `exrate = 0.30`. `calc_stake_limits_k` computes `min_stake_k = ceil(bet_limit[0] / exrate) = 34 K` and `base_max_k = floor(bet_limit[1] / exrate) = 3333 K` (`6666 K` for `[10, 2000]`), capped further by live high-odds scaling and account `max_stake` / `max_bonus` limits.

### `POST /v2/order` Wire Schema & Financial Safety Guards

Live placement posts `application/x-www-form-urlencoded` body `order=<JSON>` to `POST https://vncfgameinfo.365raylines.com/v2/order` (`build_single_order_payload` in `backend/providers/raybet/bettor.py`) with integer `total_stake`, `total_bet_bonus`, and single-order detail. Server `code == 200` returns the updated balance string; `code == 501` rejects the order on server-side odds movement.

`RaybetBettor.place_bet` enforces `dry_run: bool = True` and `allow_live_execution: bool = False` by default, raising `LiveExecutionDisabledError` before any `POST /v2/order` request if live execution is locked, and re-verifying live `/v2/odds` suspension, integer stake limits, and `max_odds_drift_pct` on every preview and placement.

### Read-Only Automatic Settlement Lookup (`backend/providers/raybet/settlement.py`)

To power Daily Stop-Loss realized P&L tracking in both Live and Dry-Run modes without mutating external state, `fetch_bet_settlements(pending_bets, proxy_url=None)` resolves pending bets via two read-only channels:

1. **Authenticated Live Order History**: Queries `GET /v2/order?status=1&page=1` (settled orders) and `GET /v2/order?status=4&page=1` (rejected/returned orders), falling back to `GET /v2/detail?id=<order_id>` when needed. Maps `order.status == 4` or `win in {2, 99}` to `"void"`, `win == 1` to `"won"` (computing effective `settled_odds = total_bonus / total_stake` to support Asian `.25/.75` half-wins accurately), and `win == 0` to `"lost"` (or `"void"` when full stake was refunded).
2. **Finished Match & Round Selection Outcomes**: Queries `GET /v2/odds?match_id=<id>` (falling back to `GET /v2/match?match_type=4` finished match lists) to inspect per-selection `status` and `win` flags. Even while a Bo3/Bo5 series is still in progress (`match.status == 2`), completed earlier maps (`R1`, `R2`) transition to `selection.status == 5` with `win == 1` (`"won"`) or `win == 0` (`"lost"`), while cancelled matches (`match.status == 5`) or voided selections (`selection.status == 99`, `win in {2, 99}`) resolve to `"void"`. For Dry-Run selections settled via `/v2/odds`, `settled_odds` is returned as `None` so the ledger preserves the bet's locked pre-match `executed_odds` rather than in-play closing `1.00` odds.
