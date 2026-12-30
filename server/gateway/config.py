# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The gateway's settings, from the environment (prefix WHISPERNIB_).

Secrets are never values here: the API keys and the upstream's key are FILES (mounted secrets),
named by path, so no key reaches argv, an env dump or a log line.
"""
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix='WHISPERNIB_', populate_by_name=True,
                                      extra='ignore')

    # Which upstream decodes: speaches (the CUDA image), localai (the Vulkan image), or the
    # in-process fake the tests use.
    backend: Literal['speaches', 'localai', 'fake'] = 'speaches'
    backend_url: str = 'http://127.0.0.1:8001'
    # The upstream's own API key (a file holding it); the upstream is never exposed directly.
    backend_key_file: str | None = None
    # The model a request without `model` gets; speaches requires one, so without this setting
    # the first model the upstream lists is used.
    default_model: str | None = None
    # Other names of a model, as a JSON object {"other name": "model id"}: a request with the other name
    # gets the model, and GET /v1/capabilities says it to the keys that may use the model (#466).
    model_aliases: dict[str, str] = {}

    # Clients' API keys. key_db: the SQLite key store (gateway/keys.py; manage it with
    # `python -m gateway.keyctl`); it must already exist. key_file: static keys, one per line
    # (server/keyauth.py, fail-closed), still accepted next to the store. With neither, the
    # gateway refuses to start unless allow_no_auth is exactly "1".
    key_file: str = '/run/secrets/whisper-api-keys'
    key_db: str | None = None
    # Where per-key usage and the audit log are written (gateway/accounting.py). Unset: the key
    # database; with no key database either, nothing is recorded (a static key has no key id).
    accounting_db: str | None = None
    # The device the backend decodes on, as the operator knows it (the Compose overlays set it):
    # recorded with the usage totals (#46). The gateway cannot see the backend's own device;
    # the CUDA image logs it at start (#30).
    backend_device: Literal['cuda', 'cpu', 'vulkan', 'unknown'] = 'unknown'
    # The address of the account service (https, no path; http only for a loopback host), when
    # one runs beside this gateway. Set, /health advertises it so the app can offer "sign in"
    # (#48). The account service must be reachable on the SAME origin as the API: the app
    # refuses to sign in otherwise. Unset or empty: nothing is advertised.
    accounts_url: str | None = None
    # Authentication off only for exactly "1" (the snapshot server's ALLOW_NO_AUTH, accepted
    # under both names); any other value, "true" included, keeps it on.
    allow_no_auth: str = Field('', validation_alias=AliasChoices(
        'WHISPERNIB_ALLOW_NO_AUTH', 'ALLOW_NO_AUTH', 'allow_no_auth'))

    # Upload cap. Enforced while the body streams in: a body past this plus a small allowance
    # for the other form parts is refused with 413 without being read to the end.
    max_upload_bytes: int = 25 * 1024 * 1024

    # Decoding limits (gateway/limits.py). At most max_concurrent decodes run at once (one per
    # GPU); queue_max more requests wait, each for at most queue_timeout_s; the rest get
    # 503 + Retry-After at once. max_concurrent unset: what the backend says it can do, else 1 (#466).
    max_concurrent: int | None = Field(None, ge=1)
    queue_max: int = Field(8, ge=0)
    queue_timeout_s: float = Field(60.0, ge=0)
    request_timeout_s: float = 300.0

    # Per-key limits, 0 = off. A key may send rate_limit_per_minute requests in a burst, refilled
    # evenly over the minute (429 + Retry-After beyond that); daily_audio_seconds is the audio a
    # key may have transcribed per UTC day (429 + Retry-After until 00:00 UTC).
    rate_limit_per_minute: int = Field(0, ge=0)
    daily_audio_seconds: int = Field(0, ge=0)

    # Shared GPU hosts: loopback unless the operator says otherwise.
    host: str = '127.0.0.1'
    port: int = 8000

    @property
    def no_auth(self):
        return self.allow_no_auth == '1'
