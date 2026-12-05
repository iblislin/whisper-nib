# API schema compatibility rules

Decided 2026-12-05. Applies to `docs/api/openapi.yaml` (the contract between the WhisperWriter app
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

## Enforcement

- CI diffs `openapi.yaml` against the previous release tag with
  [oasdiff](https://github.com/oasdiff/oasdiff) (`oasdiff breaking`) and fails a patch release
  that contains a breaking change.
- The contract tests run against both sides at the release version.
- Config schema: a new setting needs a default; a stored key never changes type; a rename or
  removal ships with a migration that keeps old files loading (pydantic parity tests guard this).
