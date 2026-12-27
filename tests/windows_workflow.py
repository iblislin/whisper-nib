# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The steps of .github/workflows/windows-msi.yml that build, test and publish, as one list."""


def steps(doc):
    """The step that decides the version, the build job's steps, then the install tests' own (those
    behind a `matrix.suite` condition; the setup every test runner repeats is left out), then the
    publishing step (#240). Within a suite the order is the order they run in; across suites it means
    nothing."""
    jobs = doc['jobs']
    return ([s for s in jobs['version']['steps'] if s.get('id') == 'v']
            + jobs['msi']['steps']
            + [s for s in jobs['install-tests']['steps'] if 'matrix.suite' in str(s.get('if', ''))]
            + [s for s in jobs['release']['steps'] if s.get('name', '').startswith('Publish')])
