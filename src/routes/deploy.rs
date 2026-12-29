//! The Deploy tab: what the Pi runs, what's waiting on GitHub, and adding apps from there.
//!
//! The dashboard builds and starts nothing. It shares a folder with the Pi's deploy script
//! (scripts/deploy.sh), so every deploy goes through the same checks:
//!
//!   status.json          the script's last word on each repo
//!   logs/<name>.log      the script's log of each
//!   apps/<name>.json     the apps added here
//!   phone-apps/<name>.*  the phone apps added here, which the script never sees
//!   requests/<name>      "do it now": starts the script, which deletes it

use std::collections::{BTreeMap, HashMap};
use std::path::Path as FilePath;
use std::sync::Arc;

use axum::extract::{Path, Query, State};
use axum::http::StatusCode;
use axum::response::IntoResponse;
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use futures_util::future::join_all;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use super::{Ctx, devices, phone_apps};
use crate::App;
use crate::auth::Admin;
use crate::docker::Row;
use crate::error::{Result, refuse};
use crate::github::{self, Commit, Repo, app_name};
use crate::manifest::{ICON_MAX_BYTES, Manifest, name_problem, parse};
use crate::stamp::Stamp;

const CI: &str = ".github/workflows/ci.yml";

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/deploy/apps", get(list).post(add))
        .route("/deploy/apps/latest", get(latest))
        .route("/deploy/apps/{name}", delete(remove))
        .route("/deploy/apps/{name}/deploy", post(deploy_now))
        .route("/deploy/apps/{name}/log", get(log))
        .route("/deploy/repos", get(repos))
        .route("/deploy/repos/{name}/check", get(check))
}

/// An app added in the tab, as kept in the shared folder.
#[derive(Clone, Default, Deserialize, Serialize)]
#[serde(default)]
pub struct Added {
    pub name: String,
    pub repo: String,
    pub branch: String,
    pub title: String,
    pub added_by: String,
    pub added_at: String,
    /// For a phone app's tile; a web app's comes from its container's labels.
    pub description: String,
    pub accent: String,
}

/// Everything in one of the folder's lists, by name. A file that can't be read is left out.
pub fn added(app: &App, folder: &str) -> Vec<Added> {
    let Ok(files) = std::fs::read_dir(app.config.deploy.join(folder)) else { return vec![] };
    let read = |path: &FilePath| serde_json::from_str::<Added>(&std::fs::read_to_string(path).ok()?).ok();
    let paths = files.flatten().map(|f| f.path()).filter(|p| p.extension().is_some_and(|e| e == "json"));
    let mut apps: Vec<_> = paths.filter_map(|p| read(&p)).filter(|a| !a.name.is_empty() && !a.repo.is_empty()).collect();
    for app in apps.iter_mut().filter(|a| a.branch.is_empty()) {
        app.branch = "main".into();
    }
    apps.sort_by(|a, b| a.name.cmp(&b.name));
    apps
}

/// A repo the Pi deploys: an app added here, or the stack itself. Its container has its name;
/// `others` are the repo's other containers, which run its commit too.
struct Deployed {
    name: String,
    title: String,
    repo: String,
    branch: String,
    kind: &'static str,
    others: &'static [&'static str],
}

/// The apps, then the stack.
fn deployed(app: &App) -> Vec<Deployed> {
    let apps = added(app, "apps").into_iter().map(|a| Deployed {
        title: if a.title.is_empty() { a.name.clone() } else { a.title },
        name: a.name,
        repo: a.repo,
        branch: a.branch,
        kind: "app",
        others: &[],
    });
    let stack = Deployed {
        name: "dashboard".into(),
        title: "Dashboard".into(),
        repo: format!("{}/dashboard", app.config.github_owner),
        branch: "master".into(),
        kind: "stack",
        others: &["mcp"],
    };
    apps.chain([stack]).collect()
}

/// Asks the deploy script to run now.
pub fn request(app: &App, name: &str) -> Result<()> {
    let folder = app.config.deploy.join("requests");
    std::fs::create_dir_all(&folder)?;
    Ok(std::fs::write(folder.join(name), Stamp::now().iso())?)
}

/// Written aside, then moved into place: someone may be reading it, or another user own it.
fn replace(path: &FilePath, text: &str) -> Result<()> {
    let aside = path.with_extension("part");
    std::fs::write(&aside, text)?;
    Ok(std::fs::rename(aside, path)?)
}

// ---------- the list ----------

/// The stack as the Pi sees it. What GitHub has is there only if it's known already: asking
/// takes seconds, and the page does that apart (/deploy/apps/latest).
pub fn rows(app: &App, containers: &[Row]) -> Vec<Value> {
    let status = std::fs::read_to_string(app.config.deploy.join("status.json")).ok();
    let status: Value = status.and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default();
    let states: HashMap<_, _> = containers.iter().map(|c| (c.name.as_str(), c)).collect();
    deployed(app)
        .into_iter()
        .map(|a| {
            let (pi, running) = (&status[&a.name], &status["_heads"][&a.name]);
            let failed: Vec<_> =
                a.others.iter().filter(|o| status[**o]["state"] == "failed" && status[**o]["sha"] == *running).collect();
            json!({
                "running": running,
                "failed": failed,
                "pi": pi["state"].is_string().then(|| json!({"state": pi["state"], "sha": pi["sha"], "at": pi["at"]})),
                "container": states.get(a.name.as_str()).map(|c| json!({"state": c.state, "status": c.status, "since": c.history.since})),
                "container_name": a.name,
                "queued": app.config.deploy.join("requests").join(&a.name).exists(),
                "latest": app.github.known_commit(&a.repo, &a.branch),
                "name": a.name, "title": a.title, "kind": a.kind, "repo": a.repo, "branch": a.branch,
            })
        })
        .collect()
}

/// The apps on the other devices, which update themselves when asked (devices.rs).
fn elsewhere(app: &App) -> Result<Vec<Value>> {
    let row = |(mut row, code): (Value, devices::Code)| {
        row["latest"] = json!(app.github.known_commit(&code.repo, &code.branch));
        row["running"] = code.running.into();
        row["unpushed"] = code.unpushed.into();
        row
    };
    Ok(devices::deployed(app)?.into_iter().map(row).collect())
}

async fn list(State(app): Ctx, _: Admin) -> Result<impl IntoResponse> {
    let mut apps = rows(&app, &app.docker.rows(false).await.unwrap_or_default());
    apps.extend(elsewhere(&app)?);
    let devices: Vec<_> =
        devices::devices(&app)?.into_iter().map(|d| json!({"id": d.id, "name": d.name, "online": d.online})).collect();
    let problem = app.github.problem();
    Ok(Json(json!({"apps": apps, "devices": devices, "owner": app.config.github_owner, "github_problem": problem})))
}

/// Each app's newest commit on GitHub with its CI result, every repo asked at once.
pub async fn newest(app: &App) -> Result<BTreeMap<String, Option<Commit>>> {
    let here = deployed(app).into_iter().map(|a| (a.name, (a.repo, a.branch)));
    let there =
        devices::deployed(app)?.into_iter().map(|(row, c)| (row["name"].as_str().unwrap_or("").into(), (c.repo, c.branch)));
    let sources: BTreeMap<String, _> = here.chain(there).collect();
    let mut repos: Vec<_> = sources.values().cloned().collect();
    repos.sort();
    repos.dedup();
    let commits = join_all(repos.iter().map(|(repo, branch)| github::latest_commit(app, repo, branch))).await;
    let found: HashMap<_, Option<Commit>> = repos.into_iter().zip(commits).collect();
    Ok(sources.into_iter().map(|(name, source)| (name, found[&source].clone())).collect())
}

async fn latest(State(app): Ctx, _: Admin) -> Result<impl IntoResponse> {
    let latest = newest(&app).await?;
    Ok(Json(json!({"latest": latest, "github_problem": app.github.problem()})))
}

// ---------- adding and removing ----------

async fn owned(app: &App) -> Result<Vec<Repo>> {
    github::repos(app).await.ok_or_else(|| {
        let problem = app.github.problem();
        refuse(502, if problem.is_empty() { "Couldn't list your GitHub repos." } else { problem })
    })
}

async fn find(app: &App, name: &str) -> Result<Repo> {
    let missing = || refuse(404, format!("No repo called {name} under {}.", app.config.github_owner));
    owned(app).await?.into_iter().find(|r| r.name == name.to_lowercase()).ok_or_else(missing)
}

/// Every app's name and repo, the phone apps' too.
fn joined(app: &App) -> BTreeMap<String, String> {
    let phones = added(app, "phone-apps").into_iter().map(|a| (a.name, a.repo));
    deployed(app).into_iter().map(|a| (a.name, a.repo)).chain(phones).collect()
}

async fn repos(State(app): Ctx, _: Admin) -> Result<impl IntoResponse> {
    let taken = joined(&app);
    let mut repos = owned(&app).await?;
    repos.retain(|r| !taken.values().any(|repo| repo.eq_ignore_ascii_case(&r.repo)));
    Ok(Json(json!({"owner": app.config.github_owner, "repos": repos, "private_hidden": !github::sees_private(&app.config)})))
}

#[derive(Serialize)]
struct Check {
    label: String,
    ok: bool,
    /// What to do about it, when it isn't.
    detail: String,
}

#[derive(Serialize)]
struct Checklist {
    #[serde(flatten)]
    repo: Repo,
    ok: bool,
    checks: Vec<Check>,
    manifest: Option<Manifest>,
}

fn is_icon(svg: &str) -> bool {
    svg.contains("<svg") && svg.len() <= ICON_MAX_BYTES
}

/// Whether a repo can join the stack.
async fn checklist(app: &App, repo: Repo) -> Checklist {
    let file = |path: &'static str| github::file(app, &repo.repo, &repo.branch, path);
    let (toml, dockerfile, ci) = tokio::join!(file("homestack.toml"), file("Dockerfile"), file(CI));
    let missing = || "Add homestack.toml (title, port, health path); see the dashboard's docs/APPS.md.".to_string();
    let (manifest, problem) = match toml.ok_or_else(missing).and_then(|t| parse(&t)) {
        Ok(manifest) => (Some(manifest), String::new()),
        Err(problem) => (None, problem),
    };
    let phone = manifest.as_ref().is_some_and(Manifest::is_phone_app);
    let name = app_name(&repo.repo);
    let taken = joined(app).contains_key(&name).then(|| "Already on the stack.".to_string());

    let running = app.docker.list().await.unwrap_or_default();
    let shared = std::fs::read_to_string(app.config.deploy.join("generated/folders.json")).ok();
    let shared: Vec<String> = shared.and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default();

    let mut checks = vec![];
    let mut add = |label: String, problem: Option<String>| {
        checks.push(Check { label, ok: problem.is_none(), detail: problem.unwrap_or_default() });
    };
    let path = manifest.as_ref().map(|m| m.path.as_str()).filter(|p| !p.is_empty()).unwrap_or(&name);
    let place = if phone { format!("Listed under Phone apps as {name}") } else { format!("Served at /{path}/") };
    let route = format!("/{path}/");
    let clash = running.iter().any(|c| c.name() != name && c.label("route") == Some(&route));
    let clash = clash.then(|| format!("{route} is another app's address."));
    add(place, name_problem(&name).or(taken).or(clash));
    let lacking: Vec<_> = manifest.iter().flat_map(|m| &m.folders).filter(|f| !shared.contains(f)).cloned().collect();
    if manifest.as_ref().is_some_and(|m| !m.folders.is_empty()) {
        let fix = format!("The Pi has no shared folder called {}.", lacking.join(" or "));
        add("Shared folders".into(), (!lacking.is_empty()).then_some(fix));
    }
    if !phone {
        add("Dockerfile".into(), dockerfile.is_none().then(|| "Add a Dockerfile at the repo's root.".into()));
    }
    add("homestack.toml".into(), manifest.is_none().then_some(problem));
    if let Some(path) = manifest.as_ref().map(|m| &m.icon).filter(|i| !i.is_empty()) {
        let good = github::file(app, &repo.repo, &repo.branch, path).await.is_some_and(|svg| is_icon(&svg));
        let fix = "homestack.toml names an icon that isn't an SVG in the repo (64 KB at most).";
        add(format!("Icon ({path})"), (!good).then(|| fix.into()));
    }
    let needs_ci = if phone {
        "Its CI builds the APK and publishes it as a release (tag v<versionCode>)."
    } else {
        "The Pi deploys only commits whose ci.yml run passed."
    };
    add(format!("CI workflow ({CI})"), ci.is_none().then(|| needs_ci.into()));
    Checklist { ok: checks.iter().all(|c| c.ok), repo, checks, manifest }
}

async fn check(State(app): Ctx, _: Admin, Path(name): Path<String>) -> Result<impl IntoResponse> {
    Ok(Json(checklist(&app, find(&app, &name).await?).await))
}

#[derive(Deserialize)]
struct New {
    name: String,
}

async fn add(State(app): Ctx, Admin(user): Admin, Json(new): Json<New>) -> Result<impl IntoResponse> {
    let list = checklist(&app, find(&app, &new.name).await?).await;
    let Some(manifest) = list.manifest.filter(|_| list.ok) else {
        let fixes: Vec<_> = list.checks.into_iter().filter(|c| !c.ok).map(|c| c.detail).collect();
        return Err(refuse(400, format!("This repo isn't ready yet: {}", fixes.join("; "))));
    };
    if list.repo.private && !github::sees_private(&app.config) {
        return Err(refuse(400, "Private repos need DEPLOY_GITHUB_TOKEN in the dashboard's .env on the Pi."));
    }
    let entry = Added {
        name: list.repo.name,
        repo: list.repo.repo,
        branch: list.repo.branch,
        title: manifest.title.clone(),
        added_by: user.username,
        added_at: Stamp::now().iso(),
        description: manifest.description.clone(),
        accent: manifest.accent.clone(),
    };
    if manifest.is_phone_app() {
        keep_phone_app(&app, entry, manifest).await?;
    } else {
        let folder = app.config.deploy.join("apps");
        std::fs::create_dir_all(&folder)?;
        replace(&folder.join(format!("{}.json", entry.name)), &serde_json::to_string_pretty(&entry)?)?;
        request(&app, &entry.name)?;
    }
    Ok((StatusCode::CREATED, Json(json!({"ok": true}))))
}

/// A phone app is listed, not deployed: its details and icon go where Services reads them.
pub async fn keep_phone_app(app: &App, entry: Added, manifest: Manifest) -> Result<()> {
    let folder = app.config.deploy.join("phone-apps");
    std::fs::create_dir_all(&folder)?;
    if !manifest.icon.is_empty()
        && let Some(svg) = github::file(app, &entry.repo, &entry.branch, &manifest.icon).await.filter(|svg| is_icon(svg))
    {
        replace(&folder.join(format!("{}.svg", entry.name)), &svg)?;
    }
    let entry = Added { title: manifest.title, description: manifest.description, accent: manifest.accent, ..entry };
    replace(&folder.join(format!("{}.json", entry.name)), &serde_json::to_string_pretty(&entry)?)
}

async fn deploy_now(State(app): Ctx, _: Admin, Path(name): Path<String>) -> Result<impl IntoResponse> {
    let Some(repo) = deployed(&app).into_iter().find(|a| a.name == name) else {
        let phone = phone_apps::find(&app, &name).is_ok();
        return Err(refuse(404, if phone { "A phone app ships when its CI publishes a release." } else { "No such app." }));
    };
    for name in std::iter::once(repo.name.as_str()).chain(repo.others.iter().copied()) {
        request(&app, name)?;
    }
    Ok((StatusCode::ACCEPTED, Json(json!({"queued": true}))))
}

async fn remove(State(app): Ctx, _: Admin, Path(name): Path<String>) -> Result<impl IntoResponse> {
    let listed = |folder| added(&app, folder).iter().any(|a| a.name == name);
    if listed("phone-apps") {
        let file = app.config.deploy.join("phone-apps").join(&name);
        std::fs::remove_file(file.with_extension("json"))?;
        let _ = std::fs::remove_file(file.with_extension("svg"));
    } else if listed("apps") {
        std::fs::remove_file(app.config.deploy.join(format!("apps/{name}.json")))?;
        request(&app, &name)?; // the script stops it
    } else {
        return Err(refuse(404, "Only apps added here can be removed."));
    }
    Ok(Json(json!({"removed": name})))
}

#[derive(Deserialize)]
struct Tail {
    #[serde(default = "three_hundred")]
    tail: usize,
}

fn three_hundred() -> usize {
    300
}

async fn log(State(app): Ctx, _: Admin, Path(name): Path<String>, Query(q): Query<Tail>) -> Result<impl IntoResponse> {
    if !deployed(&app).iter().any(|a| a.name == name) {
        return Err(refuse(404, "No such app."));
    }
    let path = app.config.deploy.join(format!("logs/{name}.log"));
    let text = std::fs::read(path).map(|b| String::from_utf8_lossy(&b).into_owned()).unwrap_or_default();
    let lines: Vec<_> = text.lines().collect();
    Ok(Json(json!({"lines": lines[lines.len().saturating_sub(q.tail.clamp(1, 2000))..]})))
}
