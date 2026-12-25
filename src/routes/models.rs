//! What the home's own models were asked, and Claude's prices to compare with. The totals
//! come with the devices' reports; each app reports its own calls here.

use std::collections::BTreeMap;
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
use crate::auth::{Caller, Reader};
use crate::error::{Result, refuse};
use crate::stamp::Stamp;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/models/calls", post(call))
        .route("/models/hours", post(hours))
        .route("/models/tools", post(tools))
        .route("/models/usage", get(usage))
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
    named(&call.app, 60)?;
    app.db.run(
        "INSERT INTO app_hours (app, hour, calls, input, cached, output) VALUES (?1, ?2, 1, ?3, ?4, ?5)
         ON CONFLICT (app, hour) DO UPDATE SET calls = calls + 1, input = input + ?3, cached = cached + ?4, output = output + ?5",
        params![call.app, Stamp::now().hour(), call.input, call.cached, call.output],
    )?;
    Ok(done())
}

fn named(name: &str, most: usize) -> Result<()> {
    if name.is_empty() || name.chars().count() > most {
        return Err(refuse(422, "a name is empty or too long"));
    }
    Ok(())
}

/// An app's calls in one hour: totals, so sending them twice is harmless.
#[derive(Deserialize)]
struct Hour {
    hour: Stamp,
    calls: u32,
    input: u32,
    cached: u32,
    output: u32,
}

#[derive(Deserialize)]
struct Hours {
    app: String,
    hours: Vec<Hour>,
}

/// Calls by the hour, from an app that counts its own.
async fn hours(State(app): Ctx, _: Caller, Body(made): Body<Hours>) -> Result<impl IntoResponse> {
    named(&made.app, 60)?;
    let mut db = app.db.lock();
    let change = db.transaction()?;
    for h in &made.hours {
        change
            .prepare_cached(
                "INSERT OR REPLACE INTO app_hours (app, hour, calls, input, cached, output) VALUES (?, ?, ?, ?, ?, ?)",
            )?
            .execute(params![made.app, h.hour.hour(), h.calls, h.input, h.cached, h.output])?;
    }
    change.commit()?;
    Ok(done())
}

/// One tool's calls in one hour: totals, so sending them twice is harmless.
#[derive(Deserialize)]
struct ToolHour {
    tool: String,
    hour: Stamp,
    /// In a chat. Those in scheduled jobs are only in `scheduled`.
    calls: u32,
    failed: u32,
    refused: u32,
    /// How many of `calls` were timed, and their milliseconds in all.
    timed: u32,
    ms: u32,
    scheduled: u32,
    /// How often each reason was behind a failure.
    #[serde(default)]
    reasons: BTreeMap<String, u32>,
}

#[derive(Deserialize)]
struct Tools {
    app: String,
    hours: Vec<ToolHour>,
}

/// The tools an app's model used, from the app.
async fn tools(State(app): Ctx, _: Caller, Body(used): Body<Tools>) -> Result<impl IntoResponse> {
    named(&used.app, 60)?;
    let mut db = app.db.lock();
    let change = db.transaction()?;
    for h in &used.hours {
        named(&h.tool, 80)?;
        change
            .prepare_cached("INSERT OR REPLACE INTO tool_hours (app, tool, hour, calls, failed, refused, timed, ms, scheduled) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")?
            .execute(params![used.app, h.tool, h.hour.hour(), h.calls, h.failed, h.refused, h.timed, h.ms, h.scheduled])?;
        change.prepare_cached("DELETE FROM tool_failures WHERE app = ? AND tool = ? AND hour = ?")?.execute(params![
            used.app,
            h.tool,
            h.hour.hour()
        ])?;
        for (reason, count) in &h.reasons {
            named(reason, 160)?;
            change
                .prepare_cached("INSERT INTO tool_failures (app, tool, hour, reason, count) VALUES (?, ?, ?, ?, ?)")?
                .execute(params![used.app, h.tool, h.hour.hour(), reason, count])?;
        }
    }
    change.commit()?;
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
    days: Vec<Day>,
}

#[derive(Serialize)]
struct ToolShare {
    app: String,
    tool: String,
    calls: i64,
    failed: i64,
    refused: i64,
    scheduled: i64,
    /// On average, or nothing if none was timed.
    seconds: Option<f64>,
    /// Why it failed, the commonest first.
    reasons: Vec<Reason>,
}

#[derive(Serialize)]
struct Reason {
    reason: String,
    count: i64,
}

#[derive(Deserialize)]
struct Period {
    days: i64,
    #[serde(default)]
    tz: i64,
}

/// Calls and tokens for each of the viewer's own days (`tz` minutes east), in all and for each app.
/// Apps count from when they began reporting: before that there's no telling who called.
async fn usage(State(app): Ctx, _: Reader, Query(period): Query<Period>) -> Result<impl IntoResponse> {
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
    let containers = app.docker.list().await.unwrap_or_default();
    let title = |name: &str| containers.iter().find(|c| c.name() == name).map_or(name.into(), |c| c.title().into());
    let apps: Vec<_> = counted("app_hours", "app")?
        .chunk_by(|a, b| a.0 == b.0)
        .map(|rows| AppShare { app: title(&rows[0].0), days: daily(rows) })
        .collect();
    let days = daily(&counted("model_hours", "''")?);
    let mut failures = app.db.all(
        "SELECT app, tool, reason, sum(count) FROM tool_failures WHERE hour >= ? GROUP BY app, tool, reason ORDER BY sum(count) DESC, reason",
        [start],
        |r| Ok(((r.get::<_, String>(0)?, r.get::<_, String>(1)?), Reason { reason: r.get(2)?, count: r.get(3)? })),
    )?;
    let mut tools = app.db.all(
        "SELECT app, tool, sum(calls), sum(failed), sum(refused), sum(scheduled), sum(ms) / 1000.0 / nullif(sum(timed), 0)
         FROM tool_hours WHERE hour >= ? GROUP BY app, tool ORDER BY sum(calls) DESC, sum(scheduled) DESC, tool",
        [start],
        |r| {
            Ok(ToolShare {
                app: r.get(0)?,
                tool: r.get(1)?,
                calls: r.get(2)?,
                failed: r.get(3)?,
                refused: r.get(4)?,
                scheduled: r.get(5)?,
                seconds: r.get(6)?,
                reasons: vec![],
            })
        },
    )?;
    for t in &mut tools {
        t.reasons = failures.extract_if(.., |((app, tool), _)| *app == t.app && *tool == t.tool).map(|(_, r)| r).collect();
        t.app = title(&t.app);
    }
    Ok(Json(json!({"days": days, "apps": apps, "tools": tools, "prices": PRICES})))
}
