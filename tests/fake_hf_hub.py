# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A stand-in for the parts of `huggingface_hub` that the Colab notebook's checkpoint store uses (#113):
`HfApi(token=).create_repo / repo_info / upload_folder / super_squash_history` and
`snapshot_download`. It keeps every repo in memory, so a test can "disconnect" (throw the local disk
away) and a second session still finds what the first one uploaded. No network, no real token.

It copies the behaviours the store depends on:
  * every call is authenticated; a wrong token is an error whose TEXT contains the token (the real
    library's errors can echo request headers), so a test can check that the store masks it;
  * `upload_folder` honours allow/ignore patterns on the LOCAL relative path, and `delete_patterns`
    on the REMOTE path relative to `path_in_repo`, all in one commit (fnmatch, as the real filter does);
  * `snapshot_download(allow_patterns=)` copies only the matching files;
  * `create_repo(exist_ok=True)` on an existing repo changes nothing (it does not make a public repo private).
"""
import fnmatch
import os
import shutil
import types


class HubError(Exception):
    pass


class FakeHub:
    def __init__(self, token="hf_FAKE0123456789abcdefTOKEN"):
        self.token = token
        self.repos = {}             # repo_id -> {"private": bool, "files": {repo path: bytes}}
        self.commits = []           # (repo_id, [added paths], [deleted paths])
        self.squashes = []          # repo ids
        self.created = []           # (repo_id, private) for every repo create_repo really made
        self.fail_uploads = 0       # the next N uploads raise a connection error that echoes the token
        self.fail_squash = False
        self.cannot_create = False  # a fine-grained token without the "create repos" right
        self.dataset_dir = None     # what snapshot_download(repo_type="dataset") serves
        self.dataset_calls = []

    # --- helpers --------------------------------------------------------------------------
    def _auth(self, token):
        if token != self.token:
            raise HubError(f"401 Client Error: Invalid credentials, Authorization: Bearer {token}")

    def _repo(self, repo_id):
        if repo_id not in self.repos:
            raise HubError(f"404 Client Error: Repository Not Found: {repo_id}")
        return self.repos[repo_id]

    def files(self, repo_id, prefix=""):
        """Sorted repo paths of `repo_id` under `prefix`."""
        return sorted(p for p in self.repos[repo_id]["files"] if p.startswith(prefix))

    # --- the module the notebook imports ---------------------------------------------------
    def module(self):
        hub = self
        mod = types.ModuleType("huggingface_hub")

        class HfApi:
            def __init__(self, token=None):
                self.token = token

            def create_repo(self, repo_id, repo_type=None, private=None, exist_ok=False):
                hub._auth(self.token)
                if repo_id in hub.repos:
                    if not exist_ok:
                        raise HubError("409 Conflict")
                    return
                if hub.cannot_create:
                    raise HubError(f"403 Forbidden: this token cannot create repositories ({self.token})")
                hub.repos[repo_id] = {"private": bool(private), "files": {}}
                hub.created.append((repo_id, bool(private)))

            def repo_info(self, repo_id, repo_type=None):
                hub._auth(self.token)
                return types.SimpleNamespace(id=repo_id, private=hub._repo(repo_id)["private"])

            def upload_folder(self, *, repo_id, folder_path, path_in_repo=None, repo_type=None, commit_message=None,
                              allow_patterns=None, ignore_patterns=None, delete_patterns=None):
                hub._auth(self.token)
                if hub.fail_uploads:
                    hub.fail_uploads -= 1
                    raise ConnectionError(f"connection reset while sending to the Hub (Authorization: Bearer {self.token})")
                repo = hub._repo(repo_id)
                prefix = (path_in_repo or "").strip("/")
                local = {}
                for here, _dirs, names in os.walk(folder_path):
                    for name in names:
                        p = os.path.join(here, name)
                        rel = os.path.relpath(p, folder_path).replace(os.sep, "/")
                        if allow_patterns and not any(fnmatch.fnmatch(rel, g) for g in allow_patterns):
                            continue
                        if ignore_patterns and any(fnmatch.fnmatch(rel, g) for g in ignore_patterns):
                            continue
                        with open(p, "rb") as f:        # reading a file the trainer just pruned is an error, as in real life
                            local[rel] = f.read()
                added = []
                for rel, data in local.items():
                    key = f"{prefix}/{rel}" if prefix else rel
                    repo["files"][key] = data
                    added.append(key)
                deleted = []
                if delete_patterns:
                    for key in list(repo["files"]):
                        rel = key[len(prefix) + 1:] if prefix and key.startswith(prefix + "/") else None
                        if rel is None or rel in local:
                            continue
                        if any(fnmatch.fnmatch(rel, g) for g in delete_patterns):
                            del repo["files"][key]
                            deleted.append(key)
                hub.commits.append((repo_id, sorted(added), sorted(deleted)))

            def super_squash_history(self, repo_id, repo_type=None, branch=None):
                hub._auth(self.token)
                if hub.fail_squash:
                    raise HubError("500 squash failed")
                hub._repo(repo_id)
                hub.squashes.append(repo_id)

        def snapshot_download(repo_id, repo_type=None, local_dir=None, allow_patterns=None, token=None):
            if repo_type == "dataset":                  # step 5's public data set: no token, no patterns
                hub.dataset_calls.append(repo_id)
                shutil.copytree(hub.dataset_dir, local_dir, dirs_exist_ok=True)
                return local_dir
            hub._auth(token)
            repo = hub._repo(repo_id)
            for key, data in repo["files"].items():
                if allow_patterns and not any(fnmatch.fnmatch(key, g) for g in allow_patterns):
                    continue
                dest = os.path.join(local_dir, *key.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as f:
                    f.write(data)
            return local_dir

        mod.HfApi = HfApi
        mod.snapshot_download = snapshot_download
        return mod
