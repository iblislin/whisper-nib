# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Checks docs/api/asyncapi.yaml, and messages against it (#181).

    load_document(path)              the document as written
    document_errors(raw)             -> list of error strings; empty: a valid AsyncAPI document
    message_errors(raw, name, payload)     -> the same for one message, by the `type` it is sent with

"Valid" is AsyncAPI's own JSON Schema for version 3.0.0 (tests/fixtures/asyncapi/, unmodified) plus
what a schema cannot say: every $ref has a target, an operation names messages of its channel, a
payload is itself a valid schema, and every example of a message fits its payload. The validator is
jsonschema, which the OpenAPI checks use already: no AsyncAPI tool is installed.
"""
import json
import os

import yaml
from jsonschema import Draft7Validator, Draft202012Validator
from jsonschema.exceptions import SchemaError, best_match

from tests.contract.openapi_contract import REPO, _resolve, _schema_errors

DOCUMENT = os.path.join(REPO, 'docs', 'api', 'asyncapi.yaml')
META_SCHEMA = os.path.join(REPO, 'tests', 'fixtures', 'asyncapi', '3.0.0-without-id.json')


def load_document(path=DOCUMENT):
    with open(path, encoding='utf-8') as f:
        return yaml.safe_load(f)


def resolved(raw):
    return _resolve(raw, raw)


def messages(raw):
    """{the `type` a message is sent with: the message, every $ref resolved}."""
    return {m['name']: m for m in resolved(raw)['components']['messages'].values()}


def message_errors(raw, name, payload):
    message = messages(raw).get(name)
    if message is None:
        return [f'{name}: no such message']
    return _schema_errors(message['payload'], payload)


def document_errors(raw):
    with open(META_SCHEMA, encoding='utf-8') as f:
        meta = json.load(f)
    # best_match looks into the `oneOf` branches, where the useful message is
    errors = ['%s: %s' % ('/'.join(map(str, e.absolute_path)) or '(document)', e.message)
              for e in (best_match([top]) for top in Draft7Validator(meta).iter_errors(raw))]
    if errors:
        return errors
    try:
        whole = resolved(raw)
    except (KeyError, TypeError, ValueError) as err:
        return [f'a $ref has no target: {err}']
    for name, operation in raw.get('operations', {}).items():
        prefix = operation['channel']['$ref'] + '/messages/'
        errors += [f'operations/{name}: {m["$ref"]} is not a message of its channel'
                   for m in operation.get('messages', []) if not m['$ref'].startswith(prefix)]
    for key, message in whole['components']['messages'].items():
        try:
            Draft202012Validator.check_schema(message['payload'])
        except SchemaError as err:
            errors.append(f'{key}: the payload is not a valid schema: {err.message}')
            continue
        examples = message.get('examples', [])
        if not examples:
            errors.append(f'{key}: no example')
        for example in examples:
            errors += [f'{key}, example {example.get("name")}: {e}'
                       for e in _schema_errors(message['payload'], example['payload'])]
    return errors
