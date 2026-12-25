// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//! app-audio-helper: the sound of one program on Windows, through the Application Loopback API
//! (`AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK`), as PCM on stdout; and the list of the programs
//! that play (#213, #376). See README.md in this folder.

// Off Windows only the parts without a Windows call are built, for their tests.
#![cfg_attr(not(windows), allow(dead_code))]

mod cli;
mod jsonl;
mod pacer;
mod programs;
#[cfg(windows)]
mod win;

fn main() {
    let args = match cli::parse(std::env::args().skip(1)) {
        Ok(a) => a,
        Err(msg) => {
            eprintln!("{}", jsonl::Obj::new().str("event", "error").str("code", "usage").str("message", &msg).finish());
            std::process::exit(2);
        }
    };
    match args.mode {
        cli::Mode::Help => {
            print!("{}", cli::USAGE);
            return;
        }
        cli::Mode::Version => {
            println!("app-audio-helper {}", option_env!("APP_VERSION").unwrap_or("0.0.0"));
            return;
        }
        _ => {}
    }
    #[cfg(windows)]
    std::process::exit(win::run(args));
    #[cfg(not(windows))]
    {
        let event = jsonl::Obj::new()
            .str("event", "error")
            .str("code", "unsupported_os")
            .str("message", "process loopback exists only on Windows");
        eprintln!("{}", event.finish());
        std::process::exit(3);
    }
}
