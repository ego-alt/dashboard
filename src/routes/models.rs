//! What the home's own models were asked, by app, and Claude's prices to compare with. The
//! counts come with the reports of the devices that serve the models; the apps report their tools here.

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

use super::{Body, Ctx, done, named};
use crate::App;
use crate::auth::{Caller, Reader};
use crate::error::Result;
use crate::stamp::Stamp;

pub fn routes() -> Router<Arc<App>> {
    Router::new().route("/models/tools", post(tools)).route("/models/usage", get(usage))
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
        let hour = h.hour.hour();
        change
            .prepare_cached("INSERT OR REPLACE INTO tool_hours (app, tool, hour, calls, failed, refused, timed, ms, scheduled) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")?
            .execute(params![used.app, h.tool, hour, h.calls, h.failed, h.refused, h.timed, h.ms, h.scheduled])?;
        change
            .prepare_cached("DELETE FROM tool_failures WHERE app = ? AND tool = ? AND hour = ?")?
            .execute(params![used.app, h.tool, hour])?;
        for (reason, count) in &h.reasons {
            named(reason, 160)?;
            change
                .prepare_cached("INSERT INTO tool_failures (app, tool, hour, reason, count) VALUES (?, ?, ?, ?, ?)")?
                .execute(params![used.app, h.tool, hour, reason, count])?;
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

impl std::iter::Sum for Counts {
    fn sum<I: Iterator<Item = Self>>(all: I) -> Self {
        all.fold(Self::default(), |a, b| Self {
            calls: a.calls + b.calls,
            input: a.input + b.input,
            cached: a.cached + b.cached,
            output: a.output + b.output,
        })
    }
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
    let counted = app.db.all(
        "SELECT app, date(hour, ?1 || ' minutes') AS day, sum(calls), sum(input), sum(cached), sum(output)
         FROM call_hours WHERE hour >= ?2 GROUP BY app, day ORDER BY app, day",
        params![tz, start],
        |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, Counts::read(r, 2)?)),
    )?;
    let dates: Vec<String> = (0..days).map(|i| (first + TimeDelta::days(i)).to_string()).collect();
    let containers = app.docker.list().await.unwrap_or_default();
    let title = |name: &str| containers.iter().find(|c| c.name() == name).map_or(name.into(), |c| c.title().into());
    let apps: Vec<AppShare> = counted
        .chunk_by(|a, b| a.0 == b.0)
        .map(|rows| {
            let name = title(&rows[0].0);
            let mut rows = rows.iter().peekable();
            let days = dates
                .iter()
                .map(|date| Day {
                    date: date.clone(),
                    counts: rows.next_if(|(_, day, _)| day == date).map(|(_, _, c)| *c).unwrap_or_default(),
                })
                .collect();
            AppShare { app: name, days }
        })
        .collect();
    let days: Vec<Day> = dates
        .iter()
        .enumerate()
        .map(|(i, date)| Day { date: date.clone(), counts: apps.iter().map(|a| a.days[i].counts).sum() })
        .collect();
    let mut failures = app.db.all(
        "SELECT app, tool, reason, sum(count) FROM tool_failures WHERE hour >= ? GROUP BY app, tool, reason ORDER BY sum(count) DESC, reason",
        [start],
        |r| Ok(((r.get::<_, String>(0)?, r.get::<_, String>(1)?), Reason { reason: r.get(2)?, count: r.get(3)? })),
    )?;
    let tools = app.db.all(
        "SELECT app, tool, sum(calls), sum(failed), sum(refused), sum(scheduled), sum(ms) / 1000.0 / nullif(sum(timed), 0)
         FROM tool_hours WHERE hour >= ? GROUP BY app, tool ORDER BY sum(calls) DESC, sum(scheduled) DESC, tool",
        [start],
        |r| {
            let (name, tool): (String, String) = (r.get(0)?, r.get(1)?);
            Ok(ToolShare {
                reasons: failures.extract_if(.., |((a, t), _)| *a == name && *t == tool).map(|(_, why)| why).collect(),
                app: title(&name),
                tool,
                calls: r.get(2)?,
                failed: r.get(3)?,
                refused: r.get(4)?,
                scheduled: r.get(5)?,
                seconds: r.get(6)?,
            })
        },
    )?;
    Ok(Json(json!({"days": days, "apps": apps, "tools": tools, "prices": PRICES})))
}
