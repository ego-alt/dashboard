//! Passwords, random keys, authenticator codes: everything that must not be guessed.

use std::sync::Mutex;

use argon2::Argon2;
use argon2::password_hash::{PasswordHasher, PasswordVerifier, phc::PasswordHash};
use argon2::{Algorithm, Params, Version};
use data_encoding::{BASE32_NOPAD, BASE64URL_NOPAD, HEXLOWER, HEXUPPER};
use hmac::{Hmac, KeyInit, Mac};
use sha1::Sha1;
use sha2::{Digest, Sha256};

use crate::App;
use crate::error::{Result, refuse};

const MIN_PASSWORD: usize = 8;
/// Checked when there's no such user, so a wrong name takes as long as a wrong password.
const NOBODY: &str = "$argon2id$v=19$m=65536,t=3,p=4$+Ql9CyLl78vqjYMfwRqO1w$j/EXFdxziSovfbPhep1S+zWH8UF/7mfFitUUrrphqRw";
/// A password hash takes 64 MB, and the Pi has little: one at a time.
static HASHING: Mutex<()> = Mutex::new(());

pub fn random<const N: usize>() -> [u8; N] {
    let mut bytes = [0; N];
    getrandom::fill(&mut bytes).expect("the system's random numbers");
    bytes
}

/// A new key or session: 256 random bits.
pub fn key() -> String {
    BASE64URL_NOPAD.encode(&random::<32>())
}

/// How a key is stored. It's random enough that a plain hash can't be reversed.
pub fn hash_key(key: &str) -> String {
    HEXLOWER.encode(&Sha256::digest(key))
}

/// Compared in full whatever matches, so the time taken says nothing.
pub fn same(a: &str, b: &str) -> bool {
    a.len() == b.len() && a.bytes().zip(b.bytes()).fold(0, |d, (a, b)| d | (a ^ b)) == 0
}

pub async fn hash_password(password: String) -> Result<String> {
    Ok(tokio::task::spawn_blocking(move || {
        let _turn = HASHING.lock().unwrap_or_else(|p| p.into_inner());
        let params = Params::new(64 * 1024, 3, 4, None).expect("argon2's settings");
        Argon2::new(Algorithm::Argon2id, Version::V0x13, params).hash_password(password.as_bytes()).expect("a hash").to_string()
    })
    .await?)
}

/// Whether the password is right; `None` for a user who doesn't exist, which is never right.
pub async fn check_password(password: String, stored: Option<String>) -> Result<bool> {
    Ok(tokio::task::spawn_blocking(move || {
        let _turn = HASHING.lock().unwrap_or_else(|p| p.into_inner());
        let hash = stored.as_deref().unwrap_or(NOBODY);
        let right = PasswordHash::new(hash).is_ok_and(|h| Argon2::default().verify_password(password.as_bytes(), &h).is_ok());
        right && stored.is_some()
    })
    .await?)
}

/// Refuses a new password that's short or in a known breach.
pub async fn check_new_password(app: &App, password: &str) -> Result<()> {
    if password.chars().count() < MIN_PASSWORD {
        return Err(refuse(400, format!("password must be at least {MIN_PASSWORD} characters")));
    }
    match breaches(app, password).await {
        0 => Ok(()),
        n => Err(refuse(400, format!("that password appears in {} known breach(es) — pick another", thousands(n)))),
    }
}

/// How many breaches list the password, from Have I Been Pwned, which is sent only the first
/// five characters of its hash. None when it can't be reached: better than refusing everyone.
async fn breaches(app: &App, password: &str) -> u64 {
    let hash = HEXUPPER.encode(&Sha1::digest(password));
    let (prefix, rest) = hash.split_at(5);
    let asked = app.http.get(format!("{}/{prefix}", app.config.breaches)).header("Add-Padding", "true");
    let Ok(answer) = asked.timeout(std::time::Duration::from_secs(3)).send().await.and_then(|r| r.error_for_status()) else {
        return 0;
    };
    let list = answer.text().await.unwrap_or_default();
    list.lines()
        .filter_map(|l| l.split_once(':'))
        .find(|(suffix, _)| *suffix == rest)
        .map_or(0, |(_, n)| n.trim().parse().unwrap_or(1))
}

fn thousands(n: u64) -> String {
    let digits = n.to_string();
    let groups: Vec<_> = digits.as_bytes().rchunks(3).rev().map(|g| std::str::from_utf8(g).expect("digits")).collect();
    groups.join(",")
}

// ---------- in logs ----------

const KEY_NAMES: [&str; 8] = ["password", "passwd", "secret", "token", "key", "authorization", "cookie", "session"];

/// A log without what looks like a password or a key: whatever follows a name such as `token=`,
/// up to a space, quote or separator, and any long run of mixed letters and digits.
pub fn blanked(log: &str) -> String {
    log.split_inclusive('\n').map(blanked_line).collect()
}

fn blanked_line(line: &str) -> String {
    let in_word = |c: char| c.is_ascii_alphanumeric() || "_-+/.~".contains(c);
    let (mut out, mut rest, mut named) = (String::new(), line, false);
    while !rest.is_empty() {
        let gap = rest.find(in_word).unwrap_or(rest.len());
        let (between, after) = rest.split_at(gap);
        let word = &after[..after.find(|c| !in_word(c)).unwrap_or(after.len())];
        let name = word.to_lowercase();
        let scheme = ["bearer", "basic"].contains(&name.as_str());
        let given = named && !scheme && !between.contains([',', ';', '&', '\n']);
        let ends = |c: char| c.is_whitespace() || "\"'&,;".contains(c);
        let length = if given { after.find(ends).unwrap_or(after.len()) } else { word.len() };
        let (word, after) = after.split_at(length);
        out.push_str(between);
        out.push_str(if !word.is_empty() && (given || looks_random(word)) { "…" } else { word });
        named = scheme
            || KEY_NAMES.iter().any(|k| name.ends_with(k)) && after.trim_start_matches(['"', '\'', ' ']).starts_with([':', '=']);
        rest = after;
    }
    out
}

fn looks_random(word: &str) -> bool {
    word.split(['/', '.']).any(|part| {
        let digits = part.bytes().filter(u8::is_ascii_digit).count();
        part.len() >= 24 && digits >= 3 && part.len() - digits >= 3
    })
}

// ---------- authenticator codes ----------

pub fn totp_secret() -> String {
    BASE32_NOPAD.encode(&random::<20>())
}

/// Whether it's the authenticator's code now, or the one before or after.
pub fn check_totp(secret: &str, code: &str, unix: i64) -> bool {
    let code: String = code.chars().filter(|c| !c.is_whitespace()).collect();
    let Ok(secret) = BASE32_NOPAD.decode(secret.as_bytes()) else { return false };
    (-1..=1).fold(false, |found, step| found | same(&totp(&secret, unix / 30 + step), &code))
}

#[cfg(test)]
pub fn totp_now(secret: &str) -> String {
    totp(&BASE32_NOPAD.decode(secret.as_bytes()).unwrap(), crate::stamp::Stamp::now().0.timestamp() / 30)
}

fn totp(secret: &[u8], step: i64) -> String {
    let mut mac = Hmac::<Sha1>::new_from_slice(secret).expect("any length of key");
    mac.update(&step.to_be_bytes());
    let digest = mac.finalize().into_bytes();
    let at = usize::from(digest[19] & 15);
    let number = u32::from_be_bytes(digest[at..at + 4].try_into().expect("four bytes")) & 0x7fff_ffff;
    format!("{:06}", number % 1_000_000)
}

/// Ten one-time codes, for when the authenticator is lost.
pub fn recovery_codes() -> Vec<String> {
    let code = || {
        let hex = HEXLOWER.encode(&random::<8>());
        [&hex[..4], &hex[4..8], &hex[8..12], &hex[12..]].join("-")
    };
    (0..10).map(|_| code()).collect()
}

/// How a recovery code is stored: however it's typed, with or without dashes and capitals.
pub fn hash_recovery(code: &str) -> String {
    hash_key(&code.chars().filter(char::is_ascii_alphanumeric).collect::<String>().to_ascii_lowercase())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn codes_follow_the_standard() {
        let secret = BASE32_NOPAD.encode(b"12345678901234567890");
        assert_eq!(totp(b"12345678901234567890", 59 / 30), "287082");
        assert_eq!(totp(b"12345678901234567890", 1_234_567_890 / 30), "005924");
        assert!(check_totp(&secret, "287 082", 59) && check_totp(&secret, "287082", 89));
        assert!(!check_totp(&secret, "287082", 120) && !check_totp(&secret, "", 59));
    }

    #[test]
    fn a_recovery_code_can_be_typed_loosely() {
        let code = &recovery_codes()[0];
        assert_eq!(hash_recovery(code), hash_recovery(&format!(" {} ", code.replace('-', " ").to_uppercase())));
    }

    #[test]
    fn logs_lose_their_secrets_and_little_else() {
        let k = "sk4fQ9zLr27XbT0aVnE81mHcYw";
        for (line, left) in [
            (format!("GET /api?token={k}&page=2 200"), "GET /api?token=…&page=2 200"),
            ("password: hunt!er@2 ok".into(), "password: … ok"),
            (r#"{"api_key": "abc", "user": "sam"}"#.into(), r#"{"api_key": "…", "user": "sam"}"#),
            ("Authorization: Bearer abc".into(), "Authorization: Bearer …"),
            (format!("sent {k} on"), "sent … on"),
        ] {
            assert_eq!(blanked(&line), left);
        }
        let plain = "2026-12-25T02:39:01.123456789Z GET /library/books/123/cover.jpg 200\nthe key doesn't fit\n";
        assert_eq!(blanked(plain), plain);
    }

    #[test]
    fn counts_read_easily() {
        assert_eq!((thousands(7), thousands(1234), thousands(12_345_678)), ("7".into(), "1,234".into(), "12,345,678".into()));
    }

    #[test]
    fn the_stand_in_hash_is_a_real_one() {
        assert!(PasswordHash::new(NOBODY).is_ok());
    }

    #[tokio::test]
    async fn passwords_hashed_before_the_rewrite_still_work() {
        let old = include_str!("../tests/argon2-cffi.txt").trim().to_string();
        assert!(check_password("hunter2-secret".into(), Some(old.clone())).await.unwrap());
        assert!(!check_password("hunter3-secret".into(), Some(old)).await.unwrap());
        assert!(!check_password("hunter2-secret".into(), None).await.unwrap());
        let new = hash_password("hunter2-secret".into()).await.unwrap();
        assert!(new.starts_with("$argon2id$v=19$m=65536,t=3,p=4$"));
        assert!(check_password("hunter2-secret".into(), Some(new)).await.unwrap());
    }
}
