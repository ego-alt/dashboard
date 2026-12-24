//! What the Deploy tab and the phone apps read from GitHub: the owner's repos, each one's
//! newest commit with its CI result, files, releases. Answers are kept a few minutes.

use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::Value;

use crate::App;
use crate::config::Config;

const COMMIT_FOR: Duration = Duration::from_secs(120);
const REPOS_FOR: Duration = Duration::from_secs(300);
const RELEASE_FOR: Duration = Duration::from_secs(120);
/// A failure is asked again sooner.
const FAILURE_FOR: Duration = Duration::from_secs(30);

#[derive(Clone, Serialize)]
pub struct Repo {
    pub repo: String,
    pub name: String,
    pub description: String,
    pub branch: String,
    pub pushed_at: Option<String>,
    pub private: bool,
}

#[derive(Clone, Serialize)]
pub struct Commit {
    pub sha: String,
    message: String,
    at: Option<String>,
    ci: &'static str,
}

/// A release with an APK, tagged v<version code> and named after its version.
#[derive(Clone, Serialize)]
pub struct Release {
    pub version_code: i64,
    pub version_name: String,
    notes: String,
    pub published_at: Option<String>,
    pub size: Option<u64>,
    /// Where to fetch it: through the API with a token, which private repos need.
    #[serde(skip)]
    pub url: String,
}

struct Kept<T>(Mutex<HashMap<String, (Instant, Option<T>)>>);

impl<T: Clone> Kept<T> {
    fn fresh(&self, key: &str, keep: Duration) -> Option<Option<T>> {
        let kept = self.0.lock().unwrap_or_else(|p| p.into_inner());
        let (at, value) = kept.get(key)?;
        (at.elapsed() < if value.is_some() { keep } else { FAILURE_FOR }).then(|| value.clone())
    }

    fn put(&self, key: &str, value: Option<T>) -> Option<T> {
        self.0.lock().unwrap_or_else(|p| p.into_inner()).insert(key.into(), (Instant::now(), value.clone()));
        value
    }

    /// The last answer however old, and whether it's time to ask again. Saying so counts as
    /// asking, so one caller does; a failure leaves the answer to be asked for again.
    fn last(&self, key: &str, keep: Duration) -> Option<(T, bool)> {
        let mut kept = self.0.lock().unwrap_or_else(|p| p.into_inner());
        let (at, value) = kept.get_mut(key)?;
        let value = value.clone()?;
        let old = at.elapsed() >= keep;
        if old {
            *at = Instant::now().checked_sub(keep.saturating_sub(FAILURE_FOR)).unwrap_or_else(Instant::now);
        }
        Some((value, old))
    }
}

impl<T> Default for Kept<T> {
    fn default() -> Self {
        Self(Mutex::default())
    }
}

#[derive(Default)]
pub struct GitHub {
    commits: Kept<Commit>,
    repos: Kept<Vec<Repo>>,
    releases: Kept<Release>,
    problem: Mutex<&'static str>,
}

/// owner/Repo-Name → repo-name: its route and its container.
pub fn app_name(repo: &str) -> String {
    repo.rsplit('/').next().unwrap_or(repo).to_lowercase()
}

fn text(value: &Value) -> Option<String> {
    value.as_str().map(str::to_string)
}

impl GitHub {
    /// Why GitHub last failed to answer; empty when it's fine.
    pub fn problem(&self) -> &'static str {
        *self.problem.lock().unwrap_or_else(|p| p.into_inner())
    }

    #[cfg(test)]
    pub fn forget(&self) {
        self.releases.0.lock().unwrap().clear();
    }

    /// The newest commit if it's known already, without asking.
    pub fn known_commit(&self, repo: &str, branch: &str) -> Option<Commit> {
        self.commits.fresh(&format!("{repo}:{branch}"), COMMIT_FOR).flatten()
    }
}

fn request(app: &App, url: &str, accept: &str) -> reqwest::RequestBuilder {
    let asked = app.http.get(url).header("Accept", accept);
    match app.config.github_token.as_str() {
        "" => asked,
        token => asked.bearer_auth(token),
    }
}

async fn api(app: &App, path: &str) -> Option<Value> {
    let answer = request(app, &format!("{}{path}", app.config.github_api), "application/vnd.github+json").send().await;
    let problem = match answer.as_ref().map(|a| a.status().as_u16()) {
        Ok(200) => Some(""),
        Ok(403 | 429) if app.config.github_token.is_empty() => {
            Some("GitHub's rate limit is used up for now; set DEPLOY_GITHUB_TOKEN on the Pi to raise it.")
        }
        Ok(403 | 429) => Some("GitHub's rate limit is used up for now."),
        Ok(401) => Some("GitHub refused DEPLOY_GITHUB_TOKEN; it may have expired."),
        Ok(_) => None,
        Err(_) => Some("GitHub isn't answering."),
    };
    if let Some(problem) = problem {
        *app.github.problem.lock().unwrap_or_else(|p| p.into_inner()) = problem;
    }
    answer.ok().filter(|a| a.status() == 200)?.json().await.ok()
}

/// A file from a repo, or None.
pub async fn file(app: &App, repo: &str, branch: &str, path: &str) -> Option<String> {
    // Without a token, not through the API: that would count against its limit.
    let asked = if app.config.github_token.is_empty() {
        app.http.get(format!("{}/{repo}/{branch}/{path}", app.config.github_raw))
    } else {
        let url = format!("{}/repos/{repo}/contents/{path}?ref={branch}", app.config.github_api);
        request(app, &url, "application/vnd.github.raw")
    };
    asked.send().await.ok().filter(|a| a.status() == 200)?.text().await.ok()
}

pub async fn latest_commit(app: &App, repo: &str, branch: &str) -> Option<Commit> {
    let key = format!("{repo}:{branch}");
    if let Some(known) = app.github.commits.fresh(&key, COMMIT_FOR) {
        return known;
    }
    let commit = async {
        let c = api(app, &format!("/repos/{repo}/commits/{branch}")).await?;
        let sha = text(&c["sha"])?;
        let runs = api(app, &format!("/repos/{repo}/actions/workflows/ci.yml/runs?head_sha={sha}&per_page=5")).await;
        let first_line = c["commit"]["message"].as_str().unwrap_or("").lines().next().unwrap_or("");
        Some(Commit {
            message: first_line.chars().take(120).collect(),
            at: text(&c["commit"]["committer"]["date"]),
            ci: ci_result(runs.as_ref().and_then(|r| r["workflow_runs"].as_array()).map_or(&[], Vec::as_slice)),
            sha,
        })
    };
    app.github.commits.put(&key, commit.await)
}

/// passed, failed, running or none. The Pi's deploy script goes by the same rule
/// (scripts/ci.py): tests/ci.json holds both to it.
fn ci_result(runs: &[Value]) -> &'static str {
    if runs.is_empty() {
        return "none";
    }
    if runs.iter().any(|r| r["status"] != "completed") {
        return "running";
    }
    // A push can start two runs, of which one is cancelled: only finished ones count.
    let mut finished = runs.iter().filter(|r| r["conclusion"] != "cancelled" && r["conclusion"] != "skipped").peekable();
    if finished.peek().is_some() && finished.all(|r| r["conclusion"] == "success") { "passed" } else { "failed" }
}

/// The owner's own repos, newest push first; None when GitHub doesn't answer.
pub async fn repos(app: &App) -> Option<Vec<Repo>> {
    if let Some(known) = app.github.repos.fresh("", REPOS_FOR) {
        return known;
    }
    let owner = &app.config.github_owner;
    let path = if app.config.github_token.is_empty() {
        format!("/users/{owner}/repos?per_page=100&sort=pushed")
    } else {
        "/user/repos?affiliation=owner&per_page=100&sort=pushed".into()
    };
    let ours = |r: &Value| {
        let repo = text(&r["full_name"])?;
        let kept = repo.split('/').next()?.eq_ignore_ascii_case(owner) && r["fork"] != true && r["archived"] != true;
        kept.then(|| Repo {
            name: app_name(&repo),
            description: text(&r["description"]).unwrap_or_default(),
            branch: text(&r["default_branch"]).unwrap_or_else(|| "main".into()),
            pushed_at: text(&r["pushed_at"]),
            private: r["private"] == true,
            repo,
        })
    };
    let found = api(app, &path).await.and_then(|r| Some(r.as_array()?.iter().filter_map(ours).collect()));
    app.github.repos.put("", found)
}

pub async fn latest_release(app: &App, repo: &str) -> Option<Release> {
    match app.github.releases.fresh(repo, RELEASE_FOR) {
        Some(known) => known,
        None => app.github.releases.put(repo, ask_release(app, repo).await),
    }
}

/// The last release seen, at once; when that's old, GitHub is asked again behind it.
pub async fn last_release(app: &Arc<App>, repo: &str) -> Option<Release> {
    let Some((release, old)) = app.github.releases.last(repo, RELEASE_FOR) else { return latest_release(app, repo).await };
    if old {
        let (app, repo) = (app.clone(), repo.to_string());
        tokio::spawn(async move {
            if let Some(new) = ask_release(&app, &repo).await {
                app.github.releases.put(&repo, Some(new));
            }
        });
    }
    Some(release)
}

async fn ask_release(app: &App, repo: &str) -> Option<Release> {
    let r = api(app, &format!("/repos/{repo}/releases/latest")).await?;
    let tag = r["tag_name"].as_str()?;
    let apk = r["assets"].as_array()?.iter().find(|a| a["name"].as_str().is_some_and(|n| n.ends_with(".apk")))?;
    let from = if app.config.github_token.is_empty() { &apk["browser_download_url"] } else { &apk["url"] };
    Some(Release {
        version_code: tag.strip_prefix('v').unwrap_or(tag).parse().ok()?,
        version_name: r["name"].as_str().filter(|n| !n.is_empty()).unwrap_or(tag).trim().into(),
        notes: r["body"].as_str().unwrap_or("").trim().into(),
        published_at: text(&r["published_at"]),
        size: apk["size"].as_u64(),
        url: text(from)?,
    })
}

/// Starts fetching a release's APK. Without the API's header GitHub answers with JSON.
pub fn apk(app: &App, release: &Release) -> reqwest::RequestBuilder {
    request(app, &release.url, "application/octet-stream").timeout(Duration::from_secs(600))
}

pub fn client() -> reqwest::Client {
    reqwest::Client::builder()
        .user_agent("home-stack-dashboard")
        .timeout(Duration::from_secs(10))
        .build()
        .expect("an HTTP client")
}

/// Whether there's a token, without which GitHub hides private repos.
pub fn sees_private(config: &Config) -> bool {
    !config.github_token.is_empty()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_commit_passes_ci_by_the_shared_rule() {
        let cases: Value = serde_json::from_str(include_str!("../tests/ci.json")).unwrap();
        for case in cases.as_array().unwrap() {
            assert_eq!(ci_result(case["runs"].as_array().unwrap()), case["result"], "{case}");
        }
    }
}
