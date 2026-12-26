// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// #224: what the decoder hook decides, without whisper.cpp in it, so that it is tested with a made-up vocabulary
// (evidence_hook_test.cpp). evidence_decode.cpp calls it from `logits_filter_callback`.
//
// The evidence is TEXT: pairs "A was written, B was meant" with a weight. At each step it is mapped to the model's
// tokens by comparing bytes, so a character that is cut into several tokens, or a token of several characters, needs
// no case of its own.
//
// THE GATE. The best token goes on with A (or begins it), another token goes on with B (or begins it), and that one is
// less than G behind in the model's own log probability. A token that fits both A and B decides nothing yet.
//
// GIVING BACK. A word that is begun with a bonus carries it as a CREDIT. The path keeps the credit while it goes on
// with the word and for good when the word is complete; a token that leaves the word loses all of it. This cannot be
// said in logits alone: whisper.cpp makes them sum to one again, so "every token that leaves gets less" is undone by
// the normalisation when leaving is what the model wants. `apply` therefore returns the SHIFT that has to be added to
// the path's sum of log probabilities. With it every score is exactly
//     the model's own log probability + what `plan` adds - the credit that was open,
// and a token that nothing was said about keeps the model's own number.
#pragma once

#include <algorithm>
#include <cmath>
#include <functional>
#include <map>
#include <string>
#include <utility>
#include <vector>

namespace evidence {

// ---- text ---------------------------------------------------------------------------------------------------------

inline bool alnum(unsigned char c) {
    return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
}

inline int utf8_length(unsigned char lead) {
    return lead < 0x80 ? 1 : lead >= 0xF0 ? 4 : lead >= 0xE0 ? 3 : lead >= 0xC0 ? 2 : 0;
}

// how many bytes at the end of `s` are the beginning of a character that is not complete
inline size_t open_bytes(const std::string & s) {
    for (size_t back = 1; back <= 3 && back <= s.size(); ++back) {
        const unsigned char c = s[s.size() - back];
        if ((c & 0xC0) == 0x80) { continue; }
        return (size_t) utf8_length(c) > back ? back : 0;
    }
    return 0;
}

// the whole characters of `s`; stops at a byte that begins none, and at a character that is cut
inline std::vector<std::string> characters(const std::string & s) {
    std::vector<std::string> out;
    for (size_t i = 0; i < s.size();) {
        const size_t n = utf8_length(s[i]);
        if (n == 0 || i + n > s.size()) { break; }
        out.push_back(s.substr(i, n));
        i += n;
    }
    return out;
}

inline unsigned code_point(const std::string & c) {
    const auto b = [&](int i) { return (unsigned) (unsigned char) c[i]; };
    switch (c.size()) {
        case 1:  return b(0);
        case 2:  return (b(0) & 0x1F) << 6 | (b(1) & 0x3F);
        case 3:  return (b(0) & 0x0F) << 12 | (b(1) & 0x3F) << 6 | (b(2) & 0x3F);
        default: return (b(0) & 0x07) << 18 | (b(1) & 0x3F) << 12 | (b(2) & 0x3F) << 6 | (b(3) & 0x3F);
    }
}

// homophone_candidates.is_han
inline bool is_han(const std::string & c) {
    const unsigned p = code_point(c);
    return (p >= 0x4E00 && p <= 0x9FFF) || (p >= 0x3400 && p <= 0x4DBF) || (p >= 0xF900 && p <= 0xFAFF);
}

// The units of the character n-gram: homophone_candidates.ngram_tokens without the pause marks, and only what stands
// after the last end of a sentence (homophone_candidates.SENTENCE_END), for the n-gram was trained on sentences.
inline std::vector<std::string> ngram_units(const std::string & text) {
    std::vector<std::string> out;
    char run = 0; // 'a' in a run of letters, '0' in a run of digits
    for (const std::string & c : characters(text)) {
        const unsigned char b = c[0];
        const char kind = c.size() > 1 || !alnum(b) ? 0 : b <= '9' ? '0' : 'a';
        if (kind == 'a') {
            if (run != 'a') { out.push_back(""); }
            out.back() += (char) (b | 0x20);
        } else if (kind == '0') {
            if (run != '0') { out.push_back("<num>"); }
        } else if (is_han(c)) {
            out.push_back(c);
        } else if (c == "。" || c == "！" || c == "？" || c == "!" || c == "?" || c == "\n") {
            out.clear();
        }
        run = kind;
    }
    return out;
}

// ---- the n-gram ---------------------------------------------------------------------------------------------------

struct Ngram {
    virtual ~Ngram() = default;
    // ln P(units | the text before): `before` as ngram_units gives it, from the beginning of the sentence
    virtual double ln_p(const std::vector<std::string> & before, const std::vector<std::string> & units) const = 0;
};

struct Contest {
    bool   held  = false; // both sides hold a Chinese character at the first place where they differ
    bool   same  = false; // no difference as far as both go: the same candidate text
    double ratio = 0;     // ln P(candidate) - ln P(best), from the text before alone
};

// The two tokens are compared from the first character in which they differ, on as many characters as both hold whole.
inline Contest contest(const Ngram * ngram, const std::string & before, const std::string & best, const std::string & other) {
    const size_t open = open_bytes(before);
    const std::string head = before.substr(0, before.size() - open), begun = before.substr(before.size() - open);
    auto side = [&](const std::string & t) {
        const std::string s = begun + t;
        return characters(s[0] == ' ' ? s.substr(1) : s);
    };
    const auto a = side(best), b = side(other);
    size_t from = 0;
    while (from < a.size() && from < b.size() && a[from] == b[from]) { ++from; }
    Contest out;
    if (from == std::min(a.size(), b.size())) {
        out.same = from > 0;
        return out;
    }
    size_t to = from;
    while (to < a.size() && to < b.size() && is_han(a[to]) && is_han(b[to])) { ++to; }
    out.held = to > from;
    if (!out.held || !ngram) { return out; }
    std::string known = head;
    for (size_t i = 0; i < from; ++i) { known += a[i]; }
    const auto context = ngram_units(known);
    out.ratio = ngram->ln_p(context, { b.begin() + from, b.begin() + to }) - ngram->ln_p(context, { a.begin() + from, a.begin() + to });
    return out;
}

// ---- what a bonus is worth ----------------------------------------------------------------------------------------

struct Candidate {
    const std::string & before; // all text of the recording before this place
    const std::string & best;   // the text of the best token
    const std::string & text;   // the text of this token
    double gap;                 // how far it is behind the best one, in the model's own log probability
    double weight;              // of the pair (0: none)
    double ngram;               // Contest::ratio (0: none)
};

struct Piece {
    double to_candidate = 0;
    double to_best      = 0;
};

// The arms N, E, G and GE are Rule with its settings. C, T and M of the public twin (#229) are a class derived from it:
// `word` is given back when the path leaves the word, `piece` belongs to the token alone.
struct Rule {
    double gap         = 1.5;           // G
    double beta        = 0;             // of the pairs; 0: arm without them
    double beta_ngram  = 0;             // 0: arm without the n-gram
    double ngram_least = std::log(100.0);
    double ngram_most  = 5;
    // When the n-gram agrees with the best token: false adds the bonus to it, as the rule of #224 says. It then moves
    // away from ALL others, also from one that the n-gram holds nearly as likely. true takes the bonus from the loser,
    // so that only the two that were compared move against each other.
    bool from_loser    = false;

    virtual ~Rule() = default;
    virtual double word(const Candidate & c) const { return beta*c.weight; }
    virtual Piece piece(const Candidate & c) const {
        Piece out;
        if (beta_ngram > 0 && std::fabs(c.ngram) >= ngram_least) {
            const double bonus = beta_ngram*std::min(std::fabs(c.ngram), ngram_most);
            if (c.ngram > 0) { out.to_candidate = bonus; } else if (from_loser) { out.to_candidate = -bonus; } else { out.to_best = bonus; }
        }
        return out;
    }
    virtual bool wants_pieces() const { return beta_ngram > 0; }
};

// ---- the vocabulary -----------------------------------------------------------------------------------------------

class Vocabulary {
public:
    explicit Vocabulary(std::vector<std::string> texts) : texts_(std::move(texts)) {
        for (int i = 0; i < (int) texts_.size(); ++i) {
            if (!texts_[i].empty()) { sorted_.push_back(i); }
            starts_alnum_.push_back(!texts_[i].empty() && alnum(texts_[i][0]));
        }
        std::sort(sorted_.begin(), sorted_.end(), [&](int a, int b) { return texts_[a] != texts_[b] ? texts_[a] < texts_[b] : a < b; });
    }
    int size() const { return (int) texts_.size(); }
    const std::string & text(int id) const { return texts_[id]; }
    bool starts_alnum(int id) const { return id < size() && starts_alnum_[id]; }

    // the tokens that go on with `rest`: a beginning of it, or all of it and more
    std::vector<int> fitting(const std::string & rest) const {
        std::vector<int> out;
        const auto low = [&](const std::string & s) {
            return std::lower_bound(sorted_.begin(), sorted_.end(), s, [&](int id, const std::string & v) { return texts_[id] < v; });
        };
        for (size_t n = 1; n < rest.size(); ++n) {
            const std::string head = rest.substr(0, n);
            for (auto it = low(head); it != sorted_.end() && texts_[*it] == head; ++it) { out.push_back(*it); }
        }
        for (auto it = low(rest); it != sorted_.end() && texts_[*it].compare(0, rest.size(), rest) == 0; ++it) { out.push_back(*it); }
        return out;
    }

private:
    std::vector<std::string> texts_;
    std::vector<int>  sorted_;
    std::vector<char> starts_alnum_;
};

// Both without a branch for each token: this runs over 50,000 of them at every step of every path.
inline float highest(const float * x, int n) {
    constexpr int W = 16;
    float m[W];
    std::fill(m, m + W, -INFINITY);
    int i = 0;
    for (; i + W <= n; i += W) {
        for (int k = 0; k < W; ++k) { m[k] = x[i + k] > m[k] ? x[i + k] : m[k]; }
    }
    for (; i < n; ++i) { m[0] = x[i] > m[0] ? x[i] : m[0]; }
    return *std::max_element(m, m + W);
}

inline std::vector<int> closer_than(const float * x, int n, float top, double gap, double scale) {
    std::vector<int> out;
    for (int i = 0; i < n; i += 64) {
        const int to = std::min(i + 64, n);
        if (!((double) (top - highest(x + i, to - i))*scale < gap)) { continue; }
        for (int k = i; k < to; ++k) {
            if ((double) (top - x[k])*scale < gap) { out.push_back(k); }
        }
    }
    return out;
}

// ---- the plan of one step -----------------------------------------------------------------------------------------

struct Pair {
    std::string from; // A
    std::string to;   // B
    double weight = 0;
};

struct Live { // a word that was begun with a bonus
    std::string word;
    size_t matched = 0; // bytes; all of them: a word in Latin letters whose end is not sure yet
    double credit  = 0;
};

struct Next {
    double settled = 0;     // stays with the path
    std::vector<Live> live; // the largest credit counts, not their sum
    double open() const {
        double most = 0;
        for (const Live & l : live) { most = std::max(most, l.credit); }
        return most;
    }
};

struct Seen { // for the trace
    int id;
    double gap, weight, ngram, bonus;
    bool best;
};

struct Plan {
    double open = 0;           // the credit that every token loses that does not keep it
    double kept = 0;           // what a token gets that ends a word in Latin letters (all but letters and digits)
    std::map<int, Next> next;  // tokens that keep, get or finish a word
    std::map<int, double> piece;
    std::vector<Seen> seen;
    int best = -1;
    bool gate = false;         // two candidates were compared
    bool idle() const { return open == 0 && next.empty() && piece.empty(); }
};

// Does token `t` go on with `rest`? `word`: a word in Latin letters is not finished by a token that goes on with letters.
inline bool fits(const std::string & t, const std::string & rest) {
    if (t.empty() || rest.empty()) { return false; }
    if (t.size() <= rest.size()) { return rest.compare(0, t.size(), t) == 0; }
    return t.compare(0, rest.size(), rest) == 0 && !(alnum(rest.back()) && alnum(t[rest.size()]));
}

// `before`: all text so far; `run`: where the text after the last time stamp begins in it (a word does not go over one).
// `logits`: with every token taken out that the decoder will take out; `scale`: the temperature, 1 when it is 0;
// `text_allowed`: false when a time stamp comes next in any case; `end`: the logit of the end of the text.
inline Plan plan(const Vocabulary & vocab, const std::vector<Pair> & pairs, const Rule & rule, const Ngram * ngram,
                 const std::string & before, size_t run, const std::vector<Live> & live,
                 const float * logits, double scale, bool text_allowed, float end) {
    Plan out;
    for (const Live & l : live) {
        out.open = std::max(out.open, l.credit);
        if (l.matched == l.word.size()) { out.kept = std::max(out.kept, l.credit); }
    }
    if (!text_allowed) { return out; }

    const float top = highest(logits, vocab.size());
    if (top == -INFINITY) { return out; }
    out.best = (int) (std::find(logits, logits + vocab.size(), top) - logits);
    const bool text_is_best = top >= end;
    const double reference = std::max(top, end);
    const std::string & best = vocab.text(out.best);
    const auto gap_of = [&](int id) { return (reference - logits[id])*scale; };

    // the word goes on with `id`, of which `matched` bytes are the word's
    const auto go_on = [&](int id, const std::string & word, size_t matched, double credit) {
        Next & n = out.next[id];
        matched = std::min(matched, word.size());
        if (matched == word.size()) {
            const std::string & t = vocab.text(id);
            const bool ends_here = before.size() + t.size() >= word.size() &&
                (before + t).compare(before.size() + t.size() - word.size(), word.size(), word) == 0;
            if (!alnum(word.back()) || !ends_here) {
                n.settled = std::max(n.settled, credit);
                return;
            }
        }
        for (Live & l : n.live) {
            if (l.word == word && l.matched == matched) { l.credit = std::max(l.credit, credit); return; }
        }
        n.live.push_back({ word, matched, credit });
    };

    for (const Live & l : live) {
        const std::string rest = l.word.substr(l.matched);
        if (rest.empty()) { continue; }
        double weight = 0;
        for (const Pair & p : pairs) {
            if (p.to == l.word) { weight = std::max(weight, p.weight); }
        }
        for (const int id : vocab.fitting(rest)) {
            if (!fits(vocab.text(id), rest) || logits[id] == -INFINITY) { continue; }
            const double gap = gap_of(id);
            const double more = gap < rule.gap ? rule.word({ before, best, vocab.text(id), gap, weight, 0 }) : 0;
            go_on(id, l.word, l.matched + vocab.text(id).size(), l.credit + more/scale);
            if (more > 0) { out.seen.push_back({ id, gap, weight, 0, more, id == out.best }); }
        }
    }

    if (text_is_best) {
        std::vector<int> found;
        bool looked = false;
        const auto close = [&]() -> const std::vector<int> & { // the other tokens within G, when somebody asks
            if (!looked) {
                found = closer_than(logits, vocab.size(), top, rule.gap, scale);
                found.erase(std::remove(found.begin(), found.end(), out.best), found.end());
                looked = true;
            }
            return found;
        };
        std::map<int, double> weights;
        const std::string here = before.substr(run);
        const bool whole = open_bytes(here) == 0;
        for (const Pair & p : pairs) {
            for (size_t n = 0; n < p.from.size() && n < p.to.size(); ++n) {
                if (n > 0 && p.from[n - 1] != p.to[n - 1]) { break; }
                if (n == 0 ? !whole : here.size() < n || here.compare(here.size() - n, n, p.from, 0, n) != 0) { continue; }
                const bool in_word = here.size() > n && alnum(here[here.size() - n - 1]);
                const std::string a = p.from.substr(n), b = p.to.substr(n);
                // the token without the space that a new word may bring; false: it would begin in the middle of a word
                const auto cut = [&](const std::string & t, const std::string & word, std::string & s) {
                    const bool space = n == 0 && t.size() > 1 && t[0] == ' ';
                    s = space ? t.substr(1) : t;
                    return space || !in_word || !alnum(word[0]);
                };
                std::string s;
                if (!cut(best, p.from, s) || !fits(s, a) || fits(s, b)) { continue; }
                for (const int id : close()) {
                    if (!cut(vocab.text(id), p.to, s) || !fits(s, b) || fits(s, a)) { continue; }
                    const double gap = gap_of(id), more = rule.word({ before, best, vocab.text(id), gap, p.weight, 0 });
                    out.gate = true;
                    weights[id] = std::max(weights[id], p.weight);
                    if (more > 0) { go_on(id, p.to, n + s.size(), more/scale); }
                    out.seen.push_back({ id, gap, p.weight, 0, more, false });
                }
            }
        }
        if (rule.wants_pieces()) {
            double to_best = 0;
            std::vector<int> as_best;
            for (const int id : close()) {
                const Contest c = contest(ngram, before, best, vocab.text(id));
                if (c.same) { as_best.push_back(id); continue; }
                const double weight = weights.count(id) ? weights[id] : 0;
                if (!c.held && weight == 0) { continue; }
                const double gap = gap_of(id);
                const Piece got = rule.piece({ before, best, vocab.text(id), gap, weight, c.ratio });
                out.gate = true;
                if (got.to_candidate != 0) { out.piece[id] += got.to_candidate/scale; }
                to_best = std::max(to_best, got.to_best);
                out.seen.push_back({ id, gap, weight, c.ratio, got.to_candidate, false });
            }
            if (to_best > 0) {
                as_best.push_back(out.best);
                for (const int id : as_best) { out.piece[id] += to_best/scale; }
                out.seen.push_back({ out.best, 0, 0, 0, to_best, true });
            }
        }
    }

    // a word that ends here and one that goes on share the credit, they do not add up
    for (auto & at : out.next) {
        Next & n = at.second;
        if (!vocab.starts_alnum(at.first)) { n.settled = std::max(n.settled, out.kept); }
        for (Live & l : n.live) { l.credit = std::max(0.0, l.credit - n.settled); }
        n.live.erase(std::remove_if(n.live.begin(), n.live.end(), [](const Live & l) { return l.credit <= 0; }), n.live.end());
    }
    return out;
}

// What token `id` gets on top of the model's own number; `open` is taken off again by the shift.
inline double added(const Plan & p, const Vocabulary & vocab, int id) {
    const auto n = p.next.find(id);
    const auto c = p.piece.find(id);
    const double word = n != p.next.end() ? n->second.settled + n->second.open() : vocab.starts_alnum(id) ? 0 : p.kept;
    return word + (c != p.piece.end() ? c->second : 0);
}

inline double log_sum_exp(const float * x, int n) {
    const float top = *std::max_element(x, x + n);
    if (top == -INFINITY) { return -INFINITY; }
    double sum = 0;
    for (int i = 0; i < n; ++i) {
        if (x[i] > top - 40) { sum += std::exp((double) x[i] - top); }
    }
    return std::log(sum) + top;
}

// Writes the plan into the logits. Returns the shift for the path's sum of log probabilities.
inline double apply(const Plan & p, const Vocabulary & vocab, float * logits, int n_logits) {
    if (p.idle()) { return 0; }
    if (p.next.empty() && p.piece.empty() && p.kept == 0) { return -p.open; }
    const double was = log_sum_exp(logits, n_logits);
    if (p.kept != 0) {
        for (int i = 0; i < n_logits; ++i) { logits[i] += (float) added(p, vocab, i); }
    } else {
        for (const auto & at : p.next)  { logits[at.first] += (float) added(p, vocab, at.first); }
        for (const auto & at : p.piece) { if (!p.next.count(at.first)) { logits[at.first] += (float) at.second; } }
    }
    return log_sum_exp(logits, n_logits) - was - p.open;
}

} // namespace evidence
