//! The other devices on the network. Each runs device/reporter.py, which posts a report every
//! minute with a key of its own; the dashboard never connects to one.

use std::sync::Arc;

use axum::extract::{Path, State};
use axum::http::header;
use axum::response::IntoResponse;
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use chrono::TimeDelta;
use rusqlite::params;
use serde::{Deserialize, Serialize};
use serde_json::json;

use super::{Body, Ctx, done};
use crate::App;
use crate::auth::{Admin, Device};
use crate::docker::State as ServiceState;
use crate::error::{Result, refuse};
use crate::secrets::{hash_key, key};
use crate::stamp::Stamp;
use crate::uptime::record;

/// Reports come every minute; this many without one and it's offline.
const OFFLINE_MINUTES: i64 = 3;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/devices", get(list).post(add))
        .route("/devices/{id}", delete(remove))
        .route("/devices/report", post(report))
        .route("/devices/reporter.py", get(reporter))
}

/// The script a new device runs. It holds no secrets, so anyone may read it.
async fn reporter() -> impl IntoResponse {
    ([(header::CONTENT_TYPE, "text/plain; charset=utf-8")], include_str!("../../device/reporter.py"))
}

#[derive(Default, Deserialize, Serialize)]
#[serde(default)]
struct Metrics {
    cpu_percent: Option<f64>,
    memory_used: Option<f64>,
    memory_total: Option<f64>,
    disk_used: Option<f64>,
    disk_total: Option<f64>,
    cpu_temp_c: Option<f64>,
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
enum Health {
    Up,
    Degraded,
    Down,
}

#[derive(Deserialize, Serialize)]
struct Service {
    name: String,
    state: Health,
}

#[derive(Deserialize, Serialize)]
struct ModelServer {
    name: String,
    state: Health,
    tokens_per_second: Option<f64>,
}

/// What a device last said, as it's kept and shown.
#[derive(Default, Deserialize, Serialize)]
#[serde(default)]
struct Latest {
    metrics: Metrics,
    services: Vec<Service>,
    models: Vec<ModelServer>,
}

/// One model's calls in one hour: totals, so sending them twice is harmless.
#[derive(Deserialize)]
struct Hour {
    model: String,
    hour: Stamp,
    calls: u32,
    input: u32,
    cached: u32,
    output: u32,
}

#[derive(Deserialize)]
struct Report {
    #[serde(flatten)]
    latest: Latest,
    #[serde(default)]
    usage: Vec<Hour>,
}

#[derive(Serialize)]
struct Shown {
    id: i64,
    name: String,
    last_seen: Option<Stamp>,
    online: bool,
    #[serde(flatten)]
    latest: Latest,
}

async fn list(State(app): Ctx, _: Admin) -> Result<impl IntoResponse> {
    let devices = app.db.all("SELECT id, name, last_seen, report FROM devices ORDER BY created_at", [], |r| {
        let last_seen: Option<Stamp> = r.get(2)?;
        Ok(Shown {
            id: r.get(0)?,
            name: r.get(1)?,
            online: last_seen.is_some_and(|s| s.ago() < TimeDelta::minutes(OFFLINE_MINUTES)),
            last_seen,
            latest: serde_json::from_str(&r.get::<_, String>(3)?).unwrap_or_default(),
        })
    })?;
    Ok(Json(devices))
}

#[derive(Deserialize)]
struct New {
    name: String,
}

/// The key is in this answer and nowhere else: only its hash is kept.
async fn add(State(app): Ctx, _: Admin, Body(new): Body<New>) -> Result<impl IntoResponse> {
    let name = new.name.trim();
    if name.is_empty() || name.chars().count() > 60 || name.contains('/') {
        return Err(refuse(400, "A name is 1 to 60 letters, without a slash."));
    }
    let key = key();
    let added = app.db.run(
        "INSERT INTO devices (name, key_hash, created_at, report) VALUES (?, ?, ?, '{}') ON CONFLICT (name) DO NOTHING",
        params![name, hash_key(&key), Stamp::now()],
    )?;
    if added == 0 {
        Err(refuse(409, "There's already a device with that name."))
    } else {
        Ok(Json(json!({"name": name, "key": key})))
    }
}

/// Forgets a device, its key and its history.
async fn remove(State(app): Ctx, _: Admin, Path(id): Path<i64>) -> Result<impl IntoResponse> {
    let name: Option<String> = app.db.get("SELECT name FROM devices WHERE id = ?", [id], |r| r.get(0))?;
    let prefix = format!("{}/", name.ok_or_else(|| refuse(404, "No such device."))?);
    app.db.run("DELETE FROM uptime_hours WHERE substr(name, 1, length(?1)) = ?1", [prefix])?;
    app.db.run("DELETE FROM devices WHERE id = ?", [id])?;
    Ok(done())
}

async fn report(State(app): Ctx, device: Device, Body(report): Body<Report>) -> Result<impl IntoResponse> {
    let now = Stamp::now();
    let latest = serde_json::to_string(&report.latest)?;
    app.db.run("UPDATE devices SET last_seen = ?, report = ? WHERE id = ?", params![now, latest, device.id])?;
    {
        let mut db = app.db.lock();
        let change = db.transaction()?;
        for h in &report.usage {
            change
                .prepare_cached("INSERT OR REPLACE INTO model_hours (device_id, model, hour, calls, input, cached, output) VALUES (?, ?, ?, ?, ?, ?, ?)")?
                .execute(params![device.id, h.model, h.hour.hour(), h.calls, h.input, h.cached, h.output])?;
        }
        change.commit()?;
    }
    let services: Vec<_> = report.latest.services.iter().map(|s| (format!("{}/{}", device.name, s.name), s.state)).collect();
    let state = |s: Health| match s {
        Health::Up => ServiceState::Up,
        Health::Degraded => ServiceState::Degraded,
        Health::Down => ServiceState::Down,
    };
    record(&app, services.iter().map(|(name, s)| (name.as_str(), state(*s))), now)?;
    Ok(done())
}
