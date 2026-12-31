//! The other devices on the network. Each runs device/reporter.py, which posts a report every
//! minute with a key of its own. The dashboard never connects to one: the device asks for work,
//! and does only what its apps' own homestack.toml allows.

use std::path::PathBuf;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Duration;

use axum::body::Bytes;
use axum::extract::{DefaultBodyLimit, Path, State};
use axum::http::header;
use axum::response::IntoResponse;
use axum::routing::{delete, get, post, put};
use axum::{Json, Router};
use chrono::TimeDelta;
use rusqlite::params;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use tokio::sync::{Notify, oneshot};
use tokio::time::timeout;

use super::{Body, Ctx, done};
use crate::App;
use crate::auth::{Admin, Device};
use crate::docker::State as ServiceState;
use crate::error::{Result, refuse};
use crate::secrets::{hash_key, key};
use crate::stamp::Stamp;
use crate::uptime::record;

/// Reports come every minute; this many without one and it's offline.
/// Devices send their data every 6 hours.
const LATE_HOURS: i64 = 24;
const OFFLINE_MINUTES: i64 = 3;
/// How long a device's question for work is held. Under Docker's 10 s to stop, so none is cut off.
const HOLD: Duration = Duration::from_secs(8);
/// How long someone waits for a device to do what they asked. Under nginx's 60 s.
const PATIENCE: Duration = Duration::from_secs(55);
const BACKUP_BYTES: usize = 90 << 20;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/devices", get(list).post(add))
        .route("/devices/{id}", delete(remove))
        .route("/devices/report", post(report))
        .route("/devices/reporter.py", get(reporter))
        .route("/devices/work", get(next_job))
        .route("/devices/work/{job}", post(answered))
        .route("/devices/backup/{app}", put(back_up).layer(DefaultBodyLimit::max(BACKUP_BYTES)))
        .route("/devices/{id}/apps/{name}/logs", get(logs))
        .route("/devices/{id}/apps/{name}/{verb}", post(act))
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
    since: Option<Stamp>,
    /// Its own CPU and memory, when the device's reporter can read them.
    cpu_percent: Option<f64>,
    mem_used_mb: Option<f64>,
    /// What the device will do with it when asked: logs, restart, deploy.
    #[serde(default)]
    actions: Vec<String>,
    #[serde(flatten)]
    code: Option<Code>,
}

/// Where a service's code comes from, and the commit it was started on.
#[derive(Clone, Deserialize, Serialize)]
pub struct Code {
    pub repo: String,
    pub branch: String,
    pub running: String,
    /// Commits there that aren't on GitHub.
    pub unpushed: u32,
}

#[derive(Deserialize, Serialize)]
struct ModelServer {
    name: String,
    state: ModelState,
    tokens_per_second: Option<f64>,
    /// How long its last answer took, for a model that isn't measured in tokens.
    seconds: Option<f64>,
}

/// A model loaded only while it's needed is idle between calls, which isn't a fault.
#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
enum ModelState {
    Up,
    Idle,
    Down,
}

/// What a device last said, as it's kept and shown.
#[derive(Default, Deserialize, Serialize)]
#[serde(default)]
struct Latest {
    metrics: Metrics,
    services: Vec<Service>,
    models: Vec<ModelServer>,
}

/// One app's calls to one model in one hour: totals, so sending them twice is harmless.
#[derive(Deserialize)]
struct Hour {
    model: String,
    app: String,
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
pub struct Shown {
    pub id: i64,
    pub name: String,
    last_seen: Option<Stamp>,
    pub online: bool,
    #[serde(flatten)]
    latest: Latest,
}

impl Shown {
    pub fn services(&self) -> impl Iterator<Item = &str> {
        self.latest.services.iter().map(|s| s.name.as_str())
    }
}

pub fn devices(app: &App) -> Result<Vec<Shown>> {
    let all = app.db.all("SELECT id, name, last_seen, report FROM devices ORDER BY created_at", [], |r| {
        let last_seen: Option<Stamp> = r.get(2)?;
        let (id, name): (i64, String) = (r.get(0)?, r.get(1)?);
        Ok(Shown {
            id,
            name,
            online: last_seen.is_some_and(|s| s.ago() < TimeDelta::minutes(OFFLINE_MINUTES)),
            last_seen,
            latest: serde_json::from_str(&r.get::<_, String>(3)?).unwrap_or_default(),
        })
    })?;
    Ok(all)
}

async fn list(State(app): Ctx, _: Admin) -> Result<impl IntoResponse> {
    Ok(Json(devices(&app)?))
}

/// The apps on devices that come from a repo of the owner's, for the Deploy tab.
pub fn deployed(app: &App) -> Result<Vec<(Value, Code)>> {
    let mut rows = vec![];
    for d in devices(app)? {
        let device = json!({"id": d.id, "name": d.name, "online": d.online});
        for s in d.latest.services {
            let Some(code) = s.code.filter(|c| c.repo.starts_with(&format!("{}/", app.config.github_owner))) else { continue };
            let row = json!({
                "name": format!("{}/{}", d.id, s.name), "title": s.name, "kind": "device", "device": device,
                "container": {"state": s.state, "since": s.since},
            });
            rows.push((row, code));
        }
    }
    Ok(rows)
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
                .prepare_cached("INSERT OR REPLACE INTO call_hours (device_id, model, app, hour, calls, input, cached, output) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")?
                .execute(params![device.id, h.model, h.app, h.hour.hour(), h.calls, h.input, h.cached, h.output])?;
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

// ---------- work for a device ----------

#[derive(Deserialize)]
struct Answer {
    ok: bool,
    text: String,
}

struct Job {
    id: u64,
    device: i64,
    app: String,
    verb: String,
    taken: bool,
    answer: Option<oneshot::Sender<Answer>>,
}

/// What's been asked of the devices and not answered yet.
#[derive(Default)]
pub struct Work {
    jobs: Mutex<(u64, Vec<Job>)>,
    news: Notify,
}

impl Work {
    fn jobs(&self) -> MutexGuard<'_, (u64, Vec<Job>)> {
        self.jobs.lock().unwrap_or_else(|p| p.into_inner())
    }

    #[cfg(test)]
    pub fn idle(&self) -> bool {
        self.jobs().1.is_empty()
    }
}

/// Takes a job back when nobody waits for it any more, so a device never does it late.
struct Asked<'a>(&'a Work, u64);

impl Drop for Asked<'_> {
    fn drop(&mut self) {
        self.0.jobs().1.retain(|j| j.id != self.1);
    }
}

/// Has a device do something with one of its apps, and waits for what it says.
pub async fn ask(app: &App, id: i64, name: String, verb: &str) -> Result<String> {
    let device = devices(app)?.into_iter().find(|d| d.id == id).ok_or_else(|| refuse(404, "No such device."))?;
    if !device.online {
        return Err(refuse(503, format!("{} is offline.", device.name)));
    }
    if !device.latest.services.iter().any(|s| s.name == name && s.actions.iter().any(|a| a == verb)) {
        return Err(refuse(404, format!("{} can't {verb} {name}.", device.name)));
    }
    let (tell, answer) = oneshot::channel();
    let asked = {
        let mut jobs = app.work.jobs();
        jobs.0 += 1;
        let job = Job { id: jobs.0, device: id, app: name, verb: verb.into(), taken: false, answer: Some(tell) };
        jobs.1.push(job);
        Asked(&app.work, jobs.0)
    };
    app.work.news.notify_waiters();
    let answer = timeout(PATIENCE, answer).await;
    drop(asked);
    match answer {
        Ok(Ok(Answer { ok: true, text })) => Ok(text),
        Ok(Ok(Answer { text, .. })) => Err(refuse(502, text)),
        _ => Err(refuse(504, format!("{} didn't answer.", device.name))),
    }
}

async fn logs(State(app): Ctx, _: Admin, Path((id, name)): Path<(i64, String)>) -> Result<impl IntoResponse> {
    Ok(Json(json!({"text": ask(&app, id, name, "logs").await?})))
}

async fn act(State(app): Ctx, _: Admin, Path((id, name, verb)): Path<(i64, String, String)>) -> Result<impl IntoResponse> {
    Ok(Json(json!({"text": ask(&app, id, name, &verb).await?})))
}

/// The device's next job, or null after a few seconds without one.
async fn next_job(State(app): Ctx, device: Device) -> impl IntoResponse {
    let next = async {
        loop {
            let news = app.work.news.notified();
            if let Some(job) = app.work.jobs().1.iter_mut().find(|j| j.device == device.id && !j.taken) {
                job.taken = true;
                return json!({"id": job.id, "app": job.app, "verb": job.verb});
            }
            news.await;
        }
    };
    Json(timeout(HOLD, next).await.unwrap_or_default())
}

async fn answered(State(app): Ctx, device: Device, Path(id): Path<u64>, Body(answer): Body<Answer>) -> impl IntoResponse {
    let waiting = app.work.jobs().1.iter_mut().find(|j| j.id == id && j.device == device.id).and_then(|j| j.answer.take());
    if let Some(waiting) = waiting {
        let _ = waiting.send(answer);
    }
    done()
}

// ---------- their data ----------

/// Beside the database, so the Pi's nightly backup takes it along (docs/OPERATIONS.md).
fn backups(app: &App, id: i64, name: &str) -> PathBuf {
    let plain: String = name.to_lowercase().chars().map(|c| if c.is_ascii_alphanumeric() { c } else { '-' }).collect();
    app.config.database.with_file_name("devices").join(format!("{id}-{plain}"))
}

/// An app on a device whose data comes here to be backed up.
#[derive(Serialize)]
pub struct Sent {
    app: String,
    device: String,
    at: Stamp,
    /// Nothing for a day, so the nightly backup holds an old copy.
    pub late: bool,
}

/// Named as the app names itself, when its repo tells which one it is, or else after its folder.
pub fn sent(app: &App) -> Result<Vec<Sent>> {
    let mut all = vec![];
    for d in devices(app)? {
        let Ok(files) = std::fs::read_dir(backups(app, d.id, &d.name)) else { continue };
        for path in files.flatten().map(|f| f.path()).filter(|p| p.extension().is_some_and(|e| e == "tar")) {
            let folder = path.file_stem().unwrap_or_default().to_string_lossy();
            let from = |s: &&Service| s.code.as_ref().is_some_and(|c| c.repo.rsplit('/').next() == Some(&*folder));
            let name = d.latest.services.iter().find(from).map_or(folder.to_string(), |s| s.name.clone());
            let at = Stamp(path.metadata()?.modified()?.into());
            all.push(Sent { app: name, device: d.name.clone(), at, late: at.ago() > TimeDelta::hours(LATE_HOURS) });
        }
    }
    all.sort_by(|a, b| (&a.device, &a.app).cmp(&(&b.device, &b.app)));
    Ok(all)
}

async fn back_up(State(app): Ctx, device: Device, Path(name): Path<String>, data: Bytes) -> Result<impl IntoResponse> {
    if name.is_empty() || !name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_') || data.is_empty() {
        return Err(refuse(400, "A backup needs its app's name and its data."));
    }
    let folder = backups(&app, device.id, &device.name);
    std::fs::create_dir_all(&folder)?;
    let part = folder.join(format!("{name}.part"));
    std::fs::write(&part, data)?;
    std::fs::rename(part, folder.join(format!("{name}.tar")))?;
    Ok(done())
}
