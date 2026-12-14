use std::fmt;

use axum::body::Bytes;
use axum::extract::{FromRequest, FromRequestParts, Request};
use axum::http::request::Parts;
use serde::de::{self, DeserializeOwned, IntoDeserializer, MapAccess, SeqAccess, Visitor};
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;

use crate::error::{ApiError, ErrorKind};

// ---------------------------------------------------------------------------
// Custom Axum JSON & Query Extractors (Spec v2 §6.1 JSON Error Envelope +
// Comma-Separated AND Repeated Query Parameter Deserialization)
// ---------------------------------------------------------------------------

pub struct ApiJson<T>(pub T);

impl<S, T> FromRequest<S> for ApiJson<T>
where
    S: Send + Sync,
    T: DeserializeOwned,
{
    type Rejection = ApiError;

    async fn from_request(req: Request, state: &S) -> Result<Self, Self::Rejection> {
        let bytes = Bytes::from_request(req, state).await.map_err(|rej| {
            ApiError::new(
                rej.status(),
                ErrorKind::BadRequest,
                "INVALID_BODY",
                rej.body_text(),
            )
        })?;
        let value = serde_json::from_slice::<T>(&bytes)
            .map_err(|err| ApiError::bad_request("INVALID_JSON", format!("Invalid JSON body: {err}")))?;
        Ok(Self(value))
    }
}

pub struct OptionalApiJson<T>(pub T);

impl<S, T> FromRequest<S> for OptionalApiJson<T>
where
    S: Send + Sync,
    T: DeserializeOwned + Default,
{
    type Rejection = ApiError;

    async fn from_request(req: Request, state: &S) -> Result<Self, Self::Rejection> {
        let bytes = Bytes::from_request(req, state).await.map_err(|rej| {
            ApiError::new(
                rej.status(),
                ErrorKind::BadRequest,
                "INVALID_BODY",
                rej.body_text(),
            )
        })?;
        if bytes.iter().all(|b| b.is_ascii_whitespace()) {
            return Ok(Self(T::default()));
        }
        let value = serde_json::from_slice::<T>(&bytes)
            .map_err(|err| ApiError::bad_request("INVALID_JSON", format!("Invalid JSON body: {err}")))?;
        Ok(Self(value))
    }
}

pub struct ApiQuery<T>(pub T);

impl<S, T> FromRequestParts<S> for ApiQuery<T>
where
    S: Send + Sync,
    T: DeserializeOwned,
{
    type Rejection = ApiError;

    async fn from_request_parts(parts: &mut Parts, _state: &S) -> Result<Self, Self::Rejection> {
        let raw_query = parts.uri.query().unwrap_or("");
        let parsed = parse_query_str::<T>(raw_query)?;
        Ok(Self(parsed))
    }
}

pub fn parse_query_str<T: DeserializeOwned>(raw_query: &str) -> Result<T, ApiError> {
    let mut grouped: Vec<(String, Vec<String>)> = Vec::new();
    for segment in raw_query.split('&') {
        if segment.is_empty() {
            continue;
        }
        let (raw_k, raw_v) = match segment.split_once('=') {
            Some((k, v)) => (k, v),
            None => (segment, ""),
        };
        let key = form_url_decode(raw_k)?;
        if key.is_empty() {
            continue;
        }
        let val = form_url_decode(raw_v)?;
        if let Some((_, existing)) = grouped.iter_mut().find(|(k, _)| k == &key) {
            existing.push(val);
        } else {
            grouped.push((key, vec![val]));
        }
    }
    T::deserialize(QueryMapDeserializer { entries: &grouped })
        .map_err(|err| ApiError::bad_request("INVALID_QUERY", err.0))
}

fn form_url_decode(input: &str) -> Result<String, ApiError> {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'+' => {
                out.push(b' ');
                i += 1;
            }
            b'%' => {
                if i + 2 >= bytes.len() {
                    return Err(ApiError::bad_request(
                        "INVALID_QUERY",
                        "Incomplete percent-encoding in query string",
                    ));
                }
                let hi = decode_hex(bytes[i + 1]).ok_or_else(|| {
                    ApiError::bad_request("INVALID_QUERY", "Invalid hex in query percent-encoding")
                })?;
                let lo = decode_hex(bytes[i + 2]).ok_or_else(|| {
                    ApiError::bad_request("INVALID_QUERY", "Invalid hex in query percent-encoding")
                })?;
                out.push((hi << 4) | lo);
                i += 3;
            }
            b => {
                out.push(b);
                i += 1;
            }
        }
    }
    String::from_utf8(out)
        .map_err(|_| ApiError::bad_request("INVALID_QUERY", "Query string is not valid UTF-8"))
}

fn decode_hex(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

#[derive(Debug, Clone)]
struct QueryDeError(String);

impl fmt::Display for QueryDeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for QueryDeError {}

impl de::Error for QueryDeError {
    fn custom<T: fmt::Display>(msg: T) -> Self {
        Self(msg.to_string())
    }
}

struct QueryMapDeserializer<'a> {
    entries: &'a [(String, Vec<String>)],
}

impl<'de, 'a> de::Deserializer<'de> for QueryMapDeserializer<'a> {
    type Error = QueryDeError;

    fn deserialize_any<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        visitor.visit_map(QueryMapAccess {
            entries: self.entries,
            idx: 0,
        })
    }

    serde::forward_to_deserialize_any! {
        bool i8 i16 i32 i64 i128 u8 u16 u32 u64 u128 f32 f64 char str string
        bytes byte_buf option unit unit_struct newtype_struct seq tuple
        tuple_struct map struct enum identifier ignored_any
    }
}

struct QueryMapAccess<'a> {
    entries: &'a [(String, Vec<String>)],
    idx: usize,
}

impl<'de, 'a> MapAccess<'de> for QueryMapAccess<'a> {
    type Error = QueryDeError;

    fn next_key_seed<K>(&mut self, seed: K) -> Result<Option<K::Value>, Self::Error>
    where
        K: de::DeserializeSeed<'de>,
    {
        if self.idx >= self.entries.len() {
            return Ok(None);
        }
        let key = self.entries[self.idx].0.as_str();
        seed.deserialize(key.into_deserializer()).map(Some)
    }

    fn next_value_seed<V>(&mut self, seed: V) -> Result<V::Value, Self::Error>
    where
        V: de::DeserializeSeed<'de>,
    {
        let values = &self.entries[self.idx].1;
        self.idx += 1;
        seed.deserialize(QueryValuesDeserializer { values })
    }
}

struct QueryValuesDeserializer<'a> {
    values: &'a [String],
}

impl<'a> QueryValuesDeserializer<'a> {
    fn last_scalar(&self) -> Result<&'a str, QueryDeError> {
        self.values
            .last()
            .map(String::as_str)
            .ok_or_else(|| de::Error::custom("missing query parameter value"))
    }
}

impl<'de, 'a> de::Deserializer<'de> for QueryValuesDeserializer<'a> {
    type Error = QueryDeError;

    fn deserialize_any<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        visitor.visit_str(self.last_scalar()?)
    }

    fn deserialize_option<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        let all_empty = self.values.iter().all(|v| v.trim().is_empty());
        if all_empty {
            visitor.visit_none()
        } else {
            visitor.visit_some(self)
        }
    }

    fn deserialize_seq<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        let mut items: Vec<&'a str> = Vec::new();
        for raw in self.values {
            for part in raw.split(',') {
                let trimmed = part.trim();
                if !trimmed.is_empty() {
                    items.push(trimmed);
                }
            }
        }
        visitor.visit_seq(QuerySeqAccess { items, idx: 0 })
    }

    fn deserialize_bool<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        ScalarStrDeserializer(self.last_scalar()?).deserialize_bool(visitor)
    }

    fn deserialize_i8<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        ScalarStrDeserializer(self.last_scalar()?).deserialize_i8(visitor)
    }

    fn deserialize_i16<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        ScalarStrDeserializer(self.last_scalar()?).deserialize_i16(visitor)
    }

    fn deserialize_i32<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        ScalarStrDeserializer(self.last_scalar()?).deserialize_i32(visitor)
    }

    fn deserialize_i64<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        ScalarStrDeserializer(self.last_scalar()?).deserialize_i64(visitor)
    }

    fn deserialize_u8<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        ScalarStrDeserializer(self.last_scalar()?).deserialize_u8(visitor)
    }

    fn deserialize_u16<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        ScalarStrDeserializer(self.last_scalar()?).deserialize_u16(visitor)
    }

    fn deserialize_u32<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        ScalarStrDeserializer(self.last_scalar()?).deserialize_u32(visitor)
    }

    fn deserialize_u64<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        ScalarStrDeserializer(self.last_scalar()?).deserialize_u64(visitor)
    }

    fn deserialize_f32<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        ScalarStrDeserializer(self.last_scalar()?).deserialize_f32(visitor)
    }

    fn deserialize_f64<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        ScalarStrDeserializer(self.last_scalar()?).deserialize_f64(visitor)
    }

    fn deserialize_str<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        visitor.visit_str(self.last_scalar()?)
    }

    fn deserialize_string<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        visitor.visit_string(self.last_scalar()?.to_string())
    }

    fn deserialize_enum<V: Visitor<'de>>(
        self,
        name: &'static str,
        variants: &'static [&'static str],
        visitor: V,
    ) -> Result<V::Value, Self::Error> {
        ScalarStrDeserializer(self.last_scalar()?).deserialize_enum(name, variants, visitor)
    }

    serde::forward_to_deserialize_any! {
        i128 u128 char bytes byte_buf unit unit_struct newtype_struct
        tuple tuple_struct map struct identifier ignored_any
    }
}

struct QuerySeqAccess<'a> {
    items: Vec<&'a str>,
    idx: usize,
}

impl<'de, 'a> SeqAccess<'de> for QuerySeqAccess<'a> {
    type Error = QueryDeError;

    fn next_element_seed<T>(&mut self, seed: T) -> Result<Option<T::Value>, Self::Error>
    where
        T: de::DeserializeSeed<'de>,
    {
        if self.idx >= self.items.len() {
            return Ok(None);
        }
        let item = self.items[self.idx];
        self.idx += 1;
        seed.deserialize(ScalarStrDeserializer(item)).map(Some)
    }
}

struct ScalarStrDeserializer<'a>(&'a str);

impl<'de, 'a> de::Deserializer<'de> for ScalarStrDeserializer<'a> {
    type Error = QueryDeError;

    fn deserialize_any<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        visitor.visit_str(self.0)
    }

    fn deserialize_bool<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        match self.0.trim().to_ascii_lowercase().as_str() {
            "true" | "1" | "yes" => visitor.visit_bool(true),
            "false" | "0" | "no" => visitor.visit_bool(false),
            other => Err(de::Error::custom(format!(
                "invalid boolean query parameter: '{other}'"
            ))),
        }
    }

    fn deserialize_i8<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        let v = self
            .0
            .trim()
            .parse::<i8>()
            .map_err(|_| de::Error::custom(format!("invalid integer: '{}'", self.0)))?;
        visitor.visit_i8(v)
    }

    fn deserialize_i16<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        let v = self
            .0
            .trim()
            .parse::<i16>()
            .map_err(|_| de::Error::custom(format!("invalid integer: '{}'", self.0)))?;
        visitor.visit_i16(v)
    }

    fn deserialize_i32<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        let v = self
            .0
            .trim()
            .parse::<i32>()
            .map_err(|_| de::Error::custom(format!("invalid integer: '{}'", self.0)))?;
        visitor.visit_i32(v)
    }

    fn deserialize_i64<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        let v = self
            .0
            .trim()
            .parse::<i64>()
            .map_err(|_| de::Error::custom(format!("invalid integer: '{}'", self.0)))?;
        visitor.visit_i64(v)
    }

    fn deserialize_u8<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        let v = self
            .0
            .trim()
            .parse::<u8>()
            .map_err(|_| de::Error::custom(format!("invalid positive integer: '{}'", self.0)))?;
        visitor.visit_u8(v)
    }

    fn deserialize_u16<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        let v = self
            .0
            .trim()
            .parse::<u16>()
            .map_err(|_| de::Error::custom(format!("invalid positive integer: '{}'", self.0)))?;
        visitor.visit_u16(v)
    }

    fn deserialize_u32<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        let v = self
            .0
            .trim()
            .parse::<u32>()
            .map_err(|_| de::Error::custom(format!("invalid positive integer: '{}'", self.0)))?;
        visitor.visit_u32(v)
    }

    fn deserialize_u64<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        let v = self
            .0
            .trim()
            .parse::<u64>()
            .map_err(|_| de::Error::custom(format!("invalid positive integer: '{}'", self.0)))?;
        visitor.visit_u64(v)
    }

    fn deserialize_f32<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        let v = self
            .0
            .trim()
            .parse::<f32>()
            .map_err(|_| de::Error::custom(format!("invalid float: '{}'", self.0)))?;
        visitor.visit_f32(v)
    }

    fn deserialize_f64<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        let v = self
            .0
            .trim()
            .parse::<f64>()
            .map_err(|_| de::Error::custom(format!("invalid float: '{}'", self.0)))?;
        visitor.visit_f64(v)
    }

    fn deserialize_option<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value, Self::Error> {
        if self.0.trim().is_empty() {
            visitor.visit_none()
        } else {
            visitor.visit_some(self)
        }
    }

    fn deserialize_enum<V: Visitor<'de>>(
        self,
        _name: &'static str,
        _variants: &'static [&'static str],
        visitor: V,
    ) -> Result<V::Value, Self::Error> {
        visitor.visit_enum(self.0.trim().into_deserializer())
    }

    serde::forward_to_deserialize_any! {
        i128 u128 char str string bytes byte_buf unit unit_struct
        newtype_struct seq tuple tuple_struct map struct identifier ignored_any
    }
}

// ---------------------------------------------------------------------------
// Standard API Response Envelope (§6.1)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct PaginationMeta {
    pub limit: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub offset: Option<usize>,
    pub returned: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub total: Option<usize>,
    pub has_more: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub next_cursor_date: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub next_cursor_game_id: Option<String>,
}

impl PaginationMeta {
    pub fn offset_page(limit: usize, offset: usize, returned: usize, total: usize) -> Self {
        Self {
            limit,
            offset: Some(offset),
            returned,
            total: Some(total),
            has_more: offset.saturating_add(returned) < total,
            next_cursor_date: None,
            next_cursor_game_id: None,
        }
    }

    pub fn cursor_page(
        limit: usize,
        returned: usize,
        has_more: bool,
        next_cursor_date: Option<String>,
        next_cursor_game_id: Option<String>,
    ) -> Self {
        Self {
            limit,
            offset: None,
            returned,
            total: None,
            has_more,
            next_cursor_date,
            next_cursor_game_id,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct ResponseMeta {
    pub data_as_of: Option<String>,
    pub sync_updated_at: Option<String>,
    pub sync_version: u64,
    pub complete_only: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pagination: Option<PaginationMeta>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct ApiResponse<T> {
    pub success: bool,
    pub data: T,
    pub meta: ResponseMeta,
}

impl<T> ApiResponse<T> {
    pub fn ok(data: T, meta: ResponseMeta) -> Self {
        Self {
            success: true,
            data,
            meta,
        }
    }
}

// ---------------------------------------------------------------------------
// System, Health, Sync & AI Catalog DTOs
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct HealthResponse {
    pub status: String,
    pub ready: bool,
    pub games_total: u64,
    pub data_as_of: Option<String>,
    pub last_synced_at: Option<String>,
    pub sync_version: u64,
    pub last_error: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct SyncFileRecordDto {
    pub source_year: i32,
    pub drive_file_id: Option<String>,
    pub file_name: String,
    pub modified_time: Option<String>,
    pub sha256: String,
    pub file_size: i64,
    pub row_count: i64,
    pub game_count: i64,
    pub dropped_games: i64,
    pub conflict_rows: i64,
    pub is_frozen: bool,
    pub source_mode: String,
    pub synced_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct SyncRunRecordDto {
    pub run_id: i64,
    pub trigger: String,
    pub status: String,
    pub years_checked: Option<String>,
    pub years_updated: Option<String>,
    pub dropped_games: i64,
    pub conflict_rows: i64,
    pub duration_ms: Option<i64>,
    pub error_message: Option<String>,
    pub started_at: String,
    pub finished_at: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct SyncStatusDto {
    pub ready: bool,
    pub status: String,
    pub sync_mode: String,
    pub sync_years_policy: String,
    pub poll_interval_sec: u64,
    pub is_running: bool,
    pub files: Vec<SyncFileRecordDto>,
    pub recent_runs: Vec<SyncRunRecordDto>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct TriggerSyncRequest {
    #[serde(default)]
    pub years: Option<Vec<i32>>,
    #[serde(default)]
    pub force: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct TriggerSyncResponseDto {
    pub accepted: bool,
    pub message: String,
    pub years: Option<Vec<i32>>,
    pub force: bool,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct ImportSyncQuery {
    pub year: Option<i32>,
    #[serde(default)]
    pub force: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct ImportSyncResponseDto {
    pub source_year: i32,
    pub game_count: usize,
    pub row_count: usize,
    pub dropped_games: usize,
    pub conflict_rows: usize,
    pub sha256: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct AiParamSpec {
    pub name: String,
    pub location: String,
    pub required: bool,
    pub param_type: String,
    pub description: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct AiEndpointSpec {
    pub method: String,
    pub path: String,
    pub auth: String,
    pub summary: String,
    pub params: Vec<AiParamSpec>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub hard_caps: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub notes: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct AiSemanticsDoc {
    pub datacompleteness: String,
    pub unweighted_sql_averages: String,
    pub patch_normalization: String,
    pub entity_normalization: String,
    pub warming_up_503: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct AiEndpointsManifest {
    pub service: String,
    pub version: String,
    pub openapi_url: String,
    pub docs_url: String,
    pub auth_header: String,
    pub semantics: AiSemanticsDoc,
    pub endpoints: Vec<AiEndpointSpec>,
}

// ---------------------------------------------------------------------------
// Discovery DTOs (/lol/search, /lol/leagues, /lol/patches)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct SearchQuery {
    pub q: Option<String>,
    #[serde(rename = "type", default)]
    pub entity_types: Vec<String>,
    pub limit: Option<usize>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct SearchHitDto {
    pub entity_type: String,
    pub display_name: String,
    pub norm_name: String,
    pub external_id: Option<String>,
    pub primary_league: Option<String>,
    pub leagues: Vec<String>,
    pub games_count: i64,
    pub latest_date_utc: Option<String>,
    pub score: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct LeagueSummaryDto {
    pub league: String,
    pub league_norm: String,
    pub years: Vec<i32>,
    pub splits: Vec<String>,
    pub games_count: i64,
    pub complete_games_count: i64,
    pub complete_ratio: f64,
    pub latest_date_utc: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct PatchSummaryDto {
    pub patch_prefix: String,
    pub patch_raw: String,
    pub games_count: i64,
    pub first_date: String,
    pub last_date: String,
}

// ---------------------------------------------------------------------------
// Games & Boxscore DTOs (/lol/games, /lol/games/{game_id})
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct GamesFilterQuery {
    pub league: Option<String>,
    #[serde(default)]
    pub leagues: Vec<String>,
    pub year: Option<i32>,
    pub source_year: Option<i32>,
    pub split: Option<String>,
    pub playoffs: Option<bool>,
    pub patch: Option<String>,
    pub team: Option<String>,
    #[serde(default)]
    pub aliases: Vec<String>,
    pub from: Option<String>,
    pub to: Option<String>,
    pub complete_only: Option<bool>,
    pub include_players: Option<bool>,
    pub limit: Option<usize>,
    pub offset: Option<usize>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct PlayerGameStatDto {
    pub game_id: String,
    pub participant_id: i64,
    pub player_id: Option<String>,
    pub player_name: String,
    pub team_name: String,
    pub side: String,
    pub position: String,
    pub champion: String,
    pub won: bool,
    pub kills: Option<i64>,
    pub deaths: Option<i64>,
    pub assists: Option<i64>,
    pub total_cs: Option<i64>,
    pub cspm: Option<f64>,
    pub total_gold: Option<i64>,
    pub damage_to_champions: Option<i64>,
    pub dpm: Option<f64>,
    pub damage_share: Option<f64>,
    pub vision_score: Option<i64>,
    pub wards_placed: Option<i64>,
    pub wards_killed: Option<i64>,
    pub control_wards_bought: Option<i64>,
    pub kills_at_10: Option<i64>,
    pub deaths_at_10: Option<i64>,
    pub gold_at_10: Option<i64>,
    pub kills_at_15: Option<i64>,
    pub deaths_at_15: Option<i64>,
    pub gold_diff_at_15: Option<i64>,
    pub xp_diff_at_15: Option<i64>,
    pub cs_diff_at_15: Option<i64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct GameDetailDto {
    pub game_id: String,
    pub source_year: i32,
    pub season_year: i32,
    pub league: String,
    pub split: Option<String>,
    pub playoffs: bool,
    pub tournament_label: String,
    pub game_number: Option<i64>,
    pub date_utc: String,
    pub patch_raw: String,
    pub patch_prefix: String,
    pub duration_sec: i64,
    pub duration_min: f64,
    pub datacompleteness: String,
    pub has_early_stats: bool,
    pub riot_platform_game_id: Option<String>,
    pub url: Option<String>,
    pub blue_team: String,
    pub blue_team_id: Option<String>,
    pub red_team: String,
    pub red_team_id: Option<String>,
    pub winner_side: String,
    pub blue_kills: Option<i64>,
    pub red_kills: Option<i64>,
    pub blue_gold: Option<i64>,
    pub red_gold: Option<i64>,
    pub blue_dragons: Option<i64>,
    pub red_dragons: Option<i64>,
    pub blue_elemental_drakes: Option<i64>,
    pub red_elemental_drakes: Option<i64>,
    pub blue_elders: Option<i64>,
    pub red_elders: Option<i64>,
    pub blue_heralds: Option<i64>,
    pub red_heralds: Option<i64>,
    pub blue_void_grubs: Option<i64>,
    pub red_void_grubs: Option<i64>,
    pub blue_atakhans: Option<i64>,
    pub red_atakhans: Option<i64>,
    pub blue_barons: Option<i64>,
    pub red_barons: Option<i64>,
    pub blue_towers: Option<i64>,
    pub red_towers: Option<i64>,
    pub blue_turret_plates: Option<i64>,
    pub red_turret_plates: Option<i64>,
    pub blue_inhibitors: Option<i64>,
    pub red_inhibitors: Option<i64>,
    pub first_blood_side: String,
    pub first_tower_side: String,
    pub first_midtower_side: String,
    pub first_to_three_towers_side: String,
    pub first_dragon_side: String,
    pub first_herald_side: String,
    pub first_baron_side: String,
    pub kills_at_10_blue: Option<i64>,
    pub kills_at_10_red: Option<i64>,
    pub deaths_at_10_blue: Option<i64>,
    pub deaths_at_10_red: Option<i64>,
    pub gold_at_10_blue: Option<i64>,
    pub gold_at_10_red: Option<i64>,
    pub gold_diff_at_10_blue: Option<i64>,
    pub kills_at_15_blue: Option<i64>,
    pub kills_at_15_red: Option<i64>,
    pub deaths_at_15_blue: Option<i64>,
    pub deaths_at_15_red: Option<i64>,
    pub gold_diff_at_15_blue: Option<i64>,
    pub xp_diff_at_15_blue: Option<i64>,
    pub cs_diff_at_15_blue: Option<i64>,
    pub blue_picks: Vec<String>,
    pub red_picks: Vec<String>,
    pub blue_bans: Vec<String>,
    pub red_bans: Vec<String>,
    pub players: Vec<PlayerGameStatDto>,
}

// ---------------------------------------------------------------------------
// Teams DTOs (/lol/teams, /lol/teams/{team}/games, /summary, /h2h/{opponent})
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct TeamsListQuery {
    pub league: Option<String>,
    pub q: Option<String>,
    pub limit: Option<usize>,
    pub offset: Option<usize>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct TeamDirectoryEntryDto {
    pub team_name: String,
    pub display_name: String,
    pub norm_name: String,
    pub external_id: Option<String>,
    pub acronyms: Vec<String>,
    pub primary_league: Option<String>,
    pub leagues: Vec<String>,
    pub games_count: i64,
    pub latest_date_utc: Option<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct TeamGamesQuery {
    #[serde(default)]
    pub aliases: Vec<String>,
    pub league: Option<String>,
    #[serde(default)]
    pub leagues: Vec<String>,
    pub year: Option<i32>,
    pub source_year: Option<i32>,
    pub split: Option<String>,
    pub playoffs: Option<bool>,
    pub patch: Option<String>,
    pub from: Option<String>,
    pub to: Option<String>,
    pub complete_only: Option<bool>,
    pub include_players: Option<bool>,
    pub limit: Option<usize>,
    pub offset: Option<usize>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct TeamSummaryQuery {
    #[serde(default)]
    pub aliases: Vec<String>,
    pub league: Option<String>,
    #[serde(default)]
    pub leagues: Vec<String>,
    pub year: Option<i32>,
    pub source_year: Option<i32>,
    pub split: Option<String>,
    pub playoffs: Option<bool>,
    pub patch: Option<String>,
    pub from: Option<String>,
    pub to: Option<String>,
    pub complete_only: Option<bool>,
    pub last: Option<usize>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct TeamSummaryDto {
    pub team_name: String,
    pub matched_norms: Vec<String>,
    pub games_played: i64,
    pub wins: i64,
    pub losses: i64,
    pub win_rate: f64,
    pub blue_games: i64,
    pub blue_wins: i64,
    pub blue_win_rate: Option<f64>,
    pub red_games: i64,
    pub red_wins: i64,
    pub red_win_rate: Option<f64>,
    pub complete_games: i64,
    pub early_stats_sample_games: i64,
    pub avg_duration_sec: f64,
    pub avg_duration_min: f64,
    pub avg_kills: Option<f64>,
    pub avg_deaths: Option<f64>,
    pub avg_total_gold: Option<f64>,
    pub first_blood_rate: Option<f64>,
    pub first_tower_rate: Option<f64>,
    pub first_midtower_rate: Option<f64>,
    pub first_to_three_towers_rate: Option<f64>,
    pub first_dragon_rate: Option<f64>,
    pub first_herald_rate: Option<f64>,
    pub first_baron_rate: Option<f64>,
    pub avg_dragons: Option<f64>,
    pub avg_elemental_drakes: Option<f64>,
    pub avg_elders: Option<f64>,
    pub avg_heralds: Option<f64>,
    pub avg_void_grubs: Option<f64>,
    pub avg_atakhans: Option<f64>,
    pub avg_barons: Option<f64>,
    pub avg_towers: Option<f64>,
    pub avg_turret_plates: Option<f64>,
    pub avg_inhibitors: Option<f64>,
    pub avg_inhibitors_for: Option<f64>,
    pub avg_inhibitors_against: Option<f64>,
    pub avg_kills_at_10: Option<f64>,
    pub avg_deaths_at_10: Option<f64>,
    pub avg_gold_at_10: Option<f64>,
    pub avg_gold_diff_at_10: Option<f64>,
    pub avg_kills_at_15: Option<f64>,
    pub avg_deaths_at_15: Option<f64>,
    pub avg_gold_at_15: Option<f64>,
    pub avg_gold_diff_at_15: Option<f64>,
    pub avg_xp_diff_at_15: Option<f64>,
    pub avg_cs_diff_at_15: Option<f64>,
    pub global_elo: Option<f64>,
    pub global_rd: Option<f64>,
    pub games_rated: Option<i64>,
    pub win_rate_ahead_15: Option<f64>,
    pub comeback_rate_behind_15: Option<f64>,
    pub ahead_15_games: i64,
    pub behind_15_games: i64,
    pub avg_gd15: Option<f64>,
    pub avg_gd10: Option<f64>,
    pub avg_xpd15: Option<f64>,
    pub avg_csd15: Option<f64>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct TeamH2hQuery {
    #[serde(default)]
    pub team_aliases: Vec<String>,
    #[serde(default)]
    pub opponent_aliases: Vec<String>,
    pub league: Option<String>,
    pub year: Option<i32>,
    pub patch: Option<String>,
    pub from: Option<String>,
    pub to: Option<String>,
    pub complete_only: Option<bool>,
    pub limit: Option<usize>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct H2hGameEntryDto {
    pub game_id: String,
    pub date_utc: String,
    pub league: String,
    pub split: Option<String>,
    pub playoffs: bool,
    pub patch_prefix: String,
    pub duration_min: f64,
    pub team_name: String,
    pub opponent_name: String,
    pub side: String,
    pub won: bool,
    pub kills: Option<i64>,
    pub deaths: Option<i64>,
    pub gold_diff_at_15: Option<i64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct TeamH2hDto {
    pub team: String,
    pub opponent: String,
    pub total_games: usize,
    pub team_wins: usize,
    pub opponent_wins: usize,
    pub team_win_rate: Option<f64>,
    pub games: Vec<H2hGameEntryDto>,
}

// ---------------------------------------------------------------------------
// Players DTOs (/lol/players/{player}/form, /champion-pool)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct PlayerFormQuery {
    #[serde(default)]
    pub aliases: Vec<String>,
    #[serde(default)]
    pub windows: Vec<usize>,
    pub league: Option<String>,
    pub patch: Option<String>,
    pub position: Option<String>,
    pub from: Option<String>,
    pub to: Option<String>,
    pub complete_only: Option<bool>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct MetricStatsDto {
    pub avg: Option<f64>,
    pub std: Option<f64>,
    pub sample_size: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct PlayerFormWindowDto {
    pub window: usize,
    pub sample_games: usize,
    pub early_stats_sample_games: usize,
    pub win_rate: Option<f64>,
    pub aggregate_kda: Option<f64>,
    pub kills: MetricStatsDto,
    pub deaths: MetricStatsDto,
    pub assists: MetricStatsDto,
    pub kda: MetricStatsDto,
    pub cspm: MetricStatsDto,
    pub dpm: MetricStatsDto,
    pub damage_share: MetricStatsDto,
    pub vision_score: MetricStatsDto,
    pub kills_at_10: MetricStatsDto,
    pub deaths_at_10: MetricStatsDto,
    pub gold_at_10: MetricStatsDto,
    pub kills_at_15: MetricStatsDto,
    pub deaths_at_15: MetricStatsDto,
    pub gold_diff_at_15: MetricStatsDto,
    pub xp_diff_at_15: MetricStatsDto,
    pub cs_diff_at_15: MetricStatsDto,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct PlayerFormDto {
    pub player_name: String,
    pub primary_role: Option<String>,
    pub primary_team: Option<String>,
    pub max_window_fetched: usize,
    pub total_fetched_games: usize,
    pub windows: Vec<PlayerFormWindowDto>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct PlayerChampionPoolQuery {
    #[serde(default)]
    pub aliases: Vec<String>,
    pub last: Option<usize>,
    pub league: Option<String>,
    pub patch: Option<String>,
    pub from: Option<String>,
    pub to: Option<String>,
    pub complete_only: Option<bool>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct PlayerChampionEntryDto {
    pub champion: String,
    pub games: usize,
    pub wins: usize,
    pub losses: usize,
    pub win_rate: f64,
    pub avg_kills: Option<f64>,
    pub avg_deaths: Option<f64>,
    pub avg_assists: Option<f64>,
    pub kda: Option<f64>,
    pub avg_cspm: Option<f64>,
    pub avg_dpm: Option<f64>,
    pub avg_damage_share: Option<f64>,
    pub avg_gold_diff_at_15: Option<f64>,
    pub last_played_utc: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct PlayerChampionPoolDto {
    pub player_name: String,
    pub sample_games: usize,
    pub champions: Vec<PlayerChampionEntryDto>,
}

// ---------------------------------------------------------------------------
// Champions Meta DTOs (/lol/champions/meta)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct ChampionsMetaQuery {
    pub patch: Option<String>,
    pub league: Option<String>,
    #[serde(default)]
    pub leagues: Vec<String>,
    pub split: Option<String>,
    pub from: Option<String>,
    pub to: Option<String>,
    pub complete_only: Option<bool>,
    pub min_games: Option<usize>,
    pub limit: Option<usize>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct ChampionRoleBreakdownDto {
    pub role: String,
    pub picks: i64,
    pub wins: i64,
    pub win_rate: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct ChampionMetaEntryDto {
    pub champion: String,
    pub picks: i64,
    pub bans: i64,
    pub wins: i64,
    pub presence_games: i64,
    pub pick_rate: f64,
    pub ban_rate: f64,
    pub presence_rate: f64,
    pub win_rate: Option<f64>,
    pub roles: Vec<ChampionRoleBreakdownDto>,
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct ChampionsMetaResponseDto {
    pub total_draft_games: i64,
    pub total_pick_games: i64,
    pub total_ban_games: i64,
    pub champions: Vec<ChampionMetaEntryDto>,
}

// ---------------------------------------------------------------------------
// Raybet Fast-Path 1:1 Wire Contract DTOs (§6.3 & oe_contract_golden.json)
// ---------------------------------------------------------------------------

fn default_unknown_side() -> String {
    "unknown".to_string()
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, ToSchema)]
pub struct RaybetPlayerStatDto {
    pub game_id: String,
    pub player_name: String,
    pub team: String,
    pub role: String,
    pub side: String,
    pub champion: String,
    pub kills: i64,
    pub deaths: i64,
    pub assists: i64,
    pub cs: i64,
    pub gold: i64,
    pub damage: i64,
    pub won: bool,
    #[serde(default)]
    pub dpm: Option<f64>,
    #[serde(default)]
    pub damage_share: Option<f64>,
    #[serde(default)]
    pub cspm: Option<f64>,
    #[serde(default)]
    pub vision_score: Option<f64>,
    #[serde(default)]
    pub kills_at_10: Option<i64>,
    #[serde(default)]
    pub gold_diff_at_15: Option<i64>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, ToSchema)]
pub struct RaybetGameRecordDto {
    pub game_id: String,
    pub source: String,
    pub tournament: String,
    pub league: String,
    pub date_utc: String,
    pub patch: String,
    pub best_of: i32,
    pub blue_team: String,
    pub red_team: String,
    pub winner_side: String,
    pub blue_kills: i64,
    pub red_kills: i64,
    pub duration_min: f64,
    pub blue_gold: i64,
    pub red_gold: i64,
    pub blue_dragons: i64,
    pub red_dragons: i64,
    pub blue_barons: i64,
    pub red_barons: i64,
    pub blue_towers: i64,
    pub red_towers: i64,
    #[serde(default)]
    pub blue_inhibitors: Option<i64>,
    #[serde(default)]
    pub red_inhibitors: Option<i64>,
    #[serde(default)]
    pub blue_elemental_drakes: Option<i64>,
    #[serde(default)]
    pub red_elemental_drakes: Option<i64>,
    #[serde(default)]
    pub blue_elders: Option<i64>,
    #[serde(default)]
    pub red_elders: Option<i64>,
    #[serde(default)]
    pub blue_heralds: Option<i64>,
    #[serde(default)]
    pub red_heralds: Option<i64>,
    #[serde(default)]
    pub blue_void_grubs: Option<i64>,
    #[serde(default)]
    pub red_void_grubs: Option<i64>,
    #[serde(default)]
    pub blue_turret_plates: Option<i64>,
    #[serde(default)]
    pub red_turret_plates: Option<i64>,
    pub kills_at_10_blue: Option<i64>,
    pub kills_at_10_red: Option<i64>,
    #[serde(default)]
    pub deaths_at_10_blue: Option<i64>,
    #[serde(default)]
    pub deaths_at_10_red: Option<i64>,
    #[serde(default)]
    pub gold_diff_at_10_blue: Option<i64>,
    #[serde(default)]
    pub kills_at_15_blue: Option<i64>,
    #[serde(default)]
    pub kills_at_15_red: Option<i64>,
    #[serde(default)]
    pub deaths_at_15_blue: Option<i64>,
    #[serde(default)]
    pub deaths_at_15_red: Option<i64>,
    pub gold_diff_at_15_blue: Option<i64>,
    #[serde(default)]
    pub xp_diff_at_15_blue: Option<i64>,
    #[serde(default)]
    pub cs_diff_at_15_blue: Option<i64>,
    pub first_blood_side: String,
    pub first_tower_side: String,
    pub first_dragon_side: String,
    pub first_baron_side: String,
    #[serde(default = "default_unknown_side")]
    pub first_herald_side: String,
    #[serde(default = "default_unknown_side")]
    pub first_midtower_side: String,
    #[serde(default = "default_unknown_side")]
    pub first_to_three_towers_side: String,
    pub blue_picks: Vec<String>,
    pub red_picks: Vec<String>,
    pub blue_bans: Vec<String>,
    pub red_bans: Vec<String>,
    pub riot_platform_game_id: Option<String>,
    pub players: Vec<RaybetPlayerStatDto>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, ToSchema)]
pub struct TeamRatingSummaryDto {
    pub team_norm: String,
    pub team_name: String,
    pub global_elo: f64,
    pub global_rd: f64,
    pub games_rated: i64,
    pub last_game_date: Option<String>,
    pub win_rate_ahead_15: Option<f64>,
    pub comeback_rate_behind_15: Option<f64>,
    pub ahead_15_games: i64,
    pub behind_15_games: i64,
    pub avg_gd15: Option<f64>,
    pub avg_gd10: Option<f64>,
    pub avg_xpd15: Option<f64>,
    pub avg_csd15: Option<f64>,
    pub first_herald_rate: Option<f64>,
    pub avg_void_grubs: Option<f64>,
    pub avg_turret_plates: Option<f64>,
    pub avg_inhibitors_for: Option<f64>,
    pub avg_inhibitors_against: Option<f64>,
    pub avg_elemental_drakes: Option<f64>,
    pub avg_elders: Option<f64>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, ToSchema)]
pub struct PatchChampionPriorEntryDto {
    pub champion: String,
    pub picks: i64,
    pub bans: i64,
    pub wins: i64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, ToSchema)]
pub struct PatchChampionPriorsDto {
    pub patch: String,
    pub total_pick_games: i64,
    pub total_ban_games: i64,
    pub champions: Vec<PatchChampionPriorEntryDto>,
}

fn default_true() -> bool {
    true
}

fn default_lookback_days() -> i64 {
    180
}

fn default_limit_per_team() -> usize {
    60
}

fn default_tournament_limit() -> usize {
    160
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct RaybetMatchBundleRequest {
    #[serde(default)]
    pub team_a_aliases: Vec<String>,
    #[serde(default)]
    pub team_b_aliases: Vec<String>,
    #[serde(default)]
    pub league_codes: Option<Vec<String>>,
    pub split: Option<String>,
    pub playoffs: Option<bool>,
    pub patch: Option<String>,
    #[serde(default = "default_lookback_days")]
    pub tournament_lookback_days: i64,
    #[serde(default = "default_limit_per_team")]
    pub limit_per_team: usize,
    #[serde(default = "default_tournament_limit")]
    pub tournament_limit: usize,
    #[serde(default = "default_true")]
    pub include_players: bool,
    #[serde(default = "default_true")]
    pub include_tournament_games: bool,
    #[serde(default = "default_true")]
    pub include_patch_priors: bool,
}

impl Default for RaybetMatchBundleRequest {
    fn default() -> Self {
        Self {
            team_a_aliases: Vec::new(),
            team_b_aliases: Vec::new(),
            league_codes: None,
            split: None,
            playoffs: None,
            patch: None,
            tournament_lookback_days: default_lookback_days(),
            limit_per_team: default_limit_per_team(),
            tournament_limit: default_tournament_limit(),
            include_players: true,
            include_tournament_games: true,
            include_patch_priors: true,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, ToSchema)]
pub struct RaybetMatchBundleResponse {
    pub team_a_games: Vec<RaybetGameRecordDto>,
    pub team_b_games: Vec<RaybetGameRecordDto>,
    pub tournament_games: Vec<RaybetGameRecordDto>,
    pub resolved_patch: Option<String>,
    pub patch_champion_priors: Option<PatchChampionPriorsDto>,
    #[serde(default)]
    pub team_a_rating: Option<TeamRatingSummaryDto>,
    #[serde(default)]
    pub team_b_rating: Option<TeamRatingSummaryDto>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, ToSchema)]
pub struct RaybetBacktestGamesQuery {
    #[serde(default)]
    pub leagues: Vec<String>,
    pub league: Option<String>,
    pub from: Option<String>,
    pub to: Option<String>,
    pub complete_only: Option<bool>,
    pub include_players: Option<bool>,
    pub limit: Option<usize>,
    pub cursor_date: Option<String>,
    pub cursor_game_id: Option<String>,
}
