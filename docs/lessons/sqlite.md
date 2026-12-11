# SQLite & SQLAlchemy gotchas

## SQLite strips timezone offsets from aware non-UTC datetimes

SQLAlchemy's built-in `DateTime(timezone=True)` on SQLite does not convert non-UTC aware `datetime` values (such as `+07:00` from `parse_raybet_time`) to UTC before storing; it drops the offset and stores the local wall-clock string, then reads it back naive. Serializing that naive value as UTC (`Z`) shifts timestamps by +7 hours.

**Rule**: All timestamp columns in `backend/db/models.py` must use `UTCDateTime()` (a `TypeDecorator` over `DateTime(timezone=False)` that converts aware values to UTC in `process_bind_param` and re-attaches `timezone.utc` in `process_result_value`), and `_as_utc` helpers must always call `.astimezone(timezone.utc)` when `tzinfo` is already set.
