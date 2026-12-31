//! The server as a browser meets it, with a stand-in for Docker and another for GitHub.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use axum::body::Body;
use axum::extract::{Request, State};
use axum::http::{HeaderMap, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::{Json, Router};
use chrono::{TimeDelta, TimeZone, Utc};
use rusqlite::params;
use serde_json::{Value, json};
use tower::ServiceExt;

use crate::auth::User;
use crate::config::Config;
use crate::docker::State as Health;
use crate::routes::users;
use crate::secrets::totp_now;
use crate::server::router;
use crate::stamp::Stamp;
use crate::uptime::{record, strips, tidy};
use crate::{App, db};

const PASSWORD: &str = "hunter2-secret";

// ---------- the stand-ins ----------

/// Answers with whatever a test put at a path, and remembers who asked.
#[derive(Clone, Default)]
struct Fake {
    answers: Arc<Mutex<HashMap<String, Vec<u8>>>>,
    asked: Arc<Mutex<Vec<String>>>,
}

impl Fake {
    fn put(&self, path: &str, answer: impl ToString) {
        self.answers.lock().unwrap().insert(path.into(), answer.to_string().into_bytes());
    }

    fn asked(&self, path: &str) -> usize {
        self.asked.lock().unwrap().iter().filter(|a| a.ends_with(path)).count()
    }

    fn router(self) -> Router {
        async fn answer(State(fake): State<Fake>, request: Request) -> Response {
            let path = request.uri().path().to_string();
            fake.asked.lock().unwrap().push(format!("{} {path}", request.method()));
            match fake.answers.lock().unwrap().get(&path) {
                Some(body) => body.clone().into_response(),
                None => (StatusCode::NOT_FOUND, Json(json!({"message": "no such thing"}))).into_response(),
            }
        }
        Router::new().fallback(answer).with_state(self)
    }
}

struct Home {
    app: Arc<App>,
    docker: Fake,
    github: Fake,
    _files: tempfile::TempDir,
}

impl Home {
    async fn new() -> Self {
        Self::with(|_| ()).await
    }

    async fn with(change: impl FnOnce(&mut Config)) -> Self {
        let files = tempfile::tempdir().unwrap();
        let at = |name: &str| files.path().join(name);
        let (docker, github) = (Fake::default(), Fake::default());
        docker.put("/containers/json", "[]");
        let socket = tokio::net::UnixListener::bind(at("docker.sock")).unwrap();
        tokio::spawn(axum::serve(socket, docker.clone().router()).into_future());
        let web = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}", web.local_addr().unwrap());
        tokio::spawn(axum::serve(web, github.clone().router()).into_future());
        std::fs::create_dir_all(at("pages/assets")).unwrap();
        std::fs::write(at("pages/index.html"), "<!doctype html>the page").unwrap();
        std::fs::write(at("pages/assets/app-1.js"), "the code").unwrap();
        std::fs::write(at("pages/assets/app-1.js.br"), "squeezed").unwrap();
        let mut config = Config {
            database: at("dashboard.db"),
            pages: at("pages"),
            deploy: at("deploy"),
            apks: at("apks"),
            backup_status: at("backup.json"),
            docker_socket: at("docker.sock"),
            internal_secret: "s3cret".into(),
            origins: vec!["https://home.local".into()],
            github_owner: "ego-alt".into(),
            github_token: String::new(),
            github_api: url.clone(),
            github_raw: format!("{url}/raw"),
            breaches: format!("{url}/range"),
        };
        change(&mut config);
        Self { app: App::new(config).unwrap(), docker, github, _files: files }
    }

    fn deploy(&self, path: &str) -> PathBuf {
        self.app.config.deploy.join(path)
    }

    fn write(&self, path: &str, text: &str) {
        let path = self.deploy(path);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, text).unwrap();
    }

    async fn add(&self, name: &str, admin: bool) -> User {
        users::add(&self.app, name, PASSWORD.into(), "", admin).await.unwrap()
    }

    fn visitor(&self) -> Browser {
        Browser { app: self.app.clone(), cookie: String::new(), headers: vec![] }
    }

    async fn signed_in(&self, name: &str) -> Browser {
        let mut browser = self.visitor();
        // Not what's being tested, and five a minute isn't many.
        self.app.limit.reset();
        assert_eq!(browser.sign_in(name, PASSWORD).await.status, 200);
        browser
    }

    async fn admin(&self) -> Browser {
        self.add("root", true).await;
        self.signed_in("root").await
    }

    async fn member(&self) -> Browser {
        self.add("bob", false).await;
        self.signed_in("bob").await
    }

    /// Repos on GitHub, each with whether it's private and its files.
    fn repos(&self, repos: &[(&str, bool, Files)]) {
        let list = repos.iter().map(
            |(name, private, _)| json!({"full_name": format!("ego-alt/{name}"), "default_branch": "main", "private": private}),
        );
        let list = Value::Array(list.collect());
        self.github.put("/users/ego-alt/repos", &list);
        self.github.put("/user/repos", &list);
        for (name, _, files) in repos {
            for (path, text) in *files {
                self.github.put(&format!("/raw/ego-alt/{name}/main/{path}"), text);
                self.github.put(&format!("/repos/ego-alt/{name}/contents/{path}"), text);
            }
        }
    }
}

type Files<'a> = &'a [(&'a str, &'a str)];

struct Browser {
    app: Arc<App>,
    cookie: String,
    headers: Vec<(&'static str, String)>,
}

struct Answer {
    status: u16,
    headers: HeaderMap,
    text: String,
}

impl Answer {
    fn json(&self) -> Value {
        serde_json::from_str(&self.text).unwrap_or_else(|_| panic!("not JSON: {}", self.text))
    }

    fn detail(&self) -> String {
        self.json()["detail"].as_str().unwrap().into()
    }

    fn header(&self, name: &str) -> &str {
        self.headers.get(name).map_or("", |v| v.to_str().unwrap())
    }
}

impl Browser {
    fn with(mut self, name: &'static str, value: impl ToString) -> Self {
        self.headers.push((name, value.to_string()));
        self
    }

    async fn send(&mut self, method: &str, path: &str, kind: &str, body: String) -> Answer {
        let mut request = Request::builder().method(method).uri(path).header("host", "dash").header(header::CONTENT_TYPE, kind);
        if !self.cookie.is_empty() {
            request = request.header(header::COOKIE, format!("other=1; {}", self.cookie));
        }
        for (name, value) in &self.headers {
            request = request.header(*name, value);
        }
        let answer = router(self.app.clone()).oneshot(request.body(Body::from(body)).unwrap()).await.unwrap();
        if let Some(cookie) = answer.headers().get(header::SET_COOKIE) {
            self.cookie = cookie.to_str().unwrap().split(';').next().unwrap().into();
        }
        let (status, headers) = (answer.status().as_u16(), answer.headers().clone());
        let body = axum::body::to_bytes(answer.into_body(), usize::MAX).await.unwrap();
        Answer { status, headers, text: String::from_utf8_lossy(&body).into() }
    }

    async fn get(&mut self, path: &str) -> Answer {
        self.send("GET", path, "", String::new()).await
    }

    async fn put(&mut self, path: &str, body: &str) -> Answer {
        self.send("PUT", path, "application/x-tar", body.into()).await
    }

    async fn delete(&mut self, path: &str) -> Answer {
        self.send("DELETE", path, "", String::new()).await
    }

    async fn post(&mut self, path: &str, fields: &[(&str, &str)]) -> Answer {
        let form = reqwest::Url::parse_with_params("http://x/", fields).unwrap().query().unwrap_or("").to_string();
        self.send("POST", path, "application/x-www-form-urlencoded", form).await
    }

    async fn json(&mut self, path: &str, body: Value) -> Answer {
        self.send("POST", path, "application/json", body.to_string()).await
    }

    async fn sign_in(&mut self, name: &str, password: &str) -> Answer {
        self.post("/login", &[("username", name), ("password", password)]).await
    }

    async fn code(&mut self, path: &str, code: &str) -> Answer {
        self.app.limit.reset();
        self.post(path, &[("code", code)]).await
    }
}

/// Waits a moment for work going on behind a request.
async fn soon(what: impl Fn() -> bool) {
    for _ in 0..200 {
        if what() {
            return;
        }
        tokio::time::sleep(std::time::Duration::from_millis(10)).await;
    }
    panic!("it never happened");
}

/// A container as Docker lists it, one Compose runs.
fn container(name: &str, status: &str, summary: &str, mut labels: Value) -> Value {
    labels["com.docker.compose.service"] = json!(name);
    json!({"Id": format!("{name}-id"), "Names": [format!("/{name}")], "State": status, "Status": summary, "Labels": labels})
}

// ---------- signing in ----------

#[tokio::test]
async fn only_the_front_door_is_open() {
    let home = Home::new().await;
    let mut stranger = home.visitor();
    assert_eq!(stranger.get("/ping").await.json(), json!({"message": "pong"}));
    for path in
        ["/me", "/auth/verify", "/auth/sessions", "/auth/tokens", "/auth/login-events", "/services", "/uptime", "/phone-apps"]
    {
        assert_eq!(stranger.get(path).await.status, 401, "{path}");
    }
    let admins = [
        "/users",
        "/containers",
        "/containers/x/logs",
        "/stats/system",
        "/devices",
        "/models/usage?days=1",
        "/backups/status",
        "/stack/status",
        "/stack/logs?app=x&lines=1",
        "/deploy/apps",
        "/deploy/apps/latest",
        "/deploy/repos",
        "/deploy/apps/x/log",
    ];
    let mut bob = home.member().await;
    for path in admins {
        assert_eq!(stranger.get(path).await.status, 401, "{path}");
        assert_eq!(bob.get(path).await.status, 403, "{path}");
    }
    for path in ["/containers/x/stop", "/system/shutdown", "/deploy/apps/library/deploy", "/users/1/reset-2fa"] {
        assert_eq!(stranger.post(path, &[]).await.status, 401, "{path}");
        assert_eq!(bob.post(path, &[]).await.status, 403, "{path}");
    }
}

#[tokio::test]
async fn signed_in_until_you_sign_out() {
    let home = Home::new().await;
    home.add("bob", false).await;
    let mut bob = home.visitor().with("x-forwarded-proto", "https");
    let answer = bob.sign_in("bob", PASSWORD).await;
    assert_eq!(answer.json(), json!({"ok": true, "username": "bob"}));
    let cookie = answer.header("set-cookie");
    for part in ["HttpOnly", "Max-Age=1209600", "Path=/", "SameSite=strict", "Secure"] {
        assert!(cookie.contains(part), "{cookie}");
    }
    let me = bob.get("/me").await.json();
    assert_eq!((&me["username"], &me["is_admin"], &me["totp_enabled"]), (&json!("bob"), &json!(false), &json!(false)));
    let verified = bob.get("/auth/verify").await;
    assert_eq!((verified.status, verified.header("x-user")), (200, "bob"));
    let signed_in = bob.cookie.clone();
    bob.post("/logout", &[]).await;
    assert_eq!(bob.cookie, "session=");
    bob.cookie = signed_in;
    assert_eq!(bob.get("/me").await.status, 401);
}

#[tokio::test]
async fn failures_say_little_and_are_noted() {
    let home = Home::new().await;
    let mut bob = home.member().await;
    let mut stranger = home.visitor().with("user-agent", "curl");
    assert_eq!(stranger.sign_in("bob", "wrong").await.detail(), "bad credentials");
    assert_eq!(stranger.sign_in("nobody", "wrong").await.detail(), "bad credentials");
    let events = bob.get("/auth/login-events").await.json();
    assert_eq!(events.as_array().unwrap().len(), 2);
    assert_eq!((&events[0]["reason"], &events[0]["user_agent"]), (&json!("bad-password"), &json!("curl")));
    assert_eq!((&events[1]["success"], &events[1]["reason"]), (&json!(true), &Value::Null));
}

#[tokio::test]
async fn guessing_is_slowed_down() {
    let home = Home::new().await;
    let mut bob = home.member().await;
    home.app.limit.reset();
    let mut stranger = home.visitor();
    for _ in 0..5 {
        assert_eq!(stranger.sign_in("nobody", "wrong").await.status, 401);
    }
    assert_eq!(stranger.sign_in("bob", PASSWORD).await.status, 429);
    for _ in 0..5 {
        assert_eq!(bob.post("/auth/totp/enable", &[("code", "000000")]).await.status, 400);
    }
    assert_eq!(bob.post("/auth/totp/enable", &[("code", "000000")]).await.status, 429);
}

#[tokio::test]
async fn a_session_in_use_lasts_and_an_old_one_ends() {
    let home = Home::new().await;
    let mut bob = home.member().await;
    let set = |days: i64| {
        let (now, seen) = (Stamp::now(), Stamp::now() - TimeDelta::hours(1));
        home.app
            .db
            .run("UPDATE user_sessions SET expires_at = ?, last_seen_at = ?", params![now + TimeDelta::days(days), seen])
            .unwrap()
    };
    let left = || {
        let until: Stamp = home.app.db.get("SELECT expires_at FROM user_sessions", [], |r| r.get(0)).unwrap().unwrap();
        (until.0 - Utc::now()).num_hours()
    };
    set(10);
    bob.get("/me").await;
    assert_eq!(left(), 239);
    set(3);
    bob.get("/me").await;
    assert_eq!(left(), 335);
    set(-1);
    assert_eq!(bob.get("/me").await.status, 401);
    tidy(&home.app, Stamp::now()).unwrap();
    assert_eq!(home.app.db.get("SELECT count(*) FROM user_sessions", [], |r| r.get::<_, i64>(0)).unwrap(), Some(0));
}

#[tokio::test]
async fn another_sites_page_cant_change_anything() {
    let home = Home::new().await;
    home.add("bob", false).await;
    for (origin, status) in [("https://evil.example", 403), ("null", 403), ("https://home.local", 200), ("http://dash", 200)] {
        home.app.limit.reset();
        assert_eq!(home.visitor().with("origin", origin).sign_in("bob", PASSWORD).await.status, status, "{origin}");
    }
    assert_eq!(home.visitor().with("origin", "https://evil.example").get("/ping").await.status, 200);
}

#[tokio::test]
async fn the_page_answers_every_address_that_isnt_an_endpoint() {
    let home = Home::new().await;
    let mut anyone = home.visitor().with("accept-encoding", "gzip, br");
    for path in ["/", "/login", "/logout", "/admin/monitor"] {
        let page = anyone.get(path).await;
        assert_eq!((page.status, page.header("cache-control")), (200, "no-cache"), "{path}");
        assert!(page.text.contains("the page"));
    }
    let code = anyone.get("/assets/app-1.js").await;
    assert_eq!((code.text.as_str(), code.header("content-encoding")), ("squeezed", "br"));
    assert!(code.header("cache-control").contains("immutable"));
    assert_eq!(anyone.get("/assets/app-0.js").await.status, 404);
    assert_eq!(anyone.get("/..%2f..%2fetc/passwd").await.header("content-type"), "text/html");
    assert_eq!(anyone.post("/nothing", &[]).await.status, 405);
}

// ---------- your account ----------

#[tokio::test]
async fn changing_your_password_can_end_the_other_sessions() {
    let home = Home::new().await;
    let (mut here, mut there) = (home.member().await, home.signed_in("bob").await);
    let change = async |b: &mut Browser, current: &str, new: &str, others: &str| {
        home.app.limit.reset();
        b.post("/me/password", &[("current_password", current), ("new_password", new), ("sign_out_others", others)]).await
    };
    assert_eq!(change(&mut here, "wrong", "correct horse", "true").await.detail(), "current password is wrong");
    assert_eq!(change(&mut here, PASSWORD, "short", "true").await.detail(), "password must be at least 8 characters");
    // "password1", as its hash is listed: E38AD214943DAAD1D64C102FAEC29DE4AFE9DA3D
    home.github.put("/range/E38AD", "0018A45C4D1DEF81644B54AB7F969B88D65:3\r\n214943DAAD1D64C102FAEC29DE4AFE9DA3D:2427158\r\n");
    assert!(change(&mut here, PASSWORD, "password1", "true").await.detail().contains("2,427,158 known breach"));
    assert_eq!(change(&mut here, PASSWORD, "correct horse", "false").await.json()["sessions_ended"], 0);
    assert_eq!(there.get("/me").await.status, 200);
    assert_eq!(change(&mut here, "correct horse", "battery staple", "true").await.json()["sessions_ended"], 1);
    assert_eq!((here.get("/me").await.status, there.get("/me").await.status), (200, 401));
}

#[tokio::test]
async fn you_can_sign_out_your_other_sessions_but_no_one_elses() {
    let home = Home::new().await;
    let mut root = home.admin().await;
    let (mut here, mut there, mut third) = (home.member().await, home.signed_in("bob").await, home.signed_in("bob").await);
    let sessions = here.get("/auth/sessions").await.json();
    assert_eq!(
        (sessions.as_array().unwrap().len(), &sessions[0]["current"], &sessions[1]["current"]),
        (3, &json!(true), &json!(false))
    );
    assert!(!sessions.to_string().contains(here.cookie.trim_start_matches("session=")));
    let id = |s: &Value| s["id"].as_str().unwrap().to_string();
    assert_eq!(root.delete(&format!("/auth/sessions/{}", id(&sessions[1]))).await.status, 404);
    assert_eq!(here.delete(&format!("/auth/sessions/{}", id(&sessions[0]))).await.status, 400);
    assert_eq!(here.delete(&format!("/auth/sessions/{}", id(&sessions[1]))).await.status, 200);
    assert_eq!(here.post("/auth/sessions/revoke-others", &[]).await.json()["sessions_ended"], 1);
    assert_eq!((there.get("/me").await.status, third.get("/me").await.status, root.get("/me").await.status), (401, 401, 200));
}

#[tokio::test]
async fn a_token_opens_the_apps_and_little_else() {
    let home = Home::new().await;
    let (mut root, mut bob) = (home.admin().await, home.member().await);
    let made = bob.post("/auth/tokens", &[("name", " Capture ")]).await.json();
    let token = made["token"].as_str().unwrap();
    let listed = bob.get("/auth/tokens").await;
    assert_eq!((&listed.json()[0]["name"], &listed.json()[0]["prefix"]), (&json!("Capture"), &json!(token[..8])));
    assert!(!listed.text.contains(token));
    let mut phone = home.visitor().with("authorization", format!("Bearer {token}"));
    assert_eq!(phone.get("/auth/verify").await.header("x-user"), "bob");
    for path in ["/me", "/services", "/auth/tokens"] {
        assert_eq!(phone.get(path).await.status, 401, "{path}");
    }
    assert_eq!(phone.get("/stack/status").await.status, 403);
    assert!(bob.get("/auth/tokens").await.json()[0]["last_used_at"].is_string());
    assert_eq!(root.get("/auth/tokens").await.json(), json!([]));
    assert_eq!(root.delete("/auth/tokens/1").await.status, 404);
    assert_eq!(bob.delete("/auth/tokens/1").await.status, 200);
    assert_eq!(phone.get("/auth/verify").await.status, 401);
}

#[tokio::test]
async fn two_factor_from_start_to_finish() {
    let home = Home::new().await;
    let mut bob = home.member().await;
    let setup = bob.post("/auth/totp/setup", &[]).await.json();
    let secret = setup["secret"].as_str().unwrap().to_string();
    assert!(setup["qr_svg"].as_str().unwrap().contains("<svg") && setup["uri"].as_str().unwrap().contains(&secret));
    // Left unfinished, it asks for nothing.
    assert_eq!(home.signed_in("bob").await.get("/me").await.json()["totp_enabled"], false);
    assert_eq!(bob.code("/auth/totp/enable", "000000").await.detail(), "bad code");
    let on = bob.code("/auth/totp/enable", &totp_now(&secret)).await.json();
    let codes: Vec<_> = on["recovery_codes"].as_array().unwrap().iter().map(|c| c.as_str().unwrap().to_string()).collect();
    assert_eq!((codes.len(), &bob.get("/me").await.json()["totp_recovery_left"]), (10, &json!(10)));
    assert_eq!(bob.post("/auth/totp/setup", &[]).await.status, 409);

    let mut phone = home.visitor();
    assert_eq!(phone.sign_in("bob", PASSWORD).await.json(), json!({"ok": true, "needs_2fa": true}));
    assert_eq!((phone.get("/me").await.status, phone.get("/auth/verify").await.status), (401, 401));
    assert_eq!(phone.code("/auth/totp/verify", "000000").await.status, 401);
    assert_eq!(phone.code("/auth/totp/verify", &totp_now(&secret)).await.status, 200);
    assert_eq!(phone.get("/me").await.status, 200);
    assert_eq!(phone.code("/auth/totp/verify", &totp_now(&secret)).await.detail(), "no pending session");

    for status in [200, 401] {
        let mut lost = home.visitor();
        home.app.limit.reset();
        lost.sign_in("bob", PASSWORD).await;
        assert_eq!(lost.code("/auth/totp/verify", &codes[0].to_uppercase()).await.status, status);
    }
    let reasons: Vec<_> =
        bob.get("/auth/login-events").await.json().as_array().unwrap().iter().map(|e| e["reason"].clone()).collect();
    assert!(reasons.contains(&json!("totp-recovery")) && reasons.contains(&json!("bad-totp")));

    assert_eq!(bob.code("/auth/totp/recovery-codes", &codes[1]).await.status, 400);
    assert_eq!(
        bob.code("/auth/totp/recovery-codes", &totp_now(&secret)).await.json()["recovery_codes"].as_array().unwrap().len(),
        10
    );
    assert_eq!(bob.code("/auth/totp/disable", &codes[1]).await.status, 400);
    assert_eq!(bob.code("/auth/totp/disable", &totp_now(&secret)).await.status, 200);
    assert_eq!(bob.code("/auth/totp/disable", "").await.status, 409);
    assert_eq!(home.signed_in("bob").await.get("/me").await.status, 200);
}

// ---------- people ----------

#[tokio::test]
async fn an_admin_manages_people() {
    let home = Home::new().await;
    let (mut root, mut bob) = (home.admin().await, home.member().await);
    let new = |name, password| [("username", name), ("password", password), ("display_name", ""), ("is_admin", "true")];
    assert_eq!(root.post("/users", &new("bob", PASSWORD)).await.status, 409);
    assert_eq!(root.post("/users", &new("eve", "short")).await.status, 400);
    assert_eq!(root.post("/users", &new(" ", PASSWORD)).await.status, 400);
    let eve = root.post("/users", &new("eve", PASSWORD)).await.json();
    assert_eq!((&eve["display_name"], &eve["is_admin"]), (&json!("eve"), &json!(true)));
    assert_eq!(root.get("/users").await.json().as_array().unwrap().len(), 3);

    bob.post("/auth/tokens", &[("name", "phone")]).await;
    assert_eq!(root.post("/users/2/password", &[("password", "a new password")]).await.json()["sessions_ended"], 1);
    assert_eq!(bob.get("/me").await.status, 401);
    assert_eq!(bob.sign_in("bob", "a new password").await.status, 200);
    assert_eq!(root.post("/users/1/password", &[("password", PASSWORD)]).await.json()["sessions_ended"], 0);

    assert_eq!(root.delete("/users/1").await.detail(), "you can't delete yourself");
    assert_eq!(root.post("/users/1/admin", &[("is_admin", "false")]).await.detail(), "you can't demote yourself");
    assert_eq!(root.post("/users/3/admin", &[("is_admin", "false")]).await.json()["is_admin"], false);
    assert_eq!(root.post("/users/9/admin", &[("is_admin", "false")]).await.status, 404);

    let count = |table: &str| {
        home.app.db.get(&format!("SELECT count(*) FROM {table} WHERE user_id = 2"), [], |r| r.get::<_, i64>(0)).unwrap()
    };
    assert_eq!((count("user_sessions"), count("api_tokens")), (Some(1), Some(1)));
    assert_eq!(root.delete("/users/2").await.status, 200);
    assert_eq!((count("user_sessions"), count("api_tokens"), count("login_events")), (Some(0), Some(0), Some(0)));
    assert_eq!(
        home.app.db.get("SELECT count(*) FROM login_events WHERE username = 'bob'", [], |r| r.get::<_, i64>(0)).unwrap(),
        Some(2)
    );
}

#[tokio::test]
async fn an_admin_can_clear_a_lost_authenticator() {
    let home = Home::new().await;
    let (mut root, mut bob) = (home.admin().await, home.member().await);
    let secret = bob.post("/auth/totp/setup", &[]).await.json()["secret"].as_str().unwrap().to_string();
    bob.code("/auth/totp/enable", &totp_now(&secret)).await;
    assert_eq!(root.get("/users").await.json()[1]["totp_enabled"], true);
    root.post("/users/2/reset-2fa", &[]).await;
    assert_eq!(home.signed_in("bob").await.get("/me").await.json()["totp_enabled"], false);
}

// ---------- containers and services ----------

#[tokio::test]
async fn services_are_the_labelled_containers() {
    let home = Home::new().await;
    let tile = |route: &str, name: &str| json!({"homehub.enable": "true", "homehub.route": route, "homehub.name": name, "homehub.accent": "#ffb020"});
    home.docker.put(
        "/containers/json",
        json!([
            container("tapes", "running", "Up 1 hour (unhealthy)", tile("/tapes/", "Tapes")),
            container("library", "exited", "Exited (0)", tile("/library/", "")),
            container("mcp", "running", "Up", json!({"homehub.enable": "false", "homehub.route": "/mcp/"})),
            container("odd", "running", "Up", json!({"homehub.enable": "true"})),
        ]),
    );
    home.docker.put("/containers/tapes-id/json", json!({"State": {"StartedAt": "2026-12-24T01:02:03.4Z"}}));
    home.docker.put("/containers/library-id/json", json!({"State": {"FinishedAt": "0001-01-01T00:00:00Z"}}));
    home.write("generated/icons/tapes.svg", "<svg/>");
    let mut bob = home.member().await;
    let tiles = bob.get("/services").await.json();
    assert_eq!(tiles.as_array().unwrap().iter().map(|t| &t["title"]).collect::<Vec<_>>(), ["library", "Tapes"]);
    assert_eq!((&tiles[0]["state"], &tiles[0]["since"], &tiles[0]["icon_url"]), (&json!("down"), &Value::Null, &Value::Null));
    assert_eq!((&tiles[1]["state"], &tiles[1]["since"]), (&json!("degraded"), &json!("2026-12-24T01:02:03.4Z")));
    let icon = bob.get(tiles[1]["icon_url"].as_str().unwrap()).await;
    assert_eq!((icon.text.as_str(), icon.header("content-type")), ("<svg/>", "image/svg+xml"));
    assert!(icon.header("content-security-policy").contains("sandbox"));
    assert_eq!(bob.get("/services/library/icon.svg").await.status, 404);
    assert_eq!(bob.get("/services/..%2F..%2Fstatus/icon.svg").await.status, 404);

    home.docker.put("/containers/json", "not Docker");
    let last = bob.get("/services").await;
    assert_eq!(
        (last.status, &last.json()["services"][1]["state"], &last.json()["services"][1]["route"]),
        (503, &json!("unknown"), &json!("/tapes/"))
    );
}

#[tokio::test]
async fn containers_come_with_their_readings() {
    let home = Home::new().await;
    home.docker.put(
        "/containers/json",
        json!([
            container("tapes", "running", "Up 1 hour (healthy)", json!({})),
            container("old", "exited", "Exited (1)", json!({})),
        ]),
    );
    home.docker.put(
        "/containers/tapes-id/json",
        json!({"Name": "/tapes", "RestartCount": 2, "State": {"StartedAt": "2026-12-24T01:02:03Z"}}),
    );
    home.docker.put(
        "/containers/tapes-id/stats",
        json!({
            "cpu_stats": {"cpu_usage": {"total_usage": 5}, "system_cpu_usage": 100, "online_cpus": 4},
            "memory_stats": {"usage": 3 << 20, "limit": 8 << 20, "stats": {"inactive_file": 1 << 20}},
        }),
    );
    let mut root = home.admin().await;
    let rows = root.get("/containers?stats=1").await.json();
    let wanted = json!({
        "name": "tapes", "state": "up", "restart_count": 2, "cpu_total": 5, "system_cpu": 100, "online_cpus": 4,
        "mem_used_mb": 2.0, "mem_percent": 25.0,
    });
    for (key, value) in wanted.as_object().unwrap() {
        assert_eq!(&rows[0][key], value, "{key}");
    }
    assert_eq!((&rows[1]["state"], rows[1].get("cpu_total")), (&json!("down"), None));
    assert!(root.get("/containers").await.json()[0].get("cpu_total").is_none());
    assert_eq!(home.docker.asked("/stats"), 1);
}

#[tokio::test]
async fn apps_stop_and_the_stack_only_restarts() {
    let home = Home::new().await;
    for (name, labels) in [("tapes", json!({"homehub.enable": "true"})), ("mcp", json!({})), ("dashboard", json!({}))] {
        let facts = json!({"Name": format!("/{name}"), "Config": {"Labels": labels}}).to_string();
        home.docker.put(&format!("/containers/{name}/json"), &facts);
        home.docker.put(&format!("/containers/{name}-id/json"), &facts);
        for verb in ["stop", "restart"] {
            home.docker.put(&format!("/containers/{name}/{verb}"), "");
        }
    }
    let mut root = home.admin().await;
    assert_eq!(root.post("/containers/tapes/stop", &[]).await.json(), json!({"ok": true}));
    for id in ["mcp", "mcp-id", "dashboard", "dashboard-id"] {
        assert_eq!(root.post(&format!("/containers/{id}/stop"), &[]).await.status, 409, "{id}");
    }
    assert_eq!(home.docker.asked("/stop"), 1);
    assert_eq!(root.post("/containers/mcp/restart", &[]).await.status, 200);
    assert_eq!(home.docker.asked("/mcp/restart"), 1);

    // The dashboard answers first, then restarts.
    assert_eq!(root.post("/containers/dashboard-id/restart", &[]).await.status, 200);
    assert_eq!(home.docker.asked("/dashboard/restart"), 0);
    tokio::time::sleep(std::time::Duration::from_millis(800)).await;
    assert_eq!(home.docker.asked("/dashboard/restart"), 1);

    assert_eq!(root.post("/containers/gone/start", &[]).await.detail(), "no such thing");
    assert_eq!(root.post("/containers/tapes/kill", &[]).await.status, 404);
    assert_eq!(root.post("/containers/..%2Fimages/start", &[]).await.status, 400);
    home.docker.put("/containers/tapes/logs", "2026-12-24T01:02:03Z hello\n");
    assert_eq!(root.get("/containers/tapes/logs?tail=5").await.json(), json!({"logs": "2026-12-24T01:02:03Z hello\n"}));
}

// ---------- uptime ----------

fn at(day: u32, hour: u32, minute: u32) -> Stamp {
    Stamp(Utc.with_ymd_and_hms(2026, 12, day, hour, minute, 7).unwrap())
}

#[tokio::test]
async fn minutes_add_up_by_the_hour_and_by_the_viewers_day() {
    let home = Home::new().await;
    for (state, times) in [(Health::Up, 3), (Health::Degraded, 1), (Health::Starting, 1)] {
        for _ in 0..times {
            record(&home.app, [("tapes", state)], at(23, 23, 30)).unwrap();
        }
    }
    record(&home.app, [("tapes", Health::Down)], at(24, 5, 0)).unwrap();
    let show = |days, tz| serde_json::to_value(strips(&home.app, days, tz, at(24, 5, 59)).unwrap()).unwrap();
    let day = show(1, 0);
    assert_eq!((&day["bucket"], &day["start"]), (&json!("hour"), &json!("2026-12-23T06:00:00+00:00")));
    let strip = &day["services"]["tapes"];
    assert_eq!(
        (&strip["buckets"][17], &strip["buckets"][23], &strip["pct"]),
        (&json!([3, 1, 0]), &json!([0, 0, 1]), &json!(60.0))
    );
    assert_eq!((strip["buckets"].as_array().unwrap().len(), &strip["buckets"][18]), (24, &Value::Null));
    let buckets = |v: Value| v["services"]["tapes"]["buckets"].clone();
    assert_eq!(buckets(show(3, 0)), json!([null, [3, 1, 0], [0, 0, 1]]));
    assert_eq!(buckets(show(3, 60)), json!([null, null, [3, 1, 1]]));
    assert_eq!(show(3, 60)["start"], "2026-12-21T23:00:00+00:00");
    tidy(&home.app, at(24, 4, 0) + TimeDelta::days(90)).unwrap();
    assert_eq!(buckets(show(3, 0)), json!([null, null, [0, 0, 1]]));
}

// ---------- devices and models ----------

#[tokio::test]
async fn a_device_reports_itself() {
    let home = Home::new().await;
    let mut root = home.admin().await;
    assert_eq!(root.json("/devices", json!({"name": "a/b"})).await.status, 400);
    let key = root.json("/devices", json!({"name": " Mac_mini "})).await.json()["key"].as_str().unwrap().to_string();
    assert_eq!(root.json("/devices", json!({"name": "Mac_mini"})).await.status, 409);
    assert_eq!(root.get("/devices").await.json()[0]["online"], false);

    let mut mac = home.visitor().with("authorization", format!("Bearer {key}"));
    let hour = |calls| json!({"model": "qwen", "app": "other", "hour": Stamp::now().hour().iso(), "calls": calls, "input": 100, "cached": 80, "output": 10});
    let report = |calls| {
        json!({
            "metrics": {"cpu_percent": 12.5}, "services": [{"name": "splash", "state": "up"}],
            "models": [{"name": "qwen", "state": "up", "tokens_per_second": 88.8}, {"name": "qwen3-asr-1.7b", "state": "idle", "seconds": 1.2}],
            "usage": [hour(calls)],
        })
    };
    assert_eq!(home.visitor().json("/devices/report", report(1)).await.status, 401);
    for calls in [1, 2, 2] {
        assert_eq!(mac.json("/devices/report", report(calls)).await.status, 200);
    }
    assert_eq!(mac.json("/devices/report", json!({"services": [{"name": "x", "state": "odd"}]})).await.status, 422);
    assert_eq!(mac.get("/me").await.status, 401);
    let device = root.get("/devices").await.json()[0].clone();
    assert_eq!(
        (&device["online"], &device["metrics"]["cpu_percent"], &device["services"][0]["state"]),
        (&json!(true), &json!(12.5), &json!("up"))
    );
    assert_eq!(device["models"][0]["tokens_per_second"], 88.8);
    assert_eq!(device["models"][1]["state"], "idle");
    assert_eq!(device["models"][1]["seconds"], 1.2);
    assert_eq!(root.get("/uptime").await.json()["services"]["Mac_mini/splash"]["pct"], 100.0);
    let usage = root.get("/models/usage?days=2").await.json();
    assert_eq!(
        usage["days"][1],
        json!({"date": Utc::now().date_naive().to_string(), "calls": 2, "input": 100, "cached": 80, "output": 10})
    );
    assert_eq!((&usage["days"][0]["calls"], usage["days"].as_array().unwrap().len()), (&json!(0), 2));
    let measured = json!({"services": [{"name": "splash", "state": "up", "cpu_percent": 15.5, "mem_used_mb": 512.0}]});
    assert_eq!(mac.json("/devices/report", measured).await.status, 200);
    let device = root.get("/devices").await.json()[0].clone();
    assert_eq!((&device["services"][0]["cpu_percent"], &device["services"][0]["mem_used_mb"]), (&json!(15.5), &json!(512.0)));

    home.app.db.run("UPDATE devices SET last_seen = ?", [Stamp::now() - TimeDelta::minutes(4)]).unwrap();
    assert_eq!(root.get("/devices").await.json()[0]["online"], false);
    // A name isn't a pattern: Mac-mini's history stays when Mac_mini goes.
    record(&home.app, [("Mac-mini/splash", Health::Up)], Stamp::now()).unwrap();
    assert_eq!(root.delete(&format!("/devices/{}", device["id"])).await.status, 200);
    let left = root.get("/uptime").await.json()["services"].clone();
    assert_eq!(left.as_object().unwrap().keys().collect::<Vec<_>>(), ["Mac-mini/splash"]);
    assert_eq!(root.get("/models/usage?days=1").await.json()["days"][0]["calls"], 0);
    assert_eq!(mac.json("/devices/report", report(1)).await.status, 401);
    assert!(home.visitor().get("/devices/reporter.py").await.text.starts_with("#!/usr/bin/env python3"));
}

#[tokio::test]
async fn a_device_does_what_its_apps_allow() {
    let home = Home::new().await;
    let mut root = home.admin().await;
    let mut key = async |name: &str| {
        let key = root.json("/devices", json!({"name": name})).await.json()["key"].as_str().unwrap().to_string();
        home.visitor().with("authorization", format!("Bearer {key}"))
    };
    let (mut mac, mut other) = (key("Mac mini").await, key("Other").await);
    let agent = json!({"name": "大鵰", "state": "up", "since": "2026-12-24T05:41:18+00:00", "actions": ["logs", "restart", "deploy"],
        "repo": "ego-alt/dadiao", "branch": "main", "running": "abc", "unpushed": 0});
    let borrowed = json!({"name": "x", "state": "up", "repo": "someone/x", "branch": "main", "running": "abc", "unpushed": 0});
    let report = json!({"services": [agent, borrowed, {"name": "Splash", "state": "up", "actions": ["logs"]}]});
    assert_eq!(mac.json("/devices/report", report).await.status, 200);

    let logs = "/devices/1/apps/%E5%A4%A7%E9%B5%B0/logs";
    assert_eq!(home.visitor().get(logs).await.status, 401);
    assert_eq!(mac.get(logs).await.status, 401);
    assert_eq!(home.visitor().get("/devices/work").await.status, 401);
    assert_eq!(root.post("/devices/1/apps/Splash/restart", &[]).await.status, 404);
    assert_eq!(root.get("/devices/2/apps/Splash/logs").await.status, 503);

    // The one who asks waits until the device has done it; another device never sees it.
    let ask = root.get(logs);
    let work = async {
        let job = mac.get("/devices/work").await.json();
        assert_eq!((&job["app"], &job["verb"]), (&json!("大鵰"), &json!("logs")));
        let answer = format!("/devices/work/{}", job["id"]);
        assert_eq!(other.json(&answer, json!({"ok": true, "text": "forged"})).await.status, 200);
        mac.json(&answer, json!({"ok": true, "text": "hello"})).await;
    };
    let (asked, ()) = tokio::join!(ask, work);
    assert_eq!(asked.json(), json!({"text": "hello"}));
    let work = async {
        let job = mac.get("/devices/work").await.json();
        mac.json(&format!("/devices/work/{}", job["id"]), json!({"ok": false, "text": "diverged"})).await;
    };
    let (asked, ()) = tokio::join!(root.post("/devices/1/apps/%E5%A4%A7%E9%B5%B0/deploy", &[]), work);
    assert_eq!((asked.status, asked.detail()), (502, "diverged".into()));
    // One nobody waits for any more is never done.
    let _ = tokio::time::timeout(std::time::Duration::from_millis(50), root.get(logs)).await;
    assert!(home.app.work.idle());

    let rows = root.get("/deploy/apps").await.json()["apps"].clone();
    let away: Vec<_> = rows.as_array().unwrap().iter().filter(|r| r["kind"] == "device").collect();
    assert_eq!(away.len(), 1);
    assert_eq!(
        (&away[0]["title"], &away[0]["device"]["name"], &away[0]["running"]),
        (&json!("大鵰"), &json!("Mac mini"), &json!("abc"))
    );
    let devices = root.get("/deploy/apps").await.json()["devices"].clone();
    assert_eq!(devices.as_array().unwrap().len(), root.get("/devices").await.json().as_array().unwrap().len());
    assert!(devices.as_array().unwrap().iter().any(|d| d["name"] == "Mac mini" && d["online"].is_boolean()));

    let run = json!({"ok": true, "finished_at": Stamp::now().iso()});
    std::fs::write(&home.app.config.backup_status, run.to_string()).unwrap();
    assert_eq!(root.get("/backups/status").await.json()["sent"], json!([]));
    assert_eq!(mac.put("/devices/backup/..%2Fdashboard", "x").await.status, 400);
    assert_eq!(root.put("/devices/backup/dadiao", "x").await.status, 401);
    assert_eq!(mac.put("/devices/backup/dadiao", "tar").await.status, 200);
    let kept = home.app.config.database.with_file_name("devices").join("1-mac-mini/dadiao.tar");
    assert_eq!(std::fs::read_to_string(&kept).unwrap(), "tar");

    let backups = root.get("/backups/status").await.json();
    assert_eq!((&backups["state"], &backups["sent"][0]["late"]), (&json!("healthy"), &json!(false)));
    let old = std::time::SystemTime::now() - std::time::Duration::from_secs(25 * 3600);
    std::fs::File::options().write(true).open(kept).unwrap().set_modified(old).unwrap();
    let backups = root.get("/backups/status").await.json();
    let sent = &backups["sent"][0];
    assert_eq!((&backups["state"], &sent["late"]), (&json!("late"), &json!(true)));
    assert_eq!((&sent["app"], &sent["device"]), (&json!("大鵰"), &json!("Mac mini")));
}

#[tokio::test]
async fn calls_are_counted_by_app_where_the_model_answers() {
    let home = Home::new().await;
    let mut root = home.admin().await;
    home.docker.put("/containers/json", json!([container("library", "running", "Up", json!({"homehub.name": "Library"}))]));
    let key = root.json("/devices", json!({"name": "mini"})).await.json()["key"].as_str().unwrap().to_string();
    let mut mini = home.visitor().with("authorization", format!("Bearer {key}"));
    let hour = Stamp::now().hour().iso();
    let row = |app: &str, calls: u32| json!({"model": "qwen", "app": app, "hour": hour, "calls": calls, "input": 100, "cached": 80, "output": 10});
    for _ in 0..2 {
        let usage = json!({"services": [], "usage": [row("library", 2), row("大鵰 terminal", 3), row("other", 1)]});
        assert_eq!(mini.json("/devices/report", usage).await.status, 200);
    }
    let usage = root.get("/models/usage?days=1").await.json();
    let today =
        |calls| json!([{"date": Utc::now().date_naive().to_string(), "calls": calls, "input": 100, "cached": 80, "output": 10}]);
    assert_eq!(
        usage["apps"],
        json!([{"app": "Library", "days": today(2)}, {"app": "other", "days": today(1)}, {"app": "大鵰 terminal", "days": today(3)}])
    );
    assert_eq!(usage["days"][0]["calls"], 6);
    assert_eq!(usage["prices"].as_array().unwrap().len(), 3);
}

#[test]
fn the_old_totals_fold_into_calls_by_app() {
    let files = tempfile::tempdir().unwrap();
    let path = files.path().join("home.db");
    let old = rusqlite::Connection::open(&path).unwrap();
    old.execute_batch(
        "CREATE TABLE devices (id INTEGER PRIMARY KEY, name TEXT);
         INSERT INTO devices VALUES (1, 'mini');
         CREATE TABLE model_hours (device_id INTEGER, model TEXT, hour DATETIME, calls INTEGER, input INTEGER, cached INTEGER, output INTEGER);
         CREATE TABLE app_hours (app TEXT, hour DATETIME, calls INTEGER, input INTEGER, cached INTEGER, output INTEGER);
         INSERT INTO model_hours VALUES (1, 'qwen', '2026-12-30 10:00:00', 10, 1000, 800, 100), (1, 'qwen', '2026-12-30 11:00:00', 4, 400, 0, 40);
         INSERT INTO app_hours VALUES ('library', '2026-12-30 10:00:00', 3, 300, 200, 30), ('tapes', '2026-12-30 11:00:00', 4, 400, 0, 40),
             ('situation', '2026-12-30 12:00:00', 1, 10, 0, 1);",
    )
    .unwrap();
    drop(old);
    let db = db::Db::open(&path).unwrap();
    let rows = db
        .all("SELECT app, hour, calls, input, cached, output FROM call_hours ORDER BY hour, app", [], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?[11..13].to_string(),
                r.get::<_, i64>(2)?,
                r.get::<_, i64>(3)?,
                r.get::<_, i64>(4)?,
                r.get::<_, i64>(5)?,
            ))
        })
        .unwrap();
    let row = |app: &str, hour: &str, c, i, k, o| (app.to_string(), hour.to_string(), c, i, k, o);
    assert_eq!(
        rows,
        [
            row("library", "10", 3, 300, 200, 30),
            row("other", "10", 7, 700, 600, 70),
            row("tapes", "11", 4, 400, 0, 40),
            row("situation", "12", 1, 10, 0, 1)
        ]
    );
    assert!(
        db.get("SELECT 1 FROM sqlite_master WHERE name IN ('app_hours', 'model_hours')", [], |r| r.get::<_, i64>(0))
            .unwrap()
            .is_none()
    );
    drop(db);
    db::Db::open(&path).unwrap();
}

#[tokio::test]
async fn the_tools_an_app_used_are_counted_once() {
    let home = Home::new().await;
    let mut root = home.admin().await;
    let hour = |ago: i64, tool: &str, calls: u32, timed: u32| {
        json!({"tool": tool, "hour": (Utc::now() - TimeDelta::days(ago)).to_rfc3339(), "calls": calls, "failed": 1, "refused": 0,
            "timed": timed, "ms": timed * 500, "scheduled": 2, "reasons": {"The link answered 404.": 1}})
    };
    let used = json!({"app": "agent", "hours": [hour(0, "web_search", 3, 2), hour(1, "web_search", 4, 0), hour(0, "remember", 1, 0), hour(40, "old", 9, 9)]});
    assert_eq!(home.visitor().json("/models/tools", used.clone()).await.status, 401);
    let mut agent = home.visitor().with("x-internal-auth", "s3cret");
    for _ in 0..2 {
        assert_eq!(agent.json("/models/tools", used.clone()).await.status, 200);
    }
    assert_eq!(agent.json("/models/tools", json!({"app": "agent", "hours": [hour(0, "", 1, 1)]})).await.status, 422);
    assert_eq!(
        root.get("/models/usage?days=7").await.json()["tools"],
        json!([
            {"app": "agent", "tool": "web_search", "calls": 7, "failed": 2, "refused": 0, "scheduled": 4, "seconds": 0.5,
                "reasons": [{"reason": "The link answered 404.", "count": 2}]},
            {"app": "agent", "tool": "remember", "calls": 1, "failed": 1, "refused": 0, "scheduled": 2, "seconds": null,
                "reasons": [{"reason": "The link answered 404.", "count": 1}]},
        ])
    );
}

// ---------- the stack ----------

#[tokio::test]
async fn an_assistant_reads_the_stack_for_an_admin() {
    let home = Home::new().await;
    let (mut root, _) = (home.admin().await, home.member().await);
    assert_eq!(root.get("/stack/status").await.json()["backup"], json!({"available": false}));
    let token = root.post("/auth/tokens", &[("name", "")]).await.json()["token"].as_str().unwrap().to_string();
    let mut holder = home.visitor().with("authorization", format!("Bearer {token}"));
    assert_eq!((holder.get("/stack/status").await.status, holder.get("/containers").await.status), (200, 401));
    let mcp = |secret: &str, user: &str| home.visitor().with("x-internal-auth", secret).with("x-forwarded-user", user);
    for (secret, user, status) in
        [("s3cret", "root", 200), ("s3cret", "bob", 403), ("s3cret", "eve", 401), ("no", "root", 401), ("", "root", 401)]
    {
        assert_eq!(mcp(secret, user).get("/stack/status").await.status, status, "{secret} {user}");
    }
    assert_eq!(mcp("s3cret", "root").get("/containers").await.status, 401);
    let unset = Home::with(|c| c.internal_secret.clear()).await;
    unset.add("root", true).await;
    assert_eq!(
        unset.visitor().with("x-internal-auth", "").with("x-forwarded-user", "root").get("/stack/status").await.status,
        401
    );
}

#[tokio::test]
async fn an_assistant_sees_every_machine_and_its_logs() {
    let home = Home::new().await;
    let mut root = home.admin().await;
    home.docker.put(
        "/containers/json",
        json!([container("dashboard", "running", "Up", json!({})), container("searxng", "exited", "Exited (1)", json!({}))]),
    );
    home.docker.put("/containers/searxng-id/logs", "one\ntoken=abc\nthree\n");
    home.github.put("/repos/ego-alt/dadiao/commits/main", json!({"sha": "new", "commit": {"message": "x"}}));
    let key = root.json("/devices", json!({"name": "Mac mini"})).await.json()["key"].as_str().unwrap().to_string();
    let mut mac = home.visitor().with("authorization", format!("Bearer {key}"));
    let agent = json!({"name": "大鵰", "state": "up", "actions": ["logs"], "repo": "ego-alt/dadiao", "branch": "main", "running": "old", "unpushed": 1});
    mac.json("/devices/report", json!({"services": [agent], "models": [{"name": "Q", "state": "up"}]})).await;

    let mut mcp = home.visitor().with("x-internal-auth", "s3cret").with("x-forwarded-user", "root");
    let stack = mcp.get("/stack/status").await.json();
    assert_eq!(stack["helpers"], json!([{"name": "searxng", "state": "down"}]));
    assert_eq!((&stack["devices"][0]["online"], &stack["devices"][0]["models"][0]["name"]), (&json!(true), &json!("Q")));
    let agent = &stack["devices"][0]["services"][0];
    assert_eq!((&agent["running"], &agent["latest"]["sha"], &agent["unpushed"]), (&json!("old"), &json!("new"), &json!(1)));
    assert_eq!(agent["uptime"], json!(100.0));

    assert_eq!(mcp.get("/stack/logs?app=SearXNG&lines=2").await.json(), json!({"logs": "token=…\nthree"}));
    let missing = mcp.get("/stack/logs?app=nothing&lines=9").await;
    assert_eq!((missing.status, missing.detail()), (404, "No app is called that. There are: dashboard, searxng, 大鵰.".into()));
    let work = async {
        let job = mac.get("/devices/work").await.json();
        mac.json(&format!("/devices/work/{}", job["id"]), json!({"ok": true, "text": "password: x\nhello"})).await;
    };
    let (asked, ()) = tokio::join!(mcp.get("/stack/logs?app=%E5%A4%A7%E9%B5%B0&lines=9"), work);
    assert_eq!(asked.json(), json!({"logs": "password: …\nhello"}));
    assert_eq!(mcp.get("/models/usage?days=1").await.status, 200);
}

#[tokio::test]
async fn shutting_down_leaves_a_request() {
    let home = Home::new().await;
    assert_eq!(home.admin().await.post("/system/shutdown", &[]).await.status, 202);
    assert!(std::fs::read_to_string(home.deploy("power/shutdown")).unwrap().ends_with(" by root\n"));
}

const READY: Files = &[
    ("Dockerfile", "FROM scratch"),
    ("homestack.toml", "title = \"Situation\"\nicon = \"icon.svg\"\n"),
    (".github/workflows/ci.yml", "name: CI"),
    ("icon.svg", "<svg/>"),
];

#[tokio::test]
async fn the_deploy_tab_shows_the_pi_and_github_apart() {
    let home = Home::new().await;
    home.docker.put("/containers/json", json!([container("tapes", "running", "Up", json!({}))]));
    home.write("apps/tapes.json", &json!({"name": "tapes", "repo": "ego-alt/tapes", "title": "Tapes"}).to_string());
    home.write("phone-apps/scanner.json", &json!({"name": "scanner", "repo": "ego-alt/scanner"}).to_string());
    home.write("status.json", &json!({
        "_heads": {"dashboard": "abc", "tapes": "old"}, "tapes": {"state": "rolled-back", "sha": "bad", "at": "2026-12-24T01:02:03+00:00"},
        "mcp": {"state": "failed", "sha": "abc"},
    }).to_string());
    let mut root = home.admin().await;
    let list = root.get("/deploy/apps").await.json();
    let names: Vec<_> = list["apps"].as_array().unwrap().iter().map(|a| a["name"].as_str().unwrap()).collect();
    assert_eq!(names, ["tapes", "dashboard"]);
    assert_eq!((&list["apps"][1]["running"], &list["apps"][1]["failed"]), (&json!("abc"), &json!(["mcp"])));
    assert_eq!(list["apps"][0]["failed"], json!([]));
    let tapes = &list["apps"][0];
    assert_eq!(
        (&tapes["running"], &tapes["pi"]["sha"], &tapes["container"]["state"], &tapes["latest"]),
        (&json!("old"), &json!("bad"), &json!("up"), &Value::Null)
    );
    assert_eq!(
        home.github.asked.lock().unwrap().iter().filter(|a| !a.contains("/range/") && !a.contains("/releases")).count(),
        0
    );

    home.github.put(
        "/repos/ego-alt/dashboard/commits/master",
        json!({"sha": "def", "commit": {"message": "small/fix\n\nmore", "committer": {"date": "2026-12-24T01:00:00Z"}}}),
    );
    home.github.put(
        "/repos/ego-alt/dashboard/actions/workflows/ci.yml/runs",
        json!({"workflow_runs": [{"status": "completed", "conclusion": "success"}]}),
    );
    let latest = root.get("/deploy/apps/latest").await.json()["latest"].clone();
    assert_eq!(latest["dashboard"], json!({"sha": "def", "message": "small/fix", "at": "2026-12-24T01:00:00Z", "ci": "passed"}));
    assert_eq!((latest.get("mcp"), &latest["tapes"]), (None, &Value::Null));
    assert_eq!(home.github.asked("/repos/ego-alt/dashboard/commits/master"), 1);
    assert_eq!(root.get("/deploy/apps").await.json()["apps"][1]["latest"]["sha"], "def");

    home.write("logs/dashboard.log", &(0..500).map(|i| format!("line {i}\n")).collect::<String>());
    assert_eq!(root.get("/deploy/apps/dashboard/log?tail=2").await.json()["lines"], json!(["line 498", "line 499"]));
    assert_eq!(root.get("/deploy/apps/mcp/log").await.status, 404);
    assert_eq!(root.get("/deploy/apps/nothing/log").await.status, 404);
}

#[tokio::test]
async fn an_app_joins_and_leaves() {
    let home = Home::new().await;
    home.repos(&[
        ("situation", false, READY),
        ("half-done", false, &[("Dockerfile", "FROM scratch")]),
        ("dashboard", false, &[]),
    ]);
    let mut root = home.admin().await;
    let offered = root.get("/deploy/repos").await.json();
    assert_eq!(offered["repos"].as_array().unwrap().iter().map(|r| &r["name"]).collect::<Vec<_>>(), ["situation", "half-done"]);
    let ready = root.get("/deploy/repos/situation/check").await.json();
    assert_eq!(
        (&ready["ok"], &ready["manifest"]["port"], &ready["checks"][0]["label"]),
        (&json!(true), &json!(8000), &json!("Served at /situation/"))
    );
    let half = root.get("/deploy/repos/half-done/check").await.json();
    let missing: Vec<_> = half["checks"].as_array().unwrap().iter().filter(|c| c["ok"] == false).map(|c| &c["label"]).collect();
    assert_eq!(missing, ["homestack.toml", "CI workflow (.github/workflows/ci.yml)"]);

    assert!(
        root.json("/deploy/apps", json!({"name": "half-done"}))
            .await
            .detail()
            .starts_with("This repo isn't ready yet: Add homestack.toml")
    );
    assert_eq!(root.json("/deploy/apps", json!({"name": "nothing"})).await.status, 404);
    assert_eq!(root.json("/deploy/apps", json!({"name": "situation"})).await.status, 201);
    let kept: Value = serde_json::from_str(&std::fs::read_to_string(home.deploy("apps/situation.json")).unwrap()).unwrap();
    assert_eq!(
        (&kept["repo"], &kept["branch"], &kept["added_by"]),
        (&json!("ego-alt/situation"), &json!("main"), &json!("root"))
    );
    assert!(home.deploy("requests/situation").exists());
    assert_eq!(root.get("/deploy/apps").await.json()["apps"][0]["queued"], true);
    assert_eq!(root.get("/deploy/repos/situation/check").await.json()["checks"][0]["detail"], "Already on the stack.");

    assert_eq!(root.post("/deploy/apps/mcp/deploy", &[]).await.status, 404);
    assert_eq!(root.post("/deploy/apps/dashboard/deploy", &[]).await.status, 202);
    assert!(home.deploy("requests/dashboard").exists() && home.deploy("requests/mcp").exists());
    assert_eq!(root.delete("/deploy/apps/dashboard").await.status, 404);
    assert_eq!(root.delete("/deploy/apps/situation").await.json(), json!({"removed": "situation"}));
    assert!(!home.deploy("apps/situation.json").exists());
}

#[tokio::test]
async fn an_app_needs_its_folders_and_an_address_of_its_own() {
    let home = Home::new().await;
    let toml = "title = \"Radio\"\npath = \"music\"\nfolders = [\"music\", \"films\"]\n";
    home.repos(&[("radio", false, &[("Dockerfile", "x"), ("homestack.toml", toml), (".github/workflows/ci.yml", "x")])]);
    home.write("generated/folders.json", "[\"books\", \"music\"]");
    let tile = json!({"homehub.enable": "true", "homehub.route": "/music/"});
    home.docker.put("/containers/json", json!([container("tapes", "running", "Up", tile)]));
    let mut root = home.admin().await;
    let check = root.get("/deploy/repos/radio/check").await.json();
    let problems: Vec<_> = check["checks"].as_array().unwrap().iter().map(|c| &c["detail"]).filter(|d| *d != "").collect();
    assert_eq!(problems, ["/music/ is another app's address.", "The Pi has no shared folder called films."]);

    home.write("generated/folders.json", "[\"films\", \"music\"]");
    home.docker.put("/containers/json", json!([]));
    assert_eq!(root.get("/deploy/repos/radio/check").await.json()["ok"], true);
}

#[tokio::test]
async fn private_repos_need_a_token() {
    let home = Home::new().await;
    home.repos(&[("situation", true, READY)]);
    assert!(home.admin().await.json("/deploy/apps", json!({"name": "situation"})).await.detail().contains("DEPLOY_GITHUB_TOKEN"));
    let home = Home::with(|c| c.github_token = "pat".into()).await;
    home.repos(&[("situation", true, READY)]);
    assert_eq!(home.admin().await.json("/deploy/apps", json!({"name": "situation"})).await.status, 201);
    assert_eq!(home.github.asked("/raw/ego-alt/situation/main/Dockerfile"), 0);
}

// ---------- phone apps ----------

fn release(version: i64, size: usize) -> Value {
    json!({
        "tag_name": format!("v{version}"), "name": format!("1.0.{version}"), "body": " - faster ", "published_at": "2026-12-24T01:00:00Z",
        "assets": [{"name": "app.apk", "size": size, "browser_download_url": "/apk", "url": "/api-apk"}],
    })
}

#[tokio::test]
async fn a_phone_app_from_release_to_phone() {
    let home = Home::new().await;
    let manifest = "title = \"Scanner\"\nkind = \"android\"\npackage = \"com.scanner.app\"\ndescription = \"Scan\"\nicon = \"icon.svg\"\naccent = \"#7dd3fc\"\n";
    home.repos(&[("scanner", false, &[("homestack.toml", manifest), (".github/workflows/ci.yml", "x"), ("icon.svg", "<svg/>")])]);
    let mut root = home.admin().await;
    assert_eq!(root.get("/deploy/repos/scanner/check").await.json()["checks"][0]["label"], "Listed under Phone apps as scanner");
    assert_eq!(root.json("/deploy/apps", json!({"name": "scanner"})).await.status, 201);
    assert!(!home.deploy("requests").exists() && !home.deploy("apps").exists());
    let tile = root.get("/phone-apps").await.json()["apps"][0].clone();
    assert_eq!((&tile["title"], &tile["description"], &tile["accent"]), (&json!("Scanner"), &json!("Scan"), &json!("#7dd3fc")));
    assert_eq!((&tile["latest"], &tile["ready"], &tile["installed"]), (&Value::Null, &json!(false), &Value::Null));
    assert_eq!(root.get(tile["icon_url"].as_str().unwrap()).await.text, "<svg/>");
    assert_eq!(root.get("/phone-apps/scanner/download").await.status, 404);

    // A release: fetched once, kept unsigned, and offered when the Pi has signed it.
    let base = home.app.config.github_api.clone();
    let mut twelve = release(12, 3);
    twelve["assets"][0]["browser_download_url"] = json!(format!("{base}/apk"));
    home.github.put("/repos/ego-alt/scanner/releases/latest", &twelve);
    home.github.put("/apk", "APK");
    home.app.github.forget();
    assert_eq!(root.get("/phone-apps").await.json()["apps"][0]["latest"]["version_code"], 12);
    let file = home.app.config.apks.join("scanner/scanner-12.apk");
    soon(|| home.deploy("requests/sign-apks").exists()).await;
    assert_eq!(std::fs::read_to_string(file.with_extension("unsigned")).unwrap(), "APK");
    assert_eq!(root.get("/phone-apps/scanner/download").await.status, 503);
    assert_eq!(home.github.asked("/apk"), 1);
    std::fs::rename(file.with_extension("unsigned"), &file).unwrap();

    let token = root.post("/auth/tokens", &[("name", "phone")]).await.json()["token"].as_str().unwrap().to_string();
    let mut phone = home.visitor().with("authorization", format!("Bearer {token}"));
    let check = phone.get("/phone-apps/scanner/latest?installed=11&installed_name=1.0.11").await.json();
    assert_eq!((&check["update"], &check["ready"], &check["latest"]["notes"]), (&json!(true), &json!(true), &json!("- faster")));
    assert_eq!(
        root.get("/phone-apps").await.json()["apps"][0]["installed"],
        json!({"version_code": 11, "version_name": "1.0.11"})
    );
    assert_eq!(phone.get("/phone-apps/scanner/latest?installed=12&installed_name=1.0.12").await.json()["update"], false);
    let apk = phone.with("range", "bytes=1-").get("/phone-apps/scanner/download").await;
    assert_eq!((apk.status, apk.text.as_str()), (206, "PK"));
    assert_eq!(apk.header("content-type"), "application/vnd.android.package-archive");
    assert_eq!(apk.header("content-disposition"), "attachment; filename=\"scanner-1.0.12.apk\"");

    assert_eq!(
        root.post("/deploy/apps/scanner/deploy", &[]).await.detail(),
        "A phone app ships when its CI publishes a release."
    );
    assert_eq!(root.delete("/deploy/apps/scanner").await.status, 200);
    assert_eq!(root.get("/phone-apps").await.json()["apps"], json!([]));
}

#[tokio::test]
async fn an_app_added_before_the_rewrite_is_still_there() {
    let home = Home::new().await;
    home.write(
        "phone-apps/doc-scanner.json",
        r##"{"name": "doc-scanner", "repo": "ego-alt/doc-scanner", "branch": "main",
        "kind": "android", "title": "Capture", "description": "Scan documents", "accent": "#2ba88c", "package": "com.scanner.app",
        "private": false, "added_by": "admin", "added_at": "2026-10-27T12:29:35.528715+00:00"}"##,
    );
    home.write("phone-apps/broken.json", "{");
    let apps = home.member().await.get("/phone-apps").await.json()["apps"].clone();
    assert_eq!(apps.as_array().unwrap().len(), 1);
    assert_eq!((&apps[0]["description"], &apps[0]["accent"]), (&json!("Scan documents"), &json!("#2ba88c")));
}

#[tokio::test]
async fn phones_collect_what_the_apps_sent_since_they_last_asked() {
    let home = Home::new().await;
    let mut root = home.admin().await;
    let mut member = home.member().await;
    assert_eq!(root.get("/notify/since").await.json(), json!({"latest": 0, "notes": []}));

    let note = json!({"app": "situation", "title": "US strikes Cuba", "body": "Cuba · 4 outlets", "url": "/situation/#story-1", "tag": "s1"});
    assert_eq!(home.visitor().json("/notify/send", note.clone()).await.status, 401);
    let mut stack = home.visitor().with("x-internal-auth", "s3cret");
    let away = json!({"app": "situation", "title": "x", "body": "", "url": "https://elsewhere/"});
    assert_eq!(stack.json("/notify/send", away).await.status, 422);
    assert_eq!(stack.json("/notify/send", note).await.status, 200);
    assert_eq!(root.post("/notify/test", &[]).await.status, 200);

    let mine = root.get("/notify/since?after=0").await.json();
    let titles: Vec<_> = mine["notes"].as_array().unwrap().iter().map(|n| n["title"].as_str().unwrap()).collect();
    assert_eq!((mine["latest"].as_i64(), titles), (Some(2), vec!["A test from the dashboard", "US strikes Cuba"]));
    assert_eq!((&mine["notes"][1]["url"], &mine["notes"][1]["tag"]), (&json!("/situation/#story-1"), &json!("s1")));
    let theirs = member.get("/notify/since?after=0").await.json();
    assert_eq!(theirs["notes"].as_array().unwrap().len(), 1);
    assert!(root.get("/notify/since?after=2").await.json()["notes"].as_array().unwrap().is_empty());

    let page = root.get("/notify").await.json();
    assert_eq!((page["sent"].as_array().unwrap().len(), page["checked"].is_string()), (2, true));
    assert!(home.visitor().get("/notify/since").await.status == 401);
}
