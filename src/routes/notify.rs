//! Notifications to people's phones and computers by Web Push: each browser's own push service
//! carries them, encrypted for that browser alone. The stack's apps send them (`/notify/send`,
//! with the shared secret); each person turns them on for a browser in Settings.

use std::sync::Arc;

use axum::extract::{Path, State};
use axum::response::IntoResponse;
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use data_encoding::BASE64URL_NOPAD;
use rusqlite::params;
use serde::{Deserialize, Serialize};
use serde_json::json;
use web_push_native::WebPushBuilder;
use web_push_native::jwt_simple::algorithms::{ECDSAP256PublicKeyLike, ES256KeyPair};

use super::{Body, Ctx, done, named};
use crate::App;
use crate::auth::{SignedIn, Stack, Visitor};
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
    sent_at: Stamp,
    reached: i64,
}

/// The stack's key for the push services, made the first time it's needed.
fn key_pair(app: &App) -> Result<ES256KeyPair> {
    app.db.run("INSERT OR IGNORE INTO push_key (id, private) VALUES (1, ?)", [ES256KeyPair::generate().to_bytes()])?;
    let bytes = app.db.get("SELECT private FROM push_key WHERE id = 1", [], |r| r.get::<_, Vec<u8>>(0))?.unwrap_or_default();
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
    let sent =
        app.db.all("SELECT app, title, sent_at, reached FROM notifications ORDER BY sent_at DESC LIMIT ?", [SHOWN], |r| {
            Ok(Sent { app: r.get(0)?, title: r.get(1)?, sent_at: r.get(2)?, reached: r.get(3)? })
        })?;
    Ok(Json(json!({"key": key, "subscriptions": subscriptions, "sent": sent})))
}

/// What a browser's `pushManager.subscribe` gave, kept as it came.
async fn subscribe(
    State(app): Ctx,
    user: SignedIn,
    visitor: Visitor,
    Body(raw): Body<serde_json::Value>,
) -> Result<impl IntoResponse> {
    let unusable = || refuse(422, "That isn't a push subscription this server can use.");
    serde_json::from_value::<WebPushBuilder>(raw.clone()).map_err(|_| unusable())?;
    let endpoint = raw["endpoint"].as_str().unwrap_or_default();
    if !endpoint.starts_with("https://") {
        return Err(unusable());
    }
    let count = app.db.get("SELECT count(*) FROM push_subscriptions WHERE user_id = ?", [user.id], |r| r.get::<_, i64>(0))?;
    if count.unwrap_or(0) >= MOST {
        return Err(refuse(409, "Turn notifications off on a browser you don't use first."));
    }
    app.db.run(
        "INSERT INTO push_subscriptions (user_id, endpoint, subscription, user_agent, created_at) VALUES (?, ?, ?, ?, ?)
         ON CONFLICT (endpoint) DO UPDATE SET user_id = excluded.user_id, subscription = excluded.subscription,
         user_agent = excluded.user_agent",
        params![user.id, endpoint, raw.to_string(), visitor.agent, Stamp::now()],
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
    deliver(&app, Some(user.id), &note).await
}

/// From one of the stack's apps, to everyone who turned notifications on.
async fn send(State(app): Ctx, _: Stack, Body(note): Body<Note>) -> Result<impl IntoResponse> {
    named(&note.app, 60)?;
    named(&note.title, 120)?;
    if note.body.chars().count() > 400 {
        return Err(refuse(422, "A notification's body is 400 letters at most."));
    }
    if !note.url.starts_with('/') || note.url.starts_with("//") {
        return Err(refuse(422, "A notification opens a page on this site: its url starts with one /."));
    }
    deliver(&app, None, &note).await
}

/// Sends it to one person's browsers, or everyone's, all at once; forgets those the push service
/// says are gone, and keeps a record. How many it reached.
async fn deliver(app: &App, user: Option<i64>, note: &Note) -> Result<Json<serde_json::Value>> {
    let kp = key_pair(app)?;
    let contact = contact(app);
    let subscriptions =
        app.db.all("SELECT id, subscription FROM push_subscriptions WHERE ?1 IS NULL OR user_id = ?1", [user], |r| {
            Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?))
        })?;
    let body = serde_json::to_vec(note)?;
    let push = |(id, text): (i64, String)| {
        let built = serde_json::from_str::<WebPushBuilder>(&text)
            .ok()
            .and_then(|b| b.with_vapid(&kp, &contact).build(body.clone()).ok())
            .and_then(|request| reqwest::Request::try_from(request).ok());
        async move {
            let Some(request) = built else { return (id, None) };
            (id, Some(app.http.execute(request).await.map(|answer| answer.status().as_u16())))
        }
    };
    let answers = futures_util::future::join_all(subscriptions.into_iter().map(push)).await;
    let mut reached = 0;
    for (id, answer) in answers {
        match answer {
            Some(Ok(200..=299)) => reached += 1,
            None | Some(Ok(404 | 410)) => {
                app.db.run("DELETE FROM push_subscriptions WHERE id = ?", [id])?;
            }
            Some(Ok(status)) => eprintln!("push: the push service answered {status}"),
            Some(Err(e)) => eprintln!("push: {e}"),
        }
    }
    app.db.run(
        "INSERT INTO notifications (app, title, body, url, sent_at, reached) VALUES (?, ?, ?, ?, ?, ?)",
        params![note.app, note.title, note.body, note.url, Stamp::now(), reached],
    )?;
    Ok(Json(json!({"ok": true, "reached": reached})))
}
