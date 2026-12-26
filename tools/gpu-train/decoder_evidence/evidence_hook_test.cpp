// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// Tests of evidence_hook.h with a made-up vocabulary and made-up scores (#224). No model, no sound.
// `evidence_hook_test` runs all and prints one line for each; exit 1 when one fails. tests/test_evidence_hook.py runs it.
//
//   g++ -O1 -std=c++17 -Wall -Wextra evidence_hook_test.cpp -o evidence_hook_test

#include "evidence_hook.h"

#include <cstdio>
#include <cstring>
#include <memory>

using namespace evidence;

static int g_wrong = 0;
#define CHECK(x) do { if (!(x)) { ++g_wrong; printf("  line %d: %s\n", __LINE__, #x); } } while (0)
#define NEAR(a, b) do { const double a_ = (a), b_ = (b); if (!(std::fabs(a_ - b_) < 1e-4)) { \
    ++g_wrong; printf("  line %d: %s is %g, expected %g\n", __LINE__, #a, a_, b_); } } while (0)

// The first bytes of characters that the model cuts: 署 = E7 BD B2, 屬 = E5 B1 AC
static const std::vector<std::string> TEXTS = {
    "不", "部", "屬", "署", "部署", "部署了", "長", "了", "\xE7\xBD", "\xB2", "\xE5\xB1", "\xAC", "Git", "git", " Git", " git",
    "hub", "Github", "a", "Kaf", "ka", "ca", ",", "，", "。", " ", "他", "她", "不屬", "不署", "處", "for" };
static const Vocabulary VOCAB(TEXTS);
static const int END = (int) TEXTS.size(), TIME = END + 1, N = END + 3; // the end of the text, two time stamps

static int id(const std::string & t) {
    for (int i = 0; i < (int) TEXTS.size(); ++i) { if (TEXTS[i] == t) { return i; } }
    printf("  no token %s\n", t.c_str());
    exit(2);
}

using Scores = std::vector<std::pair<std::string, float>>;

struct Path { // one path of the beam search, as evidence_decode.cpp leads it
    std::vector<Pair> pairs;
    Rule rule;
    const Rule * other_rule = nullptr;
    const Ngram * ngram = nullptr;           // the general one alone
    const Likelihood * likelihood = nullptr; // or this
    double scale = 1;
    bool text_allowed = true;
    float times = -1000;                // how much more all time stamps have together than the first one
    std::string before;
    size_t run = 0;
    std::vector<Live> live;
    double start = 0, sum = 0, own = 0; // of log probabilities: with the evidence (before this place, and here), and the model's
    Plan p;
    std::vector<float> logits, model;

    void step(const Scores & scores) { // may be called again for the same place
        logits.assign(N, -12.0f);
        for (const auto & s : scores) { logits[s.first == "END" ? END : s.first == "TIME" ? TIME : id(s.first)] = s.second; }
        model = logits;
        const std::unique_ptr<General> general(ngram ? new General(*ngram) : nullptr);
        p = plan(VOCAB, pairs, other_rule ? *other_rule : rule, likelihood ? likelihood : general.get(), before, run, live, logits.data(), scale, text_allowed, logits[END]);
        sum = start + apply_guarded(p, VOCAB, logits.data(), N, [&](const float * x) { return x[TIME] + times > highest(x, END); });
    }
    double own_score(int t) const { return own + model[t] - log_sum_exp(model.data(), N); }
    // how much more the path has with token `t` than the model alone gives it
    double bonus(int t) const { return sum + logits[t] - log_sum_exp(logits.data(), N) - own_score(t); }
    double bonus(const std::string & t) const { return bonus(id(t)); }
    void take(const std::string & t) {
        const int k = id(t);
        sum += logits[k] - log_sum_exp(logits.data(), N);
        start = sum;
        own = own_score(k);
        before += t;
        live = p.next.count(k) ? p.next[k].live : std::vector<Live>();
    }
};

static Path path(std::vector<Pair> pairs, double beta = 2, double gap = 1.5) {
    Path out;
    out.pairs = std::move(pairs);
    out.rule.beta = beta;
    out.rule.gap  = gap;
    return out;
}

static void text_in_pieces() {
    CHECK(open_bytes("部") == 0);
    CHECK(open_bytes("部\xE7") == 1);
    CHECK(open_bytes("部\xE7\xBD") == 2);
    CHECK(open_bytes("") == 0);
    CHECK((ngram_units("我用 Qt 6，好") == std::vector<std::string>{ "我", "用", "qt", "<num>", "好" }));
    CHECK((ngram_units("前面。後面") == std::vector<std::string>{ "後", "面" }));
    CHECK((ngram_units("GPU1 a12") == std::vector<std::string>{ "gpu", "<num>", "a", "<num>" }));
    CHECK(ngram_units("好\xE7\xBD").size() == 1);
}

static void the_gate() {
    Path a = path({ { "不屬", "部署", 0.5 } });
    a.step({ { "不", 0 }, { "部", -1 }, { "他", -1 } });
    NEAR(a.bonus("部"), 1.0);            // beta * weight
    NEAR(a.bonus("不"), 0.0);            // nothing else is changed, in the sum of the path either
    NEAR(a.bonus("他"), 0.0);
    CHECK(a.p.gate);
    a.step({ { "不", 0 }, { "部", -1.5 } });
    CHECK(a.p.idle());                   // less than G, not G
    a.step({ { "不", 0 }, { "部", -1.4f } });
    CHECK(!a.p.idle());
    a.step({ { "部", 0 }, { "不", -1 } });
    CHECK(a.p.idle());                   // the model writes B by itself
    a.step({ { "他", 0 }, { "不", -0.1f }, { "部", -0.2f } });
    CHECK(a.p.idle());                   // the best token is not A
    a.step({ { "END", 0 }, { "不", -0.1f }, { "部", -0.2f } });
    CHECK(a.p.idle());
    a.step({ { "不屬", 0 }, { "部署", -1 }, { "部", -1.2f }, { "部署了", -1.3f } });
    NEAR(a.bonus("部署"), 1.0);          // tokens of several characters, and one that goes past the word
    NEAR(a.bonus("部"), 1.0);
    NEAR(a.bonus("部署了"), 1.0);
}

static void a_common_beginning() {
    Path a = path({ { "不屬", "不署", 0.5 } });
    a.step({ { "不", 0 }, { "不屬", -1 } });
    CHECK(a.p.idle());                   // both fit A
    a.step({ { "不", 0 }, { "不署", -1 } });
    CHECK(a.p.idle());                   // 不 fits both: nothing is decided yet
    a.step({ { "不屬", 0 }, { "不", -1 }, { "不署", -1 } });
    NEAR(a.bonus("不"), 0.0);
    NEAR(a.bonus("不署"), 1.0);
    a.take("不");
    a.step({ { "屬", 0 }, { "署", -1 } });
    NEAR(a.bonus("署"), 1.0);
    a.before = "他";
    a.step({ { "屬", 0 }, { "署", -1 } });
    CHECK(a.p.idle());                   // the text before is not the pair's
    a.before = "不"; a.run = a.before.size();
    a.step({ { "屬", 0 }, { "署", -1 } });
    CHECK(a.p.idle());                   // a time stamp lies between
}

static void characters_cut_into_bytes() {
    Path a = path({ { "屬", "署", 0.5 } });
    a.step({ { "\xE5\xB1", 0 }, { "\xE7\xBD", -1 } });
    NEAR(a.bonus("\xE7\xBD"), 1.0);
    a.take("\xE7\xBD");
    a.step({ { "\xB2", 0 }, { "\xAC", -5 } });
    NEAR(a.bonus("\xB2"), 2.0);          // the next token of B, the best one, gets it as well
    NEAR(a.bonus("\xAC"), 0.0);
    a.take("\xB2");
    CHECK(a.live.empty());
    a.step({ { "他", 0 } });
    CHECK(a.p.idle());
}

static void a_word_goes_on() {
    Path a = path({ { "不屬", "部署", 0.5 } });
    a.step({ { "不", 0 }, { "部", -1 } });
    a.take("部");
    CHECK(a.live.size() == 1);
    a.step({ { "長", 0 }, { "署", -1 } });
    NEAR(a.bonus("署"), 2.0);            // within G: the next token gets it too
    NEAR(a.bonus("長"), 0.0);
    a.step({ { "長", 0 }, { "署", -2 } });
    NEAR(a.bonus("署"), 1.0);            // farther: no more, and what was given stays while the path is in the word
    NEAR(a.bonus("長"), 0.0);
}

static void a_begun_word_is_given_back() {
    for (const float leave : { 0.0f, 9.0f }) { // 9: leaving is all that the model wants, and logits alone cannot say it
        Path a = path({ { "不屬", "部署", 0.5 } }, 4);
        a.step({ { "不", 0 }, { "部", -1 } });
        a.take("部");
        NEAR(a.sum - a.own, 2.0);
        a.step({ { "長", leave }, { "署", -5 } });
        NEAR(a.bonus("長"), 0.0);
        NEAR(a.bonus(END), 0.0);
        a.take("長");
        NEAR(a.sum - a.own, 0.0);
        CHECK(a.live.empty());
        a.step({ { "署", 0 }, { "他", -1 } });
        CHECK(a.p.idle());
    }
    Path b = path({ { "不屬", "部署", 0.5 } }, 4); // a time stamp in the middle of the word
    b.step({ { "不", 0 }, { "部", -1 } });
    b.take("部");
    b.text_allowed = false;
    b.step({ { "TIME", 0 }, { "署", -1 } });
    NEAR(b.bonus(TIME), 0.0);
    CHECK(b.p.next.empty());
}

static void a_whole_word_keeps_it() {
    Path a = path({ { "不屬", "部署", 0.5 } });
    a.step({ { "不", 0 }, { "部", -1 } });
    a.take("部");
    a.step({ { "署", 0 } });
    a.take("署");
    NEAR(a.sum - a.own, 2.0);
    a.step({ { "長", 0 }, { "他", -1 } });
    CHECK(a.p.idle());
    a.take("長");
    NEAR(a.sum - a.own, 2.0);
}

static void words_in_latin_letters() {
    Path a = path({ { "git", "Git", 0.5 } });
    a.step({ { "git", 0 }, { "Git", -1 }, { "Github", -1 } });
    NEAR(a.bonus("Git"), 1.0);
    NEAR(a.bonus("Github"), 0.0);        // another word
    a.take("Git");
    CHECK(a.live.size() == 1);           // its end is not sure yet
    a.step({ { "hub", 0 }, { "了", -1 }, { "TIME", -1 } });
    NEAR(a.bonus("hub"), 0.0);
    NEAR(a.bonus("了"), 1.0);
    NEAR(a.bonus(END), 1.0);
    NEAR(a.bonus(TIME), 1.0);
    a.take("了");
    CHECK(a.live.empty());
    NEAR(a.sum - a.own, 1.0);
    a.step({ { " git", 0 }, { " Git", -1 } });
    NEAR(a.bonus(" Git"), 2.0);          // with the space of a new word; 1.0 is from the first one
    NEAR(a.bonus(" git"), 1.0);
    Path b = path({ { "git", "Git", 0.5 } });
    b.before = "for";
    b.step({ { "git", 0 }, { "Git", -1 } });
    CHECK(b.p.idle());                   // in the middle of a word
    Path c = path({ { "Kafca", "Kafka", 0.5 } });
    c.step({ { "Kaf", 0 } });
    c.take("Kaf");
    c.step({ { "ca", 0 }, { "ka", -1 } });
    NEAR(c.bonus("ka"), 1.0);
}

static void words_that_share_a_token() {
    Path a = path({ { "不屬", "部署", 0.5 }, { "不", "部長", 1.0 } });
    a.step({ { "不", 0 }, { "部", -1 } });
    NEAR(a.bonus("部"), 2.0);            // the larger, not the sum
    a.take("部");
    a.step({ { "署", 0 }, { "長", 0 }, { "他", 0 } });
    NEAR(a.bonus("署"), 2.0);            // its own 1.0 and 1.0 for this token
    NEAR(a.bonus("長"), 4.0);
    NEAR(a.bonus("他"), 0.0);
    Path b = path({ { "不", "部", 0.5 }, { "不屬", "部署", 1.0 } }); // one word inside the other
    b.step({ { "不", 0 }, { "部", -1 } });
    NEAR(b.bonus("部"), 2.0);
    b.take("部");
    b.step({ { "他", 0 }, { "署", -5 } });
    NEAR(b.bonus("他"), 1.0);            // the short word is whole and keeps its part
    NEAR(b.bonus("署"), 2.0);
}

static void at_a_temperature() {
    Path a = path({ { "不屬", "部署", 0.5 } });
    a.scale = 0.4;                       // the decoder has divided the scores by it
    a.step({ { "不", 0 }, { "部", -3.7f } });
    NEAR(a.bonus("部"), 1.0/0.4);        // the model's own gap is 1.48
    a.step({ { "不", 0 }, { "部", -3.8f } });
    CHECK(a.p.idle());
}

struct Toy : Ngram { // knows two pairs of characters; keeps the last question
    mutable std::vector<std::string> before;
    double she = 0;
    double ln_p(const std::vector<std::string> & b, const std::vector<std::string> & units) const override {
        before = b;
        double out = 0;
        for (const auto & u : units) { out += u == "她" ? -3 + she : -3; }
        return out;
    }
};

static void the_ngram() {
    Toy toy;
    Path a;
    a.ngram = &toy;
    a.rule.beta_ngram = 0.2;
    a.before = "好。媽媽說，";
    a.run = 0;
    toy.she = 4.7;                       // ln 100 = 4.605
    a.step({ { "他", 0 }, { "她", -1 }, { "a", -1 }, { "，", -1 } });
    NEAR(a.bonus("她"), 0.2*4.7);
    NEAR(a.bonus("a"), 0.0);
    NEAR(a.bonus("，"), 0.0);
    CHECK((toy.before == std::vector<std::string>{ "媽", "媽", "說" }));
    toy.she = 4.5;
    a.step({ { "他", 0 }, { "她", -1 } });
    CHECK(a.p.idle() && a.p.gate);       // compared, not moved
    toy.she = 9;
    a.step({ { "他", 0 }, { "她", -1 } });
    NEAR(a.bonus("她"), 1.0);            // at most 5
    a.step({ { "他", 0 }, { "她", -1.6f } });
    CHECK(a.p.idle() && !a.p.gate);
    a.step({ { "她", 0 }, { "他", -1 } });
    NEAR(a.bonus("她"), 1.0);            // it agrees with the best one: that one gets it
    NEAR(a.bonus("他"), 0.0);
    a.take("她");
    CHECK(a.live.empty());               // a character is finished with its token: nothing to give back

    Path b;                              // 部 and 部署 are the same text so far
    b.ngram = &toy;
    b.rule.beta_ngram = 0.2;
    toy.she = -9;
    b.step({ { "部", 0 }, { "部署", -1 }, { "她", -1 } });
    NEAR(b.bonus("部"), 1.0);
    NEAR(b.bonus("部署"), 1.0);
    NEAR(b.bonus("她"), 0.0);
}

struct Near : Ngram { // 他 is much likelier than 不, and hardly likelier than 她
    double ln_p(const std::vector<std::string> &, const std::vector<std::string> & u) const override {
        return u[0] == "他" ? -1 : u[0] == "她" ? -4 : -9;
    }
};

static void the_ngram_agrees_with_the_best() {
    Near near;
    Path a;
    a.ngram = &near;
    a.rule.beta_ngram = 0.4;
    a.step({ { "他", 0 }, { "她", -0.05f }, { "不", -1 } });
    NEAR(a.bonus("他"), 2.0);            // the rule: it moves away from 她 too, with which it was not to be parted
    NEAR(a.bonus("她"), 0.0);
    a.rule.from_loser = true;
    a.step({ { "他", 0 }, { "她", -0.05f }, { "不", -1 } });
    NEAR(a.bonus("他"), 0.0);
    NEAR(a.bonus("她"), 0.0);
    NEAR(a.bonus("不"), -2.0);
}

struct Table : Ngram { // ln P of the first character
    std::map<std::string, double> of;
    double ln_p(const std::vector<std::string> &, const std::vector<std::string> & u) const override { return of.at(u[0]); }
};

static int on_top(const Path & a) { return third_on_top(a.p, VOCAB, a.logits.data(), N, false); }

static void taken_from_the_best() {
    Table t;
    t.of = { { "他", -9 }, { "她", -4 }, { "不", -8 } };
    Path a;
    a.ngram = &t;
    a.rule.beta_ngram = 0.4;
    a.rule.from_loser = true;
    a.rule.ngram_least = std::log(10.0);
    a.step({ { "他", 0 }, { "她", -1 } });
    NEAR(a.bonus("他"), -2.0);           // the best one loses: it pays, the winner gets nothing
    NEAR(a.bonus("她"), 0.0);
    CHECK(on_top(a) == 0);
    a.step({ { "他", 0 }, { "不", -0.5f }, { "她", -1 } });
    NEAR(a.bonus("他"), -2.0);
    NEAR(a.bonus("不"), 0.0);            // only 1 nat likelier than 他: not compared for a bonus
    CHECK(on_top(a) == 1);               // and it comes out on top, although nobody compared it with 她
    a.rule.from_loser = false;
    a.step({ { "他", 0 }, { "不", -0.5f }, { "她", -1 } });
    NEAR(a.bonus("她"), 2.0);
    CHECK(on_top(a) == 0);
    a.rule.from_loser = true;

    t.of = { { "他", -9 }, { "她", -4 }, { "不", -6.5 } }; // it loses against two: the larger amount, once
    a.step({ { "他", 0 }, { "不", -0.5f }, { "她", -1 } });
    NEAR(a.bonus("他"), -2.0);
    NEAR(a.bonus("不"), 0.0);
    NEAR(a.bonus("她"), 0.0);
    CHECK(on_top(a) == 0);
    a.step({ { "他", 0 }, { "她", -0.5f }, { "不", -1 } });
    NEAR(a.bonus("他"), -2.0);

    t.of = { { "部", -9 }, { "她", -4 } };  // 部 and 部署 are the same text so far: 部署 is no way round
    a.step({ { "部", 0 }, { "部署", -0.5f }, { "她", -1 } });
    NEAR(a.bonus("部"), -2.0);
    NEAR(a.bonus("部署"), -2.0);
    CHECK(on_top(a) == 0);
}

static void the_end_does_not_win_by_the_ngram() {
    Table t;
    t.of = { { "他", -9 }, { "她", -4 }, { "不", -14 } };
    Path a;
    a.ngram = &t;
    a.rule.beta_ngram = 0.4;
    a.rule.from_loser = true;
    a.rule.ngram_least = std::log(10.0);
    const auto untouched = [&]() { return a.p.stopped && a.p.idle() && !a.p.third && a.sum == a.start && a.logits == a.model; };
    a.step({ { "他", 0 }, { "END", -0.5f }, { "不", -0.8f }, { "她", -1 } });
    CHECK(untouched());                  // nobody pays, 不 neither, although it lost against 他
    a.step({ { "他", 0 }, { "TIME", -0.5f }, { "她", -1 } });
    CHECK(untouched());
    a.times = 0.5f;                      // no time stamp is above 她, but all together are
    a.step({ { "他", 0 }, { "TIME", -1.2f }, { "她", -1 } });
    CHECK(untouched());
    a.times = -1000;
    a.step({ { "他", 0 }, { "END", -1.2f }, { "她", -1 } });
    CHECK(!a.p.stopped);                 // 她 comes out on top: the guard has no say
    NEAR(a.bonus("他"), -2.0);
    a.step({ { "他", 0 }, { "END", -0.5f }, { "不", -1 } });
    CHECK(!a.p.stopped);                 // 他 stays on top and 不 pays
    NEAR(a.bonus("不"), -2.0);
    a.step({ { "他", -0.5f }, { "END", 0 }, { "她", -1 } });
    CHECK(!a.p.stopped && a.p.idle());   // the end was on top before: nothing is compared
}

static void weight_nought_looks_and_changes_nothing() {
    Table t;
    t.of = { { "他", -9 }, { "她", -4 } };
    Path a;
    a.ngram = &t;
    a.rule.look = true;
    a.step({ { "他", 0 }, { "她", -1 } });
    CHECK(a.p.gate && a.p.idle());
    CHECK(memcmp(a.logits.data(), a.model.data(), N*sizeof(float)) == 0);
}

static Contest contest(const Ngram * ngram, const std::string & before, const std::string & best, const std::string & other) {
    const General general(*ngram);
    return Contests(&general, before, best).with(other);
}

static void contests() {
    Toy toy;
    CHECK(!contest(&toy, "", "2", "他").held);     // G: Chinese characters alone, as far as they go
    CHECK(!contest(&toy, "", "他", "a他").held);
    CHECK(contest(&toy, "", "他a", "她b").held);
    CHECK(!contest(&toy, "", "Git", "Gix").held);
    CHECK(contest(&toy, "Gi", "他", "她").held);
    CHECK(!contest(&toy, "Gi", "\xE7\xBD", "他").same);
    CHECK(!contest(&toy, "", "他", "a").held);
    CHECK(contest(&toy, "", "部", "部署").same);
    CHECK(contest(&toy, "", "不屬", "部署").held);
    NEAR(contest(&toy, "", "不屬", "部").ratio, 0);   // one character against one, not two against one
    CHECK(!contest(&toy, "", "部", "\xE7\xBD").held); // not a character yet
    CHECK(contest(&toy, "好\xE7\xBD", "\xB2", "\xB5").held);
    CHECK((toy.before == std::vector<std::string>{ "好" }));
}

static void the_units() { // the made-up texts of rule P (units-example.json)
    const auto joined = [](const std::string & text) {
        std::string out;
        for (const auto & u : ngram_units(text)) { out += u + "|"; }
        return out;
    };
    CHECK(joined("公園很大。大家去公園") == "大|家|去|公|園|");
    CHECK(joined("公園很大。") == "");
    CHECK(joined("用 GitHub 開 20 個 issue，再看 Python3") == "用|github|開|<num>|個|issue|再|看|python|<num>|");
    CHECK(joined("GPT-4 跟 gpt4o 不同") == "gpt|<num>|跟|gpt|<num>|o|不|同|");
    CHECK(joined("不同！3.5 倍") == "<num>|<num>|倍|");
    CHECK(joined("3.5 倍\n第二行") == "第|二|行|");
    CHECK(joined("don't 說 e-mail") == "don|t|說|e|mail|");
    CHECK(units_of("用 Gi", true).back().open);
    CHECK(!units_of("用 Gi ", true).back().open);
    CHECK(!units_of("Gi\xE7", true).back().open);
}

// 部署 in the texts 0, 1 and 5; 部長 in 1; 他 in 0; github in 0 and 2, gitlab in 3
static std::unique_ptr<Personal> table(const Ngram * general = nullptr) {
    std::unique_ptr<Personal> t(new Personal(4, 5e-5, general));
    CHECK(t->add({ "部" }, { 0, 1, 1, 5 }));
    CHECK(t->add({ "署" }, { 0, 1, 5 }));
    CHECK(t->add({ "長" }, { 1 }));
    CHECK(t->add({ "他" }, { 0 }));
    CHECK(t->add({ "github" }, { 0, 2 }));
    CHECK(t->add({ "gitlab" }, { 3 }));
    CHECK(t->add({ "部", "署" }, { 0, 1, 5 }));
    CHECK(t->add({ "部", "長" }, { 1 }));
    CHECK(t->add({ "他", "部", "署" }, { 0 }));
    CHECK(!t->add({ "部" }, { 9 }));                 // twice
    CHECK(!t->add({ "a", "b", "c", "d" }, { 1 }));
    CHECK(!t->add({ "處" }, { 3, 1 }));
    return t;
}

static void the_users_own_ngram() {
    const auto t = table();
    const auto ln = [&](const std::vector<std::string> & before, const std::string & u) { return t->ln_p(before, { { u, false, false } }, false); };
    const double f = 5e-5;
    NEAR(ln({}, "部"), std::log(f));                 // nobody has called `know`
    t->know(6);                                      // 部 4, 署 3, 長 1, 他 1, github 2, gitlab 1: 12 units
    NEAR(ln({}, "部"), std::log((4 + 4*f)/16));
    const double one = (3 + 4*f)/16, two = (3 + 4*one)/8, three = (1 + 4*two)/5;
    NEAR(ln({}, "署"), std::log(one));
    NEAR(ln({ "部" }, "署"), std::log(two));
    NEAR(ln({ "他", "部" }, "署"), std::log(three));
    NEAR(ln({ "處", "部" }, "署"), std::log(two));   // an unknown unit before: as if it were not there
    NEAR(ln({ "處" }, "署"), std::log(one));
    NEAR(t->ln_p({}, { { "部", false, false }, { "署", false, false } }, false), std::log((4 + 4*f)/16) + std::log(two));
    t->know(1);                                      // text 0 alone: 部 1, 署 1, 他 1, github 1
    NEAR(ln({ "部" }, "署"), std::log((1 + 4*(1 + 4*f)/8)/5));
    NEAR(ln({ "部" }, "長"), std::log((0 + 4*(4*f)/8)/5));
    t->know(0);
    CHECK(ln({ "部" }, "署") == std::log(f));
}

static void a_word_that_is_not_finished() {
    const auto t = table();
    t->know(6);
    const double f = 5e-5, hub = (2 + 4*f)/16, lab = (1 + 4*f)/16, none = 4*f/16;
    const auto ln = [&](const std::string & u, bool open) { return t->ln_p({}, { { u, true, open } }, true); };
    NEAR(ln("git", true), std::log(hub + lab + f));
    NEAR(ln("github", true), std::log(hub + f));
    NEAR(ln("github", false), std::log(hub));
    NEAR(ln("gix", true), std::log(f));
    t->know(3);                                      // gitlab is not known yet: 部 3, 署 2, 長 1, 他 1, github 2
    NEAR(ln("git", true), std::log((2 + 4*f)/13 + f));

    t->know(6);                                      // " Gi", "tHu" and "b": each goes on with what was begun
    const auto d = [&](const std::string & before, const std::string & best, const std::string & other) {
        const Contest c = Contests(t.get(), before, best).with(other);
        CHECK(c.held);
        return c.ratio;
    };
    NEAR(d("處", " a", " Gi"), std::log(hub + lab + f) - std::log(f));
    NEAR(d("處 Gi", "ka", "tHu"), std::log(hub + f) - std::log(f));
    NEAR(d("處 GitHu", "，", "b"), std::log(hub + f) - std::log(none)); // the mark ends the word "githu", which nobody wrote
    NEAR(d("處 GitHu", "他", "b"), std::log(hub + f) - std::log(none)); // 他 is a second unit, and "github" is one
    CHECK(!Contests(t.get(), "處 Gi", "tHub").with("thub").held);       // capitals make no other word
    CHECK(!Contests(t.get(), "處 Gi", "tHub").with("\xE7\xBD").same);    // "Gi" alone makes them no equal texts
    CHECK(Contests(t.get(), "處 Gi", "tHub").with("t").same);
    CHECK(Contests(t.get(), "處", "2").with("他").held);                // a number is a unit here
}

static void both_ngrams() {
    struct Flat : Ngram {
        double ln_p(const std::vector<std::string> &, const std::vector<std::string> & u) const override { return u[0] == "署" ? -2 : -7; }
    } general;
    const auto t = table(&general);
    const auto ln = [&](const std::vector<std::string> & before, const std::string & u, bool latin) { return t->ln_p(before, { { u, false, false } }, latin); };
    CHECK(ln({}, "署", false) == -2);                // no sighting: the general value, bit for bit
    t->know(6);
    NEAR(ln({}, "署", false), std::log((3 + 4*std::exp(-2.0))/16));
    NEAR(ln({ "部" }, "長", false), std::log((1 + 4*(1 + 4*std::exp(-7.0))/16)/8));
    NEAR(ln({}, "署", true), std::log((3 + 4*5e-5)/16)); // Latin letters on the other side: as P
}

static void a_strong_word_of_the_user() {
    Personal t(4, 5e-5, nullptr);
    CHECK(t.add({ "署" }, std::vector<int>(50, 3)));
    Path a;
    a.likelihood = &t;
    a.rule.beta_ngram = 0.4;
    a.rule.gap = 3;
    a.rule.from_loser = true;
    a.before = "部";
    for (const int known : { 0, 3 }) {               // it stands in text 3 only
        t.know(known);
        a.step({ { "屬", 0 }, { "署", -1 } });
        CHECK(a.p.idle() && a.p.gate);
    }
    t.know(4);
    a.step({ { "屬", 0 }, { "署", -1 } });
    NEAR(a.bonus("署"), 0.0);
    NEAR(a.bonus("屬"), -2.0);
    CHECK(on_top(a) == 0);
}

struct Cache : Rule { // as C of the public twin could be: a bonus for a token that a function likes
    double word(const Candidate &) const override { return 0; }
    Piece piece(const Candidate & c) const override {
        Piece out;
        out.to_candidate = c.text == "她" ? 0.5 + c.weight : 0;
        return out;
    }
    bool wants_pieces() const override { return true; }
};

static void a_rule_of_your_own() {
    Cache cache;
    Toy toy;
    Path a = path({ { "他", "她", 0.25 } });
    a.ngram = &toy;
    a.other_rule = &cache;
    a.step({ { "他", 0 }, { "她", -1 } });
    NEAR(a.bonus("她"), 0.75);
    a.ngram = nullptr;
    a.pairs.clear();
    a.step({ { "他", 0 }, { "她", -1 } });
    NEAR(a.bonus("她"), 0.5);            // without an n-gram and without a pair
}

static void both_together() {
    Toy toy;
    toy.she = 5;
    Path a = path({ { "他", "她", 0.5 } });
    a.ngram = &toy;
    a.rule.beta_ngram = 0.4;
    a.step({ { "他", 0 }, { "她", -1 } });
    NEAR(a.bonus("她"), 1.0 + 2.0);
}

static void nothing_that_fits() {
    Path a = path({ { "絕無", "僅有", 1 } }, 100, 10);
    a.step({ { "不", 0 }, { "部", -1 }, { "他", -2 } });
    CHECK(a.p.idle());
    CHECK(a.sum == 0);
    CHECK(memcmp(a.logits.data(), a.model.data(), N*sizeof(float)) == 0);
}

int main() {
    const std::vector<std::pair<const char *, void (*)()>> tests = {
#define T(f) { #f, f }
        T(text_in_pieces), T(the_gate), T(a_common_beginning), T(characters_cut_into_bytes), T(a_word_goes_on),
        T(a_begun_word_is_given_back), T(a_whole_word_keeps_it), T(words_in_latin_letters), T(words_that_share_a_token),
        T(at_a_temperature), T(the_ngram), T(the_ngram_agrees_with_the_best), T(taken_from_the_best), T(the_end_does_not_win_by_the_ngram), T(weight_nought_looks_and_changes_nothing),
        T(contests), T(the_units), T(the_users_own_ngram), T(a_word_that_is_not_finished), T(both_ngrams), T(a_strong_word_of_the_user),
        T(a_rule_of_your_own), T(both_together), T(nothing_that_fits),
    };
    int failed = 0;
    for (const auto & t : tests) {
        g_wrong = 0;
        t.second();
        printf("%s %s\n", g_wrong ? "FAILED" : "ok", t.first);
        failed += g_wrong > 0;
    }
    printf("%d tests, %d failed\n", (int) tests.size(), failed);
    return failed > 0;
}
