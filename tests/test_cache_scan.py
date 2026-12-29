# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Each store that keeps values for later has a limit, or says here why it needs none.

A cache of shadow images in fomantic-qt kept every image and made a process grow past 1 GB (#268).
This reads the source of src/ and server/ and looks for the same shape: an `lru_cache` without a
size, `functools.cache`, and a dict, list or set of a module or a class that a function adds to. A
store is limited when each function that adds to it also empties it, or takes entries out after a
comparison, or when it is a `deque` with a `maxlen`.

It does not see the stores of one object (`self._cache = {}`): for one of those, ask what makes a new
key.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_cache_scan
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import pathlib
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent

# The store has no limit of its own. The reason says what bounds it.
NO_LIMIT_NEEDED = {
    f'{folder}{name}': reason for folder, names in (
        ('server/', {
            'accounts/app.py:_templates': 'the templates in the package times the languages',
            'gateway/telemetry.py:_ACTIVE': 'the telemetry objects alive: one in the server',
        }),
        ('src/whispernib/', {
            'api_watch.py:_asking': 'the addresses being asked now; the ping takes its own out',
            'api_watch.py:_quick': 'one for each server address that a dictation was sent to',
            'api_watch.py:_unanswered': 'one for each server address that a dictation was sent to',
            'app_paths.py:_configured': 'two keys',
            'audio_stats.py:_counts': 'one for each flag name',
            'close_sounds.py:parts': 'the toneless syllables of the dictionary, about 400',
            'correction_ipc.py:_cache': 'two keys',
            'cpu_threads.py:automatic': 'no argument: one value',
            'cpu_threads.py:known_limit': 'no argument: one value',
            'cpu_threads.py:system_facts': 'no argument: one value',
            'credentials.py:_cache': 'one for each server address that the user sets',
            'debug_trace.py:_originals': 'the functions wrapped for the trace, put back at its end',
            'gui_thread.py:violations': 'filled only with the check switched on, for tests',
            'i18n.py:_installed': 'the translators of one language',
            'i18n.py:_catalogues': 'the languages in the package',
            'icons.py:_logo_glyph_aspect_cache': 'one value',
            'icons.py:_logo_split_cache': 'one value',
            'icons.py:_logo_images': '41 light angles for each screen scale: 6 MB at scale 2',
            'icons.py:_logo_layer_cache': 'one value',
            'icons.py:_glyph_parts_cache': 'one value',
            'input_method_words.py:_DEFAULT': 'one object',
            'bopomofo_export.py:_DEFAULT': 'one object',
            'bopomofo_taught.py:_DEFAULT': 'one object',
            'bopomofo_taught.py:_windows': 'one object',
            'bopomofo_taught.py:_KEPT': 'only what belongs to a request that Windows does not end within 5 s',
            'input_simulation.py:_tools': 'the input tools of the system, looked up once',
            'key_health.py:_inflight': 'the addresses being asked now',
            'key_health.py:_last_check': 'one for each server address',
            'lexicon.py:split_tone': 'the syllables of the dictionary, about 2,400',
            'lexicon.py:accent_key': 'the syllables, with and without the merge',
            'lexicon.py:fuse': 'the pairs of syllables in the dictionary: 4 MB for all four',
            'lexicon.py:fusable': 'the pairs of syllables in the dictionary',
            'personal_dictionary.py:_DEFAULT': 'one object',
            'postprocess.py:_OPENCC_CONVERTERS': 'the OpenCC configurations',
            'record_delete.py:_deleted_segments': 'numbers: one for each recording that the user deletes in a run',
            'ui/candidate_files_message.py:_DOWNLOAD': 'one object',
            'ui/dialog_folder.py:_used': 'one for each kind of file dialog, about ten',
            'server_details.py:_asking': 'the addresses being asked now',
            'server_details.py:_kept': 'one for each server address that is configured, at most 1 MB each',
            'server_details.py:_told': 'the open pages; one that is gone leaves by itself (a WeakSet)',
            'server_version.py:_then': 'the addresses being asked now; that thread takes it out',
            'server_version.py:_cache':'one for each server address; a half-typed one is not asked',
            'server_version.py:_inflight': 'the addresses being asked now',
            'server_version.py:_warned': 'one for each server address',
            'server_version.py:_pending': 'emptied when the notifier is set',
            'shipped_files.py:repaired': 'the files in the package',
            'shipped_files.py:_probes': 'the files in the package',
            'shipped_files.py:_answers': 'the files in the package',
            'shipped_files.py:_silent': 'the files in the package',
            'signal_wakeup.py:_SOCKETS': 'one pair of sockets',
            'simulate.py:_armed': 'the errors that the command line asks for',
            'simulate.py:_date': 'one value',
            'streaming_partials.py:_recognizer_cache': 'the files of one preview model folder',
            'taiwan_script.py:_taiwan_step': 'the OpenCC configurations',
            'taiwan_script.py:_simplified_words': 'no argument: one value',
            'tls.py:_state': 'one key',
            'token_table.py:_shipped': 'one table, 1 MB',
            'whispercpp_backend.py:_STARTING': 'the engines whose constructor runs, normally one; it takes itself out',
            'x11_keys.py:_open': 'the connections that are open: one for each deletion; its thread takes it out',
            'transcription.py:_not_removed': 'the old recordings that cannot be removed now; a removed one leaves',
            'transcription.py:_rows_left': 'the recordings folders of one run; the next recording takes it out',
            'transcription.py:_swept': 'the recordings folders of one run',
            'transcription.py:_APP_VERSION': 'one value',
            'transcription.py:_told_left_out': 'the models of the configured servers that a request went to',
            'transcripts/folders.py:_looked': 'the transcripts folders of a run: one in the program',
            'transcripts/session_audio.py:_syncs': 'the files being synced; its thread takes it out',
            'tray_icon.py:_source_cache': 'two keys: heavy or not',
            'ui/correction_panel.py:_active_hotkey': 'one value',
            'ui/correction_panel.py:_CANDIDATE_ENGINE': 'one object',
            'ui/correction_panel.py:_CANDIDATE_POOL': 'one pool',
            'ui/correction_panel.py:_CLIP_POOL': 'one pool',
            'ui/correction_panel.py:_LABEL_POOL': 'one pool',
            'ui/correction_panel.py:_LISTS_WAITED_FOR': 'the lists asked for and not made; the worker takes one out for each',
            'ui/widgets/buttons.py:_registered_from': 'the icons of assets/phosphor',
            'ui/widgets/modal.py:Modal._running': 'the dialogs open now; each takes itself out',
            'ui/widgets/scrollbar.py:_fades': 'one for each scroll bar alive; destroyed takes it out',
            'ui/widgets/worker_relay.py:_held': 'each new relay drops the ones nobody else holds',
            'x11_clipboard.py:_late': 'no reading begins when it holds MOST_LATE; each leaves after LATE_S at most',
        })) for name, reason in names.items()
}

CONTAINERS = {'dict', 'list', 'set', 'OrderedDict', 'defaultdict', 'deque', 'Counter',
              'WeakKeyDictionary', 'WeakValueDictionary', 'WeakSet'}
ADDS = {'add', 'append', 'appendleft', 'extend', 'insert', 'setdefault', 'update'}
TAKES = {'pop', 'popitem', 'popleft'}


def _name(node):
    return getattr(node, 'attr', getattr(node, 'id', ''))


def _container(value):
    if isinstance(value, (ast.Dict, ast.List, ast.Set, ast.DictComp, ast.ListComp, ast.SetComp)):
        return True
    if not isinstance(value, ast.Call) or _name(value.func) not in CONTAINERS:
        return False
    return not any(k.arg == 'maxlen' for k in value.keywords)


def _unbounded_decorator(node):
    if _name(node) == 'cache':
        return True
    if not isinstance(node, ast.Call):
        return False
    if _name(node.func) == 'cache':
        return True
    sizes = node.args[:1] + [k.value for k in node.keywords if k.arg == 'maxsize']
    return _name(node.func) == 'lru_cache' and any(
        isinstance(s, ast.Constant) and s.value is None for s in sizes)


def _bound(body):
    out = {}
    for node in body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name):
                    out[target.id] = node.value
    return out


def _changes(function, is_store):
    """(the function adds to the store, it also keeps the store in a limit)."""
    adds = empties = takes = compares = False
    for node in ast.walk(function):
        if isinstance(node, ast.Compare) and not all(
                isinstance(op, (ast.In, ast.NotIn, ast.Is, ast.IsNot)) for op in node.ops):
            compares = True
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and is_store(node.func.value):
            adds |= node.func.attr in ADDS
            empties |= node.func.attr == 'clear'
            takes |= node.func.attr in TAKES
        elif isinstance(node, ast.Subscript) and is_store(node.value):
            adds |= isinstance(node.ctx, ast.Store) and not isinstance(node.slice, ast.Slice)
            takes |= isinstance(node.ctx, ast.Del)
        elif isinstance(node, ast.AugAssign) and is_store(node.target):
            adds = True
    return adds, empties or (takes and compares)


def stores(source):
    """name -> it is limited, for the stores of one module that grow."""
    tree = ast.parse(source)
    out = {}
    functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
    for function in functions:
        if any(_unbounded_decorator(d) for d in function.decorator_list):
            out[function.name] = False
    for node in ast.walk(tree):         # f = functools.cache(g)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) \
                and _unbounded_decorator(node.value.func):
            out[_name(node.targets[0])] = False

    def look(key, is_store, where):
        found = [_changes(f, is_store) for f in where]
        if any(adds for adds, _ in found):
            out[key] = all(limited for adds, limited in found if adds)

    for name, value in _bound(tree.body).items():
        if not _container(value):
            continue
        # (a function that binds the name itself, without `global`, has a store of its own)
        see = [f for f in functions
               if any(isinstance(n, ast.Global) and name in n.names for n in ast.walk(f))
               or not any(isinstance(n, ast.Name) and n.id == name
                          and isinstance(n.ctx, ast.Store) for n in ast.walk(f))]
        look(name, lambda n, name=name: isinstance(n, ast.Name) and n.id == name, see)
    for cls in classes:
        methods = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        own = {t.attr for f in methods for t in ast.walk(f)      # self.x = ... hides the class's
               if isinstance(t, ast.Attribute) and isinstance(t.ctx, ast.Store)
               and isinstance(t.value, ast.Name) and t.value.id == 'self'}
        for name, value in _bound(cls.body).items():
            if _container(value) and name not in own:
                owners = {'self', 'cls', cls.name}
                look(f'{cls.name}.{name}',
                     lambda n, name=name, owners=owners: isinstance(n, ast.Attribute)
                     and n.attr == name and _name(n.value) in owners, methods)
    return out


def program():
    return {f'{path.relative_to(REPO).as_posix()}:{name}': limited
            for folder in ('src', 'server')
            for path in sorted((REPO / folder).rglob('*.py'))
            for name, limited in stores(path.read_text(encoding='utf-8')).items()}


PLANTED = """
import functools
from collections import OrderedDict, deque

_images = {}
_recent = deque(maxlen=8)
_kept: OrderedDict = OrderedDict()


@functools.lru_cache(maxsize=None)
def picture(size):
    return size


@functools.cache
def mask(size):
    return size


@functools.lru_cache(maxsize=4)
def small(size):
    return size


def draw(size):
    _images[size] = picture(size)
    _recent.append(size)


def keep(size):
    _kept[size] = size
    if len(_kept) > 8:
        _kept.popitem(last=False)


def own_names():
    _images = {}
    _images[1] = 1


class Widget:
    seen = set()

    def paint(self):
        self.seen.add(self.width())
"""


class CacheScanTest(unittest.TestCase):
    def test_a_planted_store_is_found(self):
        self.assertEqual(stores(PLANTED), {'picture': False, 'mask': False, '_images': False,
                                           '_kept': True, 'Widget.seen': False})

    def test_each_store_has_a_limit_or_a_reason(self):
        found = program()
        # (controls: stores that are known to be there)
        self.assertIn('src/whispernib/lexicon.py:fuse', found)
        self.assertIn('src/whispernib/credentials.py:_cache', found)
        without = {name for name, limited in found.items() if not limited}
        self.assertEqual(sorted(without - set(NO_LIMIT_NEEDED)), [],
                         'give it a limit, or say here what bounds it')
        self.assertEqual(sorted(set(NO_LIMIT_NEEDED) - without), [],
                         'no longer there, or it has a limit now: remove the line')


if __name__ == '__main__':
    unittest.main()
