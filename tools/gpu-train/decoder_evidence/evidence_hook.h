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
#include <cstdint>
#include <map>
#include <string>
#include <unordered_map>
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

// A unit of the n-grams: one Chinese character, one word in Latin letters (small), `<num>` for a number.
struct Unit {
    std::string text;
    bool latin = false;
    bool open  = false; // a word in Latin letters at the very end: letters may still follow
    bool operator==(const Unit & o) const { return text == o.text && open == o.open; }
};

// homophone_candidates.ngram_tokens without the pause marks. `last`: only what stands after the last end of a sentence
// (homophone_candidates.SENTENCE_END); else only what stands before the first one.
inline std::vector<Unit> units_of(const std::string & text, bool last) {
    std::vector<Unit> out;
    char run = 0; // 'a' in a run of letters, '0' in a run of digits
    size_t at = 0;
    for (const std::string & c : characters(text)) {
        const unsigned char b = c[0];
        const char kind = c.size() > 1 || !alnum(b) ? 0 : b <= '9' ? '0' : 'a';
        if (kind == 'a') {
            if (run != 'a') { out.push_back({ "", true, false }); }
            out.back().text += (char) (b | 0x20);
        } else if (kind == '0') {
            if (run != '0') { out.push_back({ "<num>", false, false }); }
        } else if (is_han(c)) {
            out.push_back({ c, false, false });
        } else if (c == "。" || c == "！" || c == "？" || c == "!" || c == "?" || c == "\n") {
            if (!last) { return out; }
            out.clear();
        }
        run = kind;
        at += c.size();
    }
    if (run == 'a' && at == text.size()) { out.back().open = true; }
    return out;
}

inline std::vector<std::string> ngram_units(const std::string & text) {
    std::vector<std::string> out;
    for (const Unit & u : units_of(text, true)) { out.push_back(u.text); }
    return out;
}

// ---- the n-gram ---------------------------------------------------------------------------------------------------

struct Ngram {
    virtual ~Ngram() = default;
    // ln P(units | the text before): `before` as ngram_units gives it, from the beginning of the sentence
    virtual double ln_p(const std::vector<std::string> & before, const std::vector<std::string> & units) const = 0;
};

// How likely some units are after the text before. The arms G, P and GP differ in this alone.
struct Likelihood {
    virtual ~Likelihood() = default;
    virtual bool knows_latin() const = 0;
    // ln P(units | before). `latin`: one of the two sides of the comparison has Latin letters
    virtual double ln_p(const std::vector<std::string> & before, const std::vector<Unit> & units, bool latin) const = 0;
};

struct General : Likelihood { // the general n-gram: it knows whole words only, so nothing about Latin letters
    const Ngram & ngram;
    explicit General(const Ngram & n) : ngram(n) {}
    bool knows_latin() const override { return false; }
    double ln_p(const std::vector<std::string> & before, const std::vector<Unit> & units, bool) const override {
        std::vector<std::string> texts;
        for (const Unit & u : units) { texts.push_back(u.text); }
        return ngram.ln_p(before, texts);
    }
};

struct Contest {
    bool   held  = false; // the two were compared
    bool   same  = false; // no difference as far as both go: the same candidate text
    double ratio = 0;     // ln P(candidate) - ln P(best), from the text before alone
};

// The tokens of one place against the best one, from the first place where they differ. Two ways:
// - the general n-gram alone (G): on as many Chinese characters as both hold there, nothing else;
// - with the user's own (P, GP): on as many units as both have. A word in Latin letters that `before` has begun belongs to
//   both sides, as a character that is not complete does in both ways.
class Contests {
public:
    Contests(const Likelihood * likelihood, const std::string & before, const std::string & best)
        : likelihood_(likelihood), in_units_(likelihood && likelihood->knows_latin()) {
        size_t begun = open_bytes(before);
        if (begun == 0 && in_units_) {
            const auto letter = [](char c) { return alnum(c) && c > '9'; };
            while (begun < before.size() && letter(before[before.size() - 1 - begun])) { ++begun; }
        }
        begun_ = before.substr(before.size() - begun);
        before_ = before.substr(0, before.size() - begun);
        head_   = ngram_units(before_);
        best_  = characters(side(best));
        units_ = in_units_ ? units_of(side(best), false) : std::vector<Unit>();
        shared_ = characters(begun_).size();
    }

    Contest with(const std::string & other) const {
        Contest out;
        const auto text = characters(side(other));
        size_t n = 0;
        while (n < best_.size() && n < text.size() && best_[n] == text[n]) { ++n; }
        if (n == std::min(best_.size(), text.size())) {
            out.same = n > shared_; // what `before` has begun is no text of the token
            return out;
        }
        std::vector<std::string> before = head_;
        std::vector<Unit> a, b;
        bool latin = false;
        if (in_units_) {
            const auto units = units_of(side(other), false);
            const size_t to = std::min(units_.size(), units.size());
            size_t from = 0;
            while (from < to && units_[from] == units[from]) { before.push_back(units_[from++].text); }
            a.assign(units_.begin() + from, units_.begin() + to);
            b.assign(units.begin() + from, units.begin() + to);
            for (size_t i = 0; i < a.size(); ++i) { latin = latin || a[i].latin || b[i].latin; }
        } else {
            for (size_t i = n; i < best_.size() && i < text.size() && is_han(best_[i]) && is_han(text[i]); ++i) {
                a.push_back({ best_[i], false, false });
                b.push_back({ text[i], false, false });
            }
        }
        out.held = !a.empty();
        if (!out.held || !likelihood_) { return out; }
        if (!in_units_ && n > 0) { // the characters that both have may end a sentence or go on with a word
            std::string known = before_;
            for (size_t i = 0; i < n; ++i) { known += best_[i]; }
            before = ngram_units(known);
        }
        out.ratio = likelihood_->ln_p(before, b, latin) - likelihood_->ln_p(before, a, latin);
        return out;
    }

private:
    std::string side(const std::string & token) const {
        const std::string s = begun_ + token;
        return (begun_.empty() || !in_units_) && s[0] == ' ' ? s.substr(1) : s;
    }
    const Likelihood * likelihood_;
    bool in_units_;
    size_t shared_ = 0; // characters of begun_
    std::string before_, begun_; // the text before the token, without and with only what is begun in it
    std::vector<std::string> head_, best_;
    std::vector<Unit> units_; // of the best token
};

// ---- the user's own n-gram (rule P of #224) -------------------------------------------------------------------------

// Counts of 1 to 3 units in a row. A row holds the numbers of the texts it stands in, one for each sighting; after
// `know(k)` only the texts below k count.
//     P_k(w | h) = ( c(h w) + mu * P_(k-1)(w | h without its first unit) ) / ( c(h) + mu ),   c(h) = sum of c(h w) over w
// Below k = 1 stands `floor`, or the value of the general n-gram. That one knows no beginning of a word, so a comparison
// with Latin letters uses the floor. A word that is not finished has the sum over all the user's words that begin so.
class Personal : public Likelihood {
public:
    Personal(double mu, double floor, const Ngram * general) : mu_(mu), floor_(floor), general_(general) {}

    // false: not 1 to 3 units with growing numbers, or a second row for the same units
    bool add(const std::vector<std::string> & units, std::vector<int> texts) {
        if (units.empty() || units.size() > 3 || texts.empty() || !std::is_sorted(texts.begin(), texts.end())) { return false; }
        std::vector<int> id;
        for (const std::string & u : units) {
            if (u.empty()) { return false; }
            id.push_back(ids_.emplace(u, (int) ids_.size() + 1).first->second);
        }
        const uint64_t context = id.size() == 1 ? 0 : id.size() == 2 ? pack(0, id[0]) : pack(id[0], id[1]);
        const int at = contexts_.emplace(context, (int) contexts_.size()).first->second;
        if (!rows_.emplace(pack(context, id.back()), (int) texts_.size()).second) { return false; }
        texts_.push_back(std::move(texts));
        context_of_.push_back(at);
        if (id.size() == 1 && alnum(units[0][0])) { words_[units[0]] = id[0]; }
        return true;
    }

    void know(int below) {
        count_.assign(texts_.size(), 0);
        total_.assign(contexts_.size(), 0);
        for (size_t i = 0; i < texts_.size(); ++i) {
            count_[i] = (int) (std::lower_bound(texts_[i].begin(), texts_[i].end(), below) - texts_[i].begin());
            total_[context_of_[i]] += count_[i];
        }
    }

    bool knows_latin() const override { return true; }
    double ln_p(const std::vector<std::string> & before, const std::vector<Unit> & units, bool latin) const override {
        const Ngram * general = latin ? nullptr : general_;
        const double ln_floor = std::log(floor_);
        std::vector<std::string> h = before;
        double sum = 0;
        for (const Unit & u : units) {
            if (u.open) {
                double p = floor_;
                for (auto it = words_.lower_bound(u.text); it != words_.end() && it->first.compare(0, u.text.size(), u.text) == 0; ++it) {
                    if (count(0, it->second) > 0) { p += std::exp(ln_unit(h, it->second, ln_floor)); }
                }
                sum += std::log(p);
            } else {
                const auto id = ids_.find(u.text);
                sum += ln_unit(h, id == ids_.end() ? 0 : id->second, general ? general->ln_p(h, { u.text }) : ln_floor);
            }
            h.push_back(u.text);
        }
        return sum;
    }

private:
    static uint64_t pack(uint64_t first, int last) { return first << 21 | (uint64_t) last; }
    int count(uint64_t context, int w) const {
        const auto it = rows_.find(pack(context, w));
        return it == rows_.end() || count_.empty() ? 0 : count_[it->second];
    }
    int total(uint64_t context) const {
        const auto it = contexts_.find(context);
        return it == contexts_.end() || total_.empty() ? 0 : total_[it->second];
    }
    double ln_unit(const std::vector<std::string> & before, int w, double ln_base) const {
        std::vector<uint64_t> contexts = { 0 };
        int last = 0;
        for (size_t i = 1; i <= 2 && i <= before.size(); ++i) {
            const auto it = ids_.find(before[before.size() - i]);
            if (it == ids_.end()) { break; } // c(h) = 0 from here on, which changes nothing
            contexts.push_back(i == 1 ? pack(0, it->second) : pack(it->second, last));
            last = it->second;
        }
        double p = 0;
        bool seen = false; // without a sighting the base goes back as it came, bit for bit
        for (const uint64_t h : contexts) {
            const int all = total(h);
            if (all == 0) { continue; }
            p = (count(h, w) + mu_*(seen ? p : std::exp(ln_base)))/(all + mu_);
            seen = true;
        }
        return seen ? std::log(p) : ln_base;
    }

    double mu_, floor_;
    const Ngram * general_;
    std::unordered_map<std::string, int> ids_; // from 1
    std::map<std::string, int> words_;         // those in Latin letters
    std::unordered_map<uint64_t, int> rows_, contexts_;
    std::vector<std::vector<int>> texts_;
    std::vector<int> context_of_, count_, total_;
};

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

// The arms N, E, G, GE, P and GP are Rule with its settings; G, P and GP differ in their Likelihood. C, T and M of the public twin (#229) are a class derived from it:
// `word` is given back when the path leaves the word, `piece` belongs to the token alone.
struct Rule {
    double gap         = 1.5;           // G
    double beta        = 0;             // of the pairs; 0: arm without them
    double beta_ngram  = 0;             // 0: arm without the n-gram
    double ngram_least = std::log(100.0);
    double ngram_most  = 5;
    // false: the side that the n-gram prefers gets the bonus. It then moves against ALL others, also against one that it
    // was never compared with. true: the loser of the pair pays the same amount, whichever of the two it is, and the
    // winner keeps the model's own number. A best token that loses against several pays the largest amount, once.
    // Then a third text may come out on top, one that the model itself holds higher than the winner (third_on_top). The
    // end or a time stamp may not: then nobody pays at that place (apply_guarded).
    bool from_loser    = false;
    bool look          = false;         // compare although beta_ngram is 0 (the control "weight 0")

    virtual ~Rule() = default;
    virtual double word(const Candidate & c) const { return beta*c.weight; }
    virtual Piece piece(const Candidate & c) const {
        Piece out;
        if (beta_ngram > 0 && std::fabs(c.ngram) >= ngram_least) {
            const double bonus = beta_ngram*std::min(std::fabs(c.ngram), ngram_most);
            const bool wins = c.ngram > 0;
            if (from_loser) { (wins ? out.to_best : out.to_candidate) = -bonus; } else { (wins ? out.to_candidate : out.to_best) = bonus; }
        }
        return out;
    }
    virtual bool wants_pieces() const { return beta_ngram > 0 || look; }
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

// The scores are read once; what is asked of them afterwards is answered from the highest of each block.
class Scan {
public:
    Scan(const float * x, int n) : x_(x), n_(n) {
        for (int i = 0; i < n; i += BLOCK) { blocks_.push_back(highest(x + i, std::min(BLOCK, n - i))); }
        top_ = blocks_.empty() ? -INFINITY : *std::max_element(blocks_.begin(), blocks_.end());
    }
    float top() const { return top_; }
    int best() const { // the first of the highest
        const int i = (int) (std::find(blocks_.begin(), blocks_.end(), top_) - blocks_.begin())*BLOCK;
        return (int) (std::find(x_ + i, x_ + std::min(i + BLOCK, n_), top_) - x_);
    }
    std::vector<int> closer_than(double gap, double scale) const {
        std::vector<int> out;
        for (int b = 0; b < (int) blocks_.size(); ++b) {
            if (!((double) (top_ - blocks_[b])*scale < gap)) { continue; }
            for (int k = b*BLOCK; k < std::min((b + 1)*BLOCK, n_); ++k) {
                if ((double) (top_ - x_[k])*scale < gap) { out.push_back(k); }
            }
        }
        return out;
    }

private:
    static constexpr int BLOCK = 64;
    const float * x_;
    int n_;
    std::vector<float> blocks_;
    float top_;
};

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
    bool wins = false; // the best token paid because of this one
};

struct Plan {
    double open = 0;           // the credit that every token loses that does not keep it
    double kept = 0;           // what a token gets that ends a word in Latin letters (all but letters and digits)
    std::map<int, Next> next;  // tokens that keep, get or finish a word
    std::map<int, double> piece;
    std::vector<Seen> seen;
    std::vector<int> payers;   // the best token and those with the same text, when they paid
    std::vector<int> winners;  // the tokens that they lost against
    int best = -1;
    bool gate = false;         // two candidates were compared
    bool stopped = false;      // by the guard of apply_guarded
    bool third = false;        // another text came out on top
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
// `scan`: of the text tokens, when the caller has made it already.
inline Plan plan(const Vocabulary & vocab, const std::vector<Pair> & pairs, const Rule & rule, const Likelihood * likelihood,
                 const std::string & before, size_t run, const std::vector<Live> & live,
                 const float * logits, double scale, bool text_allowed, float end, const Scan * scan = nullptr) {
    Plan out;
    for (const Live & l : live) {
        out.open = std::max(out.open, l.credit);
        if (l.matched == l.word.size()) { out.kept = std::max(out.kept, l.credit); }
    }
    if (!text_allowed) { return out; }

    const Scan own(logits, scan ? 0 : vocab.size());
    const Scan & scores = scan ? *scan : own;
    const float top = scores.top();
    if (top == -INFINITY) { return out; }
    out.best = scores.best();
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
                found = scores.closer_than(rule.gap, scale);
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
        if (rule.wants_pieces() && !close().empty()) {
            double to_best = 0;
            std::vector<int> as_best;
            const Contests contests(likelihood, before, best);
            for (const int id : close()) {
                const Contest c = contests.with(vocab.text(id));
                if (c.same) { as_best.push_back(id); continue; }
                const double weight = weights.count(id) ? weights[id] : 0;
                if (!c.held && weight == 0) { continue; }
                const double gap = gap_of(id);
                const Piece got = rule.piece({ before, best, vocab.text(id), gap, weight, c.ratio });
                out.gate = true;
                if (got.to_candidate != 0) { out.piece[id] += got.to_candidate/scale; }
                if (std::fabs(got.to_best) > std::fabs(to_best)) { to_best = got.to_best; }
                if (got.to_best < 0) { out.winners.push_back(id); }
                out.seen.push_back({ id, gap, weight, c.ratio, got.to_candidate, false, got.to_best < 0 });
            }
            if (to_best != 0) {
                as_best.push_back(out.best);
                for (const int id : as_best) { out.piece[id] += to_best/scale; }
                out.seen.push_back({ out.best, 0, 0, 0, to_best, true });
                if (to_best < 0) { out.payers = as_best; }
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

// After `apply`, when the best token paid: who is on top now? 0: one of the two sides (or nobody paid), 1: a third text,
// 2: the end or a time stamp. `time_next`: the decoder will take a time stamp whatever the text tokens say.
inline int third_on_top(const Plan & p, const Vocabulary & vocab, const float * logits, int n_logits, bool time_next) {
    if (p.payers.empty()) { return 0; }
    if (time_next) { return 2; }
    const int top = (int) (std::max_element(logits, logits + n_logits) - logits);
    if (top >= vocab.size()) { return 2; }
    const auto in = [&](const std::vector<int> & ids) { return std::find(ids.begin(), ids.end(), top) != ids.end(); };
    return in(p.payers) || in(p.winners) ? 0 : 1;
}

// `apply` with a guard: the n-gram speaks about characters and says nothing about where a text ends. When the end or a
// time stamp would come out on top because the best token paid, the n-gram's part is dropped at this place. (`plan` pays
// only where a text token was on top.) `time_next(logits)`: the decoder will take a time stamp in any case.
template <typename F>
double apply_guarded(Plan & p, const Vocabulary & vocab, float * logits, int n_logits, F time_next) {
    if (p.payers.empty()) { return apply(p, vocab, logits, n_logits); }
    const std::vector<float> model(logits, logits + n_logits);
    const double shift = apply(p, vocab, logits, n_logits);
    const int third = third_on_top(p, vocab, logits, n_logits, time_next(logits));
    p.third = third == 1;
    if (third != 2) { return shift; }
    std::copy(model.begin(), model.end(), logits);
    p.stopped = true;
    p.piece.clear();
    p.payers.clear();
    p.winners.clear();
    for (Seen & s : p.seen) {
        if (s.best || s.ngram != 0) { s.bonus = 0; s.wins = false; }
    }
    return apply(p, vocab, logits, n_logits);
}

} // namespace evidence
