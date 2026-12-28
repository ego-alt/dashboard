//! Notifications to people's phones and computers by Web Push: each browser's own push service
//! carries them, encrypted for that browser alone. The stack's apps send them (`/notify/send`,
//! with the shared secret); each person turns them on for a browser in Settings.

use std::sync::Arc;

use axum::extract::{Path, State};
use axum::http::{HeaderMap, header};
use axum::response::IntoResponse;
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use data_encoding::BASE64URL_NOPAD;
use rusqlite::params;
use serde::{Deserialize, Serialize};
use serde_json::json;
use web_push_native::WebPushBuilder;
use web_push_native::jwt_simple::algorithms::{ECDSAP256PublicKeyLike, ES256KeyPair};

use super::{Body, Ctx, done};
use crate::App;
use crate::auth::{SignedIn, Stack};
use crate::error::{Result, refuse};
use crate::stamp::Stamp;

/// The most browsers one person can turn them on for.
const MOST: i64 = 20;
/// How many of the latest the page shows.
const SHOWN: i64 = 20;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/notify", get(mine))
        .route("/notify/subscriptions", post(subscribe))
        .route("/notify/subscriptions/{id}", delete(unsubscribe))
        .route("/notify/test", post(test))
        .route("/notify/send", post(send))
}

/// One notification: what it says and the page on this site it opens.
#[derive(Deserialize, Serialize)]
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
struct Subscription {
    id: i64,
    endpoint: String,
    user_agent: Option<String>,
    created_at: Stamp,
}

#[derive(Serialize)]
struct Sent {
    app: String,
    title: String,
    body: String,
    url: String,
    sent_at: Stamp,
    reached: i64,
}

/// The stack's key for the push services, made the first time it's needed.
fn key_pair(app: &App) -> Result<ES256KeyPair> {
    let stored = || app.db.get("SELECT private FROM push_key WHERE id = 1", [], |r| r.get::<_, Vec<u8>>(0));
    if stored()?.is_none() {
        app.db.run("INSERT OR IGNORE INTO push_key (id, private) VALUES (1, ?)", [ES256KeyPair::generate().to_bytes()])?;
    }
    let bytes = stored()?.unwrap_or_default();
    ES256KeyPair::from_bytes(&bytes).map_err(|_| refuse(500, "The push key is unreadable."))
}

/// Who the push services can write to about this stack: its own address, if it has one.
fn contact(app: &App) -> String {
    app.config.origins.iter().find(|o| o.starts_with("https://")).cloned().unwrap_or_else(|| "mailto:dashboard@localhost".into())
}

async fn mine(State(app): Ctx, user: SignedIn) -> Result<impl IntoResponse> {
    let key = BASE64URL_NOPAD.encode(&key_pair(&app)?.public_key().public_key().to_bytes_uncompressed());
    let subscriptions = app.db.all(
        "SELECT id, endpoint, user_agent, created_at FROM push_subscriptions WHERE user_id = ? ORDER BY created_at DESC",
        [user.id],
        |r| Ok(Subscription { id: r.get(0)?, endpoint: r.get(1)?, user_agent: r.get(2)?, created_at: r.get(3)? }),
    )?;
    let sent = app.db.all(
        "SELECT app, title, body, url, sent_at, reached FROM notifications ORDER BY sent_at DESC LIMIT ?",
        [SHOWN],
        |r| {
            Ok(Sent { app: r.get(0)?, title: r.get(1)?, body: r.get(2)?, url: r.get(3)?, sent_at: r.get(4)?, reached: r.get(5)? })
        },
    )?;
    Ok(Json(json!({"key": key, "subscriptions": subscriptions, "sent": sent})))
}

#[derive(Deserialize)]
struct Asked {
    endpoint: String,
}

/// What a browser's `pushManager.subscribe` gave, kept as it came.
async fn subscribe(
    State(app): Ctx,
    user: SignedIn,
    headers: HeaderMap,
    Body(raw): Body<serde_json::Value>,
) -> Result<impl IntoResponse> {
    let unusable = || refuse(422, "That isn't a push subscription this server can use.");
    serde_json::from_value::<WebPushBuilder>(raw.clone()).map_err(|_| unusable())?;
    let Asked { endpoint } = serde_json::from_value(raw.clone()).map_err(|_| unusable())?;
    if !endpoint.starts_with("https://") {
        return Err(unusable());
    }
    let count = app.db.get("SELECT count(*) FROM push_subscriptions WHERE user_id = ?", [user.id], |r| r.get::<_, i64>(0))?;
    if count.unwrap_or(0) >= MOST {
        return Err(refuse(409, "Turn notifications off on a browser you don't use first."));
    }
    let agent: Option<String> =
        headers.get(header::USER_AGENT).and_then(|v| v.to_str().ok()).map(|a| a.chars().take(255).collect());
    app.db.run(
        "INSERT INTO push_subscriptions (user_id, endpoint, subscription, user_agent, created_at) VALUES (?, ?, ?, ?, ?)
         ON CONFLICT (endpoint) DO UPDATE SET user_id = excluded.user_id, subscription = excluded.subscription,
         user_agent = excluded.user_agent",
        params![user.id, endpoint, raw.to_string(), agent, Stamp::now()],
    )?;
    Ok(done())
}

async fn unsubscribe(State(app): Ctx, user: SignedIn, Path(id): Path<i64>) -> Result<impl IntoResponse> {
    match app.db.run("DELETE FROM push_subscriptions WHERE id = ? AND user_id = ?", [id, user.id])? {
        0 => Err(refuse(404, "not found")),
        _ => Ok(done()),
    }
}

async fn test(State(app): Ctx, user: SignedIn) -> Result<impl IntoResponse> {
    let note = Note {
        app: "dashboard".into(),
        title: "A test from the dashboard".into(),
        body: "Notifications reach this browser.".into(),
        url: "/settings".into(),
        tag: Some("test".into()),
    };
    let reached = deliver(&app, Some(user.id), &note).await?;
    Ok(Json(json!({"ok": true, "reached": reached})))
}

/// From one of the stack's apps, to everyone who turned notifications on.
async fn send(State(app): Ctx, _: Stack, Body(note): Body<Note>) -> Result<impl IntoResponse> {
    let fits = |s: &str, most: usize| !s.trim().is_empty() && s.chars().count() <= most;
    if !fits(&note.app, 60) || !fits(&note.title, 120) || note.body.chars().count() > 400 {
        return Err(refuse(422, "A notification needs an app and a title, and its words kept short."));
    }
    if !note.url.starts_with('/') || note.url.starts_with("//") {
        return Err(refuse(422, "A notification opens a page on this site: its url starts with one /."));
    }
    let reached = deliver(&app, None, &note).await?;
    Ok(Json(json!({"ok": true, "reached": reached})))
}

/// Sends it to one person's browsers, or everyone's, forgets those the push service says are
/// gone, and keeps a record. How many it reached.
async fn deliver(app: &App, user: Option<i64>, note: &Note) -> Result<i64> {
    let kp = key_pair(app)?;
    let contact = contact(app);
    let subscriptions =
        app.db.all("SELECT id, subscription FROM push_subscriptions WHERE ?1 IS NULL OR user_id = ?1", [user], |r| {
            Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?))
        })?;
    let body = serde_json::to_vec(note)?;
    let mut reached = 0;
    for (id, text) in subscriptions {
        let built = serde_json::from_str::<WebPushBuilder>(&text)
            .ok()
            .and_then(|b| b.with_vapid(&kp, &contact).build(body.clone()).ok())
            .and_then(|request| reqwest::Request::try_from(request).ok());
        let Some(request) = built else {
            app.db.run("DELETE FROM push_subscriptions WHERE id = ?", [id])?;
            continue;
        };
        match app.http.execute(request).await {
            Ok(answer) if answer.status().is_success() => reached += 1,
            Ok(answer) if matches!(answer.status().as_u16(), 404 | 410) => {
                app.db.run("DELETE FROM push_subscriptions WHERE id = ?", [id])?;
            }
            Ok(answer) => eprintln!("push: the push service answered {}", answer.status()),
            Err(e) => eprintln!("push: {e}"),
        }
    }
    app.db.run(
        "INSERT INTO notifications (app, title, body, url, sent_at, reached) VALUES (?, ?, ?, ?, ?, ?)",
        params![note.app, note.title, note.body, note.url, Stamp::now(), reached],
    )?;
    Ok(reached)
}
