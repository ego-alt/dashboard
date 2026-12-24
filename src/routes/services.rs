//! The Services page: a tile for each container that asks for one with `homehub.*` labels
//! (docs/APPS.md), its icon, and the uptime strips.

use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use axum::extract::{Path, Query, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use axum::{Json, Router};
use futures_util::future::join_all;
use serde::{Deserialize, Serialize};
use serde_json::json;

use super::Ctx;
use crate::App;
use crate::auth::SignedIn;
use crate::docker::Container;
use crate::error::{Result, refuse};
use crate::manifest::{valid_colour, valid_name};
use crate::stamp::Stamp;
use crate::uptime::strips;

pub fn routes() -> Router<Arc<App>> {
    Router::new().route("/services", get(list)).route("/services/{name}/icon.svg", get(icon)).route("/uptime", get(uptime))
}

#[derive(Clone, Serialize)]
pub struct Tile {
    /// The container's name.
    name: String,
    title: String,
    route: String,
    icon: Option<String>,
    icon_url: Option<String>,
    description: Option<String>,
    accent: Option<String>,
    state: serde_json::Value,
    since: Option<String>,
}

/// The tiles as last read, for when Docker doesn't answer: their links still work.
#[derive(Default)]
pub struct LastSeen(Mutex<Vec<Tile>>);

/// An added app's own icon, which the deploy script copies out of its repo.
fn icon_path(app: &App, name: &str) -> Option<PathBuf> {
    let path = app.config.deploy.join(format!("generated/icons/{name}.svg"));
    (valid_name(name) && path.is_file()).then_some(path)
}

async fn tile(app: &App, c: &Container) -> Option<Tile> {
    let label = |key: &str| c.label(key).map(str::to_string);
    Some(Tile {
        name: c.name().into(),
        title: label("name").unwrap_or_else(|| c.name().into()),
        route: label("route")?,
        icon: label("icon"),
        icon_url: icon_path(app, c.name()).map(|_| format!("/services/{}/icon.svg", c.name())),
        description: label("description"),
        accent: label("accent").filter(|a| valid_colour(a)),
        state: json!(c.state()),
        since: app.docker.history(c).await.since,
    })
}

async fn list(State(app): Ctx, _: SignedIn) -> Response {
    let last = &app.last_seen.0;
    let Ok(containers) = app.docker.list().await else {
        let mut tiles = last.lock().unwrap_or_else(|p| p.into_inner()).clone();
        for tile in &mut tiles {
            (tile.state, tile.since) = (json!("unknown"), None);
        }
        return (StatusCode::SERVICE_UNAVAILABLE, Json(json!({"detail": "can't reach Docker", "services": tiles})))
            .into_response();
    };
    let mut tiles: Vec<_> =
        join_all(containers.iter().filter(|c| c.on_services()).map(|c| tile(&app, c))).await.into_iter().flatten().collect();
    tiles.sort_by_key(|t| t.title.to_lowercase());
    last.lock().unwrap_or_else(|p| p.into_inner()).clone_from(&tiles);
    Json(tiles).into_response()
}

async fn icon(State(app): Ctx, _: SignedIn, Path(name): Path<String>) -> Result<Response> {
    icon_path(&app, &name).and_then(|p| super::icon(&p)).ok_or_else(|| refuse(404, "No icon."))
}

#[derive(Deserialize)]
struct Period {
    #[serde(default = "one")]
    days: i64,
    #[serde(default)]
    tz: i64,
}

fn one() -> i64 {
    1
}

async fn uptime(State(app): Ctx, _: SignedIn, Query(period): Query<Period>) -> Result<impl IntoResponse> {
    Ok(Json(strips(&app, period.days.clamp(1, 90), period.tz.clamp(-1440, 1440), Stamp::now())?))
}
