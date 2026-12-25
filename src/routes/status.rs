//! What assistants read about the stack: how it's doing, and one app's logs (the MCP server's
//! homehub_status and homehub_logs). Nothing here changes anything.

use std::collections::BTreeMap;
use std::sync::Arc;

use axum::extract::{Query, State};
use axum::response::IntoResponse;
use axum::routing::get;
use axum::{Json, Router};
use serde::Deserialize;
use serde_json::{Value, json};

use super::{Ctx, backups, deploy, devices};
use crate::App;
use crate::auth::Reader;
use crate::error::{Result, refuse};
use crate::secrets::blanked;
use crate::stamp::Stamp;
use crate::uptime::strips;

const MOST_LINES: usize = 200;

pub fn routes() -> Router<Arc<App>> {
    Router::new().route("/stack/status", get(status)).route("/stack/logs", get(logs))
}

async fn status(State(app): Ctx, _: Reader) -> Result<impl IntoResponse> {
    deploy::newest(&app).await?;
    let mut apps = deploy::rows(&app).await;
    let containers = app.docker.list().await.unwrap_or_default();
    let helpers: Vec<Value> = containers
        .iter()
        .filter(|c| !apps.iter().any(|a| a["name"] == c.name()))
        .map(|c| json!({"name": c.name(), "state": c.state()}))
        .collect();
    apps.extend(deploy::elsewhere(&app)?);
    let uptime = strips(&app, 1, 0, Stamp::now())?.services;
    Ok(Json(json!({
        "apps": apps,
        "helpers": helpers,
        "devices": devices::devices(&app)?,
        "github_problem": app.github.problem(),
        "uptime_24h": uptime.into_iter().map(|(name, strip)| (name, strip.pct)).collect::<BTreeMap<_, _>>(),
        "backup": backups::read(&app)?,
        "system": app.system.read(),
    })))
}

#[derive(Deserialize)]
struct Wanted {
    app: String,
    #[serde(default = "fifty")]
    lines: usize,
}

fn fifty() -> usize {
    50
}

/// The end of one app's log, wherever it runs, without its passwords and keys.
async fn logs(State(app): Ctx, _: Reader, Query(wanted): Query<Wanted>) -> Result<impl IntoResponse> {
    let lines = wanted.lines.clamp(1, MOST_LINES);
    let name = wanted.app.trim().to_lowercase();
    let containers = app.docker.list().await.unwrap_or_default();
    let away: Vec<_> =
        devices::devices(&app)?.iter().flat_map(|d| d.services().map(|s| (d.id, s.to_string())).collect::<Vec<_>>()).collect();
    let text = if let Some(c) = containers.iter().find(|c| [c.name(), c.title()].iter().any(|n| n.to_lowercase() == name)) {
        app.docker.logs(&c.id, lines as u32).await?
    } else if let Some((device, service)) = away.iter().find(|(_, s)| s.to_lowercase() == name) {
        devices::ask(&app, *device, service.clone(), "logs").await?
    } else {
        let names: Vec<_> = containers.iter().map(|c| c.name()).chain(away.iter().map(|(_, s)| s.as_str())).collect();
        return Err(refuse(404, format!("No app is called that. There are: {}.", names.join(", "))));
    };
    let all: Vec<_> = text.lines().collect();
    Ok(Json(json!({"logs": blanked(&all[all.len().saturating_sub(lines)..].join("\n"))})))
}
