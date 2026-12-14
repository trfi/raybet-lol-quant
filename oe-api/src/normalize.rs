use std::sync::LazyLock;

use regex::Regex;
use unicode_normalization::UnicodeNormalization;

static MN_RE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\p{Mn}+").unwrap());
static PAREN_RE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\([^)]*\)").unwrap());
static NON_ASCII_ALNUM_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"[^a-z0-9]+").unwrap());
static NON_UNICODE_ALNUM_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"[^\p{L}\p{N}]+").unwrap());
static WORD_RE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[A-Za-z0-9]+").unwrap());
static PATCH_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(\d+)\.(?:[Ss]\d+\.)?(\d+)").unwrap());
static RIOT_PLATFORM_ID_RE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(?:LOLTMNT|ESPORTSTMNT)").unwrap());

fn collapse_ws(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for word in s.split_whitespace() {
        if !out.is_empty() {
            out.push(' ');
        }
        out.push_str(word);
    }
    out
}

pub fn normalize_name(name: &str) -> String {
    let trimmed = name.trim();
    if trimmed.is_empty() {
        return String::new();
    }

    let lowered = trimmed.to_lowercase().replace('đ', "d");
    let nfd: String = lowered.nfd().collect();
    let without_marks = MN_RE.replace_all(&nfd, "");
    let without_parens = PAREN_RE.replace_all(&without_marks, " ");
    let ascii_clean = NON_ASCII_ALNUM_RE.replace_all(&without_parens, " ");
    let ascii_norm = collapse_ws(&ascii_clean);
    if !ascii_norm.is_empty() {
        return ascii_norm;
    }

    let nfkc_lower: String = trimmed.nfkc().collect::<String>().to_lowercase();
    let nfkc_no_parens = PAREN_RE.replace_all(&nfkc_lower, " ");
    let unicode_clean = NON_UNICODE_ALNUM_RE.replace_all(&nfkc_no_parens, " ");
    collapse_ws(&unicode_clean)
}

pub fn normalize_aliases(aliases: &[String]) -> Vec<String> {
    let mut out = Vec::new();
    for raw in aliases {
        let norm = normalize_name(raw);
        if !norm.is_empty() && !out.contains(&norm) {
            out.push(norm);
            if out.len() >= 32 {
                break;
            }
        }
    }
    out
}

pub fn parse_canonical_patch_tuple(patch: &str) -> Option<(u32, u32)> {
    let trimmed = patch.trim();
    if trimmed.is_empty() {
        return None;
    }
    let caps = PATCH_RE.captures(trimmed)?;
    let mut major: u32 = caps.get(1)?.as_str().parse().ok()?;
    let minor: u32 = caps.get(2)?.as_str().parse().ok()?;
    if (15..=24).contains(&major) {
        major += 10;
    }
    Some((major, minor))
}

pub fn canonical_patch_prefix(patch: &str) -> String {
    match parse_canonical_patch_tuple(patch) {
        Some((major, minor)) => format!("{major}.{minor}"),
        None => String::new(),
    }
}

fn is_python_isupper(word: &str) -> bool {
    let mut has_cased = false;
    for ch in word.chars() {
        if ch.is_lowercase() {
            return false;
        }
        if ch.is_uppercase() {
            has_cased = true;
        }
    }
    has_cased
}

pub fn build_acronyms_padded(display_name: &str) -> String {
    let without_parens = PAREN_RE.replace_all(display_name, " ");
    let words: Vec<&str> = WORD_RE
        .find_iter(&without_parens)
        .map(|m| m.as_str())
        .collect();
    if words.is_empty() {
        return String::new();
    }

    let mut initialism = String::new();
    let mut py_acronym = String::new();
    for w in &words {
        if let Some(first) = w.chars().next() {
            for ch in first.to_lowercase() {
                initialism.push(ch);
            }
        }
        if words.len() >= 2 && (2..=3).contains(&w.len()) && is_python_isupper(w) {
            py_acronym.push_str(&w.to_ascii_lowercase());
        } else if let Some(first) = w.chars().next() {
            for ch in first.to_lowercase() {
                py_acronym.push(ch);
            }
        }
    }

    let mut acronyms = Vec::new();
    for cand in [initialism, py_acronym] {
        if cand.len() >= 2 && !acronyms.contains(&cand) {
            acronyms.push(cand);
        }
    }
    if acronyms.is_empty() {
        String::new()
    } else {
        format!(" {} ", acronyms.join(" "))
    }
}

pub fn extract_riot_platform_game_id(game_id: &str) -> Option<String> {
    let trimmed = game_id.trim();
    if RIOT_PLATFORM_ID_RE.is_match(trimmed) {
        Some(trimmed.to_string())
    } else {
        None
    }
}
