# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Checks a request or a response against docs/api/openapi.yaml (#19).

    load_spec(path)                                     the spec as a dict, every $ref resolved
    validate_request(spec, method, path, content_type, body)    -> list of error strings
    validate_response(spec, method, path, status, content_type, body)  -> list of error strings

An empty list means valid. The validator is a tolerant reader like the contract itself: a form
field or a JSON member the spec does not name is accepted. Multipart bodies are parsed with the
stdlib email parser exactly as tests/fake_whisper_server.py does; the audio part is not decoded
(only its presence is checked). Error strings name the offending field. They may quote a value,
which is fine here: this module only ever sees synthetic test data.
"""
import json
import os
import re
from email.parser import BytesParser
from email.policy import HTTP

import yaml
from jsonschema import Draft202012Validator

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_SPEC = os.path.join(REPO, 'docs', 'api', 'openapi.yaml')

METHODS = ('get', 'put', 'post', 'delete', 'options', 'head', 'patch', 'trace')
MULTIPART = 'multipart/form-data'
JSON_TYPES = ('application/json',)


# --------------------------------------------------------------------------- loading

def _resolve(node, root, stack=()):
    """A copy of `node` with every local '#/...' $ref replaced by its target. Members next to a
    $ref (OpenAPI 3.1 allows them) override the target's."""
    if isinstance(node, list):
        return [_resolve(item, root, stack) for item in node]
    if not isinstance(node, dict):
        return node
    if '$ref' in node:
        ref = node['$ref']
        if not ref.startswith('#/'):
            raise ValueError(f'only local $ref is supported: {ref}')
        if ref in stack:
            raise ValueError(f'circular $ref: {ref}')
        target = root
        for part in ref[2:].split('/'):
            target = target[part]
        merged = dict(_resolve(target, root, stack + (ref,)))
        merged.update({k: _resolve(v, root, stack) for k, v in node.items() if k != '$ref'})
        return merged
    return {k: _resolve(v, root, stack) for k, v in node.items()}


def load_spec(path=DEFAULT_SPEC):
    with open(path, encoding='utf-8') as f:
        raw = yaml.safe_load(f)
    return _resolve(raw, raw)


# --------------------------------------------------------------------------- helpers

def _operation(spec, method, path):
    """(operation, errors). Paths with {parameters} match any single segment."""
    item = spec.get('paths', {}).get(path)
    if item is None:
        for template, candidate in spec.get('paths', {}).items():
            pattern = '^' + re.sub(r'\\\{[^/]+?\\\}', '[^/]+', re.escape(template)) + '$'
            if re.match(pattern, path):
                item = candidate
                break
    if item is None:
        return None, [f'{path}: path is not in the spec']
    op = item.get(method.lower())
    if op is None or method.lower() not in METHODS:
        return None, [f'{method.upper()} {path}: method is not declared']
    return op, []


def _media_type(content_type):
    return content_type.split(';')[0].strip().lower()


def _where(error):
    return '/'.join(str(p) for p in error.absolute_path)


def _schema_errors(schema, instance, prefix=''):
    validator = Draft202012Validator(schema)
    out = []
    for error in sorted(validator.iter_errors(instance), key=lambda e: list(map(str, e.absolute_path))):
        where = _where(error)
        label = prefix + (('.' if prefix and where else '') + where)
        out.append(f'{label}: {error.message}' if label else error.message)
    return out


def _coerce(text, schema):
    """A form part arrives as text; give it the JSON type its schema declares, when the text
    is a clean spelling of that type. Anything else stays text, so the schema rejects it."""
    kind = schema.get('type')
    if kind == 'boolean':
        return {'true': True, 'false': False}.get(text, text)
    if kind in ('number', 'integer'):
        try:
            number = float(text)
        except ValueError:
            return text
        return int(number) if kind == 'integer' and number.is_integer() else number
    return text


# --------------------------------------------------------------------------- request

def validate_request(spec, method, path, content_type, body):
    op, errors = _operation(spec, method, path)
    if errors:
        return errors
    request_body = op.get('requestBody')
    if request_body is None:
        return [] if not body else [f'{method.upper()} {path}: the operation takes no request body']
    content = request_body.get('content', {})
    media = _media_type(content_type or '')
    if media not in content:
        return [f'{method.upper()} {path}: content type {media or "(none)"} is not declared '
                f'(expected {", ".join(content)})']
    if media != MULTIPART:
        return _json_body_errors(content[media].get('schema', {}), media, body)
    return _multipart_errors(content[media], content_type, body)


def _json_body_errors(schema, media, body):
    if media not in JSON_TYPES:
        return []
    try:
        return _schema_errors(schema, json.loads(body))
    except ValueError as e:
        return [f'body is not valid JSON: {e}']


def _multipart_errors(declared, content_type, body):
    schema = declared.get('schema', {})
    encoding = declared.get('encoding', {})
    properties = schema.get('properties', {})
    msg = BytesParser(policy=HTTP).parsebytes(
        b'Content-Type: ' + content_type.encode() + b'\r\n\r\n' + body)
    if not msg.is_multipart():
        return ['body is not multipart (no parts found for the declared boundary)']
    instance, errors = {}, []
    for item in msg.iter_parts():
        name = item.get_param('name', header='content-disposition')
        if name is None:
            errors.append('a part has no name in its Content-Disposition header')
            continue
        payload = item.get_payload(decode=True) or b''
        field = properties.get(name, {})
        if encoding.get(name, {}).get('contentType') == 'application/json':
            try:
                instance[name] = json.loads(payload.decode('utf-8'))
            except ValueError as e:
                errors.append(f'{name}: part is declared application/json but is not valid JSON ({e})')
        elif field.get('format') == 'binary':
            instance[name] = '<binary>'         # the audio itself is never inspected
        else:
            try:
                instance[name] = _coerce(payload.decode('utf-8'), field)
            except UnicodeDecodeError:
                errors.append(f'{name}: part is not valid UTF-8 text')
    return errors + _schema_errors(schema, instance)


# --------------------------------------------------------------------------- response

def validate_response(spec, method, path, status, content_type, body):
    op, errors = _operation(spec, method, path)
    if errors:
        return errors
    responses = op.get('responses', {})
    declared = responses.get(str(status), responses.get('default'))
    if declared is None:
        return [f'{method.upper()} {path}: status {status} is not declared '
                f'(declared: {", ".join(sorted(responses))})']
    content = declared.get('content')
    if not content:
        return [] if not body else [f'{method.upper()} {path} {status}: the spec declares no body']
    media = _media_type(content_type or '')
    if media not in content:
        return [f'{method.upper()} {path} {status}: content type {media or "(none)"} is not '
                f'declared (expected {", ".join(content)})']
    schema = content[media].get('schema', {})
    if media in JSON_TYPES:
        return _json_body_errors(schema, media, body)
    try:
        return _schema_errors(schema, body.decode('utf-8'))
    except UnicodeDecodeError:
        return [f'{method.upper()} {path} {status}: body is not valid UTF-8 text']
