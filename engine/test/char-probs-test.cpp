// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// tests/test-server-char-probs.cpp of whisper.cpp patch 0047 (#568), unchanged below this note, for the engine's copy
// of char-probs.h. Built by engine/CMakeLists.txt as whispernib-engine-char-probs-test; tests/engine_suite.py runs it.
// examples/server/char-probs.h: the field "char_probs" of whisper-server. Made tokens, no model; stands alone:
//   c++ -std=c++11 -I examples/server tests/test-server-char-probs.cpp -o t && ./t

#include "char-probs.h"

#include <cmath>
#include <cstdio>
#include <string>
#include <vector>

static int failures = 0;

static std::string show(const std::vector<float> & probs) {
    std::string out;
    for (float p : probs) {
        out += std::isnan(p) ? std::string("null ") : std::to_string(p).substr(0, 4) + " ";
    }
    return out;
}

static void expect(const char * what, const char_probs::builder & b, const std::string & text,
                   const std::vector<float> & probs) {
    std::string got_text;
    std::vector<float> got;
    b.finish(got_text, got);
    bool same = got_text == text && got.size() == probs.size();
    for (size_t i = 0; same && i < got.size(); ++i) {
        same = std::isnan(probs[i]) ? std::isnan(got[i]) : got[i] == probs[i];
    }
    if (!same) {
        ++failures;
        std::printf("FAIL %s: '%s' [%s], expected '%s' [%s]\n", what, got_text.c_str(), show(got).c_str(),
                    text.c_str(), show(probs).c_str());
    }
}

int main() {
    const std::string zhong = "\xE4\xB8\xAD";           // U+4E2D, 3 bytes
    const std::string astral = "\xF0\xA0\x80\x8B";      // U+2000B, 4 bytes
    const std::string fffd = "\xEF\xBF\xBD";

    {
        char_probs::builder b;
        expect("an empty answer", b, "", {});
    }
    {
        char_probs::builder b;
        const std::string text = zhong;
        b.add_segment(text, {{text.substr(0, 1), 0.9f}, {text.substr(1), 0.2f}});
        expect("a character over 2 tokens", b, text, {0.2f});
    }
    {
        char_probs::builder b;
        b.add_segment(astral, {{astral.substr(0, 2), 0.9f}, {astral.substr(2, 1), 0.3f}, {astral.substr(3), 0.8f}});
        expect("a character over 3 tokens", b, astral, {0.3f});
    }
    {
        char_probs::builder b;
        b.add_segment(" to do", {{" to", 0.5f}, {" do", 0.25f}});
        expect("Latin: the spaces of a token are its own", b, " to do", {0.5f, 0.5f, 0.5f, 0.25f, 0.25f, 0.25f});
    }
    {
        char_probs::builder b;
        const std::string text = "a" + zhong + zhong + "b";
        b.add_segment(text, {{"a" + zhong.substr(0, 2), 0.6f}, {zhong.substr(2) + zhong, 0.4f}, {"b", 0.7f}});
        expect("mixed, a token that ends one character and begins another", b, text, {0.6f, 0.4f, 0.4f, 0.7f});
    }
    {
        char_probs::builder b;
        b.add_segment(zhong, {{zhong, 0.5f}});
        b.add_unknown("\n");
        b.add_unknown("(speaker 1)");
        b.add_segment("x", {{"x", 0.1f}});
        b.add_unknown("\n");
        std::vector<float> probs = {0.5f, NAN};
        probs.insert(probs.end(), 11, NAN);
        probs.push_back(0.1f);
        probs.push_back(NAN);
        expect("two segments, line breaks and a speaker counted", b, zhong + "\n(speaker 1)x\n", probs);
    }
    {
        char_probs::builder b;
        b.add_segment(zhong.substr(0, 2), {{zhong.substr(0, 2), 0.5f}});
        b.add_unknown("\n");
        b.add_segment(zhong.substr(2), {{zhong.substr(2), 0.4f}});
        b.add_unknown("\n");
        expect("a character cut between two segments", b, fffd + "\n" + fffd + "\n", {0.5f, NAN, 0.4f, NAN});
    }
    {
        char_probs::builder b;
        const std::string bad = "\xE0\x80\xED\xA0\x80\xF4\x90\xC0\xFF";
        b.add_unknown(bad);
        std::string text;
        for (int i = 0; i < 9; ++i) {
            text += fffd;
        }
        expect("overlong, surrogate, beyond the last, bytes that never stand: one each", b, text,
               std::vector<float>(9, NAN));
    }
    {
        char_probs::builder b;
        b.add_segment("abc", {{"ab", 0.5f}});
        expect("a text that is not its tokens: nothing known", b, "abc", {NAN, NAN, NAN});
    }

    std::printf(failures ? "%d failed\n" : "all passed\n", failures);
    return failures ? 1 : 0;
}
