# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The steps of .github/workflows/windows-msi.yml that build, test and publish, as one list."""


# what a job repeats because it has a runner of its own
SETUP = ('Checkout', 'Set up Python', 'Put WiX on the PATH')


def own(job):
    return [s for s in job['steps'] if s['name'] not in SETUP and not s['name'].startswith('Download the staged')]


def steps(doc):
    """The step that decides the version, whisper.cpp's (#539), those that freeze and stage the program,
    the trials', those that build the MSIs and zips, the update test's MSI, then the install tests' own
    (those behind a `matrix.suite` condition), then the publishing step (#240). The setup that each
    runner repeats is there once. Within a job and a suite the order is the order they run in. The
    order of `freeze` before `trials`, `msi` and `update-msi` is real too; these three run beside each other."""
    jobs = doc['jobs']
    return ([s for s in jobs['version']['steps'] if s.get('id') == 'v']
            + own(jobs['engine'])
            + jobs['freeze']['steps']
            + own(jobs['trials'])
            + own(jobs['msi'])
            + own(jobs['update-msi'])
            + [s for s in jobs['install-tests']['steps'] if 'matrix.suite' in str(s.get('if', ''))]
            + [s for s in jobs['release']['steps'] if s.get('name', '').startswith('Publish')])
