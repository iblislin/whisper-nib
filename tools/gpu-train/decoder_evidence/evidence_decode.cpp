// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// #224: decode clips with whisper.cpp + packaging/whisper.cpp/patches as whisper-server does it for the program, and
// move the choice between two candidates that the model itself holds close together (evidence_hook.h). Research only.
//
//   evidence_decode --model M.bin --vad V.bin --jobs JOBS.jsonl --out OUT.jsonl [--arm N|G|P|GP|E|GE]
//                   [--ngram LM.klm] [--personal T.tsv] [--gap 1.5] [--weight 0.2] [--threshold 4.605] [--most 5]
//                   [--mu 4] [--floor 5e-5] [--beta 2] [--to-winner] [--trace TRACE.jsonl]
//                   [--threads 4] [--cpu] [--no-flash-attn] [--no-previous-text]
//   evidence_decode --compare --arm G|P|GP [--ngram ...] [--personal ... --known K]
//                   stdin "<text before>\t<best>\t<other>" -> d = ln P(other) - ln P(best) or "none", one for each line
//
// The arms: N nothing, G a general n-gram, P the user's own, GP the own one on top of the general one (rule P of #224),
// E pairs from corrections, GE pairs and G. Between the best token and another less than `gap` behind it, the side that
// d speaks against pays weight*min(|d|, most) when |d| >= threshold (natural logarithm; evidence_hook.h, from_loser).
// --to-winner: the other side gets it instead. --from-loser and --ngram-from-loser say the default in words.
//
// A job: {"id": "1", "sound": "a.wav", "language": "zh", "prompt": "", "start": "", "known": 0, "evidence": [{"from":
// "A", "to": "B", "weight": 0.13}]}; all but `sound` may be left out. `prompt` is the list of words (arm L is N with
// it), `start` the text that only the first window reads. The weights come from evidence_weights.py. The sound is a
// 16 kHz mono 16-bit WAV that the caller has levelled as the program does (transcription.levelled).
// T.tsv: "<1 to 3 units with spaces between them>\t<numbers of the texts they stand in, growing, one for each
// sighting>". Only sightings in texts with a number below the job's `known` count.
//
// A row of OUT: id, text (the segments joined, as the program does), segments [begin, end, text] in seconds, sound_s,
// ms (whisper_full), hook_ms (by the clock: while at least one of the decoder's threads is in the hook, and the counting for
// `known`), hook_cpu_ms (the same added up over the threads), gates (places on the path of the text where two candidates were compared), moved (places where the text has the candidate that got a
// bonus or that the best token paid for), third (places where the best token paid and another text than the two sides
// came out on top), guard_end (places left as they were, because the end or a time stamp would have come out on top).
// Both files hold text: the caller sets the umask. stderr gets counts and job numbers, never a text or a file name.
//
// whisper.cpp itself is included, not linked: the hook has to change a path's sum of log probabilities
// (evidence_hook.h, "GIVING BACK"), and whisper.h gives no way to do that.

#include "whisper.cpp"

#include "evidence_hook.h"
#include "json.hpp"

#include <fstream>
#include <iostream>
#include <memory>
#include <mutex>

#ifdef EVIDENCE_KENLM
#include "lm/model.hh"
#endif

using json = nlohmann::json;

// ---- the n-gram (KenLM, LGPL: linked for research only, not for the program) --------------------------------------

#ifdef EVIDENCE_KENLM
struct KenLM : evidence::Ngram {
    std::unique_ptr<lm::base::Model> model;
    explicit KenLM(const std::string & path) : model(lm::ngram::LoadVirtual(path.c_str())) {}

    // log10 P of the units one after the other; `state` goes on
    double feed(lm::ngram::State & state, const std::string * from, const std::string * to) const {
        double sum = 0;
        for (; from != to; ++from) {
            lm::ngram::State after;
            sum += model->BaseFullScore(&state, model->BaseVocabulary().Index(*from), &after).prob;
            state = after;
        }
        return sum;
    }
    double ln_p(const std::vector<std::string> & before, const std::vector<std::string> & units) const override {
        const size_t reach = model->Order() - 1, n = std::min(reach, before.size());
        lm::ngram::State state;
        if (before.size() < reach) { model->BeginSentenceWrite(&state); } else { model->NullContextWrite(&state); }
        feed(state, before.data() + before.size() - n, before.data() + before.size());
        return feed(state, units.data(), units.data() + units.size())*std::log(10.0);
    }
};
#endif

static std::unique_ptr<evidence::Ngram> load_ngram(const std::string & path) {
#ifdef EVIDENCE_KENLM
    return std::unique_ptr<evidence::Ngram>(new KenLM(path));
#else
    (void) path;
    throw std::runtime_error("built without KenLM");
#endif
}

// ---- the hook -----------------------------------------------------------------------------------------------------

struct Hook {
    const evidence::Vocabulary * vocab = nullptr;
    const evidence::Rule       * rule  = nullptr;
    const evidence::Likelihood * likelihood = nullptr;
    std::vector<int>             never;  // the tokens that suppress_nst takes out after the hook
    std::vector<evidence::Pair>  pairs;  // of this clip

    struct Event { std::string before; evidence::Plan plan; };
    std::mutex                                          lock;   // the decoders run in threads
    std::string                                         done;   // the text of the windows before this one
    std::map<std::vector<int>, std::vector<evidence::Live>> live; // of each path of this attempt that is in a word
    std::vector<Event>                                  events;
    std::atomic<int64_t>                                us { 0 };     // added up over the threads
    int64_t                                             wall_us = 0;  // while at least one thread is in the hook
    int64_t                                             since   = 0;
    int                                                 inside  = 0;

    void run(whisper_context & ctx, whisper_state & state, float * logits);
};

// `others`: the highest of all tokens that are no time stamps
static bool time_comes_next(const whisper_vocab & vocab, const float * logits, int n_logits, float others) {
    const float * times = logits + vocab.token_beg;
    const int     n     = n_logits - vocab.token_beg;
    const float   top   = whisper_max(times, n);
    const float   sum   = whisper_sum_exp(times, n, top);
    return sum > 0.0f && logf(sum) + top > others;
}

void Hook::run(whisper_context & ctx, whisper_state & state, float * logits) {
    whisper_decoder * decoder = nullptr;
    for (auto & d : state.decoders) {
        if (d.logits.data() == logits) { decoder = &d; }
    }
    WHISPER_ASSERT(decoder);
    auto & tokens = decoder->sequence.tokens;
    const auto & v = ctx.vocab;
    const int n_logits = v.n_vocab;

    if (tokens.empty()) { // the first token of an attempt, before the paths part: one thread, and no word is open
        live.clear();
        done.clear();
        for (const auto & s : state.result_all) { done += s.text; }
        return;
    }

    std::vector<int> ids;
    std::string before = done;
    size_t run = before.size();
    for (const auto & t : tokens) {
        ids.push_back(t.id);
        if (t.id < v.token_eot) { before += vocab->text(t.id); } else { run = before.size(); }
    }
    std::vector<evidence::Live> open;
    {
        std::lock_guard<std::mutex> hold(lock);
        const auto it = live.find(ids);
        if (it != live.end()) { open = it->second; }
    }

    if (open.empty() && pairs.empty() && !rule->wants_pieces()) { return; }

    // What whisper_process_logits takes out after this callback, so that "the best token" is the one it will see.
    // It does the same once more; that changes nothing.
    for (const int id : never) { logits[id] = -INFINITY; }
    const bool last_time = tokens.back().id >= v.token_beg;
    const bool time_before = tokens.size() < 2 || tokens[tokens.size() - 2].id >= v.token_beg;
    if (last_time && time_before) { std::fill(logits + v.token_beg, logits + n_logits, -INFINITY); }
    if (last_time && !time_before) { std::fill(logits, logits + v.token_eot, -INFINITY); }
    if (decoder->has_ts) { std::fill(logits + v.token_beg, logits + v.token_beg + decoder->seek_delta/2, -INFINITY); }

    // the temperature by which the scores were divided
    const float * raw = state.logits.data() + (size_t) decoder->i_batch*n_logits;
    double scale = 1;
    const evidence::Scan text(logits, v.token_eot);
    const float * rest = std::max_element(logits + v.token_eot, logits + n_logits); // the few that are no text
    const int top = text.top() >= *rest && std::isfinite(text.top()) ? text.best() : rest - logits;
    if (logits[top] != raw[top] && logits[top] != 0 && std::isfinite(logits[top])) { scale = raw[top]/logits[top]; }

    const bool text_allowed = !time_comes_next(v, logits, n_logits, std::max(text.top(), whisper_max(logits + v.token_eot, v.token_beg - v.token_eot)));
    evidence::Plan plan = evidence::plan(*vocab, pairs, *rule, likelihood, before, run, open, logits, scale, text_allowed, logits[v.token_eot], &text);
    if (!plan.idle()) {
        const double shift = evidence::apply_guarded(plan, *vocab, logits, n_logits, [&](const float * x) {
            return time_comes_next(v, x, n_logits, whisper_max(x, v.token_beg));
        });
        decoder->sequence.sum_logprobs_all += shift; // orders the paths of the beam search
        tokens.back().plog += shift;                 // what whisper_sequence_score adds up at the end
    }
    if (plan.gate || !plan.idle()) {
        std::lock_guard<std::mutex> hold(lock);
        ids.push_back(0);
        for (const auto & at : plan.next) {
            ids.back() = at.first;
            if (!at.second.live.empty()) { live[ids] = at.second.live; }
        }
        events.push_back({ before, std::move(plan) });
    }
}

static void hook_callback(whisper_context * ctx, whisper_state * state, const whisper_token_data *, int, float * logits, void * user) {
    Hook & hook = *(Hook *) user;
    const int64_t t0 = ggml_time_us();
    {
        std::lock_guard<std::mutex> hold(hook.lock);
        if (hook.inside++ == 0) { hook.since = t0; }
    }
    hook.run(*ctx, *state, logits);
    const int64_t t1 = ggml_time_us();
    hook.us += t1 - t0;
    std::lock_guard<std::mutex> hold(hook.lock);
    if (--hook.inside == 0) { hook.wall_us += std::max<int64_t>(0, t1 - hook.since); }
}

// ---- jobs ---------------------------------------------------------------------------------------------------------

static void quiet(enum ggml_log_level, const char *, void *) {}

// 16 kHz mono 16-bit WAV (as in wcpp_window_decode.cpp)
static bool read_wav(const std::string & path, std::vector<float> & out) {
    std::ifstream f(path, std::ios::binary);
    std::vector<char> b((std::istreambuf_iterator<char>(f)), {});
    if (b.size() < 44 || memcmp(b.data(), "RIFF", 4) || memcmp(b.data() + 8, "WAVE", 4)) { return false; }
    bool format_ok = false;
    for (size_t p = 12; p + 8 <= b.size();) {
        uint32_t n;
        memcpy(&n, b.data() + p + 4, 4);
        const char * d = b.data() + p + 8;
        if (!memcmp(b.data() + p, "fmt ", 4) && p + 24 <= b.size()) {
            uint16_t channels, bits;
            uint32_t rate;
            memcpy(&channels, d + 2, 2); memcpy(&rate, d + 4, 4); memcpy(&bits, d + 14, 2);
            format_ok = channels == 1 && rate == 16000 && bits == 16;
        } else if (!memcmp(b.data() + p, "data", 4)) {
            n = std::min<size_t>(n, b.size() - p - 8);
            out.resize(n/2);
            for (size_t i = 0; i < out.size(); i++) {
                int16_t s;
                memcpy(&s, d + 2*i, 2);
                out[i] = s/32768.0f;
            }
            return format_ok;
        }
        p += 8 + (size_t) n + (n & 1);
    }
    return false;
}

struct Job {
    std::string id, sound, language, prompt, start;
    std::vector<evidence::Pair> pairs;
    int known = 0;
};

static std::vector<Job> read_jobs(const std::string & path) {
    std::ifstream f(path);
    if (!f) { throw std::runtime_error("the job file cannot be read"); }
    std::vector<Job> out;
    std::string line;
    while (std::getline(f, line)) {
        if (line.empty()) { continue; }
        try { // the text of a json error quotes the line
            const json j = json::parse(line);
            Job job { j.value("id", std::to_string(out.size())), j.at("sound"), j.value("language", "zh"), j.value("prompt", ""), j.value("start", ""), {}, j.value("known", 0) };
            for (const auto & e : j.value("evidence", json::array())) {
                evidence::Pair p { e.at("from"), e.at("to"), e.at("weight") };
                if (p.weight > 0 && !p.from.empty() && !p.to.empty() && p.from != p.to) { job.pairs.push_back(p); }
            }
            out.push_back(job);
        } catch (const std::exception &) {
            throw std::runtime_error("job " + std::to_string(out.size()) + " cannot be read");
        }
    }
    return out;
}

static whisper_full_params parameters(whisper_context * ctx, const Job & job, const std::string & vad, int threads, bool previous_text) {
    // server.cpp's own defaults, and the fields of whispercpp_backend.build_request_fields
    whisper_full_params p = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
    p.strategy         = WHISPER_SAMPLING_BEAM_SEARCH;
    p.print_progress   = p.print_realtime = p.print_special = false;
    p.language         = job.language.c_str();
    p.n_threads        = threads;
    p.max_len          = 60;
    p.token_timestamps = true;
    p.greedy.best_of   = 5;
    p.beam_search.beam_size = 5;
    p.temperature      = 0.0f;
    p.temperature_inc  = 0.2f;
    p.no_speech_thold  = 0.6f;
    p.entropy_thold    = 2.4f;
    p.logprob_thold    = -1.0f;
    p.no_context       = true;
    p.suppress_nst     = true;
    p.initial_prompt   = job.prompt.c_str();
    p.carry_initial_prompt = !job.prompt.empty();
    p.start_prompt     = job.start.c_str(); // read_jobs' caller has put the space before it
    const int longest  = whisper_n_text_ctx(ctx)/2 - 1;
    p.n_max_text_ctx   = previous_text ? longest + 1 : job.prompt.empty() ? 0 : std::min(whisper_token_count(ctx, job.prompt.c_str()), longest) + 1;
    p.vad              = !vad.empty();
    p.vad_model_path   = vad.c_str();
    p.vad_params.threshold               = 0.5f;
    p.vad_params.min_speech_duration_ms  = 0;
    p.vad_params.min_silence_duration_ms = 2000;
    p.vad_params.max_speech_duration_s   = FLT_MAX;
    p.vad_params.speech_pad_ms           = 400;
    p.vad_params.samples_overlap         = 0.1f;
    return p;
}

// a character may be cut between two tokens or segments
static std::string dump(const json & j) { return j.dump(-1, ' ', false, json::error_handler_t::replace); }

static json traced(const Hook & hook, const std::string & text) {
    json out = json::array();
    for (const auto & e : hook.events) {
        if (text.compare(0, e.before.size(), e.before) != 0) { continue; } // a path that was given up
        json seen = json::array();
        for (const auto & s : e.plan.seen) {
            const std::string & t = hook.vocab->text(s.id);
            seen.push_back({ { "text", t }, { "gap", s.gap }, { "weight", s.weight }, { "ngram", s.ngram }, { "bonus", s.bonus },
                             { "best", s.best }, { "wins", s.wins }, { "written", text.compare(e.before.size(), t.size(), t) == 0 } });
        }
        out.push_back({ { "before", e.before }, { "best", e.plan.best < 0 ? "" : hook.vocab->text(e.plan.best) }, { "open", e.plan.open }, { "third", e.plan.third }, { "guard_end", e.plan.stopped }, { "seen", seen } });
    }
    return out;
}

static std::vector<std::string> split(const std::string & s, char by) {
    std::vector<std::string> out(1);
    for (const char c : s) {
        if (c == by) { out.push_back(""); } else { out.back() += c; }
    }
    return out;
}

static void read_table(const std::string & path, evidence::Personal & table) {
    std::ifstream f(path);
    if (!f) { throw std::runtime_error("the table cannot be read"); }
    std::string line;
    for (int n = 1; std::getline(f, line); ++n) {
        const auto parts = split(line, '\t');
        std::vector<int> texts;
        bool good = parts.size() == 2;
        for (const auto & t : split(good ? parts[1] : "", ' ')) {
            good = good && !t.empty() && t.size() < 10 && t.find_first_not_of("0123456789") == std::string::npos;
            if (good) { texts.push_back(std::stoi(t)); }
        }
        if (!good || !table.add(split(parts[0], ' '), texts)) { throw std::runtime_error("row " + std::to_string(n) + " of the table cannot be read"); }
    }
    if (f.bad()) { throw std::runtime_error("the table cannot be read"); }
}

struct Evidence { // what an arm knows about the text before a place
    std::unique_ptr<evidence::Ngram>    ngram;
    std::unique_ptr<evidence::General>  general;
    std::unique_ptr<evidence::Personal> personal;

    explicit Evidence(std::map<std::string, std::string> & o) {
        const std::string arm = o["arm"];
        if (arm == "G" || arm == "GE" || arm == "GP") {
            ngram = load_ngram(o["ngram"]);
            general.reset(new evidence::General(*ngram));
        }
        if (arm == "P" || arm == "GP") {
            personal.reset(new evidence::Personal(std::stod(o["mu"]), std::stod(o["floor"]), ngram.get()));
            read_table(o["personal"], *personal);
        }
    }
    const evidence::Likelihood * likelihood() const {
        if (personal) { return personal.get(); }
        return general.get();
    }
};

static int decode(std::map<std::string, std::string> & o) {
    const std::string arm = o["arm"];
    if (!std::set<std::string>{ "N", "G", "P", "GP", "E", "GE" }.count(arm)) { throw std::runtime_error("no such arm"); }
    const bool pairs = arm == "E" || arm == "GE";
    const Evidence known(o);
    evidence::Rule rule;
    rule.gap         = std::stod(o["gap"]);
    rule.beta        = pairs ? std::stod(o["beta"]) : 0;
    rule.beta_ngram  = known.likelihood() ? std::stod(o["weight"]) : 0;
    rule.ngram_least = std::stod(o["threshold"]);
    rule.ngram_most  = std::stod(o["most"]);
    rule.from_loser  = !o.count("to-winner");
    if (!rule.from_loser && (o.count("from-loser") || o.count("ngram-from-loser"))) { throw std::runtime_error("either the loser pays or the winner gets it"); }
    rule.look        = known.likelihood() != nullptr;
    auto jobs = read_jobs(o["jobs"]);
    for (auto & j : jobs) {
        if (!j.start.empty()) { j.start = " " + j.start; }
    }

    whisper_context_params cp = whisper_context_default_params();
    cp.use_gpu    = !o.count("cpu");
    cp.flash_attn = !o.count("no-flash-attn");
    std::unique_ptr<whisper_context, void (*)(whisper_context *)> ctx(whisper_init_from_file_with_params(o["model"].c_str(), cp), whisper_free);
    if (!ctx) { throw std::runtime_error("the model does not load"); }

    std::vector<std::string> texts;
    for (int i = 0; i < whisper_token_eot(ctx.get()); ++i) { texts.push_back(whisper_token_to_str(ctx.get(), i)); }
    const evidence::Vocabulary vocab(texts);
    std::vector<int> never;
    const auto & by_text = ctx->vocab.token_to_id; // as whisper_process_logits
    for (const std::string & t : non_speech_tokens) {
        for (const std::string & s : { t, " " + t }) {
            if (by_text.count(s)) { never.push_back(by_text.at(s)); }
        }
    }
    for (const char * s : { " -", " '" }) {
        if (by_text.count(s)) { never.push_back(by_text.at(s)); }
    }

    std::ofstream out(o["out"], std::ios::trunc), trace;
    if (!out) { throw std::runtime_error("the output cannot be written"); }
    if (o.count("trace")) {
        trace.open(o["trace"], std::ios::trunc);
        if (!trace) { throw std::runtime_error("the trace cannot be written"); }
    }
    for (size_t n = 0; n < jobs.size(); ++n) {
        const Job & job = jobs[n];
        std::vector<float> pcm;
        if (!read_wav(job.sound, pcm)) { throw std::runtime_error("job " + std::to_string(n) + ": not a 16 kHz mono 16-bit wav"); }
        whisper_full_params p = parameters(ctx.get(), job, o["vad"], std::stoi(o["threads"]), !o.count("no-previous-text"));
        Hook hook;
        hook.vocab = &vocab;
        hook.rule  = &rule;
        hook.likelihood = known.likelihood();
        hook.never = never;
        if (known.personal) {
            const int64_t t = ggml_time_us();
            known.personal->know(job.known);
            hook.us = hook.wall_us = ggml_time_us() - t;
        }
        if (pairs) { hook.pairs = job.pairs; }
        if (arm != "N") {
            p.logits_filter_callback = hook_callback;
            p.logits_filter_callback_user_data = &hook;
        }
        const int64_t t0 = ggml_time_us();
        if (whisper_full(ctx.get(), p, pcm.data(), (int) pcm.size()) != 0) { throw std::runtime_error("job " + std::to_string(n) + ": whisper_full failed"); }
        const double ms = (ggml_time_us() - t0)/1000.0;

        std::string text;
        json segments = json::array();
        for (int i = 0; i < whisper_full_n_segments(ctx.get()); i++) {
            const char * s = whisper_full_get_segment_text(ctx.get(), i);
            segments.push_back({ whisper_full_get_segment_t0(ctx.get(), i)*0.01, whisper_full_get_segment_t1(ctx.get(), i)*0.01, s });
            text += s;
        }
        const json seen = traced(hook, text);
        std::set<std::string> gates, moved, third, guard_end;
        for (const auto & e : seen) {
            gates.insert(e["before"].get<std::string>());
            if (e["third"]) { third.insert(e["before"].get<std::string>()); }
            if (e["guard_end"]) { guard_end.insert(e["before"].get<std::string>()); }
            for (const auto & s : e["seen"]) {
                if (s["written"] && !s["best"] && (s["bonus"] > 0 || s["wins"])) { moved.insert(e["before"].get<std::string>()); }
            }
        }
        out << dump({ { "id", job.id }, { "text", text }, { "segments", segments }, { "sound_s", pcm.size()/16000.0 }, { "ms", ms },
                      { "hook_ms", hook.wall_us/1000.0 }, { "hook_cpu_ms", hook.us/1000.0 }, { "gates", gates.size() }, { "moved", moved.size() },
                      { "third", third.size() }, { "guard_end", guard_end.size() } }) << std::endl;
        if (trace.is_open()) { trace << dump({ { "id", job.id }, { "places", seen } }) << std::endl; }
        if ((n + 1) % 50 == 0) { fprintf(stderr, "%d of %d\n", (int) n + 1, (int) jobs.size()); }
    }
    if (!out) { throw std::runtime_error("the output cannot be written"); }
    fprintf(stderr, "finished, %d jobs\n", (int) jobs.size());
    return 0;
}

static int compare(std::map<std::string, std::string> & o) {
    const Evidence known(o);
    if (!known.likelihood()) { throw std::runtime_error("this arm has nothing to compare with"); }
    if (known.personal) { known.personal->know(std::stoi(o["known"])); }
    std::string line;
    while (std::getline(std::cin, line)) {
        const auto parts = split(line, '\t');
        if (parts.size() != 3 || parts[1].empty() || parts[2].empty()) { throw std::runtime_error("a line that is not three texts"); }
        const auto c = evidence::Contests(known.likelihood(), parts[0], parts[1]).with(parts[2]);
        if (c.held) { printf("%.9g\n", c.ratio); } else { puts("none"); }
    }
    return 0;
}

int main(int argc, char ** argv) {
    std::map<std::string, std::string> o = { { "arm", "N" }, { "gap", "1.5" }, { "beta", "2" }, { "weight", "0.2" }, { "threshold", "4.605170186" },
        { "most", "5" }, { "mu", "4" }, { "floor", "5e-5" }, { "known", "0" }, { "threads", "4" } };
    const std::set<std::string> flags = { "cpu", "no-flash-attn", "no-previous-text", "from-loser", "ngram-from-loser", "to-winner", "compare" };
    const std::set<std::string> values = { "model", "vad", "jobs", "out", "arm", "ngram", "personal", "known", "gap", "weight", "threshold", "most", "mu", "floor",
        "beta", "trace", "threads" };
    try {
        for (int i = 1; i < argc; ++i) {
            const std::string name = std::string(argv[i]).substr(0, 2) == "--" ? argv[i] + 2 : "";
            if (flags.count(name)) { o[name] = "1"; }
            else if (values.count(name) && i + 1 < argc) { o[name] = argv[++i]; }
            else { throw std::runtime_error("usage: see the top of the source"); }
        }
        whisper_log_set(quiet, nullptr);
        ggml_log_set(quiet, nullptr);
        return o.count("compare") ? compare(o) : decode(o);
    } catch (const std::exception & e) {
        fprintf(stderr, "failed: %s\n", e.what());
        return 1;
    }
}
