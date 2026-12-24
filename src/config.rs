//! Where things are and what's allowed, from the environment (docker-compose.yml sets it).

use std::path::PathBuf;

pub struct Config {
    pub database: PathBuf,
    /// The built frontend.
    pub pages: PathBuf,
    /// The folder shared with the Pi's deploy script (src/routes/deploy.rs).
    pub deploy: PathBuf,
    pub apks: PathBuf,
    pub backup_status: PathBuf,
    pub docker_socket: PathBuf,
    /// Proves a request came from one of the stack's own containers.
    pub internal_secret: String,
    /// Origins that may change things besides the address the page came from.
    pub origins: Vec<String>,
    pub github_owner: String,
    pub github_token: String,
    pub github_api: String,
    pub github_raw: String,
    pub breaches: String,
}

impl Config {
    pub fn from_env() -> Self {
        let var = |name: &str, default: &str| std::env::var(name).unwrap_or_else(|_| default.into());
        Self {
            database: var("DATABASE", "data/dashboard.db").into(),
            pages: var("PAGES_DIR", "frontend/dist").into(),
            deploy: var("DEPLOY_STATE_DIR", "data/deploy").into(),
            apks: var("PHONE_APPS_DIR", "data/phone-apps").into(),
            backup_status: var("BACKUP_STATUS_FILE", "data/backup-status.json").into(),
            docker_socket: var("DOCKER_SOCKET", "/var/run/docker.sock").into(),
            internal_secret: var("INTERNAL_AUTH_SECRET", ""),
            origins: var("ALLOWED_ORIGINS", "").split(',').map(|o| o.trim().to_string()).filter(|o| !o.is_empty()).collect(),
            github_owner: var("GITHUB_OWNER", "ego-alt"),
            github_token: var("DEPLOY_GITHUB_TOKEN", ""),
            github_api: "https://api.github.com".into(),
            github_raw: "https://raw.githubusercontent.com".into(),
            breaches: "https://api.pwnedpasswords.com/range".into(),
        }
    }
}

pub fn port() -> u16 {
    std::env::var("PORT").ok().and_then(|p| p.parse().ok()).unwrap_or(8000)
}
