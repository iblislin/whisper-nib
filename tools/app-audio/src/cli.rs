// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//! Command line, parsed by hand (a flat set of flags needs no argument-parsing crate).

#[derive(Debug, PartialEq, Eq)]
pub enum Mode {
    /// `started`: only the process with this start time, as `--list` gave it.
    Capture { pid: u32, started: Option<u64> },
    Probe,
    /// `watch`: a line every second. `without`: processes whose programs are left out.
    List { watch: bool, without: Vec<u32> },
    Help,
    Version,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Args {
    pub mode: Mode,
    /// Stop after this many seconds (default: run until stdin closes).
    pub seconds: Option<u64>,
    /// Write PCM to this file instead of stdout.
    pub out: Option<String>,
}

pub const USAGE: &str = "\
app-audio-helper: the sound of one program on Windows (process loopback)

  app-audio-helper --pid N [--started T] [--seconds N] [--out FILE]
                     48 kHz stereo 16 bit little-endian PCM on stdout, of process N and all
                     that it started
  app-audio-helper --list [--watch] [--without PID]...
                     the programs that play sound or did a moment ago, one JSON line on stdout
  app-audio-helper --probe
                     whether this Windows can do it, one JSON line on stdout

  --started T        refuse process N when it did not begin at T (from --list): the number may
                     belong to another process by now
  --seconds N        stop after N seconds
  --out FILE         write the PCM to FILE instead of stdout
  --watch            a line every second
  --without PID      leave out the program of this process; may be given again

--pid and --list --watch run until stdin closes. Errors and events go to stderr, one JSON object
per line. Exit codes: 0 stopped as asked, 1 runtime error, 2 usage, 3 process loopback not
supported, 4 no such process, 5 activation timed out, 10 the process has ended.
";

fn number<T: std::str::FromStr + PartialEq + Default>(flag: &str, value: Option<String>) -> Result<T, String> {
    let v = value.ok_or_else(|| format!("{flag} needs a number"))?;
    match v.parse::<T>() {
        Ok(n) if n != T::default() => Ok(n),
        _ => Err(format!("{flag}: not a number above 0: {v}")),
    }
}

pub fn parse<I: IntoIterator<Item = String>>(argv: I) -> Result<Args, String> {
    let (mut pid, mut started, mut seconds, mut out) = (None, None, None, None);
    let (mut probe, mut list, mut watch, mut help, mut version) = (false, false, false, false, false);
    let mut without = Vec::new();
    let mut it = argv.into_iter().peekable();
    if it.peek().is_none() {
        help = true;
    }
    while let Some(a) = it.next() {
        match a.as_str() {
            "--pid" => pid = Some(number("--pid", it.next())?),
            "--started" => started = Some(number("--started", it.next())?),
            "--seconds" => seconds = Some(number("--seconds", it.next())?),
            "--without" => without.push(number("--without", it.next())?),
            "--out" => out = Some(it.next().ok_or("--out needs a file name")?),
            "--probe" => probe = true,
            "--list" => list = true,
            "--watch" => watch = true,
            "-h" | "--help" => help = true,
            "-V" | "--version" => version = true,
            other => return Err(format!("unknown argument: {other}")),
        }
    }
    let of_list = watch || !without.is_empty();
    let of_capture = started.is_some() || seconds.is_some() || out.is_some();
    let mode = match (pid, probe, list) {
        _ if help => Mode::Help,
        _ if version => Mode::Version,
        (Some(pid), false, false) if !of_list => Mode::Capture { pid, started },
        (None, true, false) if !of_list && !of_capture => Mode::Probe,
        (None, false, true) if !of_capture => Mode::List { watch, without },
        (Some(_), false, false) => return Err("--watch and --without go with --list".into()),
        (None, true, false) => return Err("--probe takes no option".into()),
        (None, false, true) => return Err("--started, --seconds and --out go with --pid".into()),
        _ => return Err("give one of --pid N, --probe, --list".into()),
    };
    Ok(Args { mode, seconds, out })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn p(s: &str) -> Result<Args, String> {
        parse(s.split_whitespace().map(String::from))
    }

    #[test]
    fn a_pid_means_capture() {
        let a = p("--pid 1234").unwrap();
        assert_eq!(a, Args { mode: Mode::Capture { pid: 1234, started: None }, seconds: None, out: None });
        let a = p("--pid 7 --started 134112345678901234 --seconds 30 --out x.pcm").unwrap();
        assert_eq!(a.mode, Mode::Capture { pid: 7, started: Some(134_112_345_678_901_234) });
        assert_eq!((a.seconds, a.out.as_deref()), (Some(30), Some("x.pcm")));
    }

    #[test]
    fn the_list() {
        assert_eq!(p("--list").unwrap().mode, Mode::List { watch: false, without: vec![] });
        let a = p("--list --without 5 --watch --without 6").unwrap();
        assert_eq!(a.mode, Mode::List { watch: true, without: vec![5, 6] });
    }

    #[test]
    fn probe_and_help_and_version() {
        assert_eq!(p("--probe").unwrap().mode, Mode::Probe);
        for (text, mode) in [("", Mode::Help), ("--help", Mode::Help), ("--version", Mode::Version)] {
            assert_eq!(p(text).unwrap().mode, mode);
        }
    }

    #[test]
    fn bad_input_is_an_error() {
        for text in [
            "--pid", "--pid abc", "--pid 0", "--pid -4", "--seconds 0 --pid 3", "--started x --pid 3", "--out", "--bogus",
            "--seconds 3", "--watch", "--without 4", "--list --probe", "--list --pid 4", "--probe --pid 4",
            "--pid 4 --watch", "--pid 4 --without 5", "--list --started 5", "--list --out x", "--probe --watch",
            // gone: Windows has no "only this process", the crate's flag for it means "all others"
            "--pid 4 --no-tree",
        ] {
            assert!(p(text).is_err(), "{text}");
        }
    }
}
