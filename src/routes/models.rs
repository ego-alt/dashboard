//! What the home's own models were asked, and Claude's prices to compare with. The totals
//! come with the devices' reports; each app reports its own calls here.

use std::sync::Arc;

use axum::extract::{Query, State};
use axum::response::IntoResponse;
use axum::routing::{get, post};
use axum::{Json, Router};
use chrono::TimeDelta;
use rusqlite::{Row, params};
use serde::{Deserialize, Serialize};
use serde_json::json;

use super::{Body, Ctx, done};
use crate::App;
use crate::auth::{Admin, Caller};
use crate::error::{Result, refuse};
use crate::stamp::Stamp;

pub fn routes() -> Router<Arc<App>> {
    Router::new().route("/models/calls", post(call)).route("/models/usage", get(usage))
}

#[derive(Serialize)]
struct Price {
    id: &'static str,
    name: &'static str,
    input: f64,
    cached: f64,
    output: f64,
}

/// In dollars per million tokens (platform.claude.com, 2026-12-24). New input is priced as a
/// 5-minute cache write.
const PRICES: [Price; 3] = [
    Price { id: "sonnet", name: "Claude Sonnet 5.6", input: 2.50, cached: 0.10, output: 10.0 },
    Price { id: "opus", name: "Claude Opus 5.6", input: 5.00, cached: 0.20, output: 20.0 },
    Price { id: "haiku", name: "Claude Haiku 5.5", input: 0.125, cached: 0.01, output: 0.50 },
];

#[derive(Deserialize)]
struct Call {
    app: String,
    /// With `cached` in it.
    input: u32,
    cached: u32,
    output: u32,
}

/// One call, from the app that made it.
async fn call(State(app): Ctx, _: Caller, Body(call): Body<Call>) -> Result<impl IntoResponse> {
    if call.app.is_empty() || call.app.chars().count() > 60 {
        return Err(refuse(422, "an app's name is 1 to 60 letters"));
    }
    app.db.run(
        "INSERT INTO app_hours (app, hour, calls, input, cached, output) VALUES (?1, ?2, 1, ?3, ?4, ?5)
         ON CONFLICT (app, hour) DO UPDATE SET calls = calls + 1, input = input + ?3, cached = cached + ?4, output = output + ?5",
        params![call.app, Stamp::now().hour(), call.input, call.cached, call.output],
    )?;
    Ok(done())
}

#[derive(Clone, Copy, Default, Serialize)]
struct Counts {
    calls: i64,
    input: i64,
    cached: i64,
    output: i64,
}

impl Counts {
    /// From four columns of a row, the first at `at`.
    fn read(r: &Row, at: usize) -> rusqlite::Result<Self> {
        Ok(Self { calls: r.get(at)?, input: r.get(at + 1)?, cached: r.get(at + 2)?, output: r.get(at + 3)? })
    }

    fn add(&mut self, c: &Self, times: i64) {
        self.calls += times * c.calls;
        self.input += times * c.input;
        self.cached += times * c.cached;
        self.output += times * c.output;
    }
}

#[derive(Serialize)]
struct Day {
    date: String,
    #[serde(flatten)]
    counts: Counts,
}

#[derive(Serialize)]
struct AppShare {
    app: String,
    #[serde(flatten)]
    counts: Counts,
    days: Vec<Day>,
}

#[derive(Deserialize)]
struct Period {
    days: i64,
    #[serde(default)]
    tz: i64,
}

/// Calls and tokens for each of the viewer's own days (`tz` minutes east), in all and for each app.
/// The parts, and `other` (calls no app reported), count from when apps began reporting:
/// before that there's no telling who called.
async fn usage(State(app): Ctx, _: Admin, Query(period): Query<Period>) -> Result<impl IntoResponse> {
    let (days, tz) = (period.days.clamp(1, 90), period.tz.clamp(-1440, 1440));
    let offset = TimeDelta::minutes(tz);
    let today = (Stamp::now() + offset).0.date_naive();
    let first = today - TimeDelta::days(days - 1);
    let start = Stamp(first.and_time(chrono::NaiveTime::MIN).and_utc()) - offset;
    let daily = |counted: &[(String, String, Counts)]| -> Vec<Day> {
        let mut counted = counted.iter().peekable();
        (0..days)
            .map(|i| {
                let date = (first + TimeDelta::days(i)).to_string();
                let counts = counted.next_if(|(_, day, _)| *day == date).map(|(_, _, c)| *c).unwrap_or_default();
                Day { date, counts }
            })
            .collect()
    };
    // Rows of an app, a day and its counts; `app_name` is how the table names the app.
    let counted = |table: &str, app_name: &str| {
        app.db.all(
            &format!(
                "SELECT {app_name} AS app, date(hour, ?1 || ' minutes') AS day, sum(calls), sum(input), sum(cached), sum(output)
                 FROM {table} WHERE hour >= ?2 GROUP BY app, day ORDER BY app, day"
            ),
            params![tz, start],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, Counts::read(r, 2)?)),
        )
    };
    let began = app.db.get("SELECT min(hour) FROM app_hours", [], |r| r.get::<_, Option<Stamp>>(0))?.flatten();
    let since = began.map_or(start, |b| b.max(start));
    let mut other = app
        .db
        .get(
            "SELECT ifnull(sum(calls), 0), ifnull(sum(input), 0), ifnull(sum(cached), 0), ifnull(sum(output), 0)
             FROM model_hours WHERE hour >= ?",
            [since],
            |r| Counts::read(r, 0),
        )?
        .unwrap_or_default();
    let containers = app.docker.list().await.unwrap_or_default();
    let title = |name: &str| containers.iter().find(|c| c.name() == name).map_or(name.into(), |c| c.title().into());
    let apps: Vec<_> = counted("app_hours", "app")?
        .chunk_by(|a, b| a.0 == b.0)
        .map(|rows| {
            let mut counts = Counts::default();
            rows.iter().for_each(|(_, _, c)| counts.add(c, 1));
            other.add(&counts, -1);
            AppShare { app: title(&rows[0].0), counts, days: daily(rows) }
        })
        .collect();
    let days = daily(&counted("model_hours", "''")?);
    Ok(Json(json!({"days": days, "apps": apps, "other": other, "prices": PRICES})))
}
