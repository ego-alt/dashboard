//! Docker, over its socket. One call lists every container with its health; the few facts
//! the list leaves out (when it started, how often it restarted) take one more each.

use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::time::Duration;

use futures_util::future::join_all;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::error::{Result, refuse};

const MB: f64 = 1024.0 * 1024.0;

pub struct Docker(reqwest::Client);

#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum State {
    Up,
    /// Running, and its health check hasn't passed yet.
    Starting,
    /// Running, but its health check says the app inside isn't answering.
    Degraded,
    Down,
}

#[derive(Clone, Deserialize)]
#[serde(rename_all = "PascalCase")]
pub struct Container {
    pub id: String,
    names: Vec<String>,
    /// Docker's word for it: running, exited, paused...
    #[serde(rename = "State")]
    pub status: String,
    /// As `docker ps` shows it: "Up 2 hours (healthy)".
    #[serde(rename = "Status")]
    summary: String,
    #[serde(default)]
    pub labels: HashMap<String, String>,
}

fn yes(label: &str) -> bool {
    ["1", "true", "yes", "on"].contains(&label.trim().to_lowercase().as_str())
}

impl Container {
    pub fn name(&self) -> &str {
        self.names.first().map_or("", |n| n.trim_start_matches('/'))
    }

    pub fn state(&self) -> State {
        match self.status.as_str() {
            "running" if self.summary.contains("(unhealthy)") => State::Degraded,
            "running" if self.summary.contains("(health: starting)") => State::Starting,
            "running" => State::Up,
            _ => State::Down,
        }
    }

    pub fn label(&self, key: &str) -> Option<&str> {
        self.labels.get(&format!("homehub.{key}")).map(|v| v.trim()).filter(|v| !v.is_empty())
    }

    /// What people call it: its label's name, or its own.
    pub fn title(&self) -> &str {
        self.label("name").unwrap_or(self.name())
    }

    /// Whether it has a tile on Services.
    pub fn on_services(&self) -> bool {
        self.label("enable").is_some_and(yes)
    }
}

/// The stack's containers, those Compose runs: not a job's run once and gone (signing an app),
/// nor the replacements still waiting: while Compose updates one, the new container is there
/// beside the old, named after it with an id in front ("a3c9b40474cb_tapes").
fn settled(mut containers: Vec<Container>) -> Vec<Container> {
    containers.retain(|c| c.labels.contains_key("com.docker.compose.service"));
    let names: HashSet<String> = containers.iter().map(|c| c.name().to_string()).collect();
    containers.retain(|c| {
        let old = c.name().split_once('_').filter(|(id, _)| id.len() == 12 && id.bytes().all(|b| b.is_ascii_hexdigit()));
        !old.is_some_and(|(_, name)| names.contains(name))
    });
    containers
}

/// Since when it has been up, or down, and how often Docker restarted it.
#[derive(Default, Serialize)]
pub struct History {
    pub since: Option<String>,
    pub restart_count: i64,
}

/// Readings since the container started; the page works out rates from two of them.
#[derive(Serialize)]
pub struct Stats {
    cpu_total: u64,
    system_cpu: u64,
    online_cpus: u64,
    mem_used_mb: f64,
    mem_percent: f64,
}

#[derive(Serialize)]
pub struct Row {
    pub id: String,
    pub name: String,
    title: String,
    pub state: State,
    pub status: String,
    hub: bool,
    #[serde(flatten)]
    pub history: History,
    #[serde(flatten)]
    stats: Option<Stats>,
}

impl Docker {
    pub fn new(socket: &Path) -> Self {
        let client = reqwest::Client::builder().unix_socket(socket.to_path_buf()).timeout(Duration::from_secs(60));
        Self(client.build().expect("a client for Docker"))
    }

    async fn ask(&self, request: reqwest::RequestBuilder) -> Result<reqwest::Response> {
        let answer = request.send().await.map_err(|_| refuse(503, "can't reach Docker"))?;
        if answer.status().as_u16() < 400 {
            return Ok(answer);
        }
        let why = answer.json::<Value>().await.unwrap_or_default();
        Err(refuse(400, why["message"].as_str().unwrap_or("Docker refused.")))
    }

    async fn get(&self, path: &str) -> Result<reqwest::Response> {
        self.ask(self.0.get(format!("http://docker{path}"))).await
    }

    pub async fn list(&self) -> Result<Vec<Container>> {
        Ok(settled(self.get("/containers/json?all=1").await?.json().await?))
    }

    async fn inspect(&self, id: &str) -> Result<Value> {
        Ok(self.get(&format!("/containers/{id}/json")).await?.json().await?)
    }

    pub async fn history(&self, container: &Container) -> History {
        let Ok(facts) = self.inspect(&container.id).await else { return History::default() };
        let at = if container.status == "running" { "StartedAt" } else { "FinishedAt" };
        // "0001-01-01..." is Docker's way of saying never.
        let since = facts["State"][at].as_str().filter(|t| !t.is_empty() && !t.starts_with("0001"));
        History { since: since.map(str::to_string), restart_count: facts["RestartCount"].as_i64().unwrap_or(0) }
    }

    async fn stats(&self, id: &str) -> Option<Stats> {
        let s: Value = self.get(&format!("/containers/{id}/stats?stream=false&one-shot=true")).await.ok()?.json().await.ok()?;
        let (cpu, memory) = (&s["cpu_stats"], &s["memory_stats"]);
        // What the container needs, without the file cache the kernel would give back.
        let used = memory["usage"].as_u64()?.saturating_sub(memory["stats"]["inactive_file"].as_u64().unwrap_or(0)) as f64;
        let limit = memory["limit"].as_f64().filter(|l| *l > 0.0);
        Some(Stats {
            cpu_total: cpu["cpu_usage"]["total_usage"].as_u64()?,
            system_cpu: cpu["system_cpu_usage"].as_u64()?,
            online_cpus: cpu["online_cpus"].as_u64().unwrap_or(1),
            mem_used_mb: round(used / MB, 1),
            mem_percent: limit.map_or(0.0, |l| round(100.0 * used / l, 1)),
        })
    }

    /// Every container as Monitor shows it, everything asked at once.
    pub async fn rows(&self, with_stats: bool) -> Result<Vec<Row>> {
        let containers = self.list().await?;
        Ok(join_all(containers.iter().map(async |c| {
            let stats = async { if with_stats && c.status == "running" { self.stats(&c.id).await } else { None } };
            let (history, stats) = tokio::join!(self.history(c), stats);
            Row {
                id: c.id.clone(),
                name: c.name().into(),
                title: c.title().into(),
                state: c.state(),
                status: c.status.clone(),
                hub: c.on_services(),
                history,
                stats,
            }
        }))
        .await)
    }

    /// The name behind a name or an id, however it was written, and whether it's an app.
    pub async fn identify(&self, id: &str) -> Result<(String, bool)> {
        let facts = self.inspect(id).await?;
        let name = facts["Name"].as_str().unwrap_or("").trim_start_matches('/').to_string();
        Ok((name, facts["Config"]["Labels"]["homehub.enable"].as_str().is_some_and(yes)))
    }

    pub async fn act(&self, id: &str, verb: &str) -> Result<()> {
        self.ask(self.0.post(format!("http://docker/containers/{id}/{verb}"))).await.map(|_| ())
    }

    pub async fn logs(&self, id: &str, tail: u32) -> Result<String> {
        let answer = self.get(&format!("/containers/{id}/logs?stdout=1&stderr=1&timestamps=1&tail={tail}")).await?;
        let framed = answer.headers().get("content-type").is_some_and(|t| t.as_bytes().ends_with(b"multiplexed-stream"));
        let body = answer.bytes().await?;
        Ok(if framed { unframe(&body) } else { String::from_utf8_lossy(&body).into_owned() })
    }
}

/// Docker sends output in pieces, each behind 8 bytes: which stream, then its length.
fn unframe(mut body: &[u8]) -> String {
    let mut out = Vec::with_capacity(body.len());
    while let Some((head, rest)) = body.split_first_chunk::<8>() {
        let length = u32::from_be_bytes([head[4], head[5], head[6], head[7]]) as usize;
        let (piece, rest) = rest.split_at(length.min(rest.len()));
        out.extend_from_slice(piece);
        body = rest;
    }
    String::from_utf8_lossy(&out).into_owned()
}

pub fn round(value: f64, places: i32) -> f64 {
    let scale = 10f64.powi(places);
    (value * scale).round() / scale
}

#[cfg(test)]
mod tests {
    use super::*;

    fn container(status: &str, summary: &str) -> Container {
        Container {
            id: "1".into(),
            names: vec!["/music".into()],
            status: status.into(),
            summary: summary.into(),
            labels: HashMap::from([("com.docker.compose.service".into(), "music".into())]),
        }
    }

    #[test]
    fn a_containers_state_is_read_from_the_list() {
        assert_eq!(container("running", "Up 2 hours (healthy)").state(), State::Up);
        assert_eq!(container("running", "Up 2 hours").state(), State::Up);
        assert_eq!(container("running", "Up 2 hours (unhealthy)").state(), State::Degraded);
        assert_eq!(container("running", "Up 2 seconds (health: starting)").state(), State::Starting);
        assert_eq!(container("exited", "Exited (0) 2 hours ago").state(), State::Down);
        assert_eq!(container("paused", "Up 2 hours (Paused)").state(), State::Down);
        assert_eq!(container("running", "").name(), "music");
    }

    #[test]
    fn a_replacement_waits_its_turn() {
        let named = |names: &[&str]| -> Vec<Container> {
            names.iter().map(|n| Container { names: vec![format!("/{n}")], ..container("created", "Created") }).collect()
        };
        let kept = |names: &[&str]| settled(named(names)).iter().map(|c| c.name().to_string()).collect::<Vec<_>>();
        assert_eq!(kept(&["a3c9b40474cb_tapes", "tapes", "library"]), ["tapes", "library"]);
        assert_eq!(kept(&["a3c9b40474cb_tapes", "library"]), ["a3c9b40474cb_tapes", "library"], "the old one is gone");
        assert_eq!(kept(&["my_tapes", "tapes"]), ["my_tapes", "tapes"]);
    }

    #[test]
    fn a_job_run_once_is_not_the_stacks() {
        let job =
            Container { names: vec!["/goofy_elgamal".into()], labels: HashMap::new(), ..container("running", "Up 2 seconds") };
        let kept: Vec<String> =
            settled(vec![job, container("running", "Up 2 hours")]).iter().map(|c| c.name().to_string()).collect();
        assert_eq!(kept, ["music"]);
    }

    #[test]
    fn logs_lose_their_framing() {
        assert_eq!(unframe(b"\x01\0\0\0\0\0\0\x03one\x02\0\0\0\0\0\0\x04 two"), "one two");
        assert_eq!(unframe(b"\x01\0\0\0\0\0\0\x09cut"), "cut");
    }
}
