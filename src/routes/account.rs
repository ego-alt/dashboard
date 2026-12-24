//! Signing in and out, and your own account. Also /auth/verify, which nginx asks before it
//! passes any request on to an app.

use std::sync::Arc;

use axum::extract::{Path, State};
use axum::http::{HeaderMap, header};
use axum::response::IntoResponse;
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use rusqlite::params;
use serde::{Deserialize, Serialize};
use serde_json::json;

use super::{Ctx, Fields, done};
use crate::App;
use crate::auth::{Holder, SignedIn, TwoFactor, User, Visitor, cookie, end_sessions, session_token, start_session};
use crate::error::{Result, refuse};
use crate::secrets::{check_new_password, check_password, hash_key, hash_password};
use crate::stamp::Stamp;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/login", post(login))
        .route("/logout", post(logout))
        .route("/me", get(me))
        .route("/me/password", post(change_password))
        .route("/auth/verify", get(verify))
        .route("/auth/sessions", get(sessions))
        .route("/auth/sessions/{id}", delete(end_session))
        .route("/auth/sessions/revoke-others", post(end_others))
        .route("/auth/login-events", get(sign_ins))
}

/// Notes an attempt to sign in. `why` it failed, or how it's more than a password.
pub fn note(app: &App, username: &str, user: Option<i64>, success: bool, why: Option<&str>, visitor: &Visitor) -> Result<()> {
    let name: String = username.chars().take(64).collect();
    app.db.run(
        "INSERT INTO login_events (username, user_id, success, reason, ip, user_agent, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        params![name, user, success, why, visitor.ip.to_string(), visitor.agent, Stamp::now()],
    )?;
    Ok(())
}

#[derive(Deserialize)]
struct Login {
    username: String,
    password: String,
}

async fn login(State(app): Ctx, visitor: Visitor, Fields(form): Fields<Login>) -> Result<impl IntoResponse> {
    app.limit.guess(visitor.ip, "login")?;
    let user = User::named(&app, &form.username)?;
    let right = check_password(form.password, user.as_ref().map(|u| u.password_hash.clone())).await?;
    let Some(user) = user else {
        note(&app, &form.username, None, false, Some("unknown-user"), &visitor)?;
        return Err(refuse(401, "bad credentials"));
    };
    if !right {
        note(&app, &user.username, Some(user.id), false, Some("bad-password"), &visitor)?;
        return Err(refuse(401, "bad credentials"));
    }
    let needs_code = user.two_factor() == TwoFactor::On;
    let cookie = start_session(&app, &user, &visitor, needs_code)?;
    note(&app, &user.username, Some(user.id), true, needs_code.then_some("needs-2fa"), &visitor)?;
    let answer = if needs_code { json!({"ok": true, "needs_2fa": true}) } else { json!({"ok": true, "username": user.username}) };
    Ok(([(header::SET_COOKIE, cookie)], Json(answer)))
}

async fn logout(State(app): Ctx, headers: HeaderMap) -> Result<impl IntoResponse> {
    if let Some(token) = session_token(&headers) {
        app.db.run("DELETE FROM user_sessions WHERE token = ?", [token])?;
    }
    Ok(([(header::SET_COOKIE, cookie("", 0, false))], done()))
}

async fn me(user: SignedIn) -> impl IntoResponse {
    let on = user.two_factor() == TwoFactor::On;
    Json(json!({
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "is_admin": user.is_admin,
        "totp_enabled": on,
        "totp_recovery_left": on.then(|| user.recovery().len()),
    }))
}

/// 200 and who it is, or 401.
async fn verify(Holder(user): Holder) -> impl IntoResponse {
    [("x-user", user.username)]
}

#[derive(Deserialize)]
struct NewPassword {
    current_password: String,
    new_password: String,
    sign_out_others: bool,
}

async fn change_password(
    State(app): Ctx,
    visitor: Visitor,
    user: SignedIn,
    Fields(form): Fields<NewPassword>,
) -> Result<impl IntoResponse> {
    app.limit.guess(visitor.ip, "password")?;
    // 400, not 401: that would mean the session is over.
    if !check_password(form.current_password, Some(user.password_hash.clone())).await? {
        return Err(refuse(400, "current password is wrong"));
    }
    check_new_password(&app, &form.new_password).await?;
    let hash = hash_password(form.new_password).await?;
    app.db.run("UPDATE users SET password_hash = ? WHERE id = ?", params![hash, user.id])?;
    let ended = if form.sign_out_others { end_sessions(&app, user.id, &user.0.token)? } else { 0 };
    Ok(Json(json!({"ok": true, "sessions_ended": ended})))
}

#[derive(Serialize)]
struct SessionRow {
    /// Stands for the session without giving away its cookie.
    id: String,
    current: bool,
    created_at: Stamp,
    last_seen_at: Stamp,
    ip: Option<String>,
    user_agent: Option<String>,
}

fn public_id(token: &str) -> String {
    hash_key(token)[..16].into()
}

async fn sessions(State(app): Ctx, user: SignedIn) -> Result<impl IntoResponse> {
    let rows = app.db.all(
        "SELECT token, created_at, coalesce(last_seen_at, created_at) AS seen, ip, user_agent FROM user_sessions
         WHERE user_id = ?1 AND mfa_pending = 0 AND expires_at > ?2 ORDER BY token = ?3 DESC, seen DESC",
        params![user.id, Stamp::now(), user.0.token],
        |r| {
            let token: String = r.get(0)?;
            Ok(SessionRow {
                id: public_id(&token),
                current: token == user.0.token,
                created_at: r.get(1)?,
                last_seen_at: r.get(2)?,
                ip: r.get(3)?,
                user_agent: r.get(4)?,
            })
        },
    )?;
    Ok(Json(rows))
}

async fn end_session(State(app): Ctx, user: SignedIn, Path(id): Path<String>) -> Result<impl IntoResponse> {
    if id == public_id(&user.0.token) {
        return Err(refuse(400, "use sign out to end this session"));
    }
    let tokens = app.db.all("SELECT token FROM user_sessions WHERE user_id = ?", [user.id], |r| r.get::<_, String>(0))?;
    let token = tokens.into_iter().find(|t| public_id(t) == id).ok_or_else(|| refuse(404, "no such session"))?;
    app.db.run("DELETE FROM user_sessions WHERE token = ?", [token])?;
    Ok(done())
}

async fn end_others(State(app): Ctx, user: SignedIn) -> Result<impl IntoResponse> {
    let ended = end_sessions(&app, user.id, &user.0.token)?;
    Ok(Json(json!({"ok": true, "sessions_ended": ended})))
}

#[derive(Serialize)]
struct SignIn {
    at: Stamp,
    success: bool,
    reason: Option<String>,
    ip: Option<String>,
    user_agent: Option<String>,
}

/// Your latest sign-ins, with failed attempts at your username.
async fn sign_ins(State(app): Ctx, user: SignedIn) -> Result<impl IntoResponse> {
    let rows = app.db.all(
        "SELECT at, success, reason, ip, user_agent FROM login_events WHERE username = ? ORDER BY at DESC LIMIT 10",
        [&user.username],
        |r| Ok(SignIn { at: r.get(0)?, success: r.get(1)?, reason: r.get(2)?, ip: r.get(3)?, user_agent: r.get(4)? }),
    )?;
    Ok(Json(rows))
}
