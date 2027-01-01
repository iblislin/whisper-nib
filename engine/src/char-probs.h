// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// The same file as examples/server/char-probs.h of whisper.cpp patch 0047 (#568, whisper-nib-3's branch
// nib3-char-probs-568, 1b17c032), so that the engine and whisper-server give equal numbers for the same request.
// Change both together. Its test is engine/test/char-probs-test.cpp, the patch's tests/test-server-char-probs.cpp.
#pragma once

// For each character of the text of an answer, the lowest probability of the tokens that hold bytes of it: the
// field "char_probs" of /inference, on request (char_probs=true).
//
// A "character" is a Unicode code point of the text as it is sent. The bytes are the ones that
// response_format=text sends: the segments, each with its line break. Where they are not valid UTF-8 (a character
// cut at the end of a segment) the longest valid start of a sequence becomes one U+FFFD, as Unicode advises and as
// common decoders do; the text is returned in that form, so that it and the list have the same length.
//
// Needs the standard library only.

#include <cmath>
#include <cstddef>
#include <string>
#include <vector>

namespace char_probs {

struct token {
    std::string bytes;
    float       p;
};

class builder {
public:
    // bytes of the text that no token wrote (a speaker's name, a line break)
    void add_unknown(const std::string & bytes) {
        text_ += bytes;
        p_.insert(p_.end(), bytes.size(), NAN);
    }

    // a segment's text and its tokens, without the special ones. Nothing is known about a segment whose text is
    // not its tokens' bytes one behind the other
    void add_segment(const std::string & segment, const std::vector<token> & tokens) {
        std::string joined;
        std::vector<float> p;
        for (const auto & t : tokens) {
            joined += t.bytes;
            p.insert(p.end(), t.bytes.size(), t.p);
        }
        if (joined != segment) {
            add_unknown(segment);
            return;
        }
        text_ += segment;
        p_.insert(p_.end(), p.begin(), p.end());
    }

    // `text`: the text as valid UTF-8; `probs`: one value for each of its code points, NaN where unknown
    // (nlohmann::json writes NaN as null)
    void finish(std::string & text, std::vector<float> & probs) const {
        text.clear();
        probs.clear();
        for (size_t i = 0; i < text_.size();) {
            bool valid = false;
            const size_t n = sequence(i, valid);
            if (valid) {
                text.append(text_, i, n);
            } else {
                text += "\xEF\xBF\xBD";
            }
            float lowest = NAN;
            for (size_t k = i; k < i + n; ++k) {
                if (!std::isnan(p_[k]) && !(lowest <= p_[k])) {
                    lowest = p_[k];
                }
            }
            probs.push_back(lowest);
            i += n;
        }
    }

private:
    // the number of bytes of the character at `i`; when it is not valid, of the longest valid start (at least 1)
    size_t sequence(size_t i, bool & valid) const {
        const auto byte = [this](size_t k) { return static_cast<unsigned char>(text_[k]); };
        const unsigned char first = byte(i);
        size_t length = 0;
        unsigned char low = 0x80, high = 0xBF;          // of the second byte
        valid = first < 0x80;
        if (valid) {
            return 1;
        }
        if (first >= 0xC2 && first <= 0xDF) {
            length = 2;
        } else if (first >= 0xE0 && first <= 0xEF) {
            length = 3;
            low  = first == 0xE0 ? 0xA0 : low;          // overlong
            high = first == 0xED ? 0x9F : high;         // a surrogate
        } else if (first >= 0xF0 && first <= 0xF4) {
            length = 4;
            low  = first == 0xF0 ? 0x90 : low;
            high = first == 0xF4 ? 0x8F : high;         // beyond U+10FFFF
        } else {
            return 1;
        }
        size_t n = 1;
        for (; n < length && i + n < text_.size(); ++n) {
            const unsigned char next = byte(i + n);
            if (next < (n == 1 ? low : 0x80) || next > (n == 1 ? high : 0xBF)) {
                break;
            }
        }
        valid = n == length;
        return n;
    }

    std::string        text_;
    std::vector<float> p_;      // one for each byte of text_, NaN where unknown
};

} // namespace char_probs
