# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# evidence_decode (#224) and the whisper-server it is compared with, from one tree:
#
#   git clone --depth 1 --branch v1.9.6 https://github.com/ggml-org/whisper.cpp W
#   git -C W am <this repository>/packaging/whisper.cpp/patches/*.patch
#   cmake -S . -B B -DCMAKE_BUILD_TYPE=Release -DWCPP=W [-DKENLM=<a KenLM source tree>] [-DGGML_CUDA=ON]
#   cmake --build B --target evidence_decode whisper-server
cmake_minimum_required(VERSION 3.20)
project(decoder_evidence C CXX)
set(WCPP "" CACHE PATH "whisper.cpp v1.9.6 with packaging/whisper.cpp/patches")
set(KENLM "" CACHE PATH "KenLM's source, for the arms G and GE; empty: without them")
option(GGML_NATIVE "" OFF)
set(WHISPER_BUILD_EXAMPLES ON CACHE BOOL "")
set(WHISPER_BUILD_SERVER ON CACHE BOOL "")

add_subdirectory(${WCPP} whisper.cpp)
find_package(Threads REQUIRED)

add_executable(evidence_decode evidence_decode.cpp ${WCPP}/src/aneforge/whisper-aneforge.cpp)
target_compile_features(evidence_decode PRIVATE cxx_std_17)
target_include_directories(evidence_decode PRIVATE ${WCPP}/src ${WCPP}/include ${WCPP}/examples)
target_compile_definitions(evidence_decode PRIVATE WHISPER_VERSION="evidence_decode")
target_link_libraries(evidence_decode PRIVATE ggml Threads::Threads) # whisper.cpp is compiled in, not linked

if(KENLM)
    file(GLOB KENLM_SOURCES ${KENLM}/lm/*.cc ${KENLM}/util/*.cc ${KENLM}/util/double-conversion/*.cc)
    list(FILTER KENLM_SOURCES EXCLUDE REGEX "(main|test)\\.cc$")
    add_library(kenlm STATIC ${KENLM_SOURCES})
    target_include_directories(kenlm PUBLIC ${KENLM})
    target_compile_definitions(kenlm PUBLIC KENLM_MAX_ORDER=6)
    target_compile_options(kenlm PRIVATE -w)
    target_link_libraries(evidence_decode PRIVATE kenlm)
    target_compile_definitions(evidence_decode PRIVATE EVIDENCE_KENLM)
endif()
