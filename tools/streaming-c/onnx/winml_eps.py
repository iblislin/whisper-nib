# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Windows ML execution providers for bench.py (Windows only): the Python path Microsoft documents
(learn.microsoft.com, "Register Windows ML execution providers", 2026-12): find the catalog's
providers, ensure_ready_async() each one (this may DOWNLOAD it), then register its library with
this process's ONNX Runtime. The catalog's own register calls do not reach Python's ONNX Runtime,
so they are not used.

Needs: pip install wasdk-Microsoft.Windows.AI.MachineLearning[all]
       wasdk-Microsoft.Windows.ApplicationModel.DynamicDependency.Bootstrap onnxruntime-windowsml
"""


_BOOTSTRAP = []      # the Windows App SDK bootstrap stays open while the registered EPs are in use


def register_all():
    """{provider name: 'registered' | reason}. DmlExecutionProvider and the CPU EP need nothing:
    onnxruntime-windowsml includes them. The bootstrap call is not quoted in Microsoft's pages;
    if it fails here, the error is returned and the bench goes on with the included EPs."""
    import onnxruntime as ort
    try:
        from winui3.microsoft.windows.applicationmodel.dynamicdependency.bootstrap import (
            InitializeOptions, initialize)
        import winui3.microsoft.windows.ai.machinelearning as winml
        boot = initialize(options=InitializeOptions.ON_NO_MATCH_SHOW_UI)
        boot.__enter__()
        _BOOTSTRAP.append(boot)
    except Exception as e:      # noqa: BLE001
        return {'bootstrap': f'failed: {str(e)[:200]}'}
    result = {}
    for p in winml.ExecutionProviderCatalog.get_default().find_all_providers():
        try:
            r = p.ensure_ready_async().get()
            if r.status != winml.ExecutionProviderReadyResultState.SUCCESS:
                result[p.name] = f'not ready: {r.status}'
                continue
            ort.register_execution_provider_library(p.name, p.library_path)
            result[p.name] = 'registered'
        except Exception as e:      # noqa: BLE001 -- report and go on with the others
            result[p.name] = f'failed: {str(e)[:160]}'
    return result
