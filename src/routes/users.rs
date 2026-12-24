//! Managing people, for admins.

use std::sync::Arc;

use axum::extract::{Path, State};
use axum::response::IntoResponse;
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use rusqlite::params;
use serde::Deserialize;
use serde_json::{Value, json};

use super::{Ctx, Fields, done, two_factor};
use crate::App;
use crate::auth::{Admin, SignedIn, TwoFactor, User, end_sessions};
use crate::error::{Result, refuse};
use crate::secrets::{check_new_password, hash_password};
use crate::stamp::Stamp;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/users", get(list).post(create))
        .route("/users/{id}", delete(remove))
        .route("/users/{id}/password", post(set_password))
        .route("/users/{id}/admin", post(set_admin))
        .route("/users/{id}/reset-2fa", post(reset_two_factor))
}

fn shown(u: &User) -> Value {
    json!({
        "id": u.id,
        "username": u.username,
        "display_name": u.display_name,
        "is_admin": u.is_admin,
        "totp_enabled": u.two_factor() == TwoFactor::On,
        "created_at": u.created_at,
        "last_login_at": u.last_login_at,
    })
}

async fn list(State(app): Ctx, _: Admin) -> Result<impl IntoResponse> {
    Ok(Json(User::everyone(&app)?.iter().map(shown).collect::<Vec<_>>()))
}

/// Adds someone, by the page or the command line.
pub async fn add(app: &App, username: &str, password: String, display_name: &str, is_admin: bool) -> Result<User> {
    let username = username.trim();
    if username.is_empty() {
        return Err(refuse(400, "username is required"));
    }
    if User::named(app, username)?.is_some() {
        return Err(refuse(409, "username already exists"));
    }
    check_new_password(app, &password).await?;
    let hash = hash_password(password).await?;
    let display_name = Some(display_name.trim()).filter(|n| !n.is_empty()).unwrap_or(username);
    app.db.run(
        "INSERT INTO users (username, display_name, password_hash, is_admin, created_at) VALUES (?, ?, ?, ?, ?)",
        params![username, display_name, hash, is_admin, Stamp::now()],
    )?;
    User::named(app, username)?.ok_or_else(|| refuse(500, "the user wasn't saved"))
}

#[derive(Deserialize)]
struct New {
    username: String,
    password: String,
    #[serde(default)]
    display_name: String,
    #[serde(default)]
    is_admin: bool,
}

async fn create(State(app): Ctx, _: Admin, Fields(form): Fields<New>) -> Result<impl IntoResponse> {
    let user = add(&app, &form.username, form.password, &form.display_name, form.is_admin).await?;
    Ok(Json(shown(&user)))
}

/// A new password ends the user's sessions: it's usually a lost device or a leak.
pub async fn change_password(app: &App, user: &User, password: String, keep: &str) -> Result<usize> {
    check_new_password(app, &password).await?;
    let hash = hash_password(password).await?;
    app.db.run("UPDATE users SET password_hash = ? WHERE id = ?", params![hash, user.id])?;
    end_sessions(app, user.id, keep)
}

#[derive(Deserialize)]
struct Password {
    password: String,
}

async fn set_password(
    State(app): Ctx,
    _: Admin,
    me: SignedIn,
    Path(id): Path<i64>,
    Fields(form): Fields<Password>,
) -> Result<impl IntoResponse> {
    let ended = change_password(&app, &User::by_id(&app, id)?, form.password, &me.0.token).await?;
    Ok(Json(json!({"ok": true, "sessions_ended": ended})))
}

/// Someone must stay in charge: not you, and never the last admin.
fn must_not_be_last(app: &App, me: &User, user: &User, itself: &str, last: &str) -> Result<()> {
    if user.id == me.id {
        return Err(refuse(400, itself));
    }
    let admins: Option<i64> = app.db.get("SELECT count(*) FROM users WHERE is_admin", [], |r| r.get(0))?;
    if user.is_admin && admins.unwrap_or(0) <= 1 { Err(refuse(400, last)) } else { Ok(()) }
}

#[derive(Deserialize)]
struct Role {
    is_admin: bool,
}

async fn set_admin(
    State(app): Ctx,
    Admin(me): Admin,
    Path(id): Path<i64>,
    Fields(form): Fields<Role>,
) -> Result<impl IntoResponse> {
    let user = User::by_id(&app, id)?;
    if !form.is_admin && user.is_admin {
        must_not_be_last(&app, &me, &user, "you can't demote yourself", "can't remove the last admin")?;
    }
    app.db.run("UPDATE users SET is_admin = ? WHERE id = ?", params![form.is_admin, id])?;
    Ok(Json(shown(&User::by_id(&app, id)?)))
}

/// For someone who lost their authenticator: they sign in with their password and set it up again.
async fn reset_two_factor(State(app): Ctx, _: Admin, Path(id): Path<i64>) -> Result<impl IntoResponse> {
    two_factor::turn_off(&app, User::by_id(&app, id)?.id)?;
    Ok(done())
}

/// Their sessions and tokens go with them; the sign-in history stays.
async fn remove(State(app): Ctx, Admin(me): Admin, Path(id): Path<i64>) -> Result<impl IntoResponse> {
    let user = User::by_id(&app, id)?;
    must_not_be_last(&app, &me, &user, "you can't delete yourself", "can't delete the last admin")?;
    app.db.run("DELETE FROM users WHERE id = ?", [id])?;
    Ok(done())
}
