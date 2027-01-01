// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// Text from the model is bytes: a character can be split over two tokens, and over two segments. JSON needs valid
// UTF-8, so invalid bytes become U+FFFD, as the program's own decoding makes them (Python's "replace": one U+FFFD
// for each maximal part of a sequence that is not valid, Unicode 15, section 3.9, "U+FFFD Substitution of Maximal
// Subparts"). nlohmann's json.hpp does the same when it writes with error_handler_t::replace, which is how
// whisper-server writes its segments; utf8_test.cpp compares the two.
#pragma once

#include <cstddef>
#include <string>
#include <vector>

namespace engine {

struct code_point {
    std::size_t first;   // its bytes in the input: [first, first + count)
    std::size_t count;
};

// The input as valid UTF-8, and, when `points` is given, for each code point of the result the bytes of the input it
// was made of (a U+FFFD stands for the invalid bytes it replaces).
std::string valid_utf8(const std::string & in, std::vector<code_point> * points = nullptr);

// The last `limit` bytes of `text` at most, starting at the start of a UTF-8 character (patches 0037, 0039: a prompt
// keeps its end). A continuation byte is never the first byte of the result.
std::string keep_last(const std::string & text, std::size_t limit);

}  // namespace engine
