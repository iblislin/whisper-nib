# API schema compatibility rules

Decided 2026-12-05. Applies to `docs/api/openapi.yaml` and `docs/api/asyncapi.yaml` (the contract between the WhisperNib app
and its server) and, by the same logic, to the stored config schema.

**Only backward compatibility is promised**: a newer server keeps serving older apps, and a newer
app keeps reading older config files. Forward compatibility (an older server serving a newer app,
an older app reading a newer config) is **not** promised — the app detects an older server from
its reported version and tells the user to update the server.

## Compatible changes (allowed in a patch release)

- Adding an **optional** request field (the server must behave exactly as before when it is
  absent).
- Adding a response field.
- Adding a new endpoint.
- Relaxing a constraint (wider range, longer maximum).

## Breaking changes (need a minor bump while 0.x, a major bump from 1.0)

- Removing or renaming a field or endpoint.
- **Changing a field's data type** or format.
- Making an optional field required, or adding a required request field.
- Changing a default value or the meaning of an existing field.
- Tightening a constraint, or adding an enum value to a **response** field (strict clients may
  reject it; adding one to a request field is compatible).

## What a model says about itself (`model_details`)

`model_details` of `GET /v1/capabilities` (#383) has one entry for each model. A server need not have it.
Each member of an entry has three states:

| In the entry | It means | What a client does |
|---|---|---|
| not there | the server does not say | what it did before the member existed |
| `false` | the model cannot | does not count on it |
| a value | the model can, up to the limit given | uses it |

- **"Not there" never means "cannot".** Older servers and servers of other people say nothing, and they go
  on working as they do.
- A member of the wrong type, or with a word that the client does not know, counts as not there. The
  other members of the entry still count.
- So adding a member is a compatible change, and so is a new word in `unit`, `keeps`, `timestamps`,
  `format` or `request_fields`. For that reason they are plain strings and no enums.
- What "not there" means is part of the contract. Changing it is a breaking change.
- `version` in `/health` and here is the version of this contract. A server of somebody else that speaks
  it reports the version it was written for.

## The streaming preview (`asyncapi.yaml`)

The messages of the preview stream have a version of their own, the protocol id in
`streaming_preview.protocol` of `GET /v1/capabilities` (`whispernib-realtime-preview.v1`). The rules
above apply to it with "a new protocol id" in place of "a minor bump": a compatible change keeps the
id, a breaking one gets a new id, and a client that does not know the id has no preview. A server
without the route or without the object has no preview either; that is never an error. No release
implements the stream yet, so until the first one does the document may still change.

`tests/contract/test_asyncapi_contract.py` checks the document against AsyncAPI's own schema and its
examples against the message schemas. oasdiff reads OpenAPI only: a change of `asyncapi.yaml` is
reviewed by hand.

## Upgrade order: server first (always)

Because only backward compatibility is promised, every rollout upgrades the **server before the
apps**. Release procedure: publish the server images, upgrade the shared server(s), confirm
`/health` reports the new version, and only then promote the app (MSI) from the beta to the
stable channel, so users are never offered an app newer than the server they use.

## How both sides behave (tolerant reader)

- The app ignores response fields it does not know; the server ignores request fields it does not
  know. Our extension fields already rely on this.
- App and server share one version number (`server/DESIGN-deploy.md`). Server version ≥ app
  version (same major while 0.x: same minor) = supported. Server older than the app = not
  promised; the app warns 「伺服器版本較舊，請更新伺服器」 and keeps trying.
- Which answer of `/health` is "a server older than the app" (`server_version.classify`, #129):
  one that reports a `version` lower than the app's, and the snapshot server that predates
  version reporting, which has no `version` but reports `model` and `compute_type`. **Any other
  answer without a `version` is not a WhisperNib server** (whisper.cpp's `whisper-server`
  answers `{"status": "ok"}`): the app shows no notice, reads no capabilities or account advert
  from it and treats it as nothing it knows: a plain server of one's own, with no authentication,
  works as it is. An unreadable `version`, an unreachable server and a development build of the
  app are "unknown": never a notice.

## Enforcement

- CI diffs `openapi.yaml` against the previous release tag with
  [oasdiff](https://github.com/oasdiff/oasdiff) (`oasdiff breaking`) and fails a patch release
  that contains a breaking change. The gate is `tools/api_compat_gate.py` (see below).
- The contract tests run against both sides at the release version.
- Config schema: a new setting needs a default; a stored key never changes type; a rename or
  removal ships with a migration that keeps old files loading (pydantic parity tests guard this).

### The oasdiff gate (`tools/api_compat_gate.py`)

```
python tools/api_compat_gate.py                          # a branch
python tools/api_compat_gate.py --release-version X.Y.Z  # a release
python tools/api_compat_gate.py --control                # is a breaking change caught at all?
```

1. The base is the spec of the **last release**: the highest `vX.Y.Z` (or `win-vX.Y.Z`) tag among those
   reachable from `--base-ref` (default `HEAD`); for a release, the highest strictly below it. `-rc.N`
   tags never count. On a branch `info.version` of the spec is the version of the **next** release, and
   that number decides in step 3. It is an error when it is older than the last release, or when a
   release has another number. `tests/test_api_compat_gate.py` compares it with the CHANGELOG, so
   that it is not left behind (it stood at 0.3.0 until 0.4.1, and nothing was compared, #394).
2. It runs `oasdiff breaking <old> <head> --fail-on ERR` on the base spec taken from
   `git show <tag>:docs/api/openapi.yaml`.
3. Breaking changes fail a **patch** release (exit 1). They pass, with the list printed, in a
   **minor** bump while 0.x and in a **major** bump (the rule from 1.0 on).
4. Exit 2 means the gate itself could not run (oasdiff missing or failing, bad arguments) or had
   nothing to compare with: no release tag, as in a checkout without tags, or no spec at that tag. It
   never passes silently. `--allow-no-base` lets the second case pass, for a repository without a release.
5. `--control` takes the spec of the last release, takes a path away, and exits 2 unless the gate
   refuses it. CI runs it before each real check.

What oasdiff does **not** flag (measured with v1.42.0): removing an *optional* response
property is not reported at any severity, although the rules above call removal breaking.
Review such a diff by hand.

**CI** (`.github/workflows/server.yml`, job `api-compat`, on branches, pull requests and release tags).
oasdiff is pinned by version and by the sha256 of its release tarball, not installed from a
moving tag; the unit tests need no binary, the integration test must run in CI
(`REQUIRE_OASDIFF=1` turns "binary absent" from a skip into a failure):

```yaml
  api-compat:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0   # the gate reads release tags and their history
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: Install pinned oasdiff
        run: |
          set -euo pipefail
          version=1.42.0
          sha256=38e86350eac8a1cb6e0dfe2e87b0fee04ebb44f552e2db693ce7284cbaed9462
          curl -fsSL -o "$RUNNER_TEMP/oasdiff.tar.gz" \
            "https://github.com/oasdiff/oasdiff/releases/download/v${version}/oasdiff_${version}_linux_amd64.tar.gz"
          echo "${sha256}  $RUNNER_TEMP/oasdiff.tar.gz" | sha256sum -c -
          mkdir "$RUNNER_TEMP/oasdiff-bin"
          tar -xzf "$RUNNER_TEMP/oasdiff.tar.gz" -C "$RUNNER_TEMP/oasdiff-bin" oasdiff
          echo "$RUNNER_TEMP/oasdiff-bin" >> "$GITHUB_PATH"
      - name: oasdiff is present (the integration test must not be skipped)
        run: oasdiff --version
      - name: Gate tests
        run: REQUIRE_OASDIFF=1 python -m unittest tests.test_api_compat_gate -v
      - name: Control - a change that breaks the API is caught
        run: python tools/api_compat_gate.py --control
      - name: Breaking-change gate (pull request or branch)
        if: github.ref_type != 'tag'
        run: python tools/api_compat_gate.py
      - name: Breaking-change gate (release tag)
        if: github.ref_type == 'tag'
        run: |
          version="${GITHUB_REF_NAME#win-}"
          python tools/api_compat_gate.py --release-version "${version#v}"
```

Bumping oasdiff: change `version` and `sha256` together (the digest is in the release's
`checksums.txt`, line `oasdiff_<version>_linux_amd64.tar.gz`).
