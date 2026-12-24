//! One read-only summary of the stack, for assistants (the MCP server's homehub_status).

use std::collections::BTreeMap;
use std::sync::Arc;

use axum::extract::State;
use axum::response::IntoResponse;
use axum::routing::get;
use axum::{Json, Router};
use serde_json::json;

use super::{Ctx, backups, deploy};
use crate::App;
use crate::auth::Reader;
use crate::error::Result;
use crate::stamp::Stamp;
use crate::uptime::strips;

pub fn routes() -> Router<Arc<App>> {
    Router::new().route("/stack/status", get(status))
}

async fn status(State(app): Ctx, _: Reader) -> Result<impl IntoResponse> {
    let uptime = strips(&app, 1, 0, Stamp::now())?.services;
    Ok(Json(json!({
        "apps": deploy::rows(&app).await,
        "github_problem": app.github.problem(),
        "uptime_24h": uptime.into_iter().map(|(name, strip)| (name, strip.pct)).collect::<BTreeMap<_, _>>(),
        "backup": backups::read(&app)?,
        "system": app.system.read(),
    })))
}
