# The server connection file

Status: written with #112 (0.3.x). The writer is the server setup skill's
`server/skill/whisper-server-setup/scripts/write-connection.sh`; the reader is Settings → API →
「匯入連線設定…」 (Import connection…), `src/whisperwriter/connection_file.py`
(`ui/setting_actions.py`, action `import_connection`). The tests that pin this page are
`tests/test_connection_file.py` and `tests/test_settings_install_import.py`.

## What it is for

At the end of a successful setup the skill has a Base URL that the person must now type into the
app. The skill writes it to a small file instead, and the app reads it: no typing, no copy
errors, and the file is safe to move between machines because **it never holds a secret**.

The app's key (or the sign-in that creates it) is never part of it. After the import the person
still presses Apply or OK as for any edit; importing only fills the form.

## The format

`whispernib-connection.json`, UTF-8 JSON, one object:

```json
{
  "format": "whispernib-connection",
  "version": 1,
  "server_url": "https://whisper.example.com/v1",
  "sign_in": true,
  "models": ["Systran/faster-whisper-tiny"],
  "created": "2026-12-14T10:00:00Z"
}
```

| Key | Type | Needed | Meaning |
|---|---|---|---|
| `format` | string | yes | always `whispernib-connection`; anything else is "not a connection file" |
| `version` | integer | yes | the format's version, `1`; a file with another one is refused and says which |
| `server_url` | string | yes | the Base URL for Settings → API, with its `/v1` (`https://host/v1`, `http://localhost:18182/v1`) |
| `sign_in` | boolean | yes | the server has the account service, so the app's 「登入…」 is offered |
| `models` | list of strings | no | model names the server serves |
| `created` | string, ISO 8601 | no | when the skill wrote the file |

Keys that are not in this table are **ignored**, so a later skill may add fields without breaking
an older app. The reader refuses a file at most 64 KiB long.

## The rules the reader enforces

1. **No secret, ever.** A key whose name contains `key`, `token`, `secret` or `password`
   (case-insensitive, at any depth, so `api_key`, `Token` and `auth.client_secret` all count)
   refuses the whole file, with a message that says which name and tells the person to delete the
   file and enter the key in the settings themselves. A server URL with a user name or password in
   it (`https://user:pw@host/v1`) is refused the same way. The value is never shown.
2. **The address is https, or http only for this machine or the local network.** `localhost`,
   loopback, private and link-local addresses, a host name without a dot and names ending in
   `.local`, `.lan`, `.internal` or `.home.arpa` count as local. Plain http to such a host is
   accepted and the form shows a warning under the Base URL (the recordings and the key are not
   encrypted on the way). Plain http to any other host is refused.
3. **The version is checked first.** A file whose `version` is not 1 is refused with the number it
   has, and the message says to update WhisperNib.
4. **Nothing is imported unless the whole file is valid.** A refusal changes nothing in the form.

## What the import does

It puts `server_url` into the Base URL control of the form and shows under it whether the server
has sign-in (`sign_in`): with it, 「登入…」 under Account after Apply; without it, "enter an API
key". It writes no configuration and stores no key; the form shows the usual unapplied mark until
the person applies.

## Writing one

```sh
scripts/write-connection.sh https://whisper.example.com/v1 sign-in Systran/faster-whisper-tiny
scripts/write-connection.sh [--out FILE] SERVER_URL (sign-in|no-sign-in) [MODEL ...]
```

POSIX `sh`, no dependencies. It refuses a URL with a user name, a query string, a fragment or any
character outside `A-Za-z0-9._~:/%-`, and model names with anything outside `A-Za-z0-9._:/-`, so
that nothing needing JSON escaping or carrying a credential can end up in the file. Its output is
read back by the importer's own validator in `tests/test_connection_file.py`, so the writer and
the reader cannot drift apart.

## Installing the skill itself

Settings → API → 「安裝到 Claude Code」 (Install for Claude Code) copies the bundled skill to
`$CLAUDE_CONFIG_DIR/skills/whisper-server-setup/` (`~/.claude/skills/whisper-server-setup/` when
the variable is not set; the user's profile folder on Windows). A folder already there is only
replaced after a confirmation, atomically: the new copy is written to a hidden sibling first, the
old folder is renamed to `whisper-server-setup.bak`, the new one renamed into place and the
`.bak` removed; a failure at any step leaves the old folder as it was
(`src/whisperwriter/skill_install.py`, `tests/test_skill_install.py`). The zip download next to
it stays for other agents.
