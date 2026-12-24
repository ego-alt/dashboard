//! The database: one SQLite connection behind a lock, every statement prepared once.
//!
//! Queries here take microseconds, so handlers run them in place. The write-ahead log
//! means a write doesn't wait for the disk.

use std::path::Path;
use std::sync::{Mutex, MutexGuard};

use rusqlite::{Connection, OptionalExtension, Params, Row};

pub struct Db(Mutex<Connection>);

type Result<T> = rusqlite::Result<T>;

impl Db {
    pub fn open(path: &Path) -> Result<Self> {
        let conn = Connection::open(path)?;
        conn.busy_timeout(std::time::Duration::from_secs(10))?;
        conn.execute_batch("PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL; PRAGMA foreign_keys = ON;")?;
        conn.execute_batch(include_str!("schema.sql"))?;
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
