//! The home stack's dashboard: it signs people in for every app behind nginx, watches the
//! Pi's containers and the other devices, and deploys the apps.

mod auth;
mod config;
mod db;
mod docker;
mod error;
mod github;
mod limit;
mod manifest;
mod routes;
mod secrets;
mod server;
mod stamp;
mod system;
#[cfg(test)]
mod tests;
mod uptime;

use std::io::{IsTerminal, Read, Write};
use std::net::TcpStream;
use std::process::ExitCode;
use std::sync::Arc;
use std::time::Duration;

use config::Config;
use error::{Result, refuse};
use routes::users;

const USAGE: &str = "\
dashboard serve                        answer on port $PORT (8000)
dashboard create-admin <username>      add an admin
dashboard create-user <username>       add someone
dashboard passwd <username>            set a password, which ends their sessions
dashboard list-users
dashboard healthcheck                  whether it's answering";

/// Everything a request may need.
pub struct App {
    config: Config,
    db: db::Db,
    docker: docker::Docker,
    http: reqwest::Client,
    github: github::GitHub,
    system: system::System,
    limit: limit::Limit,
    last_seen: routes::LastSeen,
    fetching: routes::Fetching,
    work: routes::Work,
}

impl App {
    fn new(config: Config) -> Result<Arc<Self>> {
        Ok(Arc::new(Self {
            http: github::client(),
            docker: docker::Docker::new(&config.docker_socket),
            db: db::Db::open(&config.database)?,
            github: Default::default(),
            system: Default::default(),
            limit: Default::default(),
            last_seen: Default::default(),
            fetching: Default::default(),
            work: Default::default(),
            config,
        }))
    }
}

/// Asked for twice at a terminal, or read from a pipe.
fn read_password() -> Result<String> {
    if !std::io::stdin().is_terminal() {
        let mut line = String::new();
        std::io::stdin().read_line(&mut line)?;
        return Ok(line.trim_end_matches(['\r', '\n']).into());
    }
    let password = rpassword::prompt_password("password: ")?;
    if password != rpassword::prompt_password("password (repeat): ")? {
        return Err(refuse(400, "the two aren't the same"));
    }
    Ok(password)
}

fn answering(port: u16) -> std::io::Result<bool> {
    let mut to = TcpStream::connect(("127.0.0.1", port))?;
    to.set_read_timeout(Some(Duration::from_secs(4)))?;
    to.write_all(b"GET /ping HTTP/1.0\r\n\r\n")?;
    let mut answer = String::new();
    to.read_to_string(&mut answer)?;
    Ok(answer.contains(" 200 "))
}

async fn run(command: &[&str]) -> Result<()> {
    let app = || App::new(Config::from_env());
    match command {
        ["serve"] => server::serve(app()?, config::port()).await,
        [verb @ ("create-admin" | "create-user"), name] => {
            let user = users::add(&*app()?, name, read_password()?, "", *verb == "create-admin").await?;
            println!("added {}", user.username);
            Ok(())
        }
        ["passwd", name] => {
            let app = app()?;
            let user = auth::User::named(&app, name)?.ok_or_else(|| refuse(404, "no such user"))?;
            users::change_password(&app, &user, read_password()?, "").await?;
            println!("changed; their sessions are over");
            Ok(())
        }
        ["list-users"] => {
            for user in auth::User::everyone(&*app()?)? {
                let last = user.last_login_at.map_or("never signed in".into(), |t| format!("last signed in {}", t.iso()));
                println!("{:<24} {:<5} {last}", user.username, if user.is_admin { "admin" } else { "" });
            }
            Ok(())
        }
        _ => Err(refuse(400, USAGE)),
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    if args == ["healthcheck"] {
        return if answering(config::port()).unwrap_or(false) { ExitCode::SUCCESS } else { ExitCode::FAILURE };
    }
    let runtime = tokio::runtime::Builder::new_multi_thread().worker_threads(2).enable_all().build().expect("a runtime");
    match runtime.block_on(run(&args)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("{}", e.detail);
            ExitCode::FAILURE
        }
    }
}
