# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""measure.py TREE: lines on stderr for each shader that ggml-vulkan compiles, each pipeline that the driver makes, and
which attention it takes (#364). For measuring only, never shipped."""
import sys

PATH = sys.argv[1] + '/ggml/src/ggml-vulkan/ggml-vulkan.cpp'
NOW = 'std::chrono::steady_clock::now()'
MS = 'std::chrono::duration<double, std::milli>(' + NOW + ' - {}).count()'

with open(PATH, encoding='utf-8', newline='') as f:
    text = f.read().replace('\r\n', '\n')


def before(mark, new, needed=True):
    """`new` in front of the only `mark`."""
    global text
    count = text.count(mark)
    if count != 1 and (needed or count):
        raise SystemExit(f'{count} times in the source, not once: {mark[:80]!r}')
    text = text.replace(mark, new + mark)


# a shader compiled at run time: only the newer ggml does it
if 'vk_compiled_shader ggml_vk_compile_variant(' in text:
    at = text.index('    vk_compiled_shader result;\n', text.index('vk_compiled_shader ggml_vk_compile_variant('))
    end = text.index('    return result;\n', at)
    said = ('    fprintf(stderr, "wn-shader %.*s%s opt=%d %.2f ms\\n", (int) std::string(data, size).find(\' \'), data, '
            'epilogue.empty() ? "" : "+epilogue", (int) optimize, ' + MS.format('wn_t0') + ');\n')
    text = text[:at] + f'    const auto wn_t0 = {NOW};\n' + text[at:end] + said + text[end:]

# a pipeline made by the driver
at = text.index('static void ggml_vk_create_pipeline_func(')
at = text.index('{\n', at) + 2
text = text[:at] + ('    struct wn_timer { std::string n; std::chrono::steady_clock::time_point t = ' + NOW + '; ~wn_timer() { '
                    'fprintf(stderr, "wn-pipeline %s %.2f ms\\n", n.c_str(), ' + MS.format('t') + '); } } wn_time{pipeline->name};\n'
                    ) + text[at:]

# which attention, and what the driver offers for it
before('    switch (path) {\n    case FA_SCALAR:\n        return get_fa_tuning_params_scalar(', r'''    {
        static std::mutex wn_m; static std::set<std::string> wn_seen;
        char wn[400];
        snprintf(wn, sizeof(wn), "wn-attention rows=%s path=%s f32acc=%d vendor=%x driver_id=%d driver=%u.%u arch=%d uma=%d coopmat1=%d coopmat2=%d 16x16f16=%d",
                 n_rows == 1 ? "1" : n_rows < 64 ? "few" : "many", path == FA_SCALAR ? "scalar" : path == FA_COOPMAT1 ? "coopmat1" : "coopmat2", (int) f32acc,
                 device->vendor_id, (int) device->driver_id, device->properties.driverVersion >> 22, device->properties.driverVersion & 0x3fffff,
                 (int) device->architecture, (int) device->uma, (int) device->coopmat1_fa_support, (int) device->coopmat2,
                 (int) device->coopmat_support_16x16x16_f16acc);
        std::lock_guard<std::mutex> wn_l(wn_m);
        if (wn_seen.insert(wn).second) { fprintf(stderr, "%s\n", wn); }
    }
''')
before('        result.flip = true;\n', '        static std::once_flag wn_f; std::call_once(wn_f, [] { fprintf(stderr, "wn-attention the new way (flip) is '
       'taken\\n"); });\n', needed=False)

text = ''.join(f'#include <{name}>\n' for name in ('chrono', 'cstdio', 'mutex', 'set', 'string')) + text
with open(PATH, 'w', encoding='utf-8', newline='\n') as f:
    f.write(text)
