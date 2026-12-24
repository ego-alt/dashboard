//! Turning the Pi off. The dashboard can't: it leaves a request in the folder it shares with
//! the Pi, where scripts/power.sh is waiting for one.

use std::sync::Arc;

use axum::Router;
use axum::extract::State;
use axum::http::StatusCode;
use axum::response::IntoResponse;
use axum::routing::post;

use super::{Ctx, done};
use crate::App;
use crate::auth::Admin;
use crate::error::Result;
use crate::stamp::Stamp;

pub fn routes() -> Router<Arc<App>> {
    Router::new().route("/system/shutdown", post(shutdown))
}

async fn shutdown(State(app): Ctx, Admin(user): Admin) -> Result<impl IntoResponse> {
    let folder = app.config.deploy.join("power");
    std::fs::create_dir_all(&folder)?;
    std::fs::write(folder.join("shutdown"), format!("{} by {}\n", Stamp::now().iso(), user.username))?;
    Ok((StatusCode::ACCEPTED, done()))
}
