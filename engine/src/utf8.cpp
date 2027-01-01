// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
#include "utf8.h"

namespace engine {

namespace {

// the range the second byte must be in after lead byte `b`, and how many continuation bytes follow; 0: no lead byte
int expect(unsigned char b, unsigned char & low, unsigned char & high) {
    low = 0x80;
    high = 0xBF;
    if (b >= 0xC2 && b <= 0xDF) {
        return 1;
    }
    if (b >= 0xE0 && b <= 0xEF) {
        if (b == 0xE0) {
            low = 0xA0;      // no overlong form
        } else if (b == 0xED) {
            high = 0x9F;     // no surrogate
        }
        return 2;
    }
    if (b >= 0xF0 && b <= 0xF4) {
        if (b == 0xF0) {
            low = 0x90;
        } else if (b == 0xF4) {
            high = 0x8F;     // nothing above U+10FFFF
        }
        return 3;
    }
    return 0;
}

}  // namespace

std::string valid_utf8(const std::string & in, std::vector<code_point> * points) {
    static const char replacement[] = "\xEF\xBF\xBD";
    std::string out;
    out.reserve(in.size());
    const size_t n = in.size();
    size_t i = 0;
    while (i < n) {
        const unsigned char b = (unsigned char) in[i];
        if (b < 0x80) {
            out += (char) b;
            if (points) {
                points->push_back({i, 1});
            }
            ++i;
            continue;
        }
        unsigned char low, high;
        const int more = expect(b, low, high);
        size_t j = i + 1;
        int have = 0;
        while (have < more && j < n) {
            const unsigned char c = (unsigned char) in[j];
            if (c < low || c > high) {
                break;
            }
            low = 0x80;      // only the second byte has a narrower range
            high = 0xBF;
            ++j;
            ++have;
        }
        if (more > 0 && have == more) {
            out.append(in, i, j - i);
        } else {
            out += replacement;     // the lead byte and the continuation bytes that fitted
        }
        if (points) {
            points->push_back({i, j - i});
        }
        i = j;
    }
    return out;
}

std::string keep_last(const std::string & text, std::size_t limit) {
    if (text.size() <= limit) {
        return text;
    }
    size_t cut = text.size() - limit;
    while (cut < text.size() && (static_cast<unsigned char>(text[cut]) & 0xC0) == 0x80) {
        ++cut;
    }
    return text.substr(cut);
}

}  // namespace engine
