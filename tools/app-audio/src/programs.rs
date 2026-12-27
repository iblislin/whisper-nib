// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//! Which programs the audio sessions belong to. No Windows call here, so all of it is tested on
//! any system; `win.rs` reads the sessions, the processes and the version resources.

use std::collections::{BTreeMap, HashMap};

pub struct Process {
    pub parent: u32,
    pub exe: String,
    /// When it began, a FILETIME as one number. None when Windows does not say.
    pub started: Option<u64>,
}

pub type Table = HashMap<u32, Process>;

pub struct Session {
    pub pid: u32,
    pub active: bool,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Program {
    /// The top of its process tree: what `--pid` takes.
    pub pid: u32,
    pub started: Option<u64>,
    pub name: String,
    /// The name of its file, as Windows has it.
    pub exe: String,
    pub active: bool,
}

/// Shows web pages inside other programs, as a child process of theirs.
const WEB_VIEW: &str = "msedgewebview2.exe";
/// Never the top for a web view: the tree under these holds what the user started, not one program.
const SHELL: [&str; 2] = ["explorer.exe", "svchost.exe"];

/// The parent of `pid`. A process keeps the number of a parent that has gone, and another process may
/// have that number now: one that began later is not the parent.
fn parent_of(table: &Table, pid: u32) -> Option<u32> {
    let me = table.get(&pid)?;
    let parent = table.get(&me.parent)?;
    if me.parent == pid || matches!((parent.started, me.started), (Some(p), Some(m)) if p > m) {
        return None;
    }
    Some(me.parent)
}

/// `pid` and its ancestors. The length is limited, should the table hold a ring.
pub fn ancestry(table: &Table, pid: u32) -> impl Iterator<Item = u32> + '_ {
    std::iter::successors(Some(pid), |&p| parent_of(table, p)).take(32)
}

/// The top of the chain of ancestors that belong to the same program. A browser's sound comes from a
/// child process, but the tree to capture begins at its main process.
pub fn tree_root(table: &Table, pid: u32) -> u32 {
    let mut top = pid;
    for above in ancestry(table, pid).skip(1) {
        let (Some(me), Some(parent)) = (table.get(&top), table.get(&above)) else { break };
        let same = parent.exe.eq_ignore_ascii_case(&me.exe);
        let host = me.exe.eq_ignore_ascii_case(WEB_VIEW) && !SHELL.iter().any(|s| parent.exe.eq_ignore_ascii_case(s));
        if !same && !host {
            break;
        }
        top = above;
    }
    top
}

/// One entry for each program with a session, by name. Left out: the system sounds (process 0),
/// a process that has gone, and the programs of `without`. What such a program started stays: a browser
/// that a link opened is a child of the program with the link.
pub fn programs(
    sessions: &[Session],
    table: &Table,
    without: &[u32],
    mut name_of: impl FnMut(u32, &Process) -> String,
) -> Vec<Program> {
    let without: Vec<u32> = without.iter().map(|&pid| tree_root(table, pid)).collect();
    let mut active_of: BTreeMap<u32, bool> = BTreeMap::new();
    for session in sessions {
        let top = tree_root(table, session.pid);
        if session.pid != 0 && table.contains_key(&session.pid) && !without.contains(&top) {
            *active_of.entry(top).or_default() |= session.active;
        }
    }
    let mut found: Vec<Program> = active_of
        .into_iter()
        .filter_map(|(pid, active)| {
            let process = table.get(&pid)?;
            Some(Program { pid, started: process.started, name: name_of(pid, process), exe: process.exe.clone(), active })
        })
        .collect();
    found.sort_by_cached_key(|p| (p.name.to_lowercase(), p.started, p.pid));
    found
}

/// What the user calls the program. A part of Windows names Windows as its product, so there the
/// description says more ("Windows Media Player"); without either it is the file's name.
pub fn display_name(product: Option<&str>, description: Option<&str>, exe: &str) -> String {
    let said = |text: Option<&str>| text.map(str::trim).filter(|t| !t.is_empty()).map(String::from);
    let of_windows = |t: &String| t.replace('®', "").starts_with("Microsoft Windows");
    let stem = match exe.len().checked_sub(4).and_then(|n| exe.split_at_checked(n)) {
        Some((stem, end)) if !stem.is_empty() && end.eq_ignore_ascii_case(".exe") => stem,
        _ => exe,
    };
    said(product).filter(|t| !of_windows(t)).or_else(|| said(description)).unwrap_or_else(|| stem.into())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn table(rows: &[(u32, u32, &str, u64)]) -> Table {
        rows.iter()
            .map(|&(pid, parent, exe, started)| {
                (pid, Process { parent, exe: exe.into(), started: (started > 0).then_some(started) })
            })
            .collect()
    }

    fn listed(sessions: &[(u32, bool)], table: &Table, without: &[u32]) -> Vec<(u32, String, bool)> {
        let sessions: Vec<Session> = sessions.iter().map(|&(pid, active)| Session { pid, active }).collect();
        programs(&sessions, table, without, |_, p| display_name(None, None, &p.exe))
            .into_iter()
            .map(|p| (p.pid, p.name, p.active))
            .collect()
    }

    #[test]
    fn the_sound_of_a_child_belongs_to_the_main_process() {
        let t = table(&[(1, 0, "explorer.exe", 1), (10, 1, "finch.exe", 2), (11, 10, "Finch.exe", 3), (12, 11, "finch.exe", 4)]);
        assert_eq!(tree_root(&t, 12), 10);
        assert_eq!(listed(&[(12, true), (11, false)], &t, &[]), [(10, "finch".to_string(), true)]);
        let found = programs(&[Session { pid: 11, active: true }], &t, &[], |_, _| "Finch Browser".into());
        assert_eq!((found[0].name.as_str(), found[0].exe.as_str()), ("Finch Browser", "finch.exe"));
    }

    #[test]
    fn a_number_that_was_given_again_is_no_parent() {
        let t = table(&[(10, 0, "finch.exe", 50), (11, 10, "finch.exe", 3)]);
        assert_eq!(tree_root(&t, 11), 11);
        let unknown = table(&[(10, 0, "finch.exe", 0), (11, 10, "finch.exe", 3)]);
        assert_eq!(tree_root(&unknown, 11), 10, "nothing speaks against it");
    }

    #[test]
    fn a_ring_comes_to_an_end() {
        let t = table(&[(10, 11, "finch.exe", 0), (11, 10, "finch.exe", 0), (12, 12, "wren.exe", 0)]);
        assert!([10, 11].contains(&tree_root(&t, 11)));
        assert_eq!(tree_root(&t, 12), 12);
    }

    #[test]
    fn a_web_view_belongs_to_the_program_that_shows_it() {
        let rows = |host| [(1, 0, host, 1), (10, 1, "msedgewebview2.exe", 2), (11, 10, "msedgewebview2.exe", 3)];
        assert_eq!(tree_root(&table(&rows("islet.exe")), 11), 1);
        assert_eq!(tree_root(&table(&rows("explorer.exe")), 11), 10, "that tree is all that the user started");
        assert_eq!(tree_root(&table(&rows("islet.exe")[1..]), 11), 10, "its program has gone");
    }

    #[test]
    fn whispernib_the_system_and_the_gone_are_left_out() {
        let t = table(&[
            (0, 0, "[System Process]", 0), (10, 0, "whispernib.exe", 1), (11, 10, "whispernib.exe", 2),
            (12, 11, "finch.exe", 3), (13, 12, "finch.exe", 4), (20, 0, "wren.exe", 5),
        ]);
        let sessions = [(0, true), (10, true), (11, true), (13, true), (20, false), (99, true)];
        let rest = [(12, "finch".to_string(), true), (20, "wren".to_string(), false)];
        assert_eq!(listed(&sessions, &t, &[10]), rest, "a browser that it opened is there");
        assert_eq!(listed(&sessions, &t, &[11]), rest, "any process of the program will do");
        assert_eq!(listed(&sessions, &t, &[]).len(), 3, "control");
    }

    #[test]
    fn the_order_is_by_name_and_does_not_follow_the_sessions() {
        let t = table(&[(30, 0, "b.exe", 9), (20, 0, "B.exe", 5), (10, 0, "c.exe", 1), (40, 0, "A.exe", 7)]);
        let pids = |s: &[(u32, bool)]| listed(s, &t, &[]).iter().map(|p| p.0).collect::<Vec<_>>();
        let wanted = [40, 20, 30, 10];
        assert_eq!(pids(&[(10, true), (20, true), (30, true), (40, true)]), wanted);
        assert_eq!(pids(&[(40, false), (30, true), (20, false), (10, true)]), wanted);
    }

    #[test]
    fn names() {
        assert_eq!(display_name(Some(" Finch Browser "), Some("Finch"), "finch.exe"), "Finch Browser");
        let windows = Some("Microsoft® Windows® Operating System");
        assert_eq!(display_name(windows, Some("Windows Media Player"), "wmplayer.exe"), "Windows Media Player");
        assert_eq!(display_name(windows, None, "wmplayer.EXE"), "wmplayer");
        assert_eq!(display_name(Some("  "), Some(""), "山雀.exe"), "山雀");
        assert_eq!(display_name(None, None, ".exe"), ".exe");
        assert_eq!(display_name(None, None, "鳥"), "鳥");
    }
}
