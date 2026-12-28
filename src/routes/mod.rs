//! The endpoints, one module per area.

mod account;
mod backups;
mod containers;
mod deploy;
mod devices;
mod models;
mod notify;
mod phone_apps;
mod power;
mod services;
mod status;
mod tokens;
mod two_factor;
pub mod users;

use std::path::Path;
use std::sync::Arc;

use axum::Router;
use axum::extract::{FromRequest, State};
use axum::http::header;
use axum::response::{IntoResponse, Response};
use serde_json::{Value, json};

pub use devices::Work;
pub use phone_apps::Fetching;
pub use services::LastSeen;

use crate::App;
use crate::error::Error;

type Ctx = State<Arc<App>>;

/// A JSON body.
#[derive(FromRequest)]
#[from_request(via(axum::Json), rejection(Error))]
struct Body<T>(T);

/// A form's fields.
#[derive(FromRequest)]
#[from_request(via(axum::Form), rejection(Error))]
struct Fields<T>(T);

/// A name or a line of text that's there and short enough.
fn named(name: &str, most: usize) -> crate::error::Result<()> {
    if name.trim().is_empty() || name.chars().count() > most {
        return Err(crate::error::refuse(422, "a name is empty or too long"));
    }
    Ok(())
}

fn done() -> axum::Json<Value> {
    axum::Json(json!({"ok": true}))
}

/// An SVG from an app's repo, served so it can't run anything even when opened by itself.
fn icon(path: &Path) -> Option<Response> {
    let headers = [
        (header::CONTENT_TYPE, "image/svg+xml"),
        (header::CONTENT_SECURITY_POLICY, "default-src 'none'; style-src 'unsafe-inline'; sandbox"),
        (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
        (header::CACHE_CONTROL, "private, max-age=300"),
    ];
    Some((headers, std::fs::read(path).ok()?).into_response())
}

pub fn all() -> Router<Arc<App>> {
    Router::new()
        .merge(account::routes())
        .merge(backups::routes())
        .merge(containers::routes())
        .merge(deploy::routes())
        .merge(devices::routes())
        .merge(models::routes())
        .merge(notify::routes())
        .merge(phone_apps::routes())
        .merge(power::routes())
        .merge(services::routes())
        .merge(status::routes())
        .merge(tokens::routes())
        .merge(two_factor::routes())
        .merge(users::routes())
}
