//! The server: the endpoints, the built pages for everything else, and the check on where a
//! change was asked from.

use std::net::SocketAddr;
use std::sync::Arc;

use axum::extract::{Request, State};
use axum::http::{HeaderMap, HeaderValue, Method, header};
use axum::middleware::{Next, from_fn_with_state};
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use axum::{Json, Router};
use serde_json::json;
use tokio::signal::unix::{SignalKind, signal};
use tower_http::services::{ServeDir, ServeFile};

use crate::error::{Result, refuse};
use crate::{App, routes, uptime};

/// Refuses a change asked for by another site's page. What isn't a browser sends no Origin.
async fn from_here(State(app): State<Arc<App>>, request: Request, next: Next) -> Response {
    if request.method().is_safe() || trusted(&app, request.headers()) {
        next.run(request).await
    } else {
        refuse(403, "origin mismatch").into_response()
    }
}

fn trusted(app: &App, headers: &HeaderMap) -> bool {
    let text = |name| headers.get(name).and_then(|v| v.to_str().ok());
    let Some(origin) = headers.get(header::ORIGIN) else { return true };
    let origin = origin.to_str().unwrap_or("");
    let host = origin.split_once("://").map(|(_, host)| host);
    app.config.origins.iter().any(|o| o == origin) || host.is_some() && host == text(header::HOST)
}

/// The built frontend. Its files are named after their contents, so they're kept for good;
/// the page that names them is asked for each time.
async fn pages(State(app): State<Arc<App>>, request: Request) -> Result<Response> {
    if ![Method::GET, Method::HEAD].contains(request.method()) {
        return Err(refuse(405, "Method Not Allowed"));
    }
    let named = request.uri().path().starts_with("/assets/");
    let folder = &app.config.pages;
    let files = ServeDir::new(folder).precompressed_br().precompressed_gzip();
    let mut answer = if named {
        files.append_index_html_on_directories(false).try_call(request).await?.into_response()
    } else {
        let page = ServeFile::new(folder.join("index.html")).precompressed_br().precompressed_gzip();
        files.fallback(page).try_call(request).await?.into_response()
    };
    if answer.status().is_success() {
        let keep = if named { "public, max-age=31536000, immutable" } else { "no-cache" };
        answer.headers_mut().insert(header::CACHE_CONTROL, HeaderValue::from_static(keep));
    }
    Ok(answer)
}

pub fn router(app: Arc<App>) -> Router {
    Router::new()
        .route("/ping", get(|| async { Json(json!({"message": "pong"})) }))
        .merge(routes::all())
        // /login is a page to a browser and an endpoint to a form.
        .method_not_allowed_fallback(pages)
        .fallback(pages)
        .layer(from_fn_with_state(app.clone(), from_here))
        .with_state(app)
}

pub async fn serve(app: Arc<App>, port: u16) -> Result<()> {
    tokio::spawn(uptime::watch(app.clone()));
    let listener = tokio::net::TcpListener::bind(("0.0.0.0", port)).await?;
    eprintln!("dashboard listening on :{port}");
    let mut stop = signal(SignalKind::terminate())?;
    axum::serve(listener, router(app).into_make_service_with_connect_info::<SocketAddr>())
        .with_graceful_shutdown(async move {
            stop.recv().await;
        })
        .await?;
    Ok(())
}
