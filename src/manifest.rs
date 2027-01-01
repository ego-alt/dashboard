//! homestack.toml: what an app's repo says about itself (docs/APPS.md). The Pi's deploy
//! script reads it too (scripts/stack_manifest.py): tests/manifests.json holds both to one rule.

use std::collections::BTreeMap;

use serde::Serialize;
use toml::{Table, Value};

pub const ICON_MAX_BYTES: usize = 64 * 1024;
/// The dashboard's --color-bg-inset, behind every tile's icon.
const TILE: &str = "#141d28";
/// Addresses the stack uses already.
const RESERVED: &[&str] = &[
    "dashboard",
    "mcp",
    "nginx",
    "home-nginx",
    "api",
    "auth",
    "login",
    "logout",
    "oauth",
    "static",
    "assets",
    "admin",
    "settings",
    "monitor",
    "users",
    "me",
    "backups",
    "deploy",
    "healthz",
    "ping",
    "authorize",
    "token",
    "register",
    "revoke",
];

#[derive(Debug, Serialize)]
pub struct Manifest {
    pub title: String,
    pub kind: String,
    pub package: String,
    pub description: String,
    pub icon: String,
    pub accent: String,
    pub port: i64,
    pub health: String,
    pub data: Option<String>,
    /// The device's shared folders it uses, each at /data/<folder>.
    pub folders: Vec<String>,
    /// Of those, the ones nginx hands out on links the app signs.
    pub files: Vec<String>,
    /// Its address, when that isn't the repo's name.
    pub path: String,
    /// The MB its container may use, when it sets a ceiling.
    pub memory: Option<i64>,
    pub env: BTreeMap<String, String>,
}

impl Manifest {
    pub fn is_phone_app(&self) -> bool {
        self.kind == "android"
    }
}

pub fn valid_name(name: &str) -> bool {
    let mut letters = name.chars();
    letters.next().is_some_and(|c| c.is_ascii_lowercase())
        && (2..=31).contains(&name.len())
        && letters.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

/// Why an app can't have this name, if it can't.
pub fn name_problem(name: &str) -> Option<String> {
    if !valid_name(name) {
        return Some("The repo name must be lowercase letters, digits and dashes, starting with a letter.".into());
    }
    RESERVED.contains(&name).then(|| format!("/{name}/ is already used by the stack; rename the repo."))
}

pub fn valid_colour(text: &str) -> bool {
    text.len() == 7 && text.starts_with('#') && text[1..].bytes().all(|b| b.is_ascii_hexdigit())
}

/// The manifest with its defaults filled in, or what to fix.
pub fn parse(text: &str) -> Result<Manifest, String> {
    let raw: Table = text.parse().map_err(|e: toml::de::Error| format!("homestack.toml isn't valid TOML: {}", e.message()))?;
    let word = |key: &str, default: &str| match raw.get(key) {
        None => default.to_string(),
        Some(Value::String(s)) => s.trim().to_string(),
        Some(other) => other.to_string(),
    };
    let must = |ok: bool, fix: &str| if ok { Ok(()) } else { Err(fix.to_string()) };

    let title = word("title", "");
    must(!title.is_empty(), "homestack.toml needs a title.")?;
    let kind = word("kind", "web").to_lowercase();
    must(kind == "web" || kind == "android", "kind must be \"web\" (the default) or \"android\".")?;
    let package = if kind == "android" { word("package", "") } else { String::new() };
    must(kind == "web" || valid_package(&package), "A phone app needs its package name, like package = \"com.scanner.app\".")?;
    let port = raw.get("port").map_or(Some(8000), Value::as_integer).filter(|p| (1..=65535).contains(p));
    let port = port.ok_or("port must be a number between 1 and 65535.")?;
    let health = word("health", "/healthz");
    must(health.starts_with('/'), "health must be a path starting with /.")?;
    let data = raw.get("data").map(|d| d.as_str().filter(|d| d.starts_with('/')).map(str::to_string));
    must(data != Some(None), "data must be an absolute path inside the container, like /app/instance.")?;
    let folder =
        |f: &Value| f.as_str().filter(|f| !f.is_empty() && f.bytes().all(|b| b.is_ascii_lowercase())).map(str::to_string);
    let folders = match raw.get("folders") {
        None => Some(vec![]),
        Some(list) => list.as_array().and_then(|l| l.iter().map(folder).collect()),
    };
    let folders: Vec<String> = folders.ok_or("folders must be a list of names, like [\"books\"].")?;
    let files = match raw.get("files") {
        None => Some(vec![]),
        Some(list) => list.as_array().and_then(|l| l.iter().map(|f| folder(f).filter(|f| folders.contains(f))).collect()),
    };
    let files: Vec<String> = files.ok_or("files must be a list of the folders it uses, like [\"books\"].")?;
    let path = raw.get("path").map_or(Some(""), Value::as_str).filter(|p| p.is_empty() || name_problem(p).is_none());
    let path = path.ok_or("path must be lowercase letters, digits and dashes, and not one the stack uses.")?;
    let icon = word("icon", "");
    let inside = icon.ends_with(".svg") && !icon.starts_with('/') && !icon.split('/').any(|p| p == "..");
    must(icon.is_empty() || inside, "icon must be the path of an .svg file in the repo, like icon.svg.")?;
    let accent = word("accent", "").to_lowercase();
    must(accent.is_empty() || valid_colour(&accent), "accent must be a colour like \"#ffb020\".")?;
    let dark = format!("accent {accent} is too dark to see on the tile; pick a lighter colour.");
    must(accent.is_empty() || contrast(&accent, TILE) >= 3.0, &dark)?;
    let memory = raw.get("memory").map(|m| m.as_integer().filter(|m| (64..=65536).contains(m)));
    let memory = memory.map(|m| m.ok_or("memory must be a number of MB between 64 and 65536, like 768.")).transpose()?;
    let env = match raw.get("env") {
        None => Table::new(),
        Some(Value::Table(t)) => t.clone(),
        Some(_) => return Err("env keys must be UPPER_CASE names.".into()),
    };
    must(env.keys().all(|k| valid_variable(k)), "env keys must be UPPER_CASE names.")?;
    let env = env.into_iter().map(|(k, v)| (k, v.as_str().map_or_else(|| v.to_string(), str::to_string))).collect();
    Ok(Manifest {
        title,
        kind,
        package,
        description: word("description", ""),
        icon,
        accent,
        port,
        health,
        data: data.flatten(),
        folders,
        files,
        path: path.into(),
        memory,
        env,
    })
}

/// com.scanner.app: two parts or more, each starting with a letter.
fn valid_package(name: &str) -> bool {
    let part =
        |p: &str| p.starts_with(|c: char| c.is_ascii_alphabetic()) && p.chars().all(|c| c.is_ascii_alphanumeric() || c == '_');
    name.contains('.') && name.split('.').all(part)
}

fn valid_variable(name: &str) -> bool {
    name.starts_with(|c: char| c.is_ascii_uppercase() || c == '_')
        && name.chars().all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_')
}

/// How well one colour shows on another, from 1 to 21 (WCAG).
fn contrast(a: &str, b: &str) -> f64 {
    let light = |colour: &str| {
        let part = |at: usize| {
            let c = f64::from(u8::from_str_radix(&colour[at..at + 2], 16).unwrap_or(0)) / 255.0;
            if c <= 0.03928 { c / 12.92 } else { ((c + 0.055) / 1.055).powf(2.4) }
        };
        0.2126 * part(1) + 0.7152 * part(3) + 0.0722 * part(5)
    };
    let (a, b) = (light(a), light(b));
    (a.max(b) + 0.05) / (a.min(b) + 0.05)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn manifests_follow_the_shared_rule() {
        let cases: serde_json::Value = serde_json::from_str(include_str!("../tests/manifests.json")).unwrap();
        for case in cases["manifests"].as_array().unwrap() {
            let read = parse(case["toml"].as_str().unwrap());
            match case.get("reads") {
                Some(wanted) => assert_eq!(&serde_json::to_value(read.unwrap()).unwrap(), wanted, "{case}"),
                None => assert!(read.is_err(), "{case}"),
            }
        }
        for (name, good) in cases["names"].as_object().unwrap() {
            assert_eq!(name_problem(name).is_none(), good.as_bool().unwrap(), "{name}");
        }
    }
}
