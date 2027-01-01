// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// For tests/engine_suite.py: one line of hex bytes in, one line out with three fields separated by spaces: the hex of
// valid_utf8(), the hex of what json.hpp writes for the same bytes with error_handler_t::replace (unescaped), and
// the code points' byte spans as first:count,... An empty input line is written as "-".
// A line "cut N HEX" answers the hex of keep_last(bytes, N).
#include "utf8.h"

#include "json.hpp"

#include <cstdio>
#include <iostream>
#include <string>

namespace {

std::string hex(const std::string & s) {
    static const char digits[] = "0123456789abcdef";
    std::string out;
    for (unsigned char c : s) {
        out += digits[c >> 4];
        out += digits[c & 15];
    }
    return out.empty() ? "-" : out;
}

std::string unhex(const std::string & s) {
    std::string out;
    for (size_t i = 0; i + 1 < s.size(); i += 2) {
        out += (char) std::stoi(s.substr(i, 2), nullptr, 16);
    }
    return out;
}

}  // namespace

int main() {
    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.compare(0, 4, "cut ") == 0) {
            const size_t space = line.find(' ', 4);
            const size_t limit = std::stoul(line.substr(4, space - 4));
            const std::string rest = line.substr(space + 1);
            std::cout << hex(engine::keep_last(rest == "-" ? std::string() : unhex(rest), limit)) << '\n';
            continue;
        }
        const std::string in = line == "-" ? std::string() : unhex(line);
        std::vector<engine::code_point> points;
        const std::string ours = engine::valid_utf8(in, &points);
        // json.hpp writes a string with the quotes around it; non-ASCII stays as it is (ensure_ascii false)
        const std::string dumped = nlohmann::json(in).dump(-1, ' ', false, nlohmann::json::error_handler_t::replace);
        const std::string theirs = nlohmann::json::parse(dumped).get<std::string>();
        std::string spans;
        for (const auto & p : points) {
            spans += (spans.empty() ? "" : ",") + std::to_string(p.first) + ":" + std::to_string(p.count);
        }
        std::cout << hex(ours) << ' ' << hex(theirs) << ' ' << (spans.empty() ? "-" : spans) << '\n';
    }
    return 0;
}
