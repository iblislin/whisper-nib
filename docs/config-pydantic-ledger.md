# Config → pydantic v2: TDD ledger

One row per entry of `docs/config-pydantic-test-list.md`, in the order worked. Red = the
test's first run before any implementation for it; green = the full suite afterwards
(`QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p 'test_*.py'`).
Baseline before the first cycle: `Ran 578 tests … OK`.

## K1 — every YAML key exists in the models with the same default
- test: `tests/test_config_models.py::K1KeysAndDefaults.test_every_yaml_key_exists_in_the_models_with_the_same_default`
- red: `ModuleNotFoundError: No module named 'config_models'` (predicted). A second red, `50 not greater than 50`, was the test's own control being wrong (hand count is exactly 50); fixed to `assertEqual(len, 50)`.
- green: `Ran 579 tests in 65.894s / OK`
- REFACTOR: skipped, the models are plain declarations; nothing duplicated yet.
