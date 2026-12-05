# API schema compatibility rules

Decided 2026-12-05. Applies to `docs/api/openapi.yaml` (the contract between the WhisperWriter app
and its server) and, by the same logic, to the stored config schema.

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

## How both sides behave (tolerant reader)

- The app ignores response fields it does not know; the server ignores request fields it does not
  know. Our extension fields already rely on this.
- App and server share one version number (`server/DESIGN-deploy.md`). Same major.minor =
  compatible by these rules; a different minor makes the app show a version-mismatch warning.

## Enforcement

- CI diffs `openapi.yaml` against the previous release tag with
  [oasdiff](https://github.com/oasdiff/oasdiff) (`oasdiff breaking`) and fails a patch release
  that contains a breaking change.
- The contract tests run against both sides at the release version.
- Config schema: a new setting needs a default; a stored key never changes type; a rename or
  removal ships with a migration that keeps old files loading (pydantic parity tests guard this).
