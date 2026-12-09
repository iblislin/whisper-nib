# Releasing the server (and the app that talks to it)

Status: written with server plan Task 23 (#21, #22), 2026-12-10. The workflow it describes is
`.github/workflows/server.yml` (jobs `publish` and `release-assets`); the rules behind the order
are in [`docs/api/compatibility.md`](api/compatibility.md) and
[`server/DESIGN-deploy.md`](../server/DESIGN-deploy.md).

## What a release is

One tag, `win-vX.Y.Z` (or `win-vX.Y.Z-rc.N`), is one release of **both** sides, with one version
number:

| Artefact | Where | Made by |
|---|---|---|
| Windows MSIs, portable zips, `SHA256SUMS.txt` | the GitHub release `win-vX.Y.Z` | `windows-msi.yml` |
| Gateway image `ghcr.io/<owner>/whisper-server-gateway:X.Y.Z` | GHCR | `server.yml` job `publish` |
| CUDA backend image `ghcr.io/<owner>/whisper-server:X.Y.Z-cuda` | GHCR | `server.yml` job `publish` |
| `whisper-server-compose-X.Y.Z.tar.gz`: the files of `deploy/compose/`, with `.env.example` already carrying `WHISPERNIB_VERSION=X.Y.Z` and `IMAGE_PREFIX=ghcr.io/<owner>/` | the same GitHub release | `server.yml` job `release-assets` |
| One SPDX SBOM per image, `whisper-server-gateway-X.Y.Z.spdx.json` and `whisper-server-X.Y.Z-cuda.spdx.json` (also attached to the image in the registry as an attestation) | the same GitHub release | `server.yml` jobs `publish` and `release-assets` |

`<owner>` is the lower-cased owner of the repository the workflow runs in; it is never written
into the workflow. A tag `win-v0.3.0-rc.1` gives the image tag `0.3.0-rc.1`; there are no floating
tags (`latest`, `0.3`).

**Not released:** the Vulkan image. CI builds it on every push (job `images`) and the Compose
overlay `compose.vulkan.yaml` ships in the archive as a preview, but nothing pushes the image until
it has been measured on a real AMD or Intel GPU (server plan, open question 3). There is no Helm
chart yet (Task 19 is not in 0.3.0), so none is packaged.

## The gates: the contract suite on both sides

`publish` runs only when every one of these jobs of the same run is green, so a release cannot go
out with a side that fails the contract:

| Gate (job) | What it proves |
|---|---|
| `contract-unit` | the contract validator, the app's requests against `docs/api/openapi.yaml` (the **app side** of the contract suite) |
| `gateway-unit` | the gateway, and the black-box server suite (`tools/contract_check.py`) against it (the **server side**) |
| `api-compat` | `oasdiff` against the spec of the previous release tag: no breaking change in a patch release |
| `images` | all three images build, start, run as UID 10001 and honour their key |
| `compose-smoke` | the Compose project as an operator runs it, with the contract suite against the published port |

The tag run executes them against the tagged commit, i.e. at the release version. If any fails,
nothing is pushed and no release asset is added; fix, delete the tag and tag again (or cut the
next `-rc.N`).

## Order: server first, always

`docs/api/compatibility.md` promises only that a newer server serves older apps, so users must
never be offered an app newer than the server they use:

1. **Cut a release candidate**, `win-vX.Y.Z-rc.1`. Both workflows run: images and Compose archive
   appear on GHCR and on the (pre)release; the MSIs reach only the `beta` update channel.
2. **Upgrade the shared servers** to the new images (`WHISPERNIB_VERSION=X.Y.Z-rc.1` in the
   `.env`, `docker compose pull && docker compose up -d`) and confirm `GET /health` reports the new
   `version`. Run `tools/contract_check.py` against each server if you like.
3. **Try the app** of the rc against that server: one dictation; 「關於」 shows no version
   warning.
4. **Cut the final tag**, `win-vX.Y.Z`, only once steps 2 and 3 are good; then repeat step 2 with
   the final version. Stable-channel users are offered the MSI only when `windows-msi.yml` has
   finished the release (`SHA256SUMS.txt` is uploaded last), which takes far longer than the image
   job; check `gh run list -w server -L 3` that `publish` is green before the Windows run is.

The two workflows start together on a tag; nothing makes the final MSI wait for the images. The rc
cycle above is what makes "server first" true, so do not skip it for a release that changes the
server.

## One run, two workflows, one release

Both workflows attach assets to the GitHub release named after the tag. `release-assets` looks the
release up first and creates it (as a prerelease, with `--verify-tag`, titled `WhisperNib X.Y.Z`)
only if it does not exist yet; if the other workflow creates it in between, the create fails, the
job sees the release exists and carries on. Uploads use `--clobber`, so a re-run replaces its own
assets. `windows-msi.yml` creates the release only if absent too, and edits only the notes, so
either order works. Consequences to know about: whichever workflow creates the release names it,
and `windows-msi.yml` rewrites the release notes when it finishes.

## Dry run

Actions → **server** → *Run workflow* on any branch, `dry_run` checked (the default), or
`gh workflow run server.yml --ref <branch> -f dry_run=true`. The release jobs then run every step
against a throw-away registry on the runner's loopback: the same builds and tags, the SBOMs, the
rendered and validated Compose archive. Nothing is pushed to GHCR, nothing logs in, no release is
touched. A branch push or a pull request skips these jobs altogether (and, should one ever reach
them, the plan step would still pick the throw-away registry). Only a `win-v*` **tag push**
publishes; a manual run never does, even when started on a tag. The dry run waits for the same
gates as a release (the whole CI, about an hour), because it exercises the real `needs:` chain.

## One-time steps for the maintainer

No secret is needed: the job pushes with the run's own `GITHUB_TOKEN` (`packages: write` on the
`publish` job only). After the **first** push of each package:

1. GitHub → your profile or organisation → **Packages** → `whisper-server-gateway` and
   `whisper-server` → *Package settings* → **Change visibility → Public**. New packages are
   private until you do this, and a private package cannot be pulled anonymously; Compose users
   need the public ones.
2. Check each package is **linked to this repository** (the package page shows it under
   *Repository*). The images carry `org.opencontainers.image.source`, which links them on first
   push; if the link is missing, use *Connect repository* in the package settings.
3. Under *Manage Actions access* of each package, keep this repository with **Write** role, so
   later tag runs can push with `GITHUB_TOKEN`.

Then cut `win-vX.Y.Z-rc.1` and confirm `docker pull ghcr.io/<owner>/whisper-server-gateway:X.Y.Z-rc.1`
works without logging in, `docker buildx imagetools inspect` shows an SBOM attestation, and
`docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.version"}}'` prints
`X.Y.Z-rc.1`.

Images redistribute the NVIDIA runtime libraries of the speaches base image; the notices are in
`/licenses` of the CUDA image. Public packages cannot be retracted from caches and mirrors, so
treat a pushed tag as permanent: fix forward with the next `-rc.N` or patch version.
