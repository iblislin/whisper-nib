# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The WhisperNib release version the gateway reports on `GET /health` (#22).

One version number for the app and the server: the image bakes it in at build time as
WHISPERNIB_VERSION (a build ARG); run from the repository, it is pyproject.toml's version. An
upstream's own version (speaches, LocalAI) is never reported (server/DESIGN-deploy.md).

The forms are exactly the ones a release tag can carry (.github/workflows/server.yml, `Plan the
release`): X.Y.Z, and X.Y.Z-rc.N for a release candidate. /health reports the string whole, so a
candidate says so.
"""
import os
import re
import tomllib

SEMVER = re.compile(r'\d+\.\d+\.\d+(?:-rc\.\d+)?')
PYPROJECT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                         'pyproject.toml')


def resolve_version(environ=None, pyproject=PYPROJECT):
    """WHISPERNIB_VERSION from `environ`, else the version in `pyproject`.

    Raises ValueError for a value that is not X.Y.Z or X.Y.Z-rc.N, and RuntimeError when
    neither source exists: a gateway that cannot say which release it is must not start, because
    the app's compatibility check depends on it.
    """
    environ = os.environ if environ is None else environ
    value = environ.get('WHISPERNIB_VERSION')
    if value is None:
        try:
            with open(pyproject, 'rb') as f:
                value = tomllib.load(f)['project']['version']
        except (OSError, KeyError, tomllib.TOMLDecodeError):
            raise RuntimeError('no WhisperNib version: set WHISPERNIB_VERSION (the image does) '
                               'or run from the repository (pyproject.toml)')
    if not isinstance(value, str) or not SEMVER.fullmatch(value):
        raise ValueError('WHISPERNIB_VERSION must be X.Y.Z or X.Y.Z-rc.N')
    return value


VERSION = resolve_version()
