# 0.2.0-rc.6 plan

Status: opened 2026-12-06 after rc.5 shipped. rc.6 collects fixes found after rc.5 and the
user's rc.5 test feedback; the final 0.2.0 is tagged only by the user.

## Items
1. **A manual app-only install must not lose the bundled model** (decided 2026-12-06).
   Today the full MSI installs its model under the install dir as a component, so a manual
   install of the app-only MSI over it (a major upgrade) removes the model; only the in-app
   updater copies it out first. Fix: the full MSIs (q8_0, f16) install the model into the
   per-user models directory (`src/models.py` models dir, where 「下載模型」 also saves) as a
   **permanent** component that upgrades and uninstall leave in place; the bundled-model
   resolution falls back to it naturally. Keep reading a model left at the old install-dir
   path (rc.5 installs) until it is gone. CI: the "install the app-only MSI over the full one"
   smoke asserts the model file is still there and selected afterwards; an uninstall smoke
   asserts it remains (documented). README/README.en.md: uninstall leaves the model files
   (0.8–1.5 GB) in the models folder, to delete by hand like settings and recordings.
2. (rc.5 test feedback goes here.)
