use std::sync::Arc;

use axum::extract::{Request, State};
use axum::http::HeaderMap;
use axum::middleware::Next;
use axum::response::Response;
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

use crate::config::Config;
use crate::error::ApiError;

pub const API_KEY_HEADER: &str = "x-api-key";

pub fn constant_time_key_eq(provided: &str, expected: &str) -> bool {
    let p = provided.trim();
    let e = expected.trim();
    if p.is_empty() || e.is_empty() {
        return false;
    }
    let p_hash = Sha256::digest(p.as_bytes());
    let e_hash = Sha256::digest(e.as_bytes());
    bool::from(p_hash.ct_eq(&e_hash))
}

pub fn extract_api_key(headers: &HeaderMap) -> Option<&str> {
    headers
        .get(API_KEY_HEADER)
        .and_then(|val| val.to_str().ok())
        .map(str::trim)
        .filter(|val| !val.is_empty())
}

pub fn verify_standard_access(config: &Config, headers: &HeaderMap) -> Result<(), ApiError> {
    let expected = config.api_key.trim();
    if expected.is_empty() {
        return Ok(());
    }
    let provided = extract_api_key(headers).ok_or_else(|| {
        ApiError::unauthorized("MISSING_API_KEY", "Missing required X-API-Key header.")
    })?;
    if constant_time_key_eq(provided, expected)
        || (!config.admin_api_key.trim().is_empty()
            && constant_time_key_eq(provided, &config.admin_api_key))
    {
        Ok(())
    } else {
        Err(ApiError::unauthorized(
            "INVALID_API_KEY",
            "Invalid X-API-Key header.",
        ))
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AdminAuthOutcome {
    pub authenticated_with_admin_key: bool,
}

impl AdminAuthOutcome {
    pub fn require_for_force(self, force: bool) -> Result<(), ApiError> {
        if force && !self.authenticated_with_admin_key {
            return Err(ApiError::forbidden(
                "FORCE_REQUIRES_ADMIN_KEY",
                "Parameter force=true requires a configured and valid OE_ADMIN_API_KEY.",
            ));
        }
        Ok(())
    }
}

pub fn verify_admin_access(
    config: &Config,
    headers: &HeaderMap,
) -> Result<AdminAuthOutcome, ApiError> {
    let admin_expected = config.admin_api_key.trim();
    if admin_expected.is_empty() {
        if config.allow_open_admin {
            return Ok(AdminAuthOutcome {
                authenticated_with_admin_key: false,
            });
        }
        return Err(ApiError::admin_disabled());
    }

    let provided = extract_api_key(headers).ok_or_else(|| {
        ApiError::unauthorized(
            "MISSING_API_KEY",
            "Missing required admin X-API-Key header.",
        )
    })?;

    if constant_time_key_eq(provided, admin_expected) {
        return Ok(AdminAuthOutcome {
            authenticated_with_admin_key: true,
        });
    }

    if !config.api_key.trim().is_empty() && constant_time_key_eq(provided, &config.api_key) {
        return Err(ApiError::forbidden(
            "INSUFFICIENT_SCOPE",
            "Standard API key is not authorized for admin endpoints.",
        ));
    }

    Err(ApiError::unauthorized(
        "INVALID_API_KEY",
        "Invalid admin X-API-Key header.",
    ))
}

pub async fn standard_api_auth_middleware(
    State(config): State<Arc<Config>>,
    req: Request,
    next: Next,
) -> Result<Response, ApiError> {
    verify_standard_access(&config, req.headers())?;
    Ok(next.run(req).await)
}
