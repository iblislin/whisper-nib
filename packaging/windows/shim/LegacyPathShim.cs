// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// The shim the MSI installs at the OLD program path after the rename (#44 step 3, Q3;
// docs/project-rename-design.md):
//
//     %LOCALAPPDATA%\Programs\WhisperWriter-zhTW\WhisperWriter.exe   (this program)
//  -> %LOCALAPPDATA%\Programs\WhisperNib\WhisperNib.exe               (started with our arguments)
//
// Things that still start the old path -- the 0.2.0/0.2.1 updater's helper after msiexec, a
// taskbar pin, a Startup-folder or desktop shortcut the user made by hand, a script -- reach the
// renamed app through it. Such a shortcut takes its icon from the exe it points at, so the shim
// embeds the app's .ico with all its sizes (/win32icon; `ci.py check-shim --icon` verifies it).
//
// It starts the new exe and exits at once. It never waits (a running shim would hold its own
// file open, and the next upgrade would have to replace a file in use), and it never touches
// the single-instance mutex or pipe: the new exe makes that decision itself.
//
// Built on the Windows runner with the .NET Framework's own csc.exe (C# 5, no SDK, no NuGet):
//   csc /nologo /target:winexe /optimize+ /win32icon:assets\whispernib-logo.ico
//       /out:build\shim\WhisperWriter.exe packaging\windows\shim\LegacyPathShim.cs
// Keep the source C# 5: no string interpolation, no expression-bodied members, no nameof.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;

[assembly: AssemblyTitle("WhisperNib (former WhisperWriter path)")]
[assembly: AssemblyProduct("WhisperNib")]
[assembly: AssemblyCompany("iblislin")]
[assembly: AssemblyCopyright("Copyright 2026 Iblis Lin")]
// A file version makes the shim a versioned file to Windows Installer, so it always replaces
// the unversioned WhisperWriter.exe an older install left (PyInstaller adds no version).
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

internal static class LegacyPathShim
{
    internal const string NewFolderName = "WhisperNib";
    internal const string NewExeName = "WhisperNib.exe";
    internal const int ExitNotInstalled = 2;
    internal const int ExitStartFailed = 3;
    internal const int ErrorElevationRequired = 740;

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    // The new exe next to the shim's own folder: <Programs>\WhisperNib\WhisperNib.exe.
    internal static string TargetPath(string shimPath)
    {
        string shimDir = Path.GetDirectoryName(Path.GetFullPath(shimPath));
        string programs = Path.GetDirectoryName(shimDir);
        return Path.Combine(Path.Combine(programs, NewFolderName), NewExeName);
    }

    // Everything after the program token of the raw command line, unchanged, so arguments
    // reach the new exe exactly as they were quoted for the shim.
    internal static string ArgumentsOf(string commandLine)
    {
        if (commandLine == null)
            return "";
        string s = commandLine.TrimStart();
        int i;
        if (s.StartsWith("\""))
        {
            i = s.IndexOf('"', 1);
            i = i < 0 ? s.Length : i + 1;
        }
        else
        {
            i = 0;
            while (i < s.Length && s[i] != ' ' && s[i] != '\t')
                i++;
        }
        return s.Substring(i).TrimStart(' ', '\t');
    }

    [STAThread]
    private static int Main()
    {
        string target = TargetPath(Assembly.GetExecutingAssembly().Location);
        if (!File.Exists(target))
        {
            MessageBoxW(IntPtr.Zero,
                "WhisperNib is not installed at\n" + target + "\n\nInstall WhisperNib again.",
                "WhisperNib", 0x10);
            return ExitNotInstalled;
        }
        // Arguments AND working directory pass through: WorkingDirectory is left unset, so the new
        // exe starts in the directory the shim was started in (a hand-made shortcut's "Start in").
        ProcessStartInfo info = new ProcessStartInfo(target, ArgumentsOf(Environment.CommandLine));
        info.UseShellExecute = false;
        try
        {
            try
            {
                Process.Start(info).Dispose();
            }
            catch (System.ComponentModel.Win32Exception e)
            {
                // #159: "Run as administrator" in WhisperNib's settings puts the RUNASADMIN
                // compatibility layer on the new exe, and CreateProcess of such a program from an
                // unelevated process fails with ERROR_ELEVATION_REQUIRED (740, measured on the
                // Windows test machine). Through the shell the layer asks UAC and the program starts.
                if (e.NativeErrorCode != ErrorElevationRequired)
                    throw;
                info.UseShellExecute = true;
                Process started = Process.Start(info);     // null when the shell gives no process
                if (started != null)
                    started.Dispose();
            }
        }
        catch (Exception e)
        {
            MessageBoxW(IntPtr.Zero, "WhisperNib could not be started:\n" + e.Message, "WhisperNib", 0x10);
            return ExitStartFailed;
        }
        return 0;
    }
}
