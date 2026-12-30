# Releasing the server (and the app that talks to it)

Status: written with server plan Task 23 (#21, #22), 2026-12-10. The workflow it describes is
`.github/workflows/server.yml` (jobs `publish` and `release-assets`); the rules behind the order
are in [`docs/api/compatibility.md`](api/compatibility.md) and
[`server/DESIGN-deploy.md`](../server/DESIGN-deploy.md).

## What a release is

One tag, `vX.Y.Z` (or `vX.Y.Z-rc.N`), is one release of **both** sides, with one version
number. From 0.3.0 the tag is `v…`, not `win-v…` (#32): a release covers Windows, Linux and the
server, so the Windows prefix no longer fits. Push `vX.Y.Z[-rc.N]` and nothing else. A
`win-v…` tag pushed by hand still triggers both workflows exactly as it did, and gives the same
image tags. The `win-v…` twin that CI made of every 0.3.x release ended with 0.4.0
([`windows-msi.md`](windows-msi.md), 「Release tag」).

| Artefact | Where | Made by |
|---|---|---|
| Windows MSIs, portable zips, `SHA256SUMS.txt` | the GitHub release `vX.Y.Z` | `windows-msi.yml` |
| Gateway image `ghcr.io/<owner>/whisper-server-gateway:X.Y.Z` | GHCR | `server.yml` job `publish` |
| Account service image `ghcr.io/<owner>/whisper-server-accounts:X.Y.Z` (web sign-in and self-service keys, `deploy/compose/compose.accounts.yaml`) | GHCR | `server.yml` job `publish` |
| CUDA backend image `ghcr.io/<owner>/whisper-server:X.Y.Z-cuda` | GHCR | `server.yml` job `publish` |
| `whisper-server-compose-X.Y.Z.tar.gz`: every file the compose overlays mount (`tools/server_bundle.py`, #107; `compose.cpu-ci.yaml` builds from a checkout and is left out), with `.env.example` already carrying `WHISPERNIB_VERSION=X.Y.Z` and `IMAGE_PREFIX=ghcr.io/<owner>/` | the same GitHub release | `server.yml` job `release-assets` |
| `SHA256SUMS-server.txt`: the digests of the server workflow's own assets. A file of its own because `windows-msi.yml` writes `SHA256SUMS.txt` from its own list and the workflows run at the same time (#107) | the same GitHub release | `server.yml` job `release-assets` |
| One SPDX SBOM per image, `whisper-server-gateway-X.Y.Z.spdx.json`, `whisper-server-accounts-X.Y.Z.spdx.json` and `whisper-server-X.Y.Z-cuda.spdx.json` (also attached to the image in the registry as an attestation) | the same GitHub release | `server.yml` jobs `publish` and `release-assets` |

`<owner>` is the lower-cased owner of the repository the workflow runs in; it is never written
into the workflow. A tag `v0.3.0-rc.1` (or `win-v0.3.0-rc.1`) gives the image tag `0.3.0-rc.1`: the
version is the tag without its prefix, the same form as before; there are no floating tags
(`latest`, `0.3`).

**Not released:** the Vulkan image. CI builds it on every push (job `images`) and the Compose
overlay `compose.vulkan.yaml` ships in the archive as a preview, but nothing pushes the image until
it has been measured on a real AMD or Intel GPU (server plan, open question 3).

**Not released yet:** the Helm chart (`deploy/helm/`, #42). `release-assets` packages and checks
it on every release and dry run, with `version` and `appVersion` from the tag and `image.prefix`
`ghcr.io/<owner>/`, but attaches `whisper-server-X.Y.Z.tgz` (and its line in
`SHA256SUMS-server.txt`) only when the repository variable `PUBLISH_HELM_CHART` is `true`
(Settings → Secrets and variables → Actions → Variables). Delete the variable to stop again.

## The gates: the contract suite on both sides

`publish` runs only when every one of these jobs of the same run is green, so a release cannot go
out with a side that fails the contract:

| Gate (job) | What it proves |
|---|---|
| `contract-unit` | the contract validator, the app's requests against `docs/api/openapi.yaml` (the **app side** of the contract suite) |
| `gateway-unit` | the gateway, and the black-box server suite (`tools/contract_check.py`) against it (the **server side**) |
| `api-compat` | `oasdiff` against the spec of the previous release tag: no breaking change in a patch release |
| `python-currency` | the Python minor of the images' base is still supported by python.org (a release tag fails on end of life; `tools/python_currency.py`, #38) |
| `images` | all four images build, start, run as UID 10001 and honour their key |
| `compose-smoke` | the Compose project as an operator runs it, with the contract suite against the published port; then the account service signing a person in against a fake identity provider, a key issued on its page and used at the gateway, and Traefik in front (routes, redirect, body limits) |
| `helm-chart` | the Helm chart lints, renders as committed and refuses what it should (`tests/test_helm_chart.py`) |
| `helm-install` | the chart on a throw-away kind cluster, on the CPU: contract suite, NetworkPolicy, upgrade, rollback, uninstall (`tools/helm_smoke.sh`). Outside a tag or a manual run it runs only when the chart or the server changed |

The tag run executes them against the tagged commit, i.e. at the release version. If any fails,
nothing is pushed and no release asset is added; fix, delete the tag and tag again (or cut the
next `-rc.N`).

## Order: server first, always

`docs/api/compatibility.md` promises only that a newer server serves older apps, so users must
never be offered an app newer than the server they use:

1. **Cut a release candidate**, `vX.Y.Z-rc.1`. Both workflows run: images and Compose archive
   appear on GHCR and on the (pre)release; the MSIs reach only the `beta` update channel.
2. **Upgrade the shared servers** to the new images (`WHISPERNIB_VERSION=X.Y.Z-rc.1` in the
   `.env`, `docker compose pull && docker compose up -d`) and confirm `GET /health` reports the new
   `version`. Run `tools/contract_check.py` against each server if you like.
3. **Try the app** of the rc against that server: one dictation; 「關於」 shows no version
   warning.
4. **Cut the final tag**, `vX.Y.Z`, only once steps 2 and 3 are good; then repeat step 2 with
   the final version. Stable-channel users are offered it when the page is public. That is never
   before the images are pushed, unless you publish without the server by hand (see below).

The page does not wait for your servers to be upgraded. The rc
cycle above is what makes "server first" true, so do not skip it for a release that changes the
server.

## Three workflows, one page

All platforms of a version appear together (#561). The files wait in a **draft** release. Only people who
may write to the repository see it. The update button offers nothing from it.

| Part | Workflow | Its checksum file |
|---|---|---|
| `windows` | `windows-msi.yml` | `SHA256SUMS.txt` |
| `linux` | `linux-appimage.yml` | `SHA256SUMS-linux.txt` |
| `server` | `server.yml` | `SHA256SUMS-server.txt` |

1. The first workflow that is ready makes the draft, as a pre-release.
2. Each workflow puts its files there, and its checksum file last.
3. The last one sees that everything is there, and makes the page public.

`tools/release_draft.py` does this. Its list `PARTS` names every file of a release. The page stays a draft
while a file is missing, unknown, or not the one that its checksum file names. A checksum file also names the
commit, so a file of another commit does not count.

**The text of the page.** Windows writes it. You may edit it in the draft: an edited text stays.
Edit it with `gh release edit vX.Y.Z --notes-file FILE`. That keeps the draft's tag (tried on GitHub).

A draft loses its tag when it is edited through the API without the field `tag_name`. Its files then no
longer belong to the version. The jobs stop there and print the command that gives the tag back. (The address
of every draft says `untagged-...`; that is no sign of it.) GitHub's web page was not tried.

**"Latest"** is never set by a workflow. For a final version the maintainer compares the checksums, then sets it
by hand (`gh release edit vX.Y.Z --prerelease=false --latest`). A candidate never gets it.

**The images** are not part of this. They are in the registry as soon as the job `publish` is green. The
Compose archive, which names their version, waits in the draft.

### When one workflow is red

The page stays a draft. The summary of the other runs says what it waits for.

- **Usually:** repair the cause and run the failed jobs again. The last workflow publishes.
- **Without that platform**, for an urgent repair:
  1. Take the missing files out of the text of the draft.
  2. Run `gh workflow run release-page.yml --ref vX.Y.Z -f without=linux`. Several parts have commas between
     them.
  3. Later, run the red workflow again. It adds its files to the public page.

A public file is never replaced. If one is wrong, make a new version.

### When the tag is deleted or moved

A run of the old commit is red and changes nothing. The runs of the new commit use the same draft and replace
the files. If no new tag follows, delete the draft by hand.

## The milestone gate

Before a tag push, create a GitHub milestone titled with the version (`0.3.6`) and assign to it
every issue the release must contain. Each of the three workflows that a `v…` (or `win-v…`) tag
starts (`windows-msi.yml`, `linux-appimage.yml`, `server.yml`) has the same two jobs, both calling
`tools/release_milestone.py`:

- `milestone-gate` runs first, and the build jobs of its workflow need it (`engine`, `ffmpeg`, `app-audio`,
  `freeze`, `msi` and `update-msi`; `build`; `images` and `compose-smoke`). It takes the version from the tag (`v0.3.6` and
  `win-v0.3.6` give `0.3.6`) and looks for the milestone with that title among all milestones.
- `milestone-close` runs last, after the release is published. It closes the milestone.

| Case | `milestone-gate` |
|---|---|
| The milestone has an open issue | The run **fails** before any build. The log lists each open issue (`#n title`) and the milestone URL. |
| The milestone has no open issue | It passes. |
| No milestone has that title | It passes with a **warning**. |
| The version is a pre-release (it contains `-`, for example `0.3.6-rc.1`) | It passes with a notice. It checks nothing. |
| A manual run (no tag) | It checks nothing. The job still runs, because a skipped job would skip the jobs that need it. |

To fix a failed gate, close each open issue or move it to another milestone. Then re-run the
failed workflows on GitHub (Actions, *Re-run all jobs*). A re-run uses the same tag.

`milestone-close` runs on a tag push only, when the publishing job of its workflow succeeded (`release`,
`release`, `release-assets`), the page is public, and no job failed or was cancelled. It does nothing for a
pre-release, and nothing if the milestone is closed already or does not exist. So the workflow that finishes
last closes it. After `release-page.yml` the milestone stays open until the missing platform has followed, or
until you close it by hand.

Only `milestone-close` has `issues: write`; `milestone-gate` has `issues: read`. The script uses
the standard library and the `gh` CLI. To try it on your own computer:

```
python3 tools/release_milestone.py check v0.3.6 --repo iblislin/whisper-nib
python3 tools/release_milestone.py close v0.3.6 --repo iblislin/whisper-nib --dry-run
```

`tests/test_release_milestone.py` pins the script and the wiring of the three workflows.

## Dry run

Actions → **server** → *Run workflow* on any branch, `dry_run` checked (the default), or
`gh workflow run server.yml --ref <branch> -f dry_run=true`. The release jobs then run every step
against a throw-away registry on the runner's loopback: the same builds and tags, the SBOMs, the
rendered and validated Compose archive. Nothing is pushed to GHCR, nothing logs in, no release is
touched. A branch push or a pull request skips these jobs altogether (and, should one ever reach
them, the plan step would still pick the throw-away registry). Only a `v*` (or a hand-pushed
`win-v*`) **tag push** publishes; a manual run never does, even when started on a tag. The dry run waits for the same
gates as a release (the whole CI, about an hour), because it exercises the real `needs:` chain.

## One-time steps for the maintainer

No secret is needed: the job pushes with the run's own `GITHUB_TOKEN` (`packages: write` on the
`publish` job only). After the **first** push of each package:

1. GitHub → your profile or organisation → **Packages** → `whisper-server-gateway`,
   `whisper-server-accounts` and `whisper-server` → *Package settings* → **Change visibility → Public**. New packages are
   private until you do this, and a private package cannot be pulled anonymously; Compose users
   need the public ones.
2. Check each package is **linked to this repository** (the package page shows it under
   *Repository*). The images carry `org.opencontainers.image.source`, which links them on first
   push; if the link is missing, use *Connect repository* in the package settings.
3. Under *Manage Actions access* of each package, keep this repository with **Write** role, so
   later tag runs can push with `GITHUB_TOKEN`.

Then cut `vX.Y.Z-rc.1` and confirm `docker pull ghcr.io/<owner>/whisper-server-gateway:X.Y.Z-rc.1`
works without logging in, `docker buildx imagetools inspect` shows an SBOM attestation, and
`docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.version"}}'` prints
`X.Y.Z-rc.1`.

Images redistribute the NVIDIA runtime libraries of the speaches base image; the notices are in
`/licenses` of the CUDA image. Public packages cannot be retracted from caches and mirrors, so
treat a pushed tag as permanent: fix forward with the next `-rc.N` or patch version.
