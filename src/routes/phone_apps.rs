//! Phone apps: Android apps from the owner's repos, installed and updated from here.
//!
//! An app joins in the Deploy tab. Its CI publishes each version as a GitHub release with an
//! APK, which is fetched once and kept, as `.unsigned` until the Pi has signed it
//! (scripts/sign-apks.sh). A page can't see what a phone has installed, so the app says so
//! when it asks for an update, with an API token.

use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use axum::extract::{Path, Query, Request, State};
use axum::http::{HeaderValue, header};
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use axum::{Json, Router};
use futures_util::future::join_all;
use rusqlite::params;
use serde::{Deserialize, Serialize};
use serde_json::json;
use tokio::io::AsyncWriteExt;
use tower_http::services::ServeFile;

use super::Ctx;
use super::deploy::{self, Added, added};
use crate::App;
use crate::auth::{Holder, SignedIn};
use crate::error::{Result, refuse};
use crate::github::{self, Release};
use crate::manifest::parse;
use crate::stamp::Stamp;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/phone-apps", get(list))
        .route("/phone-apps/{name}/latest", get(latest))
        .route("/phone-apps/{name}/download", get(download))
        .route("/phone-apps/{name}/icon.svg", get(icon))
}

pub fn find(app: &App, name: &str) -> Result<Added> {
    added(app, "phone-apps").into_iter().find(|a| a.name == name).ok_or_else(|| refuse(404, "No such phone app."))
}

// ---------- the APKs ----------

/// The apps whose APK is on its way.
#[derive(Default)]
pub struct Fetching(Mutex<HashSet<String>>);

fn apk(app: &App, name: &str, release: &Release) -> PathBuf {
    app.config.apks.join(name).join(format!("{name}-{}.apk", release.version_code))
}

/// Whether a release is here, signed. If it isn't here at all, starts fetching it.
fn ready(app: &Arc<App>, phone: &Added, release: Option<&Release>) -> bool {
    let Some(release) = release else { return false };
    let file = apk(app, &phone.name, release);
    if file.is_file() {
        return true;
    }
    let lock =
        |app: &App, f: &dyn Fn(&mut HashSet<String>) -> bool| f(&mut app.fetching.0.lock().unwrap_or_else(|p| p.into_inner()));
    if !file.with_extension("unsigned").is_file() && lock(app, &|f| f.insert(phone.name.clone())) {
        let (app, phone, release) = (app.clone(), phone.clone(), release.clone());
        tokio::spawn(async move {
            refresh(&app, &phone).await;
            if let Err(e) = fetch(&app, &phone.name, &release).await {
                eprintln!("couldn't fetch {} {}: {}", phone.name, release.version_name, e.detail);
            }
            lock(&app, &|f| f.remove(&phone.name));
        });
    }
    false
}

/// A new release may come with a new title, colour or icon.
async fn refresh(app: &App, phone: &Added) {
    let toml = github::file(app, &phone.repo, &phone.branch, "homestack.toml").await;
    let manifest = toml.and_then(|t| parse(&t).ok()).filter(|m| m.is_phone_app());
    if let Some(manifest) = manifest
        && let Err(e) = deploy::keep_phone_app(app, phone.clone(), manifest).await
    {
        eprintln!("couldn't refresh {}: {}", phone.name, e.detail);
    }
}

/// Fetches a release's APK and asks for it to be signed. The version before it is kept.
async fn fetch(app: &App, name: &str, release: &Release) -> Result<()> {
    let file = apk(app, name, release).with_extension("unsigned");
    let folder = file.parent().expect("a folder");
    std::fs::create_dir_all(folder)?;
    let part = file.with_extension("part");
    let mut answer = github::apk(app, release).send().await?.error_for_status()?;
    let mut out = tokio::fs::File::create(&part).await?;
    let mut size = 0;
    while let Some(piece) = answer.chunk().await? {
        size += piece.len() as u64;
        out.write_all(&piece).await?;
    }
    out.flush().await?;
    if release.size.is_some_and(|s| s != size) {
        std::fs::remove_file(&part)?;
        return Err(refuse(502, "its size doesn't match the release"));
    }
    std::fs::rename(part, &file)?;
    deploy::request(app, "sign-apks")?;
    let version = |p: &PathBuf| p.file_stem()?.to_str()?.rsplit('-').next()?.parse::<i64>().ok();
    let mut signed: Vec<_> =
        std::fs::read_dir(folder)?.flatten().map(|f| f.path()).filter(|p| p.extension().is_some_and(|e| e == "apk")).collect();
    signed.sort_by_key(version);
    signed.pop();
    for old in signed {
        std::fs::remove_file(old)?;
    }
    Ok(())
}

// ---------- endpoints ----------

#[derive(Serialize)]
struct Installed {
    version_code: i64,
    version_name: String,
}

async fn list(State(app): Ctx, user: SignedIn) -> Result<impl IntoResponse> {
    let mut installed: HashMap<String, Installed> = app
        .db
        .all("SELECT app, version_code, version_name FROM installed_apps WHERE user_id = ?", [user.id], |r| {
            Ok((r.get(0)?, Installed { version_code: r.get(1)?, version_name: r.get(2)? }))
        })?
        .into_iter()
        .collect();
    let phones = added(&app, "phone-apps");
    let releases = join_all(phones.iter().map(|p| github::last_release(&app, &p.repo))).await;
    let apps: Vec<_> = phones
        .iter()
        .zip(&releases)
        .map(|(p, release)| {
            let has_icon = app.config.deploy.join(format!("phone-apps/{}.svg", p.name)).is_file();
            json!({
                "name": p.name, "title": p.title, "description": p.description,
                "accent": Some(&p.accent).filter(|a| !a.is_empty()),
                "icon_url": has_icon.then(|| format!("/phone-apps/{}/icon.svg", p.name)),
                "latest": release, "ready": ready(&app, p, release.as_ref()), "installed": installed.remove(&p.name),
            })
        })
        .collect();
    Ok(Json(json!({"apps": apps})))
}

#[derive(Deserialize)]
struct Asking {
    /// The version code the phone has.
    installed: Option<i64>,
    #[serde(default)]
    installed_name: String,
}

/// What the app asks when it opens. The version it has is remembered for Services.
async fn latest(
    State(app): Ctx,
    Holder(user): Holder,
    Path(name): Path<String>,
    Query(asking): Query<Asking>,
) -> Result<impl IntoResponse> {
    let phone = find(&app, &name)?;
    if let Some(version) = asking.installed.filter(|v| *v >= 0) {
        let version_name: String = asking.installed_name.chars().take(40).collect();
        app.db.run(
            "INSERT INTO installed_apps (user_id, app, version_code, version_name, seen_at) VALUES (?, ?, ?, ?, ?)
             ON CONFLICT (user_id, app) DO UPDATE SET version_code = excluded.version_code,
             version_name = excluded.version_name, seen_at = excluded.seen_at",
            params![user.id, name, version, version_name, Stamp::now()],
        )?;
    }
    let release = github::latest_release(&app, &phone.repo).await;
    let newer = release.as_ref().zip(asking.installed).is_some_and(|(r, has)| r.version_code > has);
    Ok(Json(json!({
        "ready": ready(&app, &phone, release.as_ref()),
        "latest": release,
        "update": newer,
        "download": format!("/phone-apps/{name}/download"),
    })))
}

async fn download(State(app): Ctx, _: Holder, Path(name): Path<String>, request: Request) -> Result<Response> {
    let phone = find(&app, &name)?;
    let release = github::latest_release(&app, &phone.repo).await.ok_or_else(|| refuse(404, "No release of this app yet."))?;
    if !ready(&app, &phone, Some(&release)) {
        return Err(refuse(503, "The Pi is still getting this version ready; try again in a minute."));
    }
    let mut answer = ServeFile::new(apk(&app, &name, &release)).try_call(request).await?.into_response();
    let version: String = release.version_name.chars().filter(|c| c.is_ascii_alphanumeric() || ".-_".contains(*c)).collect();
    let headers = answer.headers_mut();
    headers.insert(header::CONTENT_TYPE, HeaderValue::from_static("application/vnd.android.package-archive"));
    let named = format!("attachment; filename=\"{name}-{version}.apk\"");
    headers.insert(header::CONTENT_DISPOSITION, HeaderValue::from_str(&named).map_err(axum::http::Error::from)?);
    Ok(answer)
}

async fn icon(State(app): Ctx, _: SignedIn, Path(name): Path<String>) -> Result<Response> {
    let phone = find(&app, &name)?;
    super::icon(&app.config.deploy.join(format!("phone-apps/{}.svg", phone.name))).ok_or_else(|| refuse(404, "No icon."))
}
