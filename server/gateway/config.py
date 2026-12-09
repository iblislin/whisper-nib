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

    # Clients' API keys. key_db: the SQLite key store (gateway/keys.py; manage it with
    # `python -m gateway.keyctl`); it must already exist. key_file: static keys, one per line
    # (server/keyauth.py, fail-closed), still accepted next to the store. With neither, the
    # gateway refuses to start unless allow_no_auth is exactly "1".
    key_file: str = '/run/secrets/whisper-api-keys'
    key_db: str | None = None
    # Authentication off only for exactly "1" (the snapshot server's ALLOW_NO_AUTH, accepted
    # under both names); any other value, "true" included, keeps it on.
    allow_no_auth: str = Field('', validation_alias=AliasChoices(
        'WHISPERNIB_ALLOW_NO_AUTH', 'ALLOW_NO_AUTH', 'allow_no_auth'))

    max_upload_bytes: int = 25 * 1024 * 1024
    queue_max: int = 8               # Task 12
    queue_timeout_s: float = 60.0    # Task 12
    request_timeout_s: float = 300.0

    # Shared GPU hosts: loopback unless the operator says otherwise.
    host: str = '127.0.0.1'
    port: int = 8000

    @property
    def no_auth(self):
        return self.allow_no_auth == '1'
