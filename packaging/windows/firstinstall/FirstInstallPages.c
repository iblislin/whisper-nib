/* Copyright 2026 Iblis Lin <iblis@apache.org>
 * SPDX-License-Identifier: Apache-2.0
 *
 * The two pages of a FIRST install by hand (#139): one before anything is copied, with the
 * check box for the desktop shortcut, and one at the end. A custom action DLL of
 * WhisperWriter.wxs, called only from InstallUISequence, only when no product of our UpgradeCode
 * is on the machine: no update ever loads it.
 *
 * Why not dialogs authored in the .wxs: an MSI with a Dialog table loses Windows Installer's own
 * progress window, on updates too (measured on windows-2022, docs/windows-msi.md), and an update
 * must look exactly as it did. These are task dialogs, so the font, the colours, the scaling, the
 * keyboard (Tab, Enter, Esc, Alt+letter) and what a screen reader says are Windows' own.
 *
 * Nothing here may stop an install: a page that cannot be shown is skipped (and logged), which
 * leaves the install exactly as it was before there were pages, without a desktop shortcut. The
 * one way out is the user's: Cancel, Esc or the close button.
 *
 * Built by the "Build the first-install pages" step of windows-msi.yml (build.ps1) with MSVC and
 * the static runtime; plain Win32, no library besides Windows' own. The texts are zh-TW in this
 * UTF-8 file (cl /utf-8); first_install_ci.py looks for them on the runner's screen.
 */
#define UNICODE
#define _UNICODE
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <commctrl.h>
#include <msi.h>
#include <msiquery.h>
#include <strsafe.h>

/* The task dialog lives in version 6 of the common controls only. */
#pragma comment(linker, "/manifestdependency:\"type='win32' name='Microsoft.Windows.Common-Controls' version='6.0.0.0' processorArchitecture='*' publicKeyToken='6595b64144ccf1df' language='*'\"")

#define APP_ICON 1
#define BUTTON_INSTALL 100
#define BUTTON_FINISH 101
#define TEXT_MAX 2048

#define SHORTCUT_FILE L"WhisperNib.lnk"

static HINSTANCE g_instance;

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, LPVOID reserved)
{
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH)
        g_instance = instance;
    return TRUE;
}

/* A property's value; empty when it is unset or longer than the buffer. */
static void property(MSIHANDLE install, const wchar_t *name, wchar_t *value, DWORD size)
{
    if (MsiGetPropertyW(install, name, value, &size) != ERROR_SUCCESS)
        value[0] = L'\0';
}

static BOOL has_property(MSIHANDLE install, const wchar_t *name)
{
    wchar_t value[2] = L"";
    DWORD size = 2;
    UINT rc = MsiGetPropertyW(install, name, value, &size);
    return rc == ERROR_MORE_DATA || (rc == ERROR_SUCCESS && value[0] != L'\0');
}

/* One line in the msiexec log. */
static void log_line(MSIHANDLE install, const wchar_t *text, HRESULT hr)
{
    wchar_t line[256];
    MSIHANDLE record = MsiCreateRecord(1);
    if (!record)
        return;
    StringCchPrintfW(line, ARRAYSIZE(line), L"FirstInstallPages: %s (0x%08lX)", text, (unsigned long)hr);
    MsiRecordSetStringW(record, 0, L"[1]");
    MsiRecordSetStringW(record, 1, line);
    MsiProcessMessage(install, INSTALLMESSAGE_INFO, record);
    MsiCloseHandle(record);
}

/* Windows Installer's own window ("please wait"), when it is already up: the page's owner, so the
 * page sits on top of it and it cannot be clicked meanwhile. Its title is the product's name. */
static HWND installer_window(MSIHANDLE install)
{
    wchar_t name[256];
    property(install, L"ProductName", name, ARRAYSIZE(name));
    return name[0] ? FindWindowW(L"#32770", name) : NULL;
}

static HRESULT CALLBACK on_dialog(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam, LONG_PTR data)
{
    (void)wparam; (void)lparam;
    if (message == TDN_CREATED) {
        /* The custom action runs in a process of its own, which Windows does not bring to the
         * front by itself. */
        SetForegroundWindow(hwnd);
        /* Ticked here and not by TDF_VERIFICATION_FLAG_CHECKED: with the flag the box is drawn
         * ticked but tells every screen reader "not checked" (measured on windows-2022). */
        if (data)
            SendMessageW(hwnd, TDM_CLICK_VERIFICATION, TRUE, FALSE);
    }
    return S_OK;
}

static HRESULT show(MSIHANDLE install, const wchar_t *heading, const wchar_t *text,
                    const TASKDIALOG_BUTTON *buttons, UINT count, int focus,
                    const wchar_t *check_text, int *pressed, BOOL *checked)
{
    TASKDIALOGCONFIG config = { sizeof(config) };
    /* First, so that the icon is loaded in the size the scaled page needs. */
    DPI_AWARENESS_CONTEXT before = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    HICON icon = (HICON)LoadImageW(g_instance, MAKEINTRESOURCEW(APP_ICON), IMAGE_ICON,
                                   GetSystemMetrics(SM_CXICON), GetSystemMetrics(SM_CYICON), 0);
    ULONG_PTR cookie = 0;
    HANDLE context = INVALID_HANDLE_VALUE;
    ACTCTXW manifest = { sizeof(manifest) };
    HRESULT (WINAPI *task_dialog)(const TASKDIALOGCONFIG *, int *, int *, BOOL *) = NULL;
    HMODULE controls;
    HRESULT hr = E_NOTIMPL;

    config.hwndParent = installer_window(install);
    config.hInstance = g_instance;
    config.dwFlags = TDF_ALLOW_DIALOG_CANCELLATION | TDF_SIZE_TO_CONTENT;
    if (config.hwndParent)
        config.dwFlags |= TDF_POSITION_RELATIVE_TO_WINDOW;
    if (icon) {
        config.dwFlags |= TDF_USE_HICON_MAIN;
        config.hMainIcon = icon;
    }
    config.pszWindowTitle = L"安裝 WhisperNib";
    config.pszMainInstruction = heading;
    config.pszContent = text;
    config.pButtons = buttons;
    config.cButtons = count;
    config.nDefaultButton = focus;
    config.pszVerificationText = check_text;
    config.pfCallback = on_dialog;
    config.lpCallbackData = check_text && *checked;

    /* msiexec itself uses version 5 of the common controls: activate this DLL's own manifest
     * (resource 2) for the call, or TaskDialogIndirect is not there. */
    manifest.dwFlags = ACTCTX_FLAG_RESOURCE_NAME_VALID | ACTCTX_FLAG_HMODULE_VALID;
    manifest.hModule = g_instance;
    manifest.lpResourceName = MAKEINTRESOURCEW(2);
    context = CreateActCtxW(&manifest);
    if (context != INVALID_HANDLE_VALUE && !ActivateActCtx(context, &cookie))
        cookie = 0;
    controls = LoadLibraryW(L"comctl32.dll");
    if (controls)
        task_dialog = (HRESULT (WINAPI *)(const TASKDIALOGCONFIG *, int *, int *, BOOL *))
            GetProcAddress(controls, "TaskDialogIndirect");
    if (task_dialog)
        hr = task_dialog(&config, pressed, NULL, checked);
    if (controls)
        FreeLibrary(controls);
    if (before)
        SetThreadDpiAwarenessContext(before);
    if (cookie)
        DeactivateActCtx(0, cookie);
    if (context != INVALID_HANDLE_VALUE)
        ReleaseActCtx(context);
    if (icon)
        DestroyIcon(icon);
    return hr;
}

/* Before anything is copied. Sets DESKTOPSHORTCUT to the answer, or FirstInstallCancelled. */
UINT __stdcall ShowFirstInstallPage(MSIHANDLE install)
{
    wchar_t version[64], folder[MAX_PATH], asked[16], heading[128], text[TEXT_MAX];
    const wchar_t *check_text = NULL, *note = L"";
    const TASKDIALOG_BUTTON buttons[] = {
        { BUTTON_INSTALL, L"安裝(&I)" },
        { IDCANCEL, L"取消" },
    };
    BOOL checked;
    int pressed = 0;
    HRESULT hr;

    property(install, L"ProductVersion", version, ARRAYSIZE(version));
    property(install, L"INSTALLFOLDER", folder, ARRAYSIZE(folder));
    property(install, L"DESKTOPSHORTCUT", asked, ARRAYSIZE(asked));
    if (wcslen(folder) > 3 && folder[wcslen(folder) - 1] == L'\\')
        folder[wcslen(folder) - 1] = L'\0';              /* a folder property ends in a backslash */
    checked =wcscmp(asked, L"0") != 0;                  /* ticked, unless the command line said 0 */
    if (has_property(install, L"DESKTOPLINKFOUND"))
        note = L"\n\n桌面上已經有 WhisperNib 捷徑，安裝程式不會更動它。";
    else if (has_property(install, L"DESKTOPFOLDERFOUND"))
        check_text = L"在桌面建立捷徑(&D)";

    StringCchPrintfW(heading, ARRAYSIZE(heading), L"安裝 WhisperNib %s", version);
    StringCchPrintfW(text, ARRAYSIZE(text),
                     L"程式會安裝到：\n%s\n\n"
                     L"只為目前的使用者安裝，不需要系統管理員權限。%s", folder, note);
    hr = show(install, heading, text, buttons, ARRAYSIZE(buttons), BUTTON_INSTALL, check_text, &pressed, &checked);
    if (FAILED(hr)) {
        log_line(install, L"the first page could not be shown; the install goes on without it", hr);
        return ERROR_SUCCESS;
    }
    if (pressed != BUTTON_INSTALL)
        MsiSetPropertyW(install, L"FirstInstallCancelled", L"1");
    else
        MsiSetPropertyW(install, L"DESKTOPSHORTCUT", check_text && checked ? L"1" : L"");
    return ERROR_SUCCESS;
}

/* Scheduled right after the page when FirstInstallCancelled is set: ends the install the way the
 * Cancel button of Windows Installer's own window does (msiexec exit code 1602). An action of its
 * own, because the page's return value is ignored. */
UINT __stdcall CancelFirstInstall(MSIHANDLE install)
{
    (void)install;
    return ERROR_INSTALL_USEREXIT;
}

/* After a successful install. What it says about the desktop is what is there. */
UINT __stdcall ShowInstalledPage(MSIHANDLE install)
{
    wchar_t version[64], asked[16], desktop[MAX_PATH], link[MAX_PATH + 32], heading[128];
    const wchar_t *text = L"從「開始」功能表開啟 WhisperNib。";
    const TASKDIALOG_BUTTON buttons[] = { { BUTTON_FINISH, L"完成" } };
    int pressed = 0;
    BOOL there, checked = FALSE;
    HRESULT hr;

    property(install, L"ProductVersion", version, ARRAYSIZE(version));
    property(install, L"DESKTOPSHORTCUT", asked, ARRAYSIZE(asked));
    property(install, L"DESKTOPFOLDERFOUND", desktop, ARRAYSIZE(desktop));          /* ends in a backslash */
    there = desktop[0] && SUCCEEDED(StringCchPrintfW(link, ARRAYSIZE(link), L"%s%s", desktop, SHORTCUT_FILE))
            && GetFileAttributesW(link) != INVALID_FILE_ATTRIBUTES;
    if (there)
        text = L"從「開始」功能表或桌面上的捷徑開啟 WhisperNib。";
    else if (wcscmp(asked, L"1") == 0)
        text = L"從「開始」功能表開啟 WhisperNib。\n\n桌面捷徑無法建立。";
    StringCchPrintfW(heading, ARRAYSIZE(heading), L"已安裝 WhisperNib %s", version);
    hr = show(install, heading, text, buttons, ARRAYSIZE(buttons), BUTTON_FINISH, NULL, &pressed, &checked);
    if (FAILED(hr))
        log_line(install, L"the last page could not be shown", hr);
    return ERROR_SUCCESS;
}
