//! Two-factor sign-in with an authenticator app, and the one-time codes for when it's lost.

use std::sync::Arc;

use axum::extract::State;
use axum::response::IntoResponse;
use axum::routing::post;
use axum::{Json, Router};
use qrcode::QrCode;
use qrcode::render::svg;
use rusqlite::params;
use serde::Deserialize;
use serde_json::json;

use super::account::note;
use super::{Ctx, Fields, done};
use crate::App;
use crate::auth::{Pending, SignedIn, TwoFactor, User, Visitor, finish_session};
use crate::error::{Error, Result, refuse};
use crate::secrets::{check_totp, hash_recovery, recovery_codes, totp_secret};
use crate::stamp::Stamp;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/auth/totp/setup", post(setup))
        .route("/auth/totp/enable", post(enable))
        .route("/auth/totp/disable", post(disable))
        .route("/auth/totp/recovery-codes", post(new_codes))
        .route("/auth/totp/verify", post(verify))
}

#[derive(Deserialize)]
struct Code {
    code: String,
}

fn bad_code() -> Error {
    refuse(400, "bad code")
}

fn from_authenticator(user: &User, code: &str) -> bool {
    user.totp_secret.as_deref().is_some_and(|s| check_totp(s, code, Stamp::now().0.timestamp()))
}

/// Uses up a recovery code, if it's one of the user's.
fn spend_recovery(app: &App, user: &User, code: &str) -> Result<bool> {
    let (mut left, hash) = (user.recovery(), hash_recovery(code));
    let had = left.len();
    left.retain(|c| *c != hash);
    if left.len() == had {
        return Ok(false);
    }
    // Only if the codes are still as they were read, so one code can't be spent twice at once.
    let changed = app.db.run(
        "UPDATE users SET totp_recovery_codes = ? WHERE id = ? AND totp_recovery_codes = ?",
        params![serde_json::to_string(&left)?, user.id, user.recovery_codes],
    )?;
    Ok(changed == 1)
}

/// Sets new recovery codes, turning two-factor on if it wasn't. They're shown this once.
fn give_codes(app: &App, user: &User) -> Result<Json<serde_json::Value>> {
    let codes = recovery_codes();
    let hashes: Vec<_> = codes.iter().map(|c| hash_recovery(c)).collect();
    app.db.run(
        "UPDATE users SET totp_enabled = 1, totp_recovery_codes = ? WHERE id = ?",
        params![serde_json::to_string(&hashes)?, user.id],
    )?;
    Ok(Json(json!({"ok": true, "recovery_codes": codes})))
}

pub fn turn_off(app: &App, user: i64) -> Result<()> {
    app.db.run("UPDATE users SET totp_secret = NULL, totp_enabled = 0, totp_recovery_codes = NULL WHERE id = ?", [user])?;
    Ok(())
}

/// A new secret to scan. Nothing asks for a code until /enable has seen one, so it can be left unfinished.
async fn setup(State(app): Ctx, user: SignedIn) -> Result<impl IntoResponse> {
    if user.two_factor() == TwoFactor::On {
        return Err(refuse(409, "2FA already enabled"));
    }
    let secret = totp_secret();
    app.db.run(
        "UPDATE users SET totp_secret = ?, totp_enabled = 0, totp_recovery_codes = NULL WHERE id = ?",
        params![secret, user.id],
    )?;
    let name =
        reqwest::Url::parse_with_params("otpauth://totp/", [("u", &user.username)]).map_err(|_| refuse(500, "no address"))?;
    let name = name.query().unwrap_or("u=").trim_start_matches("u=").replace('+', "%20");
    let uri = format!("otpauth://totp/Home%20Dashboard:{name}?secret={secret}&issuer=Home%20Dashboard");
    let qr = QrCode::new(&uri).map_err(|_| refuse(500, "couldn't draw the code"))?;
    let qr_svg = qr.render::<svg::Color>().min_dimensions(200, 200).build();
    Ok(Json(json!({"secret": secret, "uri": uri, "qr_svg": qr_svg})))
}

async fn enable(State(app): Ctx, visitor: Visitor, user: SignedIn, Fields(form): Fields<Code>) -> Result<impl IntoResponse> {
    app.limit.guess(visitor.ip, "code")?;
    match user.two_factor() {
        TwoFactor::On => Err(refuse(409, "2FA already enabled")),
        TwoFactor::SettingUp if from_authenticator(&user, &form.code) => give_codes(&app, &user),
        _ => Err(bad_code()),
    }
}

async fn disable(State(app): Ctx, visitor: Visitor, user: SignedIn, Fields(form): Fields<Code>) -> Result<impl IntoResponse> {
    app.limit.guess(visitor.ip, "code")?;
    if user.two_factor() != TwoFactor::On {
        return Err(refuse(409, "2FA not enabled"));
    }
    if !from_authenticator(&user, &form.code) && !spend_recovery(&app, &user, &form.code)? {
        return Err(bad_code());
    }
    turn_off(&app, user.id)?;
    Ok(done())
}

/// Replaces the recovery codes. It takes the authenticator, so a borrowed session can't.
async fn new_codes(State(app): Ctx, visitor: Visitor, user: SignedIn, Fields(form): Fields<Code>) -> Result<impl IntoResponse> {
    app.limit.guess(visitor.ip, "code")?;
    if user.two_factor() != TwoFactor::On {
        return Err(refuse(409, "2FA not enabled"));
    }
    if !from_authenticator(&user, &form.code) {
        return Err(bad_code());
    }
    give_codes(&app, &user)
}

/// The second step of signing in.
async fn verify(
    State(app): Ctx,
    visitor: Visitor,
    Pending(session): Pending,
    Fields(form): Fields<Code>,
) -> Result<impl IntoResponse> {
    app.limit.guess(visitor.ip, "code")?;
    let user = &session.user;
    let how = if from_authenticator(user, &form.code) {
        "totp-totp"
    } else if spend_recovery(&app, user, &form.code)? {
        "totp-recovery"
    } else {
        note(&app, &user.username, Some(user.id), false, Some("bad-totp"), &visitor)?;
        return Err(refuse(401, "bad code"));
    };
    finish_session(&app, &session)?;
    note(&app, &user.username, Some(user.id), true, Some(how), &visitor)?;
    Ok(Json(json!({"ok": true, "username": user.username})))
}
