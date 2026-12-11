"""Config JSON Export/Import and SQLite Backup Download/Restore service."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import sqlite3
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from backend.app.schemas import ConfigPatchRequest
from backend.config import (
    PERSISTED_SETTING_KEYS,
    Settings,
    get_config_store,
    get_proxy_pool,
    mask_proxy_entry,
    normalize_proxy_entry,
    parse_iso_utc,
    parse_proxy_list,
)
from backend.db.engine import backup_sqlite_db, close_db, get_session, init_db
from backend.db.repository import load_proxy_test_results, load_runtime_settings, save_runtime_settings
from backend.scheduler.events import get_event_bus
from backend.scheduler.pipeline import get_scheduler_manager
from backend.scheduler.upcoming_match_resume import get_upcoming_match_resume_watcher

CONFIG_EXPORT_SCHEMA_VERSION = 1
SQLITE_MAGIC_HEADER = b"SQLite format 3\x00"
MAX_SQLITE_UPLOAD_BYTES = 200 * 1024 * 1024
EXPECTED_CORE_TABLES = {"app_settings", "matches", "bet_ledger", "predictions"}

SAFE_IMPORT_OVERRIDES: dict[str, Any] = {
    "allow_live_execution": False,
    "auto_bet_enabled": False,
    "auto_bet_mode": "dry_run",
    "telegram_commands_enabled": False,
    "socketcluster_enabled": False,
}

_restore_lock = asyncio.Lock()


def _resolve_updates_preserving_masked_secrets(
    updates: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    store = get_config_store()
    cfg = store.settings
    cleaned = dict(updates)
    skipped_masked: list[str] = []

    existing_proxies = store.all_configured_proxies()
    existing_by_masked: dict[str, str] = {}
    for ep in existing_proxies:
        existing_by_masked.setdefault(mask_proxy_entry(ep), ep)
    if cfg.proxy_url:
        norm_cur = normalize_proxy_entry(cfg.proxy_url)
        if norm_cur:
            existing_by_masked.setdefault(mask_proxy_entry(norm_cur), norm_cur)

    if "proxy_urls" in cleaned:
        resolved_list: list[str] = []
        seen: set[str] = set()
        had_unmatched_masked = False
        for raw_entry in cleaned["proxy_urls"]:
            raw_str = str(raw_entry or "").strip()
            if not raw_str or raw_str.startswith("#"):
                continue
            if "****" in raw_str:
                matched = existing_by_masked.get(raw_str) or existing_by_masked.get(mask_proxy_entry(raw_str))
                if matched and matched not in seen:
                    seen.add(matched)
                    resolved_list.append(matched)
                elif not matched:
                    had_unmatched_masked = True
            else:
                for norm_item in parse_proxy_list(raw_str):
                    if norm_item not in seen:
                        seen.add(norm_item)
                        resolved_list.append(norm_item)

        if had_unmatched_masked and not resolved_list:
            cleaned.pop("proxy_urls", None)
            skipped_masked.append("proxy_urls")
            if "proxy_url" in cleaned and "****" in str(cleaned.get("proxy_url") or ""):
                cleaned.pop("proxy_url", None)
                skipped_masked.append("proxy_url")
        else:
            cleaned["proxy_urls"] = resolved_list
            if "proxy_url" in cleaned:
                raw_primary = str(cleaned["proxy_url"] or "").strip()
                if "****" in raw_primary:
                    cleaned["proxy_url"] = resolved_list[0] if resolved_list else ""
                    if not resolved_list:
                        skipped_masked.append("proxy_url")
                else:
                    norm_primary = normalize_proxy_entry(raw_primary)
                    cleaned["proxy_url"] = norm_primary
                    if norm_primary and norm_primary not in resolved_list:
                        cleaned["proxy_urls"] = [norm_primary, *resolved_list]
            else:
                cleaned["proxy_url"] = resolved_list[0] if resolved_list else ""
    elif "proxy_url" in cleaned:
        raw_primary = str(cleaned["proxy_url"] or "").strip()
        if "****" in raw_primary:
            cleaned.pop("proxy_url")
            skipped_masked.append("proxy_url")
        else:
            old_primary = normalize_proxy_entry(cfg.proxy_url)
            norm_primary = normalize_proxy_entry(raw_primary)
            cleaned["proxy_url"] = norm_primary
            if cfg.proxy_urls:
                next_list = [p for p in parse_proxy_list(cfg.proxy_urls) if p != old_primary]
                if norm_primary and norm_primary not in next_list:
                    next_list.insert(0, norm_primary)
                cleaned["proxy_urls"] = next_list

    if "telegram_bot_token" in cleaned:
        raw_tok = str(cleaned["telegram_bot_token"] or "").strip()
        if not raw_tok or "****" in raw_tok:
            cleaned.pop("telegram_bot_token")
            if "****" in raw_tok:
                skipped_masked.append("telegram_bot_token")

    return cleaned, skipped_masked


async def apply_runtime_config_updates(
    raw_updates: dict[str, Any],
    *,
    safe_mode: bool = False,
    allow_past_resume: bool = False,
) -> tuple[dict[str, Any], list[str], list[str], list[str]]:
    store = get_config_store()
    cfg = store.settings
    prev_scheduler_enabled = bool(cfg.scheduler_enabled)
    prev_before_match_enabled = bool(getattr(cfg, "scheduler_auto_resume_before_match_enabled", False))
    prev_before_match_hours = float(getattr(cfg, "scheduler_auto_resume_before_match_hours", 3.0))
    updates, skipped_masked = _resolve_updates_preserving_masked_secrets(raw_updates)

    if "scheduler_resume_at" in updates:
        raw_res = updates["scheduler_resume_at"]
        if raw_res is None or not str(raw_res).strip():
            updates["scheduler_resume_at"] = ""
        else:
            target_dt = parse_iso_utc(str(raw_res))
            if target_dt is None:
                raise HTTPException(status_code=422, detail="Thời điểm hẹn bật auto-scan không đúng định dạng ISO-8601.")
            norm_res = target_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
            if norm_res != (cfg.scheduler_resume_at or "") and target_dt <= datetime.now(timezone.utc):
                if allow_past_resume:
                    updates["scheduler_resume_at"] = ""
                else:
                    raise HTTPException(status_code=422, detail="Thời điểm hẹn bật auto-scan phải ở tương lai.")
            else:
                updates["scheduler_resume_at"] = norm_res

    if updates.get("scheduler_enabled") is True:
        updates["scheduler_resume_at"] = ""
    elif updates.get("scheduler_resume_at"):
        updates["scheduler_enabled"] = False

    safe_overrides_applied: list[str] = []
    if safe_mode:
        for key, safe_val in SAFE_IMPORT_OVERRIDES.items():
            updates[key] = safe_val
            safe_overrides_applied.append(key)

    applied_keys: list[str] = []
    for field_name, val in updates.items():
        if hasattr(cfg, field_name):
            setattr(cfg, field_name, val)
            applied_keys.append(field_name)

    if cfg.scheduler_enabled:
        cfg.scheduler_resume_at = ""

    cfg.dry_run_default = True
    get_proxy_pool().sync_proxies(store.all_configured_proxies())

    watcher = get_upcoming_match_resume_watcher()
    async with get_session() as session:
        await save_runtime_settings(session, store.persist_dict())
        if cfg.scheduler_enabled:
            watcher.reset_state()
        elif prev_scheduler_enabled and not cfg.scheduler_enabled and cfg.scheduler_auto_resume_before_match_enabled:
            await watcher.snapshot_in_window_matches(
                session,
                lead_hours=float(cfg.scheduler_auto_resume_before_match_hours),
            )
        elif not cfg.scheduler_enabled and (
            (not prev_before_match_enabled and cfg.scheduler_auto_resume_before_match_enabled)
            or (
                cfg.scheduler_auto_resume_before_match_enabled
                and float(cfg.scheduler_auto_resume_before_match_hours) != prev_before_match_hours
            )
        ):
            watcher.clear_ignored()

    get_scheduler_manager().reschedule()

    return store.public_config_dict(), applied_keys, safe_overrides_applied, skipped_masked


def build_config_export_bundle() -> tuple[dict[str, Any], str]:
    now = datetime.now(timezone.utc)
    public_cfg = get_config_store().public_config_dict()
    exported_settings = {k: public_cfg[k] for k in PERSISTED_SETTING_KEYS if k in public_cfg}
    bundle = {
        "schema_version": CONFIG_EXPORT_SCHEMA_VERSION,
        "exported_at": now.isoformat().replace("+00:00", "Z"),
        "source": "raybet-lol-quant-desk",
        "secrets_masked": True,
        "settings": exported_settings,
    }
    filename = f"raybet_config_{now.strftime('%Y%m%d_%H%M%S')}.json"
    return bundle, filename


async def import_config_bundle(
    raw_settings: dict[str, Any],
    *,
    safe_mode: bool = True,
) -> dict[str, Any]:
    if not isinstance(raw_settings, dict) or not raw_settings:
        raise HTTPException(status_code=400, detail="File cấu hình JSON trống hoặc không hợp lệ.")

    known_keys = set(ConfigPatchRequest.model_fields.keys())
    filtered = {
        k: v for k, v in raw_settings.items() if k in known_keys and (v is not None or k == "scheduler_resume_at")
    }
    ignored_keys = sorted(k for k in raw_settings.keys() if k not in known_keys)

    if not filtered:
        raise HTTPException(status_code=400, detail="Không tìm thấy trường cấu hình hợp lệ nào trong file JSON.")

    try:
        validated = ConfigPatchRequest.model_validate(filtered)
    except ValidationError as exc:
        first_err = exc.errors()[0]
        loc = ".".join(str(p) for p in first_err.get("loc", ()))
        msg = first_err.get("msg", "Dữ liệu không hợp lệ")
        raise HTTPException(status_code=422, detail=f"Cấu hình không hợp lệ tại '{loc}': {msg}")

    dumped = validated.model_dump(exclude_none=True)
    if "scheduler_resume_at" in filtered and filtered["scheduler_resume_at"] is None:
        dumped["scheduler_resume_at"] = ""

    public_cfg, applied_keys, safe_overrides, skipped_masked = await apply_runtime_config_updates(
        dumped,
        safe_mode=safe_mode,
        allow_past_resume=True,
    )

    mode_note = (
        " (Import an toàn: đã khóa Live, Auto-Bet, Telegram Polling & SocketCluster)"
        if safe_mode
        else " (giữ nguyên các công tắc vận hành từ file)"
    )
    return {
        "ok": True,
        "safe_mode": safe_mode,
        "applied_keys": applied_keys,
        "ignored_keys": ignored_keys,
        "safe_overrides_applied": safe_overrides,
        "skipped_masked_secrets": skipped_masked,
        "config": public_cfg,
        "message": f"Đã nhập {len(applied_keys)} cấu hình thành công{mode_note}.",
    }


def _validate_sqlite_staging_file(staging_path: Path) -> dict[str, int]:
    conn = sqlite3.connect(
        f"file:{staging_path.as_posix()}?mode=ro&immutable=1",
        uri=True,
        timeout=10.0,
    )
    try:
        check_row = conn.execute("PRAGMA quick_check;").fetchone()
        if not check_row or str(check_row[0]).lower() != "ok":
            raise HTTPException(status_code=400, detail="File SQLite không vượt qua kiểm tra toàn vẹn (PRAGMA quick_check).")

        table_rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        table_names = {str(r[0]) for r in table_rows}
        matched_tables = table_names.intersection(EXPECTED_CORE_TABLES)
        if not matched_tables:
            raise HTTPException(
                status_code=400,
                detail="File SQLite không chứa các bảng dữ liệu của Raybet (app_settings, matches, bet_ledger, predictions).",
            )

        counts: dict[str, int] = {}
        for tbl in sorted(matched_tables):
            cnt_row = conn.execute(f"SELECT COUNT(*) FROM {tbl};").fetchone()
            counts[tbl] = int(cnt_row[0]) if cnt_row else 0
        return counts
    except HTTPException:
        raise
    except sqlite3.DatabaseError as exc:
        raise HTTPException(status_code=400, detail=f"File SQLite bị lỗi hoặc không đọc được: {exc}")
    finally:
        conn.close()


def _replace_db_files(staging_path: Path, target_path: Path) -> None:
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{target_path}{suffix}")
        if sidecar.exists():
            try:
                sidecar.unlink()
            except OSError:
                pass
    os.replace(staging_path, target_path)


def _cleanup_path(path: Path | None) -> None:
    if path is None:
        return
    for candidate in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        if candidate.exists():
            try:
                candidate.unlink()
            except OSError:
                pass


async def create_sqlite_backup_for_download() -> dict[str, Any]:
    cfg = get_config_store().settings
    try:
        return await asyncio.to_thread(backup_sqlite_db, cfg.db_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


async def restore_sqlite_database(
    raw_bytes: bytes,
    *,
    safe_mode: bool = True,
) -> dict[str, Any]:
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="File SQLite tải lên bị rỗng.")
    if len(raw_bytes) > MAX_SQLITE_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File SQLite vượt quá giới hạn cho phép ({MAX_SQLITE_UPLOAD_BYTES // (1024 * 1024)} MB).",
        )
    if len(raw_bytes) < len(SQLITE_MAGIC_HEADER) or raw_bytes[:16] != SQLITE_MAGIC_HEADER:
        raise HTTPException(status_code=400, detail="File tải lên không đúng định dạng SQLite 3 (.sqlite3).")

    if get_event_bus().state.running:
        raise HTTPException(
            status_code=409,
            detail="Hệ thống đang chạy lượt quét dữ liệu. Vui lòng đợi quét xong rồi thử khôi phục lại.",
        )

    async with _restore_lock:
        store = get_config_store()
        cfg = store.settings
        db_path = cfg.db_path.resolve()
        db_path.parent.mkdir(parents=True, exist_ok=True)

        now = datetime.now(timezone.utc)
        staging_path = db_path.parent / f".restore_staging_{now.strftime('%Y%m%d_%H%M%S_%f')}.sqlite3"
        pre_restore_backup_path: Path | None = None
        pre_restore_backup_name: str | None = None

        try:
            await asyncio.to_thread(staging_path.write_bytes, raw_bytes)
            table_counts = await asyncio.to_thread(_validate_sqlite_staging_file, staging_path)

            if db_path.exists():
                backup_info = await asyncio.to_thread(backup_sqlite_db, db_path)
                pre_restore_backup_name = str(backup_info.get("filename") or "")
                raw_bp = backup_info.get("backup_path")
                if raw_bp:
                    pre_restore_backup_path = Path(str(raw_bp))

            await close_db()
            try:
                await asyncio.to_thread(_replace_db_files, staging_path, db_path)
                await init_db(db_path)
            except Exception as swap_exc:
                if pre_restore_backup_path is not None and pre_restore_backup_path.exists():
                    rollback_staging = db_path.parent / f".rollback_{now.strftime('%Y%m%d_%H%M%S_%f')}.sqlite3"
                    try:
                        await asyncio.to_thread(shutil.copy2, pre_restore_backup_path, rollback_staging)
                        await asyncio.to_thread(_replace_db_files, rollback_staging, db_path)
                        await init_db(db_path)
                    except Exception:
                        _cleanup_path(rollback_staging)
                raise HTTPException(status_code=500, detail=f"Khôi phục SQLite thất bại: {swap_exc}")

            fresh_defaults = Settings()
            for key in PERSISTED_SETTING_KEYS:
                if hasattr(cfg, key) and hasattr(fresh_defaults, key):
                    setattr(cfg, key, getattr(fresh_defaults, key))

            async with get_session() as session:
                saved = await load_runtime_settings(session)
                for key, val in saved.items():
                    if hasattr(cfg, key) and val is not None:
                        setattr(cfg, key, val)
                cached_proxy_tests = await load_proxy_test_results(session)

                safe_overrides_applied: list[str] = []
                if safe_mode:
                    for key, safe_val in SAFE_IMPORT_OVERRIDES.items():
                        setattr(cfg, key, safe_val)
                        safe_overrides_applied.append(key)
                    await save_runtime_settings(session, store.persist_dict())

            cfg.dry_run_default = True
            pool = get_proxy_pool()
            pool.sync_proxies(store.all_configured_proxies())
            pool.load_test_results(cached_proxy_tests)
            get_scheduler_manager().reschedule()

            mode_note = (
                " (Import an toàn: đã khóa Live, Auto-Bet, Telegram Polling & SocketCluster)"
                if safe_mode
                else " (giữ nguyên cấu hình từ bản backup)"
            )
            return {
                "ok": True,
                "safe_mode": safe_mode,
                "pre_restore_backup": pre_restore_backup_name,
                "restored_size_bytes": db_path.stat().st_size,
                "safe_overrides_applied": safe_overrides_applied,
                "tables_restored": table_counts,
                "config": store.public_config_dict(),
                "message": f"Đã khôi phục cơ sở dữ liệu SQLite thành công{mode_note}.",
            }
        finally:
            _cleanup_path(staging_path)
