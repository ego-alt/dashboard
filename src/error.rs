//! What a request that can't be answered gets: a status and `{"detail": why}`.

use axum::Json;
use axum::extract::rejection::{FormRejection, JsonRejection};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use serde_json::json;

#[derive(Debug)]
pub struct Error {
    pub status: StatusCode,
    pub detail: String,
}

pub type Result<T, E = Error> = std::result::Result<T, E>;

/// A refusal, as a value to return with `Err` or `?`.
pub fn refuse(status: u16, detail: impl Into<String>) -> Error {
    Error { status: StatusCode::from_u16(status).expect("a status"), detail: detail.into() }
}

impl IntoResponse for Error {
    fn into_response(self) -> Response {
        (self.status, Json(json!({"detail": self.detail}))).into_response()
    }
}

/// Something broke here: the log says what, the answer doesn't.
macro_rules! internal {
    ($($kind:ty),*) => {$(
        impl From<$kind> for Error {
            fn from(e: $kind) -> Self {
                eprintln!("error: {e}");
                refuse(500, "Something went wrong on the server.")
            }
        }
    )*};
}
internal!(rusqlite::Error, std::io::Error, serde_json::Error, reqwest::Error, tokio::task::JoinError, axum::http::Error);

impl From<JsonRejection> for Error {
    fn from(e: JsonRejection) -> Self {
        refuse(422, e.body_text())
    }
}

impl From<FormRejection> for Error {
    fn from(e: FormRejection) -> Self {
        refuse(422, e.body_text())
    }
}
