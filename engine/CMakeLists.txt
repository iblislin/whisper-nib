# Copyright 2027 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# whispernib-engine (#465), linked against a whisper.cpp tree that is already patched and built, the build of
# whisper-server beside it:
#
#   cmake -S engine -B BUILD -DWHISPER_CPP_SOURCE=<whisper.cpp> -DWHISPER_CPP_BUILD=<its build folder>
#   cmake --build BUILD
#
# It takes the libraries of that build as they are (shared: libwhisper, libggml, libggml-base, whose backends ggml
# loads at run time; static: every libggml*.a), so the engine computes with the very files that ship beside
# whisper-server. packaging/linux/build-native.sh and tools/native-sanitizers.sh build it this way.
cmake_minimum_required(VERSION 3.16)
project(whispernib-engine CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

set(WHISPER_CPP_SOURCE "" CACHE PATH "the patched whisper.cpp checkout")
set(WHISPER_CPP_BUILD "" CACHE PATH "its build folder, with libwhisper and libggml built")
if (NOT EXISTS "${WHISPER_CPP_SOURCE}/include/whisper.h" OR NOT IS_DIRECTORY "${WHISPER_CPP_BUILD}")
    message(FATAL_ERROR "give -DWHISPER_CPP_SOURCE=<patched whisper.cpp> and -DWHISPER_CPP_BUILD=<its build>")
endif()

# A build for the tests only: it reads WHISPERNIB_ENGINE_TEST_PEER_UID, which changes whom the engine lets in. Off in
# every build that ships; tools/native-sanitizers.sh turns it on, build-native.sh checks that the name is not there.
option(WHISPERNIB_ENGINE_TESTING "build the engine for tests/engine_suite.py (reads the test switches)" OFF)

find_package(Threads REQUIRED)

set(WHISPER_INCLUDES "${WHISPER_CPP_SOURCE}/include" "${WHISPER_CPP_SOURCE}/ggml/include"
    "${WHISPER_CPP_SOURCE}/examples")   # json.hpp (nlohmann, MIT), the one file taken from the example's folder

# wherever that build put them (a standalone whisper.cpp build puts them into bin/)
file(GLOB_RECURSE WHISPER_SHARED LIST_DIRECTORIES false "${WHISPER_CPP_BUILD}/libwhisper.so")
file(GLOB_RECURSE WHISPER_STATIC LIST_DIRECTORIES false "${WHISPER_CPP_BUILD}/libwhisper.a")
if (WHISPER_SHARED)
    file(GLOB_RECURSE GGML_SHARED LIST_DIRECTORIES false "${WHISPER_CPP_BUILD}/libggml.so")
    file(GLOB_RECURSE GGML_BASE_SHARED LIST_DIRECTORIES false "${WHISPER_CPP_BUILD}/libggml-base.so")
    list(LENGTH WHISPER_SHARED n1)
    list(LENGTH GGML_SHARED n2)
    list(LENGTH GGML_BASE_SHARED n3)
    if (NOT n1 EQUAL 1 OR NOT n2 EQUAL 1 OR NOT n3 EQUAL 1)
        message(FATAL_ERROR "not one each of libwhisper.so, libggml.so, libggml-base.so in ${WHISPER_CPP_BUILD}")
    endif()
    set(WHISPER_LIBS "${WHISPER_SHARED}" "${GGML_SHARED}" "${GGML_BASE_SHARED}")
    get_filename_component(WHISPER_LIB_DIR "${WHISPER_SHARED}" DIRECTORY)
elseif (WHISPER_STATIC)
    file(GLOB_RECURSE GGML_STATIC LIST_DIRECTORIES false "${WHISPER_CPP_BUILD}/libggml*.a")
    if (NOT GGML_STATIC)
        message(FATAL_ERROR "no libggml*.a in ${WHISPER_CPP_BUILD}")
    endif()
    set(WHISPER_LIBS -Wl,--start-group ${WHISPER_STATIC} ${GGML_STATIC} -Wl,--end-group ${CMAKE_DL_LIBS})
    set(WHISPER_LIB_DIR "")
else()
    message(FATAL_ERROR "neither libwhisper.so nor libwhisper.a in ${WHISPER_CPP_BUILD}")
endif()

add_executable(whispernib-engine
    src/main.cpp
    src/preview.cpp
    src/protocol.cpp
    src/recognizer.cpp
    src/transport_unix.cpp
    src/utf8.cpp)
target_include_directories(whispernib-engine PRIVATE ${WHISPER_INCLUDES})
target_link_libraries(whispernib-engine PRIVATE ${WHISPER_LIBS} Threads::Threads)
target_compile_options(whispernib-engine PRIVATE -Wall -Wextra)
if (WHISPERNIB_ENGINE_TESTING)
    target_compile_definitions(whispernib-engine PRIVATE WHISPERNIB_ENGINE_TESTING)
endif()
# beside its libraries, whatever LD_LIBRARY_PATH the program passes on (as whisper-server)
set_target_properties(whispernib-engine PROPERTIES BUILD_RPATH "${WHISPER_LIB_DIR}" INSTALL_RPATH "$ORIGIN")

# char-probs.h's own test, the one of whisper.cpp patch 0047 (tests/engine_suite.py runs it); never shipped
add_executable(whispernib-engine-char-probs-test test/char-probs-test.cpp)
target_include_directories(whispernib-engine-char-probs-test PRIVATE src)
target_compile_options(whispernib-engine-char-probs-test PRIVATE -Wall -Wextra)

# the test of utf8.cpp against the program's decoding and json.hpp's (tests/engine_suite.py); never shipped
add_executable(whispernib-engine-utf8-test src/utf8_test.cpp src/utf8.cpp)
target_include_directories(whispernib-engine-utf8-test PRIVATE ${WHISPER_INCLUDES})
target_compile_options(whispernib-engine-utf8-test PRIVATE -Wall -Wextra)
