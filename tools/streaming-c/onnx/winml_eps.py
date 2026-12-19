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
        from winui3.microsoft.windows.applicationmodel.dynamicdependency.bootstrap import initialize
        import winui3.microsoft.windows.ai.machinelearning as winml
        # No "show UI" option: with the Windows App SDK runtime missing it opens an install dialog
        # and waits; over a remote session (the test VM) that hung the run for 40 minutes. Without
        # it the bootstrap fails, and the message says to install the runtime (windows-b.md).
        boot = initialize()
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


if __name__ == '__main__':          # run_windows_b.ps1: what Windows ML offers on this machine
    import onnxruntime as ort
    print('catalog:', register_all())
    for d in ort.get_ep_devices():
        print('DEVICE', d.ep_name, d.device.type)
