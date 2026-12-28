//! Who is asking. A handler says who it's for by what it takes: `SignedIn`, `Admin`,
//! `Holder` (signed in, or with an API token), `Pending`, `Device` or `Reporter`.

use std::net::{IpAddr, Ipv4Addr, SocketAddr};
use std::ops::Deref;
use std::sync::Arc;

use axum::extract::{ConnectInfo, FromRequestParts};
use axum::http::request::Parts;
use axum::http::{HeaderMap, HeaderValue, header};
use chrono::TimeDelta;
use rusqlite::{Row, params};

use crate::App;
use crate::error::{Error, Result, refuse};
use crate::secrets::{hash_key, key, same};
use crate::stamp::Stamp;

const SESSION_DAYS: i64 = 14;
/// How long the second step of signing in may take.
const PENDING_MINUTES: i64 = 5;

pub struct User {
    pub id: i64,
    pub username: String,
    pub display_name: Option<String>,
    pub password_hash: String,
    pub is_admin: bool,
    pub created_at: Stamp,
    pub last_login_at: Option<Stamp>,
    pub totp_secret: Option<String>,
    pub totp_enabled: bool,
    pub recovery_codes: Option<String>,
}

/// Two-factor sign-in: off, a secret waiting for its first code, or on.
#[derive(PartialEq)]
pub enum TwoFactor {
    Off,
    SettingUp,
    On,
}

const USER: &str = "u.id, u.username, u.display_name, u.password_hash, u.is_admin, u.created_at, u.last_login_at, \
                    u.totp_secret, u.totp_enabled, u.totp_recovery_codes";

impl User {
    fn read(r: &Row) -> rusqlite::Result<Self> {
        Ok(Self {
            id: r.get(0)?,
            username: r.get(1)?,
            display_name: r.get(2)?,
            password_hash: r.get(3)?,
            is_admin: r.get(4)?,
            created_at: r.get(5)?,
            last_login_at: r.get(6)?,
            totp_secret: r.get(7)?,
            totp_enabled: r.get(8)?,
            recovery_codes: r.get(9)?,
        })
    }

    pub fn named(app: &App, username: &str) -> Result<Option<Self>> {
        Ok(app.db.get(&format!("SELECT {USER} FROM users u WHERE u.username = ?"), [username], Self::read)?)
    }

    pub fn by_id(app: &App, id: i64) -> Result<Self> {
        let user = app.db.get(&format!("SELECT {USER} FROM users u WHERE u.id = ?"), [id], Self::read)?;
        user.ok_or_else(|| refuse(404, "no such user"))
    }

    pub fn everyone(app: &App) -> Result<Vec<Self>> {
        Ok(app.db.all(&format!("SELECT {USER} FROM users u ORDER BY u.id"), [], Self::read)?)
    }

    pub fn two_factor(&self) -> TwoFactor {
        match (&self.totp_secret, self.totp_enabled) {
            (None, _) => TwoFactor::Off,
            (Some(_), false) => TwoFactor::SettingUp,
            (Some(_), true) => TwoFactor::On,
        }
    }

    /// The hashes of the recovery codes not used yet.
    pub fn recovery(&self) -> Vec<String> {
        self.recovery_codes.as_deref().and_then(|c| serde_json::from_str(c).ok()).unwrap_or_default()
    }
}

// ---------- sessions ----------

pub struct Session {
    pub token: String,
    pub user: User,
}

/// Starts a session and returns its cookie. A pending one can only finish signing in.
pub fn start_session(app: &App, user: &User, visitor: &Visitor, pending: bool) -> Result<HeaderValue> {
    let (token, now) = (key(), Stamp::now());
    let lasts = if pending { TimeDelta::minutes(PENDING_MINUTES) } else { TimeDelta::days(SESSION_DAYS) };
    app.db.run(
        "INSERT INTO user_sessions (token, user_id, created_at, expires_at, ip, user_agent, mfa_pending) VALUES (?, ?, ?, ?, ?, ?, ?)",
        params![token, user.id, now, now + lasts, visitor.ip.to_string(), visitor.agent, pending],
    )?;
    if !pending {
        app.db.run("UPDATE users SET last_login_at = ? WHERE id = ?", params![now, user.id])?;
    }
    Ok(cookie(&token, SESSION_DAYS * 86_400, visitor.https))
}

/// The second step is done: a pending session becomes a full one.
pub fn finish_session(app: &App, session: &Session) -> Result<()> {
    let now = Stamp::now();
    app.db.run(
        "UPDATE user_sessions SET mfa_pending = 0, expires_at = ? WHERE token = ?",
        params![now + TimeDelta::days(SESSION_DAYS), session.token],
    )?;
    app.db.run("UPDATE users SET last_login_at = ? WHERE id = ?", params![now, session.user.id])?;
    Ok(())
}

/// Ends a user's sessions, except the one kept. How many ended.
pub fn end_sessions(app: &App, user: i64, keep: &str) -> Result<usize> {
    Ok(app.db.run("DELETE FROM user_sessions WHERE user_id = ? AND token != ?", params![user, keep])?)
}

pub fn cookie(token: &str, seconds: i64, https: bool) -> HeaderValue {
    let secure = if https { "; Secure" } else { "" };
    let text = format!("session={token}; HttpOnly; Max-Age={seconds}; Path=/; SameSite=strict{secure}");
    HeaderValue::from_str(&text).expect("a cookie")
}

pub fn session_token(headers: &HeaderMap) -> Option<&str> {
    let cookies = headers.get_all(header::COOKIE).iter().filter_map(|v| v.to_str().ok()).flat_map(|v| v.split(';'));
    cookies.filter_map(|c| c.trim().strip_prefix("session=")).find(|t| !t.is_empty())
}

/// The session behind the cookie. A session in use is kept going, writing at most every few minutes.
fn session(app: &App, headers: &HeaderMap, pending: bool) -> Result<Option<Session>> {
    let Some(token) = session_token(headers) else { return Ok(None) };
    let now = Stamp::now();
    let sql = format!(
        "SELECT {USER}, s.expires_at, s.last_seen_at FROM user_sessions s JOIN users u ON u.id = s.user_id
         WHERE s.token = ? AND s.expires_at > ? AND s.mfa_pending = ?"
    );
    let read = |r: &Row| Ok((User::read(r)?, r.get::<_, Stamp>(10)?, r.get::<_, Option<Stamp>>(11)?));
    let Some((user, expires, seen)) = app.db.get(&sql, params![token, now, pending], read)? else { return Ok(None) };
    if !pending && seen.is_none_or(|s| now - TimeDelta::minutes(5) >= s) {
        let half_gone = expires < now + TimeDelta::days(SESSION_DAYS / 2);
        let expires = if half_gone { now + TimeDelta::days(SESSION_DAYS) } else { expires };
        app.db.run("UPDATE user_sessions SET last_seen_at = ?, expires_at = ? WHERE token = ?", params![now, expires, token])?;
    }
    Ok(Some(Session { token: token.into(), user }))
}

// ---------- keys ----------

fn bearer(headers: &HeaderMap) -> Option<&str> {
    let (scheme, key) = headers.get(header::AUTHORIZATION)?.to_str().ok()?.split_once(' ')?;
    scheme.eq_ignore_ascii_case("bearer").then(|| key.trim()).filter(|k| !k.is_empty())
}

fn token_user(app: &App, headers: &HeaderMap) -> Result<Option<User>> {
    let Some(key) = bearer(headers) else { return Ok(None) };
    let sql =
        format!("SELECT {USER}, t.id, t.last_used_at FROM api_tokens t JOIN users u ON u.id = t.user_id WHERE t.token_hash = ?");
    let read = |r: &Row| Ok((User::read(r)?, r.get::<_, i64>(10)?, r.get::<_, Option<Stamp>>(11)?));
    let Some((user, id, used)) = app.db.get(&sql, [hash_key(key)], read)? else { return Ok(None) };
    let now = Stamp::now();
    if used.is_none_or(|u| now - TimeDelta::minutes(1) >= u) {
        app.db.run("UPDATE api_tokens SET last_used_at = ? WHERE id = ?", params![now, id])?;
    }
    Ok(Some(user))
}

/// Whether one of the stack's own containers is asking. With no secret set, none is believed.
fn internal(app: &App, headers: &HeaderMap) -> bool {
    let sent = headers.get("x-internal-auth").and_then(|v| v.to_str().ok()).unwrap_or("");
    !app.config.internal_secret.is_empty() && same(sent, &app.config.internal_secret)
}

// ---------- what a handler takes ----------

/// Anyone at all: where they are and what with, for the sign-in history.
pub struct Visitor {
    pub ip: IpAddr,
    pub agent: Option<String>,
    pub https: bool,
}

/// Signed in, with the session's own token.
pub struct SignedIn(pub Session);
pub struct Admin(pub User);
/// Signed in, or holding an API token: nginx's check, and a phone app updating itself.
pub struct Holder(pub User);
/// An admin by session or token, or the MCP container on an admin's behalf. Only for reading.
pub struct Reader;
/// The first step of signing in is done, the second isn't.
pub struct Pending(pub Session);
/// A device that reports itself, by its own key, which opens nothing else.
pub struct Device {
    pub id: i64,
    pub name: String,
}
/// Something that calls models: one of the stack's apps, or an app on a device.
pub struct Caller;
/// One of the stack's own containers, by the shared secret.
pub struct Stack;

impl Deref for SignedIn {
    type Target = User;
    fn deref(&self) -> &User {
        &self.0.user
    }
}

type Asked = Arc<App>;

fn signed_out() -> Error {
    refuse(401, "not authenticated")
}

fn admins_only(user: User) -> Result<User> {
    if user.is_admin { Ok(user) } else { Err(refuse(403, "admin only")) }
}

impl FromRequestParts<Asked> for Visitor {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, _: &Asked) -> Result<Self> {
        let text = |name: &str| parts.headers.get(name).and_then(|v| v.to_str().ok());
        Ok(Self {
            ip: parts.extensions.get::<ConnectInfo<SocketAddr>>().map_or(IpAddr::V4(Ipv4Addr::LOCALHOST), |c| c.0.ip()),
            agent: text("user-agent").map(|a| a.chars().take(255).collect()),
            https: text("x-forwarded-proto") == Some("https"),
        })
    }
}

impl FromRequestParts<Asked> for SignedIn {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, app: &Asked) -> Result<Self> {
        session(app, &parts.headers, false)?.map(Self).ok_or_else(signed_out)
    }
}

impl FromRequestParts<Asked> for Admin {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, app: &Asked) -> Result<Self> {
        let session = session(app, &parts.headers, false)?.ok_or_else(signed_out)?;
        admins_only(session.user).map(Self)
    }
}

fn holder(app: &App, headers: &HeaderMap) -> Result<Option<User>> {
    match session(app, headers, false)? {
        Some(session) => Ok(Some(session.user)),
        None => token_user(app, headers),
    }
}

impl FromRequestParts<Asked> for Holder {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, app: &Asked) -> Result<Self> {
        holder(app, &parts.headers)?.map(Self).ok_or_else(signed_out)
    }
}

impl FromRequestParts<Asked> for Reader {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, app: &Asked) -> Result<Self> {
        let mut user = holder(app, &parts.headers)?;
        if user.is_none() && internal(app, &parts.headers) {
            let name = parts.headers.get("x-forwarded-user").and_then(|v| v.to_str().ok()).unwrap_or("");
            user = User::named(app, name)?;
        }
        admins_only(user.ok_or_else(signed_out)?).map(|_| Self)
    }
}

impl FromRequestParts<Asked> for Pending {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, app: &Asked) -> Result<Self> {
        session(app, &parts.headers, true)?.map(Self).ok_or_else(|| refuse(401, "no pending session"))
    }
}

impl FromRequestParts<Asked> for Device {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, app: &Asked) -> Result<Self> {
        let key = hash_key(bearer(&parts.headers).unwrap_or(""));
        let read = |r: &Row| Ok(Self { id: r.get(0)?, name: r.get(1)? });
        let device = app.db.get("SELECT id, name FROM devices WHERE key_hash = ?", [key], read)?;
        device.ok_or_else(|| refuse(401, "unknown device key"))
    }
}

impl FromRequestParts<Asked> for Stack {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, app: &Asked) -> Result<Self> {
        if internal(app, &parts.headers) { Ok(Self) } else { Err(signed_out()) }
    }
}

impl FromRequestParts<Asked> for Caller {
    type Rejection = Error;
    async fn from_request_parts(parts: &mut Parts, app: &Asked) -> Result<Self> {
        if !internal(app, &parts.headers) {
            Device::from_request_parts(parts, app).await?;
        }
        Ok(Self)
    }
}
