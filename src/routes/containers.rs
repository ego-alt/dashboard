//! Monitor's containers (their state, logs, and start, stop and restart) and the Pi itself.

use std::sync::Arc;

use axum::extract::{Path, Query, State};
use axum::response::IntoResponse;
use axum::routing::{get, post};
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::json;

use super::{Ctx, done};
use crate::App;
use crate::auth::Admin;
use crate::error::{Result, refuse};

/// Stopping either would cut off the very page that asked.
const PROTECTED: &[&str] = &["dashboard", "home-nginx"];

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/containers", get(list))
        .route("/containers/{id}/{verb}", post(act))
        .route("/containers/{id}/logs", get(logs))
        .route("/stats/system", get(system))
}

/// Docker's own rule for names and ids, so neither can reach another part of its API.
fn checked(id: &str) -> Result<&str> {
    let fine = !id.is_empty() && !id.starts_with('.') && id.bytes().all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b));
    if fine { Ok(id) } else { Err(refuse(400, "not a container's name")) }
}

#[derive(Deserialize)]
struct Listing {
    #[serde(default)]
    stats: u8,
}

async fn list(State(app): Ctx, _: Admin, Query(q): Query<Listing>) -> Result<impl IntoResponse> {
    Ok(Json(app.docker.rows(q.stats != 0).await?))
}

async fn act(State(app): Ctx, _: Admin, Path((id, verb)): Path<(String, String)>) -> Result<impl IntoResponse> {
    if !["start", "stop", "restart"].contains(&verb.as_str()) {
        return Err(refuse(404, "no such action"));
    }
    // Asked by its real name, so its long id doesn't get past the list.
    let name = app.docker.name_of(checked(&id)?).await?;
    if PROTECTED.contains(&name.as_str()) {
        return Err(refuse(409, format!("refusing to {verb} '{name}': protected gateway container")));
    }
    app.docker.act(&id, &verb).await?;
    Ok(done())
}

#[derive(Deserialize)]
struct Tail {
    #[serde(default = "fifty")]
    tail: u32,
}

fn fifty() -> u32 {
    50
}

async fn logs(State(app): Ctx, _: Admin, Path(id): Path<String>, Query(q): Query<Tail>) -> Result<impl IntoResponse> {
    Ok(Json(json!({"logs": app.docker.logs(checked(&id)?, q.tail.min(2000)).await?})))
}

async fn system(State(app): Ctx, _: Admin) -> impl IntoResponse {
    Json(app.system.read())
}
