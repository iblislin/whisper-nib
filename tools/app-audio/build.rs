// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//! Version resource and manifest of the exe: what the file's Properties, Task Manager and a virus
//! scanner show. The names are those of WhisperNib.exe (packaging/windows/exe_version.py;
//! tests/test_app_audio_helper.py compares them), the version is APP_VERSION, x.y.z or x.y.z-rc.N.

use std::path::PathBuf;
use std::process::Command;
use std::{env, fs};

const COMPANY: &str = "iblislin";
const PRODUCT: &str = "WhisperNib";
const COPYRIGHT: &str = "Copyright 2026 Iblis Lin";
const DESCRIPTION: &str = "WhisperNib (sound of one program)";
const EXE: &str = "app-audio-helper";

fn main() {
    println!("cargo::rerun-if-changed=build.rs");
    println!("cargo::rerun-if-changed=helper.manifest");
    println!("cargo::rerun-if-env-changed=APP_VERSION");
    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return;
    }
    let version = env::var("APP_VERSION").unwrap_or_else(|_| "0.0.0".into());
    let numbers: Vec<u16> = version
        .split_once("-rc.")
        .map_or(version.as_str(), |(final_version, _)| final_version)
        .split('.')
        .map(|n| n.parse().unwrap_or_else(|_| panic!("APP_VERSION {version} is not x.y.z or x.y.z-rc.N")))
        .collect();
    let &[major, minor, patch] = numbers.as_slice() else { panic!("APP_VERSION {version} is not x.y.z or x.y.z-rc.N") };

    let mut strings = String::new();
    for (key, value) in [
        ("CompanyName", COMPANY),
        ("FileDescription", DESCRIPTION),
        ("FileVersion", &version),
        ("InternalName", EXE),
        ("LegalCopyright", COPYRIGHT),
        ("OriginalFilename", &format!("{EXE}.exe")),
        ("ProductName", PRODUCT),
        ("ProductVersion", &version),
    ] {
        strings += &format!("      VALUE \"{key}\", \"{value}\"\n");
    }
    // 24 is RT_MANIFEST, 1 the id that Windows looks for in an exe
    let script = format!(
        "1 24 \"helper.manifest\"\n\
         1 VERSIONINFO\n\
         FILEVERSION {major},{minor},{patch},0\n\
         PRODUCTVERSION {major},{minor},{patch},0\n\
         FILEOS 0x40004\n\
         FILETYPE 0x1\n\
         BEGIN\n  BLOCK \"StringFileInfo\"\n  BEGIN\n    BLOCK \"040904B0\"\n    BEGIN\n{strings}    END\n  END\n  \
         BLOCK \"VarFileInfo\"\n  BEGIN\n    VALUE \"Translation\", 0x409, 0x4B0\n  END\nEND\n"
    );
    let out = PathBuf::from(env::var_os("OUT_DIR").expect("cargo sets OUT_DIR"));
    let (source, object) = (out.join("helper.rc"), out.join("helper.res.o"));
    fs::write(&source, script).expect("could not write the resource script");
    let status = Command::new("x86_64-w64-mingw32-windres")
        .args(["--codepage", "65001", "--output-format", "coff", "--include-dir", "."])
        .args([&source, &object])
        .status()
        .expect("x86_64-w64-mingw32-windres did not start (package binutils-mingw-w64-x86-64)");
    assert!(status.success(), "windres failed");
    println!("cargo::rustc-link-arg-bins={}", object.display());
}
