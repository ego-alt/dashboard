//! The last backup, from the summary scripts/restic-backup.sh leaves. The dashboard has no
//! key to the backups themselves.

use std::sync::Arc;

use axum::extract::State;
use axum::response::IntoResponse;
use axum::routing::get;
use axum::{Json, Router};
use serde_json::{Value, json};

use super::{Ctx, devices};
use crate::App;
use crate::auth::Admin;
use crate::error::{Result, refuse};
use crate::uptime::seconds_since;

const HOUR: f64 = 3600.0;
/// A run still marked running after this was cut off before it could say so.
const INTERRUPTED: f64 = 6.0 * HOUR;
const STALE: f64 = 36.0 * HOUR;

pub fn routes() -> Router<Arc<App>> {
    Router::new().route("/backups/status", get(status))
}

fn state(run: &Value, age: Option<f64>) -> &'static str {
    if run["running_since"].is_string() {
        let running = seconds_since(run["running_since"].as_str());
        return if running.is_some_and(|s| s < INTERRUPTED) { "running" } else { "interrupted" };
    }
    match age {
        _ if run["ok"] != true => "failed",
        Some(age) if age <= STALE => "healthy",
        _ => "stale",
    }
}

pub fn read(app: &App) -> Result<Value> {
    let Ok(text) = std::fs::read_to_string(&app.config.backup_status) else { return Ok(json!({"available": false})) };
    let mut run: Value = serde_json::from_str(&text).map_err(|_| refuse(500, "backup status file unreadable"))?;
    let age = seconds_since(run["finished_at"].as_str());
    let (mut state, devices) = (state(&run, age), devices::sent(app)?);
    if state == "healthy" && devices.iter().any(|d| d.late) {
        state = "late";
    }
    (run["state"], run["age_seconds"], run["available"]) = (json!(state), json!(age), json!(true));
    run["devices"] = json!(devices);
    Ok(run)
}

async fn status(State(app): Ctx, _: Admin) -> Result<impl IntoResponse> {
    Ok(Json(read(&app)?))
}

#[cfg(test)]
mod tests {
    use chrono::TimeDelta;

    use super::*;
    use crate::stamp::Stamp;

    #[test]
    fn a_backup_is_in_one_state() {
        let ago = |hours: i64| (Stamp::now() - TimeDelta::hours(hours)).iso();
        let read = |run: Value| state(&run, seconds_since(run["finished_at"].as_str()));
        assert_eq!(read(json!({"ok": true, "finished_at": ago(1)})), "healthy");
        assert_eq!(read(json!({"ok": true, "finished_at": ago(72)})), "stale");
        assert_eq!(read(json!({"ok": true})), "stale");
        assert_eq!(read(json!({"ok": false, "finished_at": ago(0)})), "failed");
        assert_eq!(read(json!({"ok": false, "finished_at": ago(24), "running_since": ago(1)})), "running");
        assert_eq!(read(json!({"ok": true, "finished_at": ago(24), "running_since": ago(7)})), "interrupted");
    }
}
