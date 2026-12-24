//! A moment, in UTC: `2026-12-24 05:29:08.338418` in the database, ISO 8601 with
//! its zone everywhere else.

use chrono::{DateTime, NaiveDateTime, SubsecRound, TimeDelta, Timelike, Utc};
use rusqlite::types::{Assign, FromSql, FromSqlError, FromSqlResult, ToSql, ValueRef};
use serde::{Deserialize, Deserializer, Serialize, Serializer};

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Stamp(pub DateTime<Utc>);

impl Stamp {
    pub fn now() -> Self {
        Self(Utc::now().trunc_subsecs(6))
    }

    /// The start of its hour, which the hourly tables are keyed by.
    pub fn hour(self) -> Self {
        Self(
            self.0
                - TimeDelta::nanoseconds(
                    i64::from(self.0.minute() * 60 + self.0.second()) * 1_000_000_000 + i64::from(self.0.nanosecond()),
                ),
        )
    }

    pub fn ago(self) -> TimeDelta {
        Utc::now() - self.0
    }

    pub fn iso(self) -> String {
        let micros = if self.0.timestamp_subsec_micros() == 0 { "" } else { "%.6f" };
        self.0.format(&format!("%Y-%m-%dT%H:%M:%S{micros}+00:00")).to_string()
    }

    pub fn parse(text: &str) -> Option<Self> {
        DateTime::parse_from_rfc3339(text).ok().map(|t| Self(t.to_utc()))
    }
}

impl std::ops::Add<TimeDelta> for Stamp {
    type Output = Self;
    fn add(self, by: TimeDelta) -> Self {
        Self(self.0 + by)
    }
}

impl std::ops::Sub<TimeDelta> for Stamp {
    type Output = Self;
    fn sub(self, by: TimeDelta) -> Self {
        Self(self.0 - by)
    }
}

impl ToSql for Stamp {
    fn to_sql(&self, to: Assign) -> rusqlite::Result<()> {
        self.0.format("%Y-%m-%d %H:%M:%S%.6f").to_string().into_sql(to)
    }
}

impl FromSql for Stamp {
    fn column_result(value: ValueRef<'_>) -> FromSqlResult<Self> {
        let text = value.as_str()?;
        NaiveDateTime::parse_from_str(text, "%Y-%m-%d %H:%M:%S%.f").map(|t| Self(t.and_utc())).map_err(FromSqlError::other)
    }
}

impl Serialize for Stamp {
    fn serialize<S: Serializer>(&self, to: S) -> Result<S::Ok, S::Error> {
        to.serialize_str(&self.iso())
    }
}

impl<'de> Deserialize<'de> for Stamp {
    fn deserialize<D: Deserializer<'de>>(from: D) -> Result<Self, D::Error> {
        let text = String::deserialize(from)?;
        Self::parse(&text).ok_or_else(|| serde::de::Error::custom("a time needs its date, hour and zone"))
    }
}
