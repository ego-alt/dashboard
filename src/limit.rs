//! At most five guesses a minute, for each address and each kind of guess.

use std::collections::HashMap;
use std::net::IpAddr;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use crate::error::{Result, refuse};

const GUESSES: u32 = 5;
const WINDOW: Duration = Duration::from_secs(60);

type Guesser = (IpAddr, &'static str);

/// For each guesser, when its minute began and how many guesses it has made in it.
#[derive(Default)]
pub struct Limit(Mutex<HashMap<Guesser, (Instant, u32)>>);

impl Limit {
    pub fn guess(&self, ip: IpAddr, what: &'static str) -> Result<()> {
        let mut made = self.0.lock().unwrap_or_else(|p| p.into_inner());
        made.retain(|_, (since, _)| since.elapsed() < WINDOW);
        let (_, count) = made.entry((ip, what)).or_insert((Instant::now(), 0));
        *count += 1;
        if *count > GUESSES { Err(refuse(429, "too many requests")) } else { Ok(()) }
    }

    #[cfg(test)]
    pub fn reset(&self) {
        self.0.lock().unwrap().clear();
    }
}
