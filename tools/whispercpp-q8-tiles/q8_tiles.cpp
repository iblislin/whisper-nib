// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// Does the tile kernel for q8_0 weights give the same bits as the old way? (#366, the patch "ggml-cpu : multiply q8_0
// weights in tiles, with the same bits")
//
//     q8_tiles LIBRARY    one processor variant, e.g. libggml-cpu-haswell.so
//     q8_tiles --linked   the one that is linked into this program (tools/native-sanitizers.sh), with fewer rows
//
// The same products are computed twice by the same library: as the program computes them, and with ggml's own switch for the
// reference way (ggml_backend_cpu_set_use_ref), which passes the tiles by. One line on stdout:
//     same|different|not-here  products  different-products
// Exit 0 same, 1 different, 2 a fault, 77 this processor cannot run the variant.
//
// It cannot tell WHETHER the tiles were used: tools/whispercpp_q8_tiles.py reads that from the library.
#include "ggml.h"
#include "ggml-backend.h"
#include "ggml-cpu.h"

#include <cstdio>
#include <cstring>
#include <random>
#include <vector>

typedef void (*set_use_ref_t)(ggml_backend_t, bool);

static ggml_backend_reg_t linked_processor() {
    ggml_backend_dev_t cpu = ggml_backend_dev_by_type(GGML_BACKEND_DEVICE_TYPE_CPU);
    return cpu ? ggml_backend_dev_backend_reg(cpu) : nullptr;
}

int main(int argc, char ** argv) {
    if (argc != 2) {
        fprintf(stderr, "usage: q8_tiles LIBRARY | --linked\n");
        return 2;
    }
    const bool linked = !strcmp(argv[1], "--linked");
    // the loader asks the library for its score first: a variant that this processor cannot run is refused
    ggml_backend_reg_t reg = linked ? linked_processor() : ggml_backend_load(argv[1]);
    if (!reg) {
        printf("not-here 0 0\n");
        return 77;
    }
    ggml_backend_t cpu = ggml_backend_dev_init(ggml_backend_reg_dev_get(reg, 0), nullptr);
    auto set_threads = (ggml_backend_set_n_threads_t) ggml_backend_reg_get_proc_address(reg, "ggml_backend_set_n_threads");
    auto set_use_ref = (set_use_ref_t) ggml_backend_reg_get_proc_address(reg, "ggml_backend_cpu_set_use_ref");
    if (!cpu || !set_threads || !set_use_ref) {
        fprintf(stderr, "the library has no switch for the reference way\n");
        return 2;
    }

    int products = 0, different = 0;
    for (int width : { 32, 64, 1280, 5120 }) {
        for (int rows : { 1, 2, 3, 4, 5, linked ? 129 : 1281 }) {
            for (int columns : { 1, 2, 3, 4, 5, 7, 8, 15, 16, 17, 31, 32, 33, 47, 77, 129, 130, 1500 }) {
                ggml_context * ctx = ggml_init({ 1 << 20, nullptr, true });
                ggml_tensor * weights = ggml_new_tensor_2d(ctx, GGML_TYPE_Q8_0, width, rows);
                ggml_tensor * input   = ggml_new_tensor_2d(ctx, GGML_TYPE_F32, width, columns);
                ggml_tensor * output  = ggml_mul_mat(ctx, weights, input);
                ggml_cgraph * graph   = ggml_new_graph(ctx);
                ggml_build_forward_expand(graph, output);
                ggml_backend_buffer_t buffer = ggml_backend_alloc_ctx_tensors(ctx, cpu);

                std::mt19937 random(width + 7*rows + 31*columns);
                std::normal_distribution<float> normal;
                std::vector<float> values(ggml_nelements(weights));
                for (float & x : values) { x = normal(random); }
                std::vector<char> packed(ggml_nbytes(weights));
                ggml_quantize_chunk(GGML_TYPE_Q8_0, values.data(), packed.data(), 0, rows, width, nullptr);
                ggml_backend_tensor_set(weights, packed.data(), 0, packed.size());
                values.resize(ggml_nelements(input));
                for (float & x : values) { x = normal(random); }
                ggml_backend_tensor_set(input, values.data(), 0, ggml_nbytes(input));

                std::vector<char> want(ggml_nbytes(output)), got(want.size());
                set_threads(cpu, 1);
                set_use_ref(cpu, true);
                if (ggml_backend_graph_compute(cpu, graph) != GGML_STATUS_SUCCESS) { return 2; }
                ggml_backend_tensor_get(output, want.data(), 0, want.size());
                set_use_ref(cpu, false);
                for (int threads : { 1, 3, 8 }) {
                    set_threads(cpu, threads);
                    memset(got.data(), 0xff, got.size());
                    if (ggml_backend_graph_compute(cpu, graph) != GGML_STATUS_SUCCESS) { return 2; }
                    ggml_backend_tensor_get(output, got.data(), 0, got.size());
                    products++;
                    different += memcmp(want.data(), got.data(), got.size()) != 0;
                }
                ggml_backend_buffer_free(buffer);
                ggml_free(ctx);
            }
        }
    }
    ggml_backend_free(cpu);
    printf("%s %d %d\n", different ? "different" : "same", products, different);
    return different ? 1 : 0;
}
