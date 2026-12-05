# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the 「診斷」 section shows and 「複製診斷資訊」 copies (rc.4 wave E): where each setting
with a precedence rule got its value, the environment variables the app reads, the resolved
paths, and the detected environment.

Privacy rules, enforced here so the page and the copied text cannot differ:

- only the variables in ENV_ALLOW (plus LC_* by prefix) are ever read for display; the
  environment is never dumped;
- a secret-like variable (is_secret) and any API key are shown as 「已設定（長度 N）」 or
  「未設定」, never the value.

Everything is collected by collect(); the UI renders its sections and as_text() is the copy.
"""
import os
import re

import app_paths

PRECEDENCE_SECTION = '設定值的來源'
ENV_SECTION = '環境變數'
PATHS_SECTION = '路徑'
ENVIRONMENT_SECTION = '執行環境'

UNSET = '未設定'
UNKNOWN = '未知'
DEFAULT_SOURCE = '預設'
NO_SOURCE = '—'

# The variables the app (or a library it runs: Qt, whisper.cpp, CUDA) reads, in display order.
ENV_ALLOW = (
    'WHISPER_RECORDINGS_DIR',     # app_paths: recordings folder, beats misc.recordings_dir
    'OPENAI_API_KEY',             # transcription: API key, beats model_options.api.api_key
    'WHISPER_ARG_DEVICE',         # whispercpp_backend: GPU index unless extra_args has -dev
    'WHISPERWRITER_PROFILE',      # utils: config profile
    'WHISPERWRITER_IPC_NAME',     # correction_ipc: the popup's local socket name
    'APPDATA',                    # app_paths: per-user data (config, logs, recordings)
    'LOCALAPPDATA',               # updater: downloaded updates
    'LANG', 'LANGUAGE', 'LC_ALL',  # locale (LC_* below by prefix)
    'QT_SCALE_FACTOR', 'QT_SCREEN_SCALE_FACTORS', 'QT_ENABLE_HIGHDPI_SCALING',
    'QT_SCALE_FACTOR_ROUNDING_POLICY', 'QT_FONT_DPI', 'QT_QPA_PLATFORM',
    'CUDA_VISIBLE_DEVICES',       # faster-whisper / CTranslate2 GPU selection
    'GGML_VK_VISIBLE_DEVICES',    # whisper.cpp Vulkan device selection
)
ENV_PREFIXES = ('LC_',)

_SECRET = re.compile(r'(KEY|TOKEN|SECRET|PASSW|CREDENTIAL|AUTH)', re.I)


def is_secret(name):
    return bool(_SECRET.search(name))


def redacted(value):
    """「已設定（長度 N）」 or 「未設定」: a secret's presence, never its value."""
    return f'已設定（長度 {len(value)}）' if value else UNSET


def env_rows(environ):
    """[(name, shown value)] of the allow-listed variables; secrets redacted."""
    names = list(ENV_ALLOW)
    names += sorted(n for n in environ if n.startswith(ENV_PREFIXES) and n not in names
                    and re.fullmatch(r'[A-Z0-9_]+', n))
    out = []
    for name in names:
        value = environ.get(name)
        if is_secret(name):
            out.append((name, redacted(value)))
        else:
            out.append((name, value if value else UNSET))
    return out


def _section(config, *keys):
    node = config or {}
    for key in keys:
        node = node.get(key) if isinstance(node, dict) else None
    return node if node is not None else None


def precedence_rows(config, environ, frozen=None):
    """[(label, value, source)] for the settings resolved env > config > default."""
    rows = []
    configured_rec = _section(config, 'misc', 'recordings_dir')
    source = app_paths.recordings_dir_source(configured_rec, environ)
    rows.append(('錄音資料夾', app_paths.recordings_dir(configured_rec, environ, frozen),
                 {'env': f'環境變數 {app_paths.RECORDINGS_ENV}',
                  'config': '設定檔 misc.recordings_dir', 'default': DEFAULT_SOURCE}[source]))

    configured_log = _section(config, 'misc', 'log_dir')
    rows.append(('log 資料夾', app_paths.log_dir(environ, configured_log),
                 '設定檔 misc.log_dir' if configured_log else DEFAULT_SOURCE))

    env_key = environ.get('OPENAI_API_KEY')
    config_key = _section(config, 'model_options', 'api', 'api_key')
    if env_key:
        rows.append(('API key', redacted(env_key), '環境變數 OPENAI_API_KEY'))
    elif config_key:
        rows.append(('API key', redacted(config_key), '設定檔 model_options.api.api_key'))
    else:
        rows.append(('API key', UNSET, NO_SOURCE))

    from whispercpp_backend import gpu_device_index
    opts = _section(config, 'model_options', 'whispercpp') or {}
    args = list(opts.get('extra_args') or [])
    if any(a in ('-dev', '--device') for a in args[:-1]):
        gpu_source = '設定檔 model_options.whispercpp.extra_args'
    elif environ.get('WHISPER_ARG_DEVICE') is not None:
        gpu_source = '環境變數 WHISPER_ARG_DEVICE'
    else:
        gpu_source = DEFAULT_SOURCE
    rows.append(('whisper.cpp GPU 編號', str(gpu_device_index(opts, environ)), gpu_source))
    return rows


def path_rows(config, environ, frozen=None):
    return [
        ('設定檔', os.path.abspath(app_paths.user_config_path(frozen, environ))),
        ('log 資料夾', app_paths.log_dir(environ, _section(config, 'misc', 'log_dir'))),
        ('錄音資料夾', app_paths.recordings_dir(_section(config, 'misc', 'recordings_dir'),
                                           environ, frozen)),
        ('使用者資料', app_paths.user_data_dir(environ)),
        ('程式資源（bundle）', app_paths.bundle_dir(frozen)),
        ('安裝位置', app_paths.install_dir(frozen)),
    ]


def environment_rows(environment, runtime):
    runtime = runtime or {}

    def get(key):
        value = runtime.get(key)
        return value if value not in (None, '') else UNKNOWN

    devices = runtime.get('input_devices')
    if devices:
        default = runtime.get('default_input')
        shown = '、'.join(f'{d}（系統預設）' if d == default else d for d in devices)
    else:
        shown = UNKNOWN if devices is None else '沒有找到錄音裝置'
    capabilities = sorted(environment.capabilities) if environment else []
    return [
        ('平台', environment.platform if environment else UNKNOWN),
        ('偵測到的功能', '、'.join(capabilities) or '（無）'),
        ('辨識方式', get('mode')),
        ('GPU', get('gpu')),
        ('鍵盤監聽後端', get('key_listener_backend')),
        ('錄音快捷鍵', get('activation_keys')),
        ('修正視窗快捷鍵（已註冊）', get('correction_hotkey')),
        ('錄音裝置', shown),
    ]


def collect(config, environ, environment, runtime, frozen=None):
    """[(section title, rows)]; precedence rows are (label, value, source), the rest pairs."""
    return [
        (PRECEDENCE_SECTION, precedence_rows(config, environ, frozen)),
        (ENV_SECTION, env_rows(environ)),
        (PATHS_SECTION, path_rows(config, environ, frozen)),
        (ENVIRONMENT_SECTION, environment_rows(environment, runtime)),
    ]


def collect_current(config, runtime, environment=None):
    """collect() for this process: os.environ is read here only through the allow-list."""
    import config_models
    return collect(config, os.environ, environment or config_models.current_environment(),
                   runtime)


def precedence(sections, label):
    """(value, source) of one precedence row."""
    rows = next(rows for title, rows in sections if title == PRECEDENCE_SECTION)
    for row_label, value, source in rows:
        if row_label == label:
            return value, source
    raise KeyError(label)


def as_text(sections):
    """The sections as plain text (「複製診斷資訊」), the same redacted values as the page."""
    out = ['WhisperWriter 診斷資訊']
    for title, rows in sections:
        out.append('')
        out.append(f'[{title}]')
        for row in rows:
            if len(row) == 3:
                out.append(f'{row[0]}：{row[1]}（來源：{row[2]}）')
            else:
                out.append(f'{row[0]}：{row[1]}')
    return '\n'.join(out) + '\n'
