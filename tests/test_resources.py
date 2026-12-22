# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
src/whisperwriter/resources.py (rc.5 item 21): the live memory of THIS program -- the app process and its
whisper-server child, summed. RAM through psutil, GPU memory through PDH on Windows and NVML
on Linux; every external library is faked here, so the tests run anywhere and pin the
arithmetic, the instance-name parsing and the three GPU outcomes (a number, 「未使用 GPU」,
「無法取得」 with a reason).

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_resources
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import resources  # noqa: E402

MB = 2 ** 20


# -- fake psutil ---------------------------------------------------------------------------------

class FakeProcess:
    def __init__(self, pid, rss, name='proc', children=(), alive=True, denied=False, psutil=None):
        self.pid, self._rss, self._name = pid, rss, name
        self._children, self._alive, self._denied = list(children), alive, denied
        self._psutil = psutil

    def name(self):
        return self._name

    def memory_info(self):
        if not self._alive:
            raise self._psutil.NoSuchProcess(self.pid)
        if self._denied:
            raise self._psutil.AccessDenied(self.pid)
        return type('MemInfo', (), {'rss': self._rss})()

    def children(self, recursive=False):
        assert recursive is True, 'the whole tree is wanted (a server may start helpers)'
        return list(self._children)


class FakePsutil:
    class NoSuchProcess(Exception):
        pass

    class AccessDenied(Exception):
        pass

    def __init__(self, *processes):
        self.processes = {p.pid: p for p in processes}
        for p in processes:
            p._psutil = self

    def Process(self, pid=None):  # noqa: N802 -- psutil's own name
        if pid not in self.processes:
            raise self.NoSuchProcess(pid)
        return self.processes[pid]


def app_and_server(app_rss=300 * MB, server_rss=1200 * MB):
    server = FakeProcess(222, server_rss, 'whisper-server.exe')
    app = FakeProcess(111, app_rss, 'WhisperWriter.exe', children=[server])
    return FakePsutil(app, server)


# -- RAM -----------------------------------------------------------------------------------------

class Ram(unittest.TestCase):
    def test_the_app_and_its_server_child_are_summed(self):
        ram = resources.measure_ram(app_and_server(), 111)
        self.assertEqual(ram.total, 1500 * MB)
        self.assertEqual([(p.pid, p.rss) for p in ram.processes], [(111, 300 * MB), (222, 1200 * MB)])
        self.assertEqual([p.name for p in ram.processes], ['WhisperWriter.exe', 'whisper-server.exe'])
        self.assertEqual(ram.pids, (111, 222))
        self.assertEqual(ram.app_pid, 111, 'the status page names that one WhisperWriter')

    def test_a_process_that_vanished_or_is_off_limits_is_skipped_not_fatal(self):
        server = FakeProcess(222, 5, alive=False)
        helper = FakeProcess(333, 7, denied=True)
        app = FakeProcess(111, 100 * MB, children=[server, helper])
        ram = resources.measure_ram(FakePsutil(app, server, helper), 111)
        self.assertEqual(ram.total, 100 * MB)
        self.assertEqual(ram.pids, (111,))

    def test_a_grandchild_is_counted_too(self):
        grandchild = FakeProcess(444, 10 * MB)
        server = FakeProcess(222, 20 * MB, children=[grandchild])
        # psutil's children(recursive=True) already returns the whole subtree
        app = FakeProcess(111, 30 * MB, children=[server, grandchild])
        ram = resources.measure_ram(FakePsutil(app, server, grandchild), 111)
        self.assertEqual(ram.total, 60 * MB)

    def test_without_the_app_process_there_is_no_measurement(self):
        with self.assertRaises(resources.ResourceError):
            resources.measure_ram(FakePsutil(), 999)


class FormatBytes(unittest.TestCase):
    def test_units(self):
        self.assertEqual(resources.format_bytes(0), '0 MB')
        self.assertEqual(resources.format_bytes(512 * MB), '512 MB')
        self.assertEqual(resources.format_bytes(1536 * MB), '1.50 GB')
        self.assertEqual(resources.format_bytes(int(0.4 * MB)), '0 MB')
        self.assertEqual(resources.format_bytes(None), '—')


# -- GPU, Windows: PDH ---------------------------------------------------------------------------

DEDICATED = '\\GPU Process Memory(*)\\Dedicated Usage'
SHARED = '\\GPU Process Memory(*)\\Shared Usage'


class FakePdh:
    """What PdhApi returns: instance name -> value per counter path, scripted per collect."""

    def __init__(self, dedicated, shared, fail_open=None, fail_add=None, fail_collect=None):
        self.data = {DEDICATED: dedicated, SHARED: shared}
        self.fail_open, self.fail_add, self.fail_collect = fail_open, fail_add, fail_collect
        self.calls = []
        self.added = []

    def open_query(self):
        self.calls.append('open')
        if self.fail_open:
            raise resources.PdhError(self.fail_open, 'PdhOpenQuery')
        return 'query'

    def add_english_counter(self, query, path):
        self.calls.append('add')
        self.added.append(path)
        if self.fail_add is not None:
            raise resources.PdhError(self.fail_add, 'PdhAddEnglishCounter')
        return path          # the counter handle is its path

    def collect(self, query):
        self.calls.append('collect')
        if self.fail_collect:
            raise resources.PdhError(self.fail_collect, 'PdhCollectQueryData')

    def read_array(self, counter):
        return list(self.data[counter].items())

    def close_query(self, query):
        self.calls.append('close')


def luid(pid, n=0):
    return f'pid_{pid}_luid_0x00000000_0x0000A1B2_phys_{n}'


class Pdh(unittest.TestCase):
    def test_the_two_english_counter_paths_are_asked_for(self):
        api = FakePdh({}, {})
        resources.PdhGpuMemory(api).collect({111})
        self.assertEqual(api.added, [DEDICATED, SHARED])

    def test_instances_of_the_app_pid_and_its_child_are_summed_per_pid_prefix(self):
        api = FakePdh(
            {luid(111, 0): 100 * MB, luid(111, 1): 50 * MB, luid(222, 0): 800 * MB,
             luid(999, 0): 5000 * MB},
            {luid(111, 0): 10 * MB, luid(222, 0): 20 * MB, luid(999, 0): 1 * MB})
        usage = resources.PdhGpuMemory(api).collect({111, 222})
        self.assertEqual(usage.state, resources.GPU_OK)
        self.assertEqual(usage.dedicated, 950 * MB)
        self.assertEqual(usage.shared, 30 * MB)
        self.assertEqual(usage.instances, 3)          # three instances belong to the program
        self.assertEqual(usage.instances_total, 4)    # four exist on the machine
        self.assertEqual(usage.source, 'pdh')

    def test_the_per_process_figures_are_kept_not_only_the_sum(self):
        # 0.2.1 #8: the status page lists WhisperWriter and whisper-server on their own rows
        api = FakePdh(
            {luid(111, 0): 6 * MB, luid(111, 1): 2 * MB, luid(222, 0): 1170 * MB,
             luid(999, 0): 5000 * MB},
            {luid(222, 0): 20 * MB, luid(999, 0): 1 * MB})
        usage = resources.PdhGpuMemory(api).collect({111, 222})
        self.assertEqual(usage.dedicated_by_pid, {111: 8 * MB, 222: 1170 * MB})
        self.assertEqual(usage.shared_by_pid, {222: 20 * MB})
        self.assertEqual(usage.dedicated, sum(usage.dedicated_by_pid.values()))

    def test_a_program_that_is_not_using_the_gpu_has_no_per_process_figures(self):
        usage = resources.PdhGpuMemory(FakePdh({luid(999): 5 * MB}, {})).collect({111})
        self.assertFalse(usage.dedicated_by_pid)

    def test_pid_prefixes_do_not_match_on_a_longer_number(self):
        api = FakePdh({luid(1111): 7 * MB, luid(11): 9 * MB}, {})
        usage = resources.PdhGpuMemory(api).collect({111})
        self.assertEqual(usage.state, resources.GPU_UNUSED)

    def test_a_program_with_no_gpu_instance_is_not_using_the_gpu(self):
        api = FakePdh({luid(999): 5000 * MB}, {luid(999): 1 * MB})
        usage = resources.PdhGpuMemory(api).collect({111, 222})
        self.assertEqual(usage.state, resources.GPU_UNUSED)
        self.assertEqual((usage.dedicated, usage.shared), (0, 0))
        self.assertEqual(usage.instances, 0)
        self.assertEqual(usage.instances_total, 1)

    def test_a_machine_with_zero_instances_reads_as_unused_not_as_an_error(self):
        # a windows-2022 runner without a WDDM GPU may report no instance at all
        usage = resources.PdhGpuMemory(FakePdh({}, {})).collect({111})
        self.assertEqual(usage.state, resources.GPU_UNUSED)
        self.assertEqual(usage.instances_total, 0)

    def test_the_query_stays_open_across_refreshes(self):
        api = FakePdh({luid(111): 1 * MB}, {})
        meter = resources.PdhGpuMemory(api)
        for _ in range(3):
            meter.collect({111})
        self.assertEqual(api.calls.count('open'), 1)
        self.assertEqual(api.calls.count('add'), 2)
        self.assertEqual(api.calls.count('collect'), 3)
        meter.close()
        self.assertEqual(api.calls.count('close'), 1)
        meter.close()
        self.assertEqual(api.calls.count('close'), 1, 'closing twice is harmless')

    def test_values_follow_each_refresh(self):
        api = FakePdh({luid(111): 1 * MB}, {})
        meter = resources.PdhGpuMemory(api)
        self.assertEqual(meter.collect({111}).dedicated, 1 * MB)
        api.data[DEDICATED] = {luid(111): 9 * MB}
        self.assertEqual(meter.collect({111}).dedicated, 9 * MB)

    def test_a_missing_counter_object_says_so_and_is_not_retried(self):
        api = FakePdh({}, {}, fail_add=resources.PDH_CSTATUS_NO_OBJECT)
        meter = resources.PdhGpuMemory(api)
        usage = meter.collect({111})
        self.assertEqual(usage.state, resources.GPU_UNAVAILABLE)
        self.assertEqual(usage.reason, 'pdh_no_counters')
        meter.collect({111})
        self.assertEqual(api.calls.count('open'), 1, 'a machine without the counters stays so')

    def test_any_other_failure_is_unavailable_with_the_status_in_the_detail(self):
        api = FakePdh({}, {}, fail_open=0x800007D0)
        usage = resources.PdhGpuMemory(api).collect({111})
        self.assertEqual(usage.state, resources.GPU_UNAVAILABLE)
        self.assertEqual(usage.reason, 'pdh_failed')
        self.assertIn('0x800007D0', usage.detail)
        self.assertIn('PdhOpenQuery', usage.detail)

    def test_a_failing_collect_is_unavailable_this_time_and_tried_again_next_time(self):
        api = FakePdh({luid(111): 1 * MB}, {}, fail_collect=0x800007D1)
        meter = resources.PdhGpuMemory(api)
        self.assertEqual(meter.collect({111}).state, resources.GPU_UNAVAILABLE)
        api.fail_collect = None
        self.assertEqual(meter.collect({111}).state, resources.GPU_OK)

    def test_the_wrapper_has_no_windows_dll_to_load_off_windows(self):
        if sys.platform == 'win32':
            self.skipTest('the real PDH is there')
        with self.assertRaises(resources.PdhError):
            resources.PdhApi().open_query()


# -- GPU, Linux NVIDIA: NVML ---------------------------------------------------------------------

class Proc:
    def __init__(self, pid, used):
        self.pid, self.usedGpuMemory = pid, used


class FakeNvml:
    NVML_VALUE_NOT_AVAILABLE = 0xFFFFFFFFFFFFFFFF

    class NVMLError(Exception):
        pass

    def __init__(self, devices=None, init_error=None, compute_error=False):
        self.devices = devices if devices is not None else []
        self.init_error, self.compute_error = init_error, compute_error
        self.calls = []

    def nvmlInit(self):  # noqa: N802
        self.calls.append('init')
        if self.init_error:
            raise self.NVMLError(self.init_error)

    def nvmlShutdown(self):  # noqa: N802
        self.calls.append('shutdown')

    def nvmlDeviceGetCount(self):  # noqa: N802
        return len(self.devices)

    def nvmlDeviceGetHandleByIndex(self, i):  # noqa: N802
        return i

    def nvmlDeviceGetComputeRunningProcesses(self, handle):  # noqa: N802
        if self.compute_error:
            raise self.NVMLError('not supported')
        return self.devices[handle].get('compute', [])

    def nvmlDeviceGetGraphicsRunningProcesses(self, handle):  # noqa: N802
        return self.devices[handle].get('graphics', [])


class Nvml(unittest.TestCase):
    def test_used_memory_of_the_programs_pids_is_summed_over_the_devices(self):
        nvml = FakeNvml([{'compute': [Proc(111, 100 * MB), Proc(555, 9000 * MB)]},
                         {'compute': [Proc(222, 700 * MB)], 'graphics': [Proc(111, 20 * MB)]}])
        usage = resources.NvmlGpuMemory(nvml).collect({111, 222})
        self.assertEqual(usage.state, resources.GPU_OK)
        self.assertEqual(usage.dedicated, 820 * MB)
        self.assertIsNone(usage.shared, 'NVML has no shared usage: not shown, not zero')
        self.assertEqual(usage.source, 'nvml')
        self.assertEqual(usage.instances, 3)

    def test_the_per_process_figures_are_kept_and_summed_over_devices(self):
        nvml = FakeNvml([{'compute': [Proc(111, 100 * MB), Proc(555, 9000 * MB)]},
                         {'compute': [Proc(222, 700 * MB)], 'graphics': [Proc(111, 20 * MB)]}])
        usage = resources.NvmlGpuMemory(nvml).collect({111, 222})
        self.assertEqual(usage.dedicated_by_pid, {111: 120 * MB, 222: 700 * MB})
        self.assertIsNone(usage.shared_by_pid, 'NVML has no shared usage')

    def test_a_process_whose_figure_the_driver_hides_is_none_not_zero(self):
        nvml = FakeNvml([{'compute': [Proc(111, None), Proc(222, 700 * MB)]}])
        usage = resources.NvmlGpuMemory(nvml).collect({111, 222})
        self.assertEqual(usage.state, resources.GPU_OK)
        self.assertEqual(usage.dedicated_by_pid, {111: None, 222: 700 * MB})
        self.assertEqual(usage.dedicated, 700 * MB)

    def test_a_process_in_both_lists_of_a_device_counts_once(self):
        nvml = FakeNvml([{'compute': [Proc(111, 100 * MB)], 'graphics': [Proc(111, 100 * MB)]}])
        self.assertEqual(resources.NvmlGpuMemory(nvml).collect({111}).dedicated, 100 * MB)

    def test_a_program_that_is_in_no_list_is_not_using_the_gpu(self):
        nvml = FakeNvml([{'compute': [Proc(555, 9000 * MB)]}])
        usage = resources.NvmlGpuMemory(nvml).collect({111})
        self.assertEqual(usage.state, resources.GPU_UNUSED)
        self.assertEqual(usage.dedicated, 0)

    def test_the_library_is_initialised_once_and_shut_down_on_close(self):
        nvml = FakeNvml([{}])
        meter = resources.NvmlGpuMemory(nvml)
        meter.collect({111})
        meter.collect({111})
        self.assertEqual(nvml.calls, ['init'])
        meter.close()
        self.assertEqual(nvml.calls, ['init', 'shutdown'])

    def test_a_machine_without_the_nvidia_driver_is_unavailable_with_the_reason(self):
        usage = resources.NvmlGpuMemory(FakeNvml(init_error='Driver Not Loaded')).collect({111})
        self.assertEqual(usage.state, resources.GPU_UNAVAILABLE)
        self.assertEqual(usage.reason, 'nvml_init_failed')
        self.assertIn('Driver Not Loaded', usage.detail)

    def test_no_nvidia_device_is_unavailable(self):
        usage = resources.NvmlGpuMemory(FakeNvml([])).collect({111})
        self.assertEqual(usage.state, resources.GPU_UNAVAILABLE)
        self.assertEqual(usage.reason, 'nvml_no_device')

    def test_a_driver_that_hides_per_process_memory_is_unavailable_not_zero(self):
        nvml = FakeNvml([{'compute': [Proc(111, None)]}])
        usage = resources.NvmlGpuMemory(nvml).collect({111})
        self.assertEqual(usage.state, resources.GPU_UNAVAILABLE)
        self.assertEqual(usage.reason, 'nvml_no_per_process')
        nvml = FakeNvml([{'compute': [Proc(111, FakeNvml.NVML_VALUE_NOT_AVAILABLE)]}])
        self.assertEqual(resources.NvmlGpuMemory(nvml).collect({111}).reason, 'nvml_no_per_process')

    def test_the_python_package_being_absent_is_a_reason_not_a_crash(self):
        meter = resources.NvmlGpuMemory(nvml=resources.MISSING)
        usage = meter.collect({111})
        self.assertEqual(usage.state, resources.GPU_UNAVAILABLE)
        self.assertEqual(usage.reason, 'nvml_missing')

    def test_a_compute_listing_that_fails_still_reads_the_graphics_one(self):
        nvml = FakeNvml([{'graphics': [Proc(111, 4 * MB)]}], compute_error=True)
        self.assertEqual(resources.NvmlGpuMemory(nvml).collect({111}).dedicated, 4 * MB)


# -- the meter -----------------------------------------------------------------------------------

class FakeGpu:
    def __init__(self, usage):
        self.usage, self.seen, self.closed = usage, [], False

    def collect(self, pids):
        self.seen.append(set(pids))
        return self.usage

    def close(self):
        self.closed = True


class Meter(unittest.TestCase):
    def test_a_sample_has_ram_and_gpu_for_the_same_pids(self):
        usage = resources.GpuUsage(resources.GPU_OK, 5 * MB, 1 * MB, source='pdh', instances=1)
        gpu = FakeGpu(usage)
        meter = resources.ResourceMeter(pid=111, psutil_module=app_and_server(), gpu=gpu)
        snap = meter.sample()
        self.assertEqual(snap.ram.total, 1500 * MB)
        self.assertIs(snap.gpu, usage)
        self.assertEqual(gpu.seen, [{111, 222}])
        meter.close()
        self.assertTrue(gpu.closed)

    def test_without_psutil_the_ram_is_a_reason_and_the_gpu_is_still_measured(self):
        gpu = FakeGpu(resources.GpuUsage(resources.GPU_UNUSED, 0, 0))
        meter = resources.ResourceMeter(pid=111, psutil_module=resources.MISSING, gpu=gpu)
        snap = meter.sample()
        self.assertIsNone(snap.ram)
        self.assertEqual(snap.ram_reason, 'psutil_missing')
        self.assertEqual(snap.gpu.state, resources.GPU_UNUSED)
        self.assertEqual(gpu.seen, [{111}], 'only the app pid is known without psutil')

    def test_a_gpu_meter_that_raises_is_unavailable_not_fatal(self):
        class Broken:
            def collect(self, pids):
                raise OSError('boom')

            def close(self):
                pass

        meter = resources.ResourceMeter(pid=111, psutil_module=app_and_server(), gpu=Broken())
        snap = meter.sample()
        self.assertEqual(snap.gpu.state, resources.GPU_UNAVAILABLE)
        self.assertIn('boom', snap.gpu.detail)
        self.assertEqual(snap.ram.total, 1500 * MB)

    def test_the_default_gpu_meter_follows_the_platform(self):
        self.assertIsInstance(resources.default_gpu_meter('win32'), resources.PdhGpuMemory)
        self.assertIsInstance(resources.default_gpu_meter('linux'), resources.NvmlGpuMemory)
        self.assertIsInstance(resources.default_gpu_meter('darwin'), resources.NoGpuMeter)
        self.assertEqual(resources.default_gpu_meter('darwin').collect({1}).reason, 'unsupported')


if __name__ == '__main__':
    unittest.main()
