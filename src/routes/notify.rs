//! Notifications to people's phones. The stack's apps send them here (`/notify/send`, with the
//! shared secret) and the dashboard keeps them; the Home stack phone app collects what's new every
//! quarter of an hour, with the sign-in its pages hold, and shows each under the app it's from.

use std::sync::Arc;

use axum::extract::{Query, State};
use axum::response::IntoResponse;
use axum::routing::{get, post};
use axum::{Json, Router};
use rusqlite::params;
use serde::{Deserialize, Serialize};
use serde_json::json;

use super::{Body, Ctx, named};
use crate::App;
use crate::auth::{SignedIn, Stack};
use crate::error::{Result, refuse};
use crate::stamp::Stamp;

/// How many of the latest the page shows.
const SHOWN: i64 = 20;
/// The most a phone is given at once, and how old they may be: a phone that was off for a day
/// isn't shown the day's.
const AT_ONCE: i64 = 10;
const FRESH_HOURS: i64 = 6;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/notify", get(mine))
        .route("/notify/since", get(since))
        .route("/notify/test", post(test))
        .route("/notify/send", post(send))
}

/// One notification: what it says and the page on this site it opens.
#[derive(Deserialize)]
pub struct Note {
    pub app: String,
    pub title: String,
    pub body: String,
    /// A path here, like /situation/.
    pub url: String,
    /// One with the same tag replaces the last on the phone.
    #[serde(default)]
    pub tag: Option<String>,
}

#[derive(Serialize)]
struct Kept {
    id: i64,
    app: String,
    title: String,
    body: String,
    url: String,
    tag: Option<String>,
    sent_at: Stamp,
}

const KEPT: &str =
    "SELECT id, app, title, body, url, tag, sent_at FROM sent_notifications WHERE (user_id IS NULL OR user_id = ?)";

fn kept(r: &rusqlite::Row) -> rusqlite::Result<Kept> {
    Ok(Kept {
        id: r.get(0)?,
        app: r.get(1)?,
        title: r.get(2)?,
        body: r.get(3)?,
        url: r.get(4)?,
        tag: r.get(5)?,
        sent_at: r.get(6)?,
    })
}

/// What was sent lately, and when this person's phone last asked.
async fn mine(State(app): Ctx, user: SignedIn) -> Result<impl IntoResponse> {
    let sent = app.db.all(&format!("{KEPT} ORDER BY id DESC LIMIT ?"), params![user.id, SHOWN], kept)?;
    let checked: Option<Stamp> = app.db.get("SELECT at FROM notify_checks WHERE user_id = ?", [user.id], |r| r.get(0))?;
    Ok(Json(json!({"sent": sent, "checked": checked})))
}

#[derive(Deserialize)]
struct After {
    after: Option<i64>,
}

/// For the phone app: what's been sent since the last it saw. Asked the first time, with
/// nothing to go on, only where things stand.
async fn since(State(app): Ctx, user: SignedIn, Query(After { after }): Query<After>) -> Result<impl IntoResponse> {
    let now = Stamp::now();
    app.db.run(
        "INSERT INTO notify_checks (user_id, at) VALUES (?, ?) ON CONFLICT (user_id) DO UPDATE SET at = excluded.at",
        params![user.id, now],
    )?;
    let latest: i64 = app.db.get("SELECT coalesce(max(id), 0) FROM sent_notifications", [], |r| r.get(0))?.unwrap_or(0);
    let notes = match after {
        Some(after) => app.db.all(
            &format!("{KEPT} AND id > ? AND sent_at >= ? ORDER BY id DESC LIMIT ?"),
            params![user.id, after, now - chrono::TimeDelta::hours(FRESH_HOURS), AT_ONCE],
            kept,
        )?,
        None => vec![],
    };
    Ok(Json(json!({"latest": latest, "notes": notes})))
}

async fn test(State(app): Ctx, user: SignedIn) -> Result<impl IntoResponse> {
    let note = Note {
        app: "dashboard".into(),
        title: "A test from the dashboard".into(),
        body: "Notifications reach this phone.".into(),
        url: "/settings".into(),
        tag: Some("test".into()),
    };
    keep(&app, Some(user.id), &note)
}

/// From one of the stack's apps, to everyone.
async fn send(State(app): Ctx, _: Stack, Body(note): Body<Note>) -> Result<impl IntoResponse> {
    named(&note.app, 60)?;
    named(&note.title, 120)?;
    if note.body.chars().count() > 400 {
        return Err(refuse(422, "A notification's body is 400 letters at most."));
    }
    if !note.url.starts_with('/') || note.url.starts_with("//") {
        return Err(refuse(422, "A notification opens a page on this site: its url starts with one /."));
    }
    keep(&app, None, &note)
}

/// Kept for one person's phone, or everyone's, until their app next asks.
fn keep(app: &App, user: Option<i64>, note: &Note) -> Result<Json<serde_json::Value>> {
    app.db.run(
        "INSERT INTO sent_notifications (user_id, app, title, body, url, tag, sent_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        params![user, note.app, note.title, note.body, note.url, note.tag, Stamp::now()],
    )?;
    Ok(Json(json!({"ok": true})))
}
