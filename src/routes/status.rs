//! What assistants read about the stack: how it's doing, and one app's logs (the MCP server's
//! homehub_status and homehub_logs). Nothing here changes anything.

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
    let (latest, containers) = tokio::join!(deploy::newest(&app), app.docker.list());
    let (latest, containers) = (latest?, containers.unwrap_or_default());
    let uptime = strips(&app, 1, 0, Stamp::now())?.services;
    let about = |row: &mut Value, name: &str, watched: &str| {
        row["latest"] = json!(latest.get(name));
        row["uptime"] = json!(uptime.get(watched).map(|strip| strip.pct));
    };
    let mut apps = deploy::rows(&app, &containers);
    for row in &mut apps {
        let name = row["name"].as_str().unwrap_or("").to_string();
        about(row, &name, &name);
    }
    let mut devices = json!(devices::devices(&app)?);
    for device in devices.as_array_mut().into_iter().flatten() {
        let (id, name) = (device["id"].clone(), device["name"].as_str().unwrap_or("").to_string());
        for row in device["services"].as_array_mut().into_iter().flatten() {
            let service = row["name"].as_str().unwrap_or("").to_string();
            about(row, &format!("{id}/{service}"), &format!("{name}/{service}"));
        }
    }
    let helpers: Vec<Value> = containers
        .iter()
        .filter(|c| !apps.iter().any(|a| a["name"] == c.name()))
        .map(|c| json!({"name": c.name(), "state": c.state()}))
        .collect();
    Ok(Json(json!({
        "apps": apps,
        "helpers": helpers,
        "devices": devices,
        "github_problem": app.github.problem(),
        "backup": backups::read(&app)?,
        "system": app.system.read(),
    })))
}

#[derive(Deserialize)]
struct Wanted {
    app: String,
    lines: usize,
}

/// The end of one app's log, wherever it runs, without its passwords and keys.
async fn logs(State(app): Ctx, _: Reader, Query(wanted): Query<Wanted>) -> Result<impl IntoResponse> {
    let lines = wanted.lines.clamp(1, MOST_LINES);
    let name = wanted.app.trim().to_lowercase();
    let containers = app.docker.list().await.unwrap_or_default();
    let devices = devices::devices(&app)?;
    let away: Vec<_> = devices.iter().flat_map(|d| d.services().map(move |s| (d.id, s))).collect();
    let text = if let Some(c) = containers.iter().find(|c| [c.name(), c.title()].iter().any(|n| n.to_lowercase() == name)) {
        app.docker.logs(&c.id, lines as u32).await?
    } else if let Some((device, service)) = away.iter().find(|(_, s)| s.to_lowercase() == name) {
        devices::ask(&app, *device, service.to_string(), "logs").await?
    } else {
        let names: Vec<_> = containers.iter().map(|c| c.name()).chain(away.iter().map(|(_, s)| *s)).collect();
        return Err(refuse(404, format!("No app is called that. There are: {}.", names.join(", "))));
    };
    let all: Vec<_> = text.lines().collect();
    Ok(Json(json!({"logs": blanked(&all[all.len().saturating_sub(lines)..].join("\n"))})))
}
