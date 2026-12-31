//! The database: one SQLite connection behind a lock, every statement prepared once.
//!
//! Queries here take microseconds, so handlers run them in place. The write-ahead log
//! means a write doesn't wait for the disk.

use std::path::Path;
use std::sync::{Mutex, MutexGuard};

use rusqlite::{Connection, OptionalExtension, Params, Row};

pub struct Db(Mutex<Connection>);

/// Once, from before the model server counted calls by app: each hour's total becomes `other`,
/// less what the apps reported themselves, on the device and model that served that hour.
const FOLD: &str = "BEGIN;
INSERT INTO call_hours SELECT device_id, model, 'other', hour, calls, input, cached, output FROM model_hours;
INSERT INTO call_hours (device_id, model, app, hour, calls, input, cached, output)
    SELECT coalesce(s.device_id, b.device_id), coalesce(s.model, b.model), a.app, a.hour, a.calls, a.input, a.cached, a.output
    FROM app_hours a
    CROSS JOIN (SELECT device_id, model FROM model_hours GROUP BY device_id, model ORDER BY sum(calls) DESC LIMIT 1) b
    LEFT JOIN model_hours s ON s.rowid = (SELECT rowid FROM model_hours WHERE hour = a.hour ORDER BY calls DESC LIMIT 1);
UPDATE call_hours AS o SET (calls, input, cached, output) = (
    SELECT max(0, o.calls - sum(a.calls)), max(0, o.input - sum(a.input)), max(0, o.cached - sum(a.cached)), max(0, o.output - sum(a.output))
    FROM call_hours a WHERE a.device_id = o.device_id AND a.model = o.model AND a.hour = o.hour AND a.app <> 'other')
WHERE o.app = 'other'
    AND EXISTS (SELECT 1 FROM call_hours a WHERE a.device_id = o.device_id AND a.model = o.model AND a.hour = o.hour AND a.app <> 'other');
DELETE FROM call_hours WHERE app = 'other' AND calls = 0;
DROP TABLE app_hours;
DROP TABLE model_hours;
COMMIT;";

type Result<T> = rusqlite::Result<T>;

impl Db {
    pub fn open(path: &Path) -> Result<Self> {
        let conn = Connection::open(path)?;
        conn.busy_timeout(std::time::Duration::from_secs(10))?;
        conn.execute_batch("PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL; PRAGMA foreign_keys = ON;")?;
        conn.execute_batch(include_str!("schema.sql"))?;
        if conn.query_row("SELECT count(*) FROM sqlite_master WHERE name = 'app_hours'", [], |r| r.get::<_, i64>(0))? > 0 {
            conn.execute_batch(FOLD)?;
        }
        conn.set_prepared_statement_cache_capacity(64);
        Ok(Self(Mutex::new(conn)))
    }

    /// The connection itself, for several statements in one transaction.
    pub fn lock(&self) -> MutexGuard<'_, Connection> {
        self.0.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// The first row, if there is one.
    pub fn get<T>(&self, sql: &str, params: impl Params, read: impl FnOnce(&Row) -> Result<T>) -> Result<Option<T>> {
        self.lock().prepare_cached(sql)?.query_row(params, read).optional()
    }

    pub fn all<T>(&self, sql: &str, params: impl Params, read: impl FnMut(&Row) -> Result<T>) -> Result<Vec<T>> {
        self.lock().prepare_cached(sql)?.query_map(params, read)?.collect()
    }

    /// Runs a change; how many rows it touched.
    pub fn run(&self, sql: &str, params: impl Params) -> Result<usize> {
        self.lock().prepare_cached(sql)?.execute(params)
    }
}
