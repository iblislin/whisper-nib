// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//! The Windows part: activation, capture loop, the list of programs, probe.

use std::collections::{HashMap, VecDeque};
use std::ffi::c_void;
use std::fs::File;
use std::io::{self, IsTerminal, Read, Write};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use wasapi::{
    AudioClient, DeviceEnumerator, Direction, SampleType, SessionState, StreamMode, WasapiError, WaveFormat,
    initialize_mta,
};
use windows::Wdk::System::SystemServices::RtlGetVersion;
use windows::Win32::Foundation::{
    CloseHandle, ERROR_INVALID_PARAMETER, FILETIME, HANDLE, HWND, LPARAM, LRESULT, WAIT_OBJECT_0, WPARAM,
};
use windows::Win32::Storage::FileSystem::{GetFileVersionInfoSizeW, GetFileVersionInfoW, VerQueryValueW};
use windows::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, PROCESSENTRY32W, Process32FirstW, Process32NextW, TH32CS_SNAPPROCESS,
};
use windows::Win32::System::SystemInformation::OSVERSIONINFOW;
use windows::Win32::System::Threading::{
    GetProcessTimes, OpenProcess, PROCESS_ACCESS_RIGHTS, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
    PROCESS_SYNCHRONIZE, QueryFullProcessImageNameW, WaitForSingleObject,
};
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DispatchMessageW, GetMessageW, MSG, RegisterClassW, WM_CLOSE, WM_ENDSESSION,
    WNDCLASSW, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_POPUP,
};
use windows::core::{HSTRING, PCWSTR, PWSTR, w};

use crate::cli::{Args, Mode};
use crate::jsonl::{Obj, array};
use crate::pacer::{BITS, CHANNELS, FRAME_BYTES, Pacer, RATE};
use crate::programs::{Process, Program, Session, Table, display_name, programs};

const EXIT_OK: i32 = 0;
const EXIT_RUNTIME: i32 = 1;
const EXIT_USAGE: i32 = 2;
const EXIT_UNSUPPORTED: i32 = 3;
const EXIT_NO_PROCESS: i32 = 4;
const EXIT_ACTIVATE_TIMEOUT: i32 = 5;
const EXIT_TARGET_EXITED: i32 = 10;
/// AUDCLNT_E_SERVICE_NOT_RUNNING, measured on a Windows Server 2022 test machine with the
/// Windows Audio service stopped: activation succeeded, then initialize returned this.
const AUDCLNT_E_SERVICE_NOT_RUNNING: u32 = 0x8889_0010;

/// How long `ActivateAudioInterfaceAsync` may take. The `wasapi` crate waits for its completion
/// callback without a limit, and a stopped audio service can leave it waiting for ever.
/// WhisperNib gives up after 10 s (live_session.START_TIMEOUT_S), so the reason has to come before that.
const ACTIVATE_TIMEOUT: Duration = Duration::from_secs(8);
/// How often the capture loop looks at the stop flag and the target process while no packet arrives.
const TICK_MS: u32 = 100;
/// How often `--list --watch` looks.
const WATCH_EVERY: Duration = Duration::from_secs(1);

static STDIN_CLOSED: AtomicBool = AtomicBool::new(false);

/// Windows has asked the helper to end: `hear_the_end`.
static ASKED_TO_END: AtomicBool = AtomicBool::new(false);
const END_WINDOW: PCWSTR = w!("WhisperNib.AppAudio.End");

/// Why it has to stop, None while it has not.
fn stopped() -> Option<&'static str> {
    if STDIN_CLOSED.load(Ordering::SeqCst) {
        Some("stdin_closed")
    } else if ASKED_TO_END.load(Ordering::SeqCst) {
        Some("asked_to_end")
    } else {
        None
    }
}

fn eprint_json(o: Obj) {
    // never eprintln!: it panics when the reader has gone, and there is nobody left to tell
    let _ = writeln!(io::stderr(), "{}", o.finish());
}

fn error_event(code: &str, message: &str, hresult: Option<u32>) -> Obj {
    let o = Obj::new().str("event", "error").str("code", code).str("message", message);
    match hresult {
        Some(h) => o.str("hresult", &format!("0x{h:08X}")),
        None => o,
    }
}

fn wasapi_error(code: &str, e: &WasapiError) -> Obj {
    error_event(code, &e.to_string(), hresult_of(e))
}

/// The HRESULT inside a wasapi error, if it carries one.
fn hresult_of(e: &WasapiError) -> Option<u32> {
    match e {
        WasapiError::Windows(w) => Some(w.code().0 as u32),
        _ => None,
    }
}

/// One JSON line on stdout. False when nobody reads it any more.
fn print_line(line: &str) -> bool {
    let mut out = io::stdout().lock();
    writeln!(out, "{line}").and_then(|()| out.flush()).is_ok()
}

fn os_version() -> (u32, u32, u32) {
    let mut v = OSVERSIONINFOW {
        dwOSVersionInfoSize: std::mem::size_of::<OSVERSIONINFOW>() as u32,
        ..Default::default()
    };
    // RtlGetVersion is not subject to the manifest-based version lie of GetVersionEx.
    let _ = unsafe { RtlGetVersion(&mut v) };
    (v.dwMajorVersion, v.dwMinorVersion, v.dwBuildNumber)
}

/// Exit the whole program if `done` is still false after `ACTIVATE_TIMEOUT`.
fn start_activation_watchdog() -> Arc<AtomicBool> {
    let done = Arc::new(AtomicBool::new(false));
    let flag = done.clone();
    std::thread::spawn(move || {
        std::thread::sleep(ACTIVATE_TIMEOUT);
        if !flag.load(Ordering::SeqCst) {
            eprint_json(error_event(
                "activate_timeout",
                "ActivateAudioInterfaceAsync did not complete (is the Windows Audio service running?)",
                None,
            ));
            std::process::exit(EXIT_ACTIVATE_TIMEOUT);
        }
    });
    done
}

/// A client for the sound of `pid` and all that it started, in the format of the output: the audio
/// engine converts (process loopback has no mix format of its own to ask for).
///
/// The second argument of the crate's function has to stay `true`. `false` does not mean "only this
/// process": it is PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE, the sound of all OTHER programs.
fn open_client(pid: u32) -> Result<AudioClient, (&'static str, WasapiError)> {
    let wave = WaveFormat::new(BITS as usize, BITS as usize, SampleType::Int, RATE as usize, CHANNELS as usize, None);
    let mut client = AudioClient::new_application_loopback_client(pid, true).map_err(|e| ("activate", e))?;
    let mode = StreamMode::EventsShared { autoconvert: true, buffer_duration_hns: 0 };
    client.initialize_client(&wave, Direction::Capture, mode, None).map_err(|e| ("initialize", e))?;
    Ok(client)
}

pub fn run(args: Args) -> i32 {
    match args.mode {
        Mode::Probe => probe(),
        Mode::List { watch, ref without } => {
            if watch {
                hear_the_end();
            }
            list(watch, without)
        }
        Mode::Capture { pid, started } => {
            hear_the_end();
            capture(pid, started, &args)
        }
        Mode::Help | Mode::Version => EXIT_OK,
    }
}

// ---------------------------------------------------------------------------------------------
// --probe

fn probe() -> i32 {
    let (major, minor, build) = os_version();
    let base = Obj::new().num("os_major", major as u64).num("os_minor", minor as u64).num("os_build", build as u64);
    let done = start_activation_watchdog();
    if initialize_mta().is_err() {
        print_line(&base.bool("supported", false).str("stage", "com").finish());
        return EXIT_RUNTIME;
    }
    let result = open_client(std::process::id());
    done.store(true, Ordering::SeqCst);
    match result {
        Ok(_) => {
            print_line(&base.bool("supported", true).str("stage", "ok").finish());
            EXIT_OK
        }
        Err((stage, e)) => {
            let mut o = base.bool("supported", false).str("stage", stage).str("message", &e.to_string());
            if let Some(h) = hresult_of(&e) {
                o = o.str("hresult", &format!("0x{h:08X}"));
                // Told apart from "this Windows has no process loopback", which gives another code.
                if h == AUDCLNT_E_SERVICE_NOT_RUNNING {
                    o = o.str("hint", "audio_service_not_running");
                }
            }
            print_line(&o.finish());
            EXIT_UNSUPPORTED
        }
    }
}

// ---------------------------------------------------------------------------------------------
// processes

struct Handle(HANDLE);

impl Drop for Handle {
    fn drop(&mut self) {
        let _ = unsafe { CloseHandle(self.0) };
    }
}

fn open_process(pid: u32, rights: PROCESS_ACCESS_RIGHTS) -> windows::core::Result<Handle> {
    unsafe { OpenProcess(rights, false, pid) }.map(Handle)
}

/// When the process began, a FILETIME as one number.
fn start_time(process: &Handle) -> Option<u64> {
    let mut times = [FILETIME::default(); 4];
    let [created, exited, kernel, user] = &mut times;
    unsafe { GetProcessTimes(process.0, created, exited, kernel, user) }.ok()?;
    Some((created.dwHighDateTime as u64) << 32 | created.dwLowDateTime as u64)
}

/// All processes, without their start times.
fn process_table() -> Table {
    let mut table = Table::new();
    let Ok(snap) = (unsafe { CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) }).map(Handle) else {
        return table;
    };
    let mut entry = PROCESSENTRY32W { dwSize: std::mem::size_of::<PROCESSENTRY32W>() as u32, ..Default::default() };
    let mut ok = unsafe { Process32FirstW(snap.0, &mut entry) }.is_ok();
    while ok {
        let len = entry.szExeFile.iter().position(|&c| c == 0).unwrap_or(entry.szExeFile.len());
        let exe = String::from_utf16_lossy(&entry.szExeFile[..len]);
        table.insert(entry.th32ProcessID, Process { parent: entry.th32ParentProcessID, exe, started: None });
        ok = unsafe { Process32NextW(snap.0, &mut entry) }.is_ok();
    }
    table
}

/// Fill in the start times of `pid` and of what stands above it.
fn read_start_times(table: &mut Table, pid: u32) {
    let mut next = pid;
    for _ in 0..32 {
        let Some(process) = table.get_mut(&next) else { break };
        if process.started.is_some() {
            break;
        }
        process.started = open_process(next, PROCESS_QUERY_LIMITED_INFORMATION).ok().and_then(|h| start_time(&h));
        next = process.parent;
    }
}

/// The path of the process's file.
fn image_path(pid: u32) -> Option<HSTRING> {
    let process = open_process(pid, PROCESS_QUERY_LIMITED_INFORMATION).ok()?;
    let mut buffer = vec![0u16; 32_768];
    let mut len = buffer.len() as u32;
    unsafe { QueryFullProcessImageNameW(process.0, PROCESS_NAME_WIN32, PWSTR(buffer.as_mut_ptr()), &mut len) }.ok()?;
    Some(HSTRING::from_wide(&buffer[..len as usize]))
}

/// One value of a version resource: where it lies in `block`, and the length that Windows gives.
fn version_value(block: &[u64], key: &str) -> Option<(*const u16, usize)> {
    let mut at: *mut c_void = std::ptr::null_mut();
    let mut len = 0u32;
    let found = unsafe { VerQueryValueW(block.as_ptr().cast(), &HSTRING::from(key), &mut at, &mut len) };
    (found.as_bool() && !at.is_null() && len > 0).then_some((at.cast_const().cast(), len as usize))
}

/// (ProductName, FileDescription) of a file, in the first language that its version resource names.
fn product_and_description(path: &HSTRING) -> (Option<String>, Option<String>) {
    let size = unsafe { GetFileVersionInfoSizeW(path, None) };
    let mut block = vec![0u64; (size as usize).div_ceil(8)];
    if size == 0 || unsafe { GetFileVersionInfoW(path, None, size, block.as_mut_ptr().cast()) }.is_err() {
        return (None, None);
    }
    let language = match version_value(&block, "\\VarFileInfo\\Translation") {
        // two 16 bit numbers for each language; this length is in bytes
        Some((at, len)) if len >= 4 => unsafe { (at.read_unaligned(), at.add(1).read_unaligned()) },
        _ => (0x0409, 0x04B0),
    };
    let text = |name: &str| {
        let key = format!("\\StringFileInfo\\{:04x}{:04x}\\{name}", language.0, language.1);
        let (at, len) = version_value(&block, &key)?;
        // this length is in characters, the closing zero with them
        let wide: Vec<u16> = (0..len).map(|i| unsafe { at.add(i).read_unaligned() }).take_while(|&c| c != 0).collect();
        Some(String::from_utf16_lossy(&wide))
    };
    (text("ProductName"), text("FileDescription"))
}

// ---------------------------------------------------------------------------------------------
// --list

/// The audio sessions of all output devices that are there. The second value is the first error, when
/// a part could not be read.
fn read_sessions() -> Result<(Vec<Session>, Option<WasapiError>), WasapiError> {
    let devices = DeviceEnumerator::new()?.get_device_collection(Direction::Render)?;
    let (mut found, mut failed) = (Vec::new(), None);
    for device in &devices {
        let sessions =
            device.and_then(|d| d.get_iaudiosessionmanager()).and_then(|m| m.get_audiosessionenumerator());
        let sessions = match sessions {
            Ok(s) => s,
            Err(e) => {
                failed.get_or_insert(e);
                continue;
            }
        };
        for control in &sessions {
            let Ok(control) = control else { continue };        // gone meanwhile
            let (Ok(state), Ok(pid)) = (control.get_state(), control.get_process_id()) else { continue };
            if !matches!(state, SessionState::Expired) {
                found.push(Session { pid, active: matches!(state, SessionState::Active) });
            }
        }
    }
    Ok((found, failed))
}

/// The names that were read, for as long as their processes play: a version resource is read once.
type Names = HashMap<(u32, Option<u64>), String>;

fn read_programs(sessions: &[Session], without: &[u32], names: &mut Names) -> Vec<Program> {
    let mut table = process_table();
    for &pid in sessions.iter().map(|s| &s.pid).chain(without) {
        read_start_times(&mut table, pid);
    }
    let mut kept = Names::new();
    let found = programs(sessions, &table, without, |pid, process| {
        let key = (pid, process.started);
        let name = names.remove(&key).unwrap_or_else(|| {
            let (product, description) = image_path(pid).map(|p| product_and_description(&p)).unwrap_or_default();
            display_name(product.as_deref(), description.as_deref(), &process.exe)
        });
        kept.insert(key, name.clone());
        name
    });
    *names = kept;
    found
}

fn programs_line(found: &[Program]) -> String {
    let programs = found.iter().map(|p| {
        Obj::new()
            .num("pid", p.pid as u64)
            .opt_num("started", p.started)
            .str("name", &p.name)
            .str("exe", &p.exe)
            .bool("active", p.active)
            .finish()
    });
    Obj::new().raw("programs", &array(programs)).finish()
}

fn list(watch: bool, without: &[u32]) -> i32 {
    if initialize_mta().is_err() {
        eprint_json(error_event("com_init", "CoInitializeEx failed", None));
        return EXIT_RUNTIME;
    }
    if watch {
        spawn_stdin_watch();
    }
    let mut names = Names::new();
    let mut told: Option<String> = None;
    loop {
        let began = Instant::now();
        let error = match read_sessions() {
            Ok((sessions, failed)) => {
                if !print_line(&programs_line(&read_programs(&sessions, without, &mut names))) {
                    return EXIT_OK;
                }
                failed.map(|e| wasapi_error("sessions", &e))
            }
            // no line: an empty list would say that no program plays
            Err(e) => Some(wasapi_error("enumerate", &e)),
        };
        let error = error.map(Obj::finish);
        if error != told {                  // (the same one is not said every second)
            if let Some(line) = &error {
                let _ = writeln!(io::stderr(), "{line}");
            }
            told = error;
        }
        if !watch {
            return if told.is_some() { EXIT_RUNTIME } else { EXIT_OK };
        }
        while began.elapsed() < WATCH_EVERY {
            if stopped().is_some() {
                return EXIT_OK;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
    }
}

// ---------------------------------------------------------------------------------------------
// --pid N

#[derive(Default)]
struct Stats {
    packets: u64,
    silent_packets: u64,
    discontinuities: u64,
    timestamp_errors: u64,
    bytes_out: u64,
}

enum Sink {
    Stdout(io::Stdout),
    File(File),
}

impl Sink {
    fn open(path: Option<&str>) -> Result<Self, (Obj, i32)> {
        if let Some(path) = path {
            return File::create(path)
                .map(Sink::File)
                .map_err(|e| (error_event("out_file", &e.to_string(), None), EXIT_RUNTIME));
        }
        let out = io::stdout();
        if out.is_terminal() {
            let text = "stdout would receive raw PCM; redirect it, or give --out FILE";
            return Err((error_event("stdout_is_terminal", text, None), EXIT_USAGE));
        }
        Ok(Sink::Stdout(out))
    }

    fn write_all(&mut self, bytes: &[u8]) -> io::Result<()> {
        match self {
            Sink::Stdout(s) => {
                s.write_all(bytes)?;
                s.flush()
            }
            Sink::File(f) => f.write_all(bytes),
        }
    }
}

fn spawn_stdin_watch() {
    std::thread::spawn(|| {
        let mut buf = [0u8; 256];
        let mut stdin = io::stdin().lock();
        while matches!(stdin.read(&mut buf), Ok(1..)) {}
        STDIN_CLOSED.store(true, Ordering::SeqCst);
    });
}

/// A top-level window that is never shown, so that Windows can ask the helper to end. An installer does it
/// through the Restart Manager, which sends WM_QUERYENDSESSION and WM_ENDSESSION to the windows of a program.
/// Without this window it has only Ctrl+C for the helper, a console program. That worked on a CI machine; on a
/// test machine Windows Installer did not get the helper closed (event 10006, #376) and asked the user to do
/// it. Why the two differ is not known. The end of a session sends the same messages.
/// A message-only window would not hear them: it gets no broadcast messages.
/// Returns when the window is there.
fn hear_the_end() {
    let (made, there) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let class = WNDCLASSW { lpfnWndProc: Some(end_window), lpszClassName: END_WINDOW, ..Default::default() };
        let window = unsafe {
            RegisterClassW(&class);
            CreateWindowExW(
                WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, END_WINDOW, PCWSTR::null(), WS_POPUP, 0, 0, 0, 0, None, None,
                None, None,
            )
        };
        if let Err(e) = &window {
            eprint_json(
                Obj::new()
                    .str("event", "warn")
                    .str("code", "end_window_unavailable")
                    .str("message", &e.message())
                    .str("hresult", &format!("0x{:08X}", e.code().0 as u32)),
            );
        }
        let _ = made.send(());
        if window.is_err() {
            return;
        }
        let mut message = MSG::default();
        // (0: WM_QUIT, which nobody sends; -1: an error)
        while unsafe { GetMessageW(&mut message, None, 0, 0) }.0 > 0 {
            unsafe { DispatchMessageW(&message) };
        }
    });
    let _ = there.recv();
}

/// WM_QUERYENDSESSION goes to DefWindowProc, which says yes; wParam of WM_ENDSESSION is 0 when another
/// program said no.
extern "system" fn end_window(window: HWND, message: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    match message {
        WM_ENDSESSION if wparam.0 == 0 => LRESULT(0),
        WM_ENDSESSION | WM_CLOSE => {
            ASKED_TO_END.store(true, Ordering::SeqCst);
            LRESULT(0)
        }
        _ => unsafe { DefWindowProcW(window, message, wparam, lparam) },
    }
}

/// Open the target to learn when it ends. While the handle is open, no other process gets its number.
/// None with a warning when Windows does not allow it; an error when it is not the process that is meant.
fn open_target(pid: u32, started: Option<u64>) -> Result<Option<Handle>, Obj> {
    let (target, began) = match open_process(pid, PROCESS_SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION) {
        Ok(h) => {
            let began = start_time(&h);
            (Some(h), began)
        }
        Err(e) if e.code() == ERROR_INVALID_PARAMETER.to_hresult() => {
            return Err(error_event("no_such_process", "no process has this id", Some(e.code().0 as u32)));
        }
        Err(e) => {
            eprint_json(
                Obj::new()
                    .str("event", "warn")
                    .str("code", "target_exit_watch_unavailable")
                    .str("message", &e.message())
                    .str("hresult", &format!("0x{:08X}", e.code().0 as u32)),
            );
            (None, None)
        }
    };
    match (started, began) {
        (Some(wanted), Some(is)) if wanted != is => {
            Err(error_event("another_process", "the process with this id began at another time", None))
        }
        (Some(_), None) => Err(error_event("start_time_unknown", "Windows does not say when it began", None)),
        _ => Ok(target),
    }
}

fn capture(pid: u32, started: Option<u64>, args: &Args) -> i32 {
    let mut sink = match Sink::open(args.out.as_deref()) {
        Ok(s) => s,
        Err((event, code)) => {
            eprint_json(event);
            return code;
        }
    };
    let target = match open_target(pid, started) {
        Ok(t) => t,
        Err(event) => {
            eprint_json(event);
            return EXIT_NO_PROCESS;
        }
    };
    if initialize_mta().is_err() {
        eprint_json(error_event("com_init", "CoInitializeEx failed", None));
        return EXIT_RUNTIME;
    }
    let done = start_activation_watchdog();
    let client = open_client(pid);
    done.store(true, Ordering::SeqCst);
    let client = match client {
        Ok(c) => c,
        Err((stage, e)) => {
            eprint_json(wasapi_error(&format!("{stage}_failed"), &e));
            return EXIT_UNSUPPORTED;
        }
    };
    let opened = client.set_get_eventhandle().and_then(|h| Ok((h, client.get_audiocaptureclient()?)));
    let (event, capture_client) = match opened {
        Ok(x) => x,
        Err(e) => {
            eprint_json(wasapi_error("capture_client", &e));
            return EXIT_RUNTIME;
        }
    };
    spawn_stdin_watch();
    if let Err(e) = client.start_stream() {
        eprint_json(wasapi_error("start_stream", &e));
        return EXIT_RUNTIME;
    }
    eprint_json(
        Obj::new()
            .str("event", "started")
            .num("rate", RATE as u64)
            .num("channels", CHANNELS as u64)
            .num("bits", BITS as u64)
            .num("pid", pid as u64)
            .num("os_build", os_version().2 as u64)
            .bool("target_exit_watch", target.is_some()),
    );

    let start = Instant::now();
    let limit = args.seconds.map(Duration::from_secs);
    let mut pacer = Pacer::default();
    let mut raw: VecDeque<u8> = VecDeque::new();
    let mut bytes: Vec<u8> = Vec::new();
    let mut stats = Stats::default();

    // reads what is there; the packets of one round go out together
    let mut read_packets = |bytes: &mut Vec<u8>, pacer: &mut Pacer, stats: &mut Stats| -> Result<(), Obj> {
        while capture_client.get_next_packet_size().map_err(|e| wasapi_error("packet_size", &e))?.unwrap_or(0) > 0 {
            raw.clear();
            let info = capture_client.read_from_device_to_deque(&mut raw).map_err(|e| wasapi_error("read", &e))?;
            stats.packets += 1;
            stats.silent_packets += info.flags.silent as u64;
            stats.discontinuities += info.flags.data_discontinuity as u64;
            stats.timestamp_errors += info.flags.timestamp_error as u64;
            pacer.wrote(raw.len() / FRAME_BYTES);
            bytes.extend_from_slice(raw.make_contiguous());     // (zeros for a silent packet)
        }
        Ok(())
    };

    let (reason, code) = loop {
        if let Some(why) = stopped() {
            break (why, EXIT_OK);
        }
        if limit.is_some_and(|l| start.elapsed() >= l) {
            break ("duration_reached", EXIT_OK);
        }
        let gone = target.as_ref().is_some_and(|h| unsafe { WaitForSingleObject(h.0, 0) } == WAIT_OBJECT_0);
        bytes.clear();
        let read = match event.wait_for_event(if gone { 0 } else { TICK_MS }) {
            Ok(()) => read_packets(&mut bytes, &mut pacer, &mut stats),
            Err(WasapiError::EventTimeout) => {
                if !gone {
                    bytes.resize(pacer.pad_for_idle(start.elapsed()) * FRAME_BYTES, 0);
                }
                Ok(())
            }
            Err(e) => Err(wasapi_error("wait", &e)),
        };
        if let Err(event) = read {
            eprint_json(event);
            break ("error", EXIT_RUNTIME);
        }
        if !bytes.is_empty() {
            match sink.write_all(&bytes) {
                Ok(()) => stats.bytes_out += bytes.len() as u64,
                Err(e) if e.kind() == io::ErrorKind::BrokenPipe => break ("stdout_closed", EXIT_OK),
                Err(e) => {
                    eprint_json(error_event("write", &e.to_string(), e.raw_os_error().map(|c| c as u32)));
                    break ("error", EXIT_RUNTIME);
                }
            }
        }
        if gone {
            eprint_json(Obj::new().str("event", "target_exited").num("pid", pid as u64));
            break ("target_exited", EXIT_TARGET_EXITED);
        }
    };

    let _ = client.stop_stream();
    eprint_json(
        Obj::new()
            .str("event", "stopped")
            .str("reason", reason)
            .num("seconds", start.elapsed().as_secs())
            .num("bytes_out", stats.bytes_out)
            .num("padded_ms", pacer.padded_ms())
            .num("skipped_ms", pacer.skipped_ms())
            .num("packets", stats.packets)
            .num("silent_packets", stats.silent_packets)
            .num("discontinuities", stats.discontinuities)
            .num("timestamp_errors", stats.timestamp_errors),
    );
    code
}

/// These need Windows: build.sh makes an exe of all tests, the CI runs it there (Wine does, too).
#[cfg(test)]
mod tests {
    use super::*;

    fn me() -> u32 {
        std::process::id()
    }

    fn code_of(result: Result<Option<Handle>, Obj>) -> String {
        match result {
            Ok(target) => format!("open={}", target.is_some()),
            Err(event) => event.finish(),
        }
    }

    #[test]
    fn the_start_time_is_the_one_of_the_process() {
        let began = start_time(&open_process(me(), PROCESS_QUERY_LIMITED_INFORMATION).unwrap()).unwrap();
        // FILETIME counts 100 ns from 1601; the clock of the standard library from 1970
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos() as u64 / 100
            + 116_444_736_000_000_000;
        assert!(began <= now && now - began < 600 * 10_000_000, "{began} {now}");
        assert_eq!(code_of(open_target(me(), Some(began))), "open=true");
        assert_eq!(code_of(open_target(me(), None)), "open=true");
        assert!(code_of(open_target(me(), Some(began - 1))).contains("another_process"));
        assert!(code_of(open_target(4_000_000, None)).contains("no_such_process"));
    }

    #[test]
    fn a_child_has_its_parent_in_the_table() {
        let mut child = std::process::Command::new("cmd").args(["/c", "pause"]).stdin(std::process::Stdio::piped())
            .stdout(std::process::Stdio::null()).spawn().unwrap();
        let mut table = process_table();
        read_start_times(&mut table, child.id());
        let (process, parent) = (&table[&child.id()], &table[&me()]);
        let seen = (process.parent, process.exe.to_lowercase(), process.started >= parent.started);
        let started = (process.started.is_some(), parent.started.is_some());
        let _ = child.kill();
        let _ = child.wait();
        assert_eq!((seen, started), ((me(), "cmd.exe".to_string(), true), (true, true)));
    }

    #[test]
    fn it_ends_when_windows_asks_and_not_when_that_was_taken_back() {
        use windows::Win32::UI::WindowsAndMessaging::{FindWindowW, IsWindowVisible, SendMessageW, WM_QUERYENDSESSION};
        const CLOSEAPP: LPARAM = LPARAM(1);
        hear_the_end();
        // FindWindow finds top-level windows only
        let window = unsafe { FindWindowW(END_WINDOW, PCWSTR::null()) }.unwrap();
        assert!(!unsafe { IsWindowVisible(window) }.as_bool());
        let send = |message, wparam| unsafe { SendMessageW(window, message, Some(WPARAM(wparam)), Some(CLOSEAPP)) }.0;
        assert_eq!((send(WM_QUERYENDSESSION, 0), stopped()), (1, None));
        assert_eq!((send(WM_ENDSESSION, 0), stopped()), (0, None));
        assert_eq!((send(WM_ENDSESSION, 1), stopped()), (0, Some("asked_to_end")));
    }

    #[test]
    fn the_name_comes_from_the_file() {
        let path = image_path(me()).unwrap().to_string();
        assert!(path.to_lowercase().ends_with(".exe"), "{path}");
        let (product, description) = product_and_description(&HSTRING::from("C:\\windows\\system32\\kernel32.dll"));
        assert!(product.is_some_and(|p| !p.is_empty() && !p.contains('\0')));
        assert!(description.is_some_and(|d| !d.is_empty() && !d.contains('\0')));
        assert_eq!(product_and_description(&HSTRING::from("C:\\no\\such\\file.exe")), (None, None));
    }

    #[test]
    fn a_name_is_read_once_and_forgotten_with_its_program() {
        let mut names = Names::new();
        let session = [Session { pid: me(), active: true }];
        let found = read_programs(&session, &[], &mut names);
        assert_eq!((found.len(), found[0].active, names.len()), (1, true, 1));
        let key = *names.keys().next().unwrap();
        assert_eq!(key, (found[0].pid, found[0].started));
        names.insert(key, "Finch".into());
        assert_eq!(read_programs(&session, &[], &mut names)[0].name, "Finch");
        assert!(read_programs(&session, &[me()], &mut names).is_empty());
        assert!(names.is_empty());
    }
}
