//! Uptime: once a minute, how every container is, added to its row for the hour. The
//! strips on Services and Monitor are drawn from those rows.

use std::collections::BTreeMap;
use std::sync::Arc;
use std::time::Duration;

use chrono::{TimeDelta, Timelike, Utc};
use rusqlite::params;
use serde::Serialize;

use crate::App;
use crate::docker::{State, round};
use crate::error::Result;
use crate::stamp::Stamp;

const KEEP_DAYS: i64 = 90;

/// Counts one minute for each. Starting counts as neither up nor down.
pub fn record<'a>(app: &App, states: impl IntoIterator<Item = (&'a str, State)>, now: Stamp) -> rusqlite::Result<()> {
    let mut db = app.db.lock();
    let change = db.transaction()?;
    {
        let mut add = change.prepare_cached(
            "INSERT INTO uptime_hours (name, hour, up, degraded, down) VALUES (?1, ?2, ?3, ?4, ?5)
             ON CONFLICT (name, hour) DO UPDATE SET up = up + ?3, degraded = degraded + ?4, down = down + ?5",
        )?;
        for (name, state) in states.into_iter().filter(|(_, s)| *s != State::Starting) {
            add.execute(params![name, now.hour(), state == State::Up, state == State::Degraded, state == State::Down])?;
        }
    }
    change.commit()
}

/// Forgets hours too old to show, and sessions that have run out.
pub fn tidy(app: &App, now: Stamp) -> rusqlite::Result<()> {
    for table in ["uptime_hours", "model_hours", "app_hours", "tool_hours", "tool_failures"] {
        app.db.run(&format!("DELETE FROM {table} WHERE hour < ?"), [now - TimeDelta::days(KEEP_DAYS)])?;
    }
    app.db.run("DELETE FROM user_sessions WHERE expires_at <= ?", [now])?;
    app.db.run("DELETE FROM sent_notifications WHERE sent_at < ?", [now - TimeDelta::days(KEEP_DAYS)])?;
    Ok(())
}

/// Samples every minute for as long as the dashboard runs.
pub async fn watch(app: Arc<App>) {
    let mut minute = tokio::time::interval(Duration::from_secs(60));
    minute.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    loop {
        minute.tick().await;
        let now = Stamp::now();
        // Docker not answering leaves a gap, not a minute down.
        if let Ok(containers) = app.docker.list().await
            && let Err(e) = record(&app, containers.iter().map(|c| (c.name(), c.state())), now)
        {
            eprintln!("uptime: {e}");
        }
        if now.0.minute() == 0
            && let Err(e) = tidy(&app, now)
        {
            eprintln!("tidying: {e}");
        }
    }
}

#[derive(Serialize)]
pub struct Strips {
    start: Stamp,
    bucket: &'static str,
    pub services: BTreeMap<String, Strip>,
}

#[derive(Serialize)]
pub struct Strip {
    /// Minutes up, degraded and down in each hour or day; none where nothing was counted.
    buckets: Vec<Option<[i64; 3]>>,
    pub pct: Option<f64>,
}

/// The last 24 hours by the hour, or the last `days` by the viewer's own days (`tz` minutes east).
pub fn strips(app: &App, days: i64, tz: i64, now: Stamp) -> Result<Strips> {
    let (size, end, count) = if days <= 1 {
        (TimeDelta::hours(1), now.hour() + TimeDelta::hours(1), 24)
    } else {
        let offset = TimeDelta::minutes(tz);
        let midnight = (now + offset).0.date_naive().and_time(chrono::NaiveTime::MIN).and_utc();
        (TimeDelta::days(1), Stamp(midnight) - offset + TimeDelta::days(1), days)
    };
    let start = end - size * count as i32;
    let rows = app.db.all(
        "SELECT name, hour, up, degraded, down FROM uptime_hours WHERE hour >= ? AND hour < ?",
        [start, end],
        |r| Ok((r.get::<_, String>(0)?, r.get::<_, Stamp>(1)?, [r.get::<_, i64>(2)?, r.get(3)?, r.get(4)?])),
    )?;
    let mut services: BTreeMap<String, Strip> = BTreeMap::new();
    for (name, hour, minutes) in rows {
        let strip = services.entry(name).or_insert_with(|| Strip { buckets: vec![None; count as usize], pct: None });
        let at = (hour.0 - start.0).num_seconds() / size.num_seconds();
        let bucket = strip.buckets[at as usize].get_or_insert([0; 3]);
        for (sum, n) in bucket.iter_mut().zip(minutes) {
            *sum += n;
        }
    }
    for strip in services.values_mut() {
        let counted: i64 = strip.buckets.iter().flatten().flatten().sum();
        let up: i64 = strip.buckets.iter().flatten().map(|b| b[0]).sum();
        strip.pct = (counted > 0).then(|| round(100.0 * up as f64 / counted as f64, 2));
    }
    Ok(Strips { start, bucket: if days <= 1 { "hour" } else { "day" }, services })
}

/// Seconds since a time some script wrote down.
pub fn seconds_since(text: Option<&str>) -> Option<f64> {
    let then = Stamp::parse(text?)?;
    Some((Utc::now() - then.0).as_seconds_f64())
}
