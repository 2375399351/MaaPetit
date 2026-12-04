//! Shared update mirror configuration and release checksums.
use std::collections::HashMap;
use std::sync::{LazyLock, Mutex};

use serde::Deserialize;

use super::types::GitHubRelease;

#[derive(Deserialize)]
pub struct MirrorConfig {
    pub repository: String,
    #[serde(default)]
    pub github_proxies: Vec<String>,
    pub sourceforge_project: Option<String>,
}

pub static CONFIG: LazyLock<MirrorConfig> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../../build/update-mirrors.json"))
        .expect("invalid update mirror configuration")
});

#[derive(Clone)]
pub struct AssetIntegrity {
    pub size: u64,
    pub sha256: String,
}

static INTEGRITY: LazyLock<Mutex<HashMap<String, AssetIntegrity>>> =
    LazyLock::new(|| Mutex::new(HashMap::new()));

pub fn remember(releases: &[GitHubRelease]) {
    let mut cache = INTEGRITY.lock().unwrap_or_else(|e| e.into_inner());
    for release in releases.iter().filter(|release| !release.draft) {
        for asset in &release.assets {
            if let Some(hash) = asset
                .digest
                .as_deref()
                .and_then(|s| s.strip_prefix("sha256:"))
            {
                if hash.len() == 64 && hash.bytes().all(|b| b.is_ascii_hexdigit()) {
                    cache.insert(
                        asset.browser_download_url.clone(),
                        AssetIntegrity {
                            size: asset.size,
                            sha256: hash.to_ascii_lowercase(),
                        },
                    );
                }
            }
        }
    }
}

pub fn integrity(url: &str) -> Option<AssetIntegrity> {
    INTEGRITY
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .get(url)
        .cloned()
}

fn push_valid_base(raw: &str, out: &mut Vec<String>) {
    let trimmed = raw.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return;
    }
    let Ok(parsed) = reqwest::Url::parse(trimmed) else {
        return;
    };
    if !matches!(parsed.scheme(), "https" | "http")
        || parsed.host_str().is_none()
        || parsed.query().is_some()
        || parsed.fragment().is_some()
    {
        return;
    }
    if !out.iter().any(|existing| existing == trimmed) {
        out.push(trimmed.to_string());
    }
}

fn collect_custom_bases(custom_mirrors: Option<&[String]>) -> Vec<String> {
    let mut bases = Vec::new();
    if let Some(custom) = custom_mirrors {
        for base in custom {
            push_valid_base(base, &mut bases);
        }
    }
    bases
}

fn collect_proxy_bases(custom_mirrors: Option<&[String]>) -> Vec<String> {
    let mut bases = Vec::new();
    for base in &CONFIG.github_proxies {
        push_valid_base(base, &mut bases);
    }
    if let Some(custom) = custom_mirrors {
        for base in custom {
            push_valid_base(base, &mut bases);
        }
    }
    bases
}

pub fn custom_metadata_mirrors(api_url: &str, custom_mirrors: Option<&[String]>) -> Vec<String> {
    collect_custom_bases(custom_mirrors)
        .into_iter()
        .map(|base| format!("{base}/{api_url}"))
        .collect()
}

pub fn metadata_mirrors(api_url: &str, custom_mirrors: Option<&[String]>) -> Vec<String> {
    let mut urls: Vec<_> = collect_proxy_bases(custom_mirrors)
        .into_iter()
        .map(|base| format!("{base}/{api_url}"))
        .collect();
    if let Some(project) = &CONFIG.sourceforge_project {
        urls.push(format!(
            "https://downloads.sourceforge.net/project/{project}/releases.json"
        ));
    }
    urls
}

/// Only published assets of this repository may be sent to public mirrors.
pub fn release_asset(url: &str) -> Option<(String, String)> {
    let parsed = reqwest::Url::parse(url).ok()?;
    if parsed.scheme() != "https"
        || parsed.host_str() != Some("github.com")
        || parsed.query().is_some()
        || parsed.fragment().is_some()
    {
        return None;
    }
    let prefix = format!("/{}/releases/download/", CONFIG.repository);
    let tail = parsed.path().strip_prefix(&prefix)?;
    let (tag, filename) = tail.split_once('/')?;
    if !tag.starts_with('v')
        || !filename.starts_with("MaaPetit-")
        || filename.contains('/')
        || ![tag, filename].iter().all(|s| {
            s.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-._".contains(&b))
        })
    {
        return None;
    }
    Some((tag.into(), filename.into()))
}

pub fn custom_download_mirrors(url: &str, custom_mirrors: Option<&[String]>) -> Vec<String> {
    if release_asset(url).is_none() {
        return Vec::new();
    }
    collect_custom_bases(custom_mirrors)
        .into_iter()
        .map(|base| format!("{base}/{url}"))
        .collect()
}

pub fn download_mirrors(url: &str, custom_mirrors: Option<&[String]>) -> Vec<String> {
    let Some((tag, filename)) = release_asset(url) else {
        return Vec::new();
    };
    let mut urls: Vec<_> = collect_proxy_bases(custom_mirrors)
        .into_iter()
        .map(|base| format!("{base}/{url}"))
        .collect();
    if let Some(project) = &CONFIG.sourceforge_project {
        urls.push(format!(
            "https://downloads.sourceforge.net/project/{project}/{tag}/{filename}"
        ));
    }
    urls
}

pub fn proxy_probe_count(custom_mirrors: Option<&[String]>) -> usize {
    1 + collect_proxy_bases(custom_mirrors).len()
}
