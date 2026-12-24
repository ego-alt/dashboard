//! API tokens: long-lived keys for the phone apps, which can't hold a session.

use std::sync::Arc;

use axum::extract::{Path, State};
use axum::response::IntoResponse;
use axum::routing::{delete, get};
use axum::{Json, Router};
use rusqlite::params;
use serde::{Deserialize, Serialize};
use serde_json::json;

use super::{Ctx, Fields, done};
use crate::App;
use crate::auth::SignedIn;
use crate::error::{Result, refuse};
use crate::secrets::{hash_key, key};
use crate::stamp::Stamp;

pub fn routes() -> Router<Arc<App>> {
    Router::new().route("/auth/tokens", get(list).post(create)).route("/auth/tokens/{id}", delete(remove))
}

#[derive(Serialize)]
struct Token {
    id: i64,
    name: String,
    /// Its first letters, to tell tokens apart.
    prefix: String,
    created_at: Stamp,
    last_used_at: Option<Stamp>,
}

async fn list(State(app): Ctx, user: SignedIn) -> Result<impl IntoResponse> {
    let tokens = app.db.all(
        "SELECT id, name, prefix, created_at, last_used_at FROM api_tokens WHERE user_id = ? ORDER BY created_at DESC",
        [user.id],
        |r| Ok(Token { id: r.get(0)?, name: r.get(1)?, prefix: r.get(2)?, created_at: r.get(3)?, last_used_at: r.get(4)? }),
    )?;
    Ok(Json(tokens))
}

#[derive(Deserialize)]
struct New {
    name: String,
}

/// The token is in this answer and nowhere else: only its hash is kept.
async fn create(State(app): Ctx, user: SignedIn, Fields(form): Fields<New>) -> Result<impl IntoResponse> {
    let token = key();
    let name: String = form.name.trim().chars().take(120).collect();
    let name = if name.is_empty() { "API token" } else { &name };
    app.db.run(
        "INSERT INTO api_tokens (user_id, token_hash, prefix, name, created_at) VALUES (?, ?, ?, ?, ?)",
        params![user.id, hash_key(&token), &token[..8], name, Stamp::now()],
    )?;
    Ok(Json(json!({"ok": true, "token": token})))
}

async fn remove(State(app): Ctx, user: SignedIn, Path(id): Path<i64>) -> Result<impl IntoResponse> {
    match app.db.run("DELETE FROM api_tokens WHERE id = ? AND user_id = ?", [id, user.id])? {
        0 => Err(refuse(404, "not found")),
        _ => Ok(done()),
    }
}
