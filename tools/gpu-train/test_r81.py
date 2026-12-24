#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""CPU tests of what is new in r8.1 (#293): the lecture case, the seams, the prompts of every use, the gate, and
that the trainer without --row-prompts still gives r8's tokens. Made-up sentences only.

Run (needs torch, transformers and the turbo tokenizer in the Hugging Face cache, as test_train_main_cpu):
    python -m unittest -v test_r81        # from tools/gpu-train
"""
import collections
import contextlib
import gzip
import hashlib
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "..", "src")]

import build_joined_rows as joined
import data_sense
import leave_out
import lecture_case
import list_words
import more_rows
import one_form
import probe_prompts
import probe_watch
import prompt_arms
import row_prompts as rp
import test_train_main_cpu as smoke
import train_lora_r32 as trainer
import verify_items_r81 as verify
from test_train_main_cpu import load_processor
from whisperwriter import homophone_candidates as hc


def lecture(n, week="week1_1"):
    return f"/x/{n:05d}_clips_{week}-clips_{n:03d}-{week}.wav.wav"


class Case(unittest.TestCase):
    def tables(self, sentence="", table=""):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for name, text in (("s", sentence), ("t", table)):
            with open(os.path.join(d.name, name), "w", encoding="utf-8") as f:
                f.write(text)
        return lecture_case.Tables(os.path.join(d.name, "s"), os.path.join(d.name, "t"))

    def test_only_sure_entries_and_the_sentence_before_the_table(self):
        t = self.tables("week1_1/0007\tbert\tbert\tsure\ta person here\nweek1_1/0008\tgem\tGEM\tunsure\t?\n",
                        "bert\tBERT\tproper\tsure\ngem\tGEM\tproper\tsure\nloss\tloss\tcommon\tsure\nfoo\tFoo\tother\tdepends\n")
        c = collections.Counter()
        self.assertEqual(t.write("用 bert 算 loss", ("week1_1", 1), counts=c), "用 BERT 算 loss")
        self.assertEqual(t.write("用 bert 算", ("week1_1", 7), counts=c), "用 bert 算")
        self.assertEqual(t.write("gem 跟 foo 跟 bar", ("week1_1", 8), counts=c), "gem 跟 foo 跟 bar")
        self.assertEqual((c["case", "bert"], c["unsure", "gem"], c["depends", "foo"], c["not in the tables", "bar"]), (1, 1, 1, 1))

    def test_other_letters_only_in_step_b(self):
        t = self.tables(table="cycle gan\tCycle GAN\tproper\tunsure\tCycleGAN\n")
        self.assertEqual(t.write("叫 cycle gan 的", ("w", 1)), "叫 cycle gan 的")
        self.assertEqual(t.write("叫 cycle gan 的", ("w", 1), letters=True), "叫 CycleGAN 的")

    def test_a_table_that_changes_letters_is_refused(self):
        with self.assertRaises(SystemExit):
            self.tables(table="gan\tGANs\tacronym\tsure\n")


class StartGate(unittest.TestCase):
    """`launch_r81.sh train` against the file of the start gate. `docker` and `nohup` are stand-ins that leave a mark."""
    FILES = ("train_mix.jsonl", "dev.jsonl", "prompts.jsonl", "dev-prompts.jsonl")

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root, self.mark = d.name, os.path.join(d.name, "launched")
        self.data, code, stand_in = (os.path.join(d.name, *p) for p in (("r8.1", "data"), ("r8.1", "repo"), ("bin",)))
        for folder in (self.data, code, stand_in):
            os.makedirs(folder)
        for name in ("launch_r81.sh", "start_ok.sh"):
            shutil.copy(os.path.join(HERE, name), code)
        for name in ("docker", "nohup"):
            with open(os.path.join(stand_in, name), "w") as f:
                f.write(f"#!/bin/sh\ntouch '{self.mark}'\n")
            os.chmod(os.path.join(stand_in, name), 0o755)
        self.launch = os.path.join(code, "launch_r81.sh")
        self.env = {**os.environ, "GPU_TRAIN_DIR": d.name, "PATH": f"{stand_in}:{os.environ['PATH']}"}
        for name in self.FILES:
            with open(os.path.join(self.data, name), "w") as f:
                f.write(name)
        self.lines = [f"{hashlib.sha256(n.encode()).hexdigest()}  {n}\n" for n in self.FILES]
        self.put("GATES_OK", self.lines, 1000)

    def put(self, name, lines, at):
        path = os.path.join(self.data, name)
        with open(path, "w") as f:
            f.writelines(lines)
        os.utime(path, (at, at))

    def train(self, *more):
        done = subprocess.run(["bash", self.launch, "train", *more], env=self.env, capture_output=True, text=True, timeout=30)
        for _ in range(100 if done.returncode == 0 else 1):              # the launch goes on behind the command
            if os.path.exists(self.mark):
                break
            time.sleep(0.05)
        return done.returncode, os.path.exists(self.mark), done.stderr

    def test_the_right_file_starts_it(self):
        self.put("START_OK", self.lines, 2000)
        self.assertEqual(self.train()[:2], (0, True))

    def test_anything_else_is_refused_and_nothing_is_launched(self):
        other = [self.lines[0].replace(self.lines[0][:8], "0" * 8), *self.lines[1:]]
        for what, lines, at in (("no file", None, 0), ("older than the gates", self.lines, 500), ("other digests", other, 2000), ("a line missing", self.lines[:3], 2000),
                                ("one line only", self.lines[:1], 2000), ("another order", self.lines[::-1], 2000), ("empty", [], 2000),
                                ("a line more", [*self.lines, self.lines[0]], 2000)):
            with self.subTest(what):
                if lines is not None:
                    self.put("START_OK", lines, at)
                for more in ((), ("--smoke", "2")):
                    status, launched, said = self.train(*more)
                    self.assertEqual((status, launched), (2, False))
                    self.assertIn("the start gate has not passed for these files", said)

    def test_another_folder_needs_a_gate_of_its_own(self):
        self.put("START_OK", self.lines, 2000)
        os.makedirs(os.path.join(self.root, "r8.1", "data-B"))
        self.env["DATA_DIR"] = "data-B"
        self.assertEqual(self.train()[:2], (2, False))
        for name in ("../data", "data-", "other", "data-B/x"):
            self.env["DATA_DIR"] = name
            code, launched, said = self.train()
            self.assertEqual((code, launched, "DATA_DIR is data or" in said), (2, False, name != "data-B"), name)
        self.env["DATA_DIR"] = "data-B"
        for name in (*self.FILES, "GATES_OK", "START_OK"):
            shutil.copy2(os.path.join(self.data, name), os.path.join(self.root, "r8.1", "data-B"))
        self.assertEqual(self.train()[:2], (0, True))

    def test_the_pipeline_asks_too(self):
        with open(os.path.join(HERE, "pipeline_r81.sh"), encoding="utf-8") as f:
            text = f.read()
        self.assertLess(text.index('bash "$C/start_ok.sh" "$DATA" || exit 2'), text.index("train_lora_r32.py"))
        self.assertIn('rm -f "$DATA/GATES_OK" "$DATA/START_OK"', text)


class ProbeStart(unittest.TestCase):
    """`launch_probes.sh run`: `docker` and `nvidia-smi` are stand-ins. Whatever an arm does, the next one gets the card."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.p, stand_in = os.path.join(d.name, "r8.1", "probes"), os.path.join(d.name, "bin")
        for folder in (os.path.join(self.p, "repo"), os.path.join(self.p, "data"), stand_in):
            os.makedirs(folder)
        with open(os.path.join(HERE, "launch_probes.sh"), encoding="utf-8") as f:
            text = f.read().replace("/usr/bin/nvidia-smi", "nvidia-smi")
        self.launch = os.path.join(self.p, "repo", "launch_probes.sh")
        with open(self.launch, "w", encoding="utf-8") as f:
            f.write(text)
        self.stand_in = stand_in
        self.lock = os.path.join(d.name, "gpu1.lock")
        self.put("nvidia-smi", "echo 3")
        self.env = {**os.environ, "GPU_TRAIN_DIR": d.name, "PATH": f"{stand_in}:{os.environ['PATH']}", "PAUSE": "0", "DETACHED": "1"}
        for arm in "NH":
            with open(os.path.join(self.p, "data", f"GATES_OK-{arm}"), "w") as f:
                f.write("x")

    def put(self, name, body):
        path = os.path.join(self.stand_in, name)
        with open(path, "w") as f:
            f.write(f"#!/bin/bash\n{body}\n")
        os.chmod(path, 0o755)

    def run_arms(self, *arms):
        done = subprocess.run(["bash", self.launch, "run", *arms], env=self.env, capture_output=True, text=True, timeout=60)
        ends = {arm: sorted(n for n in ("DONE", "FAILED") if os.path.exists(os.path.join(self.p, "logs", f"probe-{arm}", n))) for arm in "NH"}
        return done.returncode, ends, done.stdout + done.stderr

    # the arm is docker's last argument; flock -n says whether this very run holds the lock
    DOCKER = 'arm="${@: -1}"; L="%s/logs/probe-$arm"; mkdir -p "$L"; echo "$arm $(flock -n "%s" true && echo free || echo held)" >> "%s/course"; '

    def docker(self, rest):
        self.put("docker", self.DOCKER % (self.p, self.lock, self.p) + rest)

    def course(self):
        with open(os.path.join(self.p, "course")) as f:
            return f.read().split("\n")[:-1]

    def test_both_arms_run_in_the_order_asked_for_and_hold_the_lock(self):
        self.docker('touch "$L/DONE"')
        status, ends, _ = self.run_arms("H", "N")
        self.assertEqual((status, ends, self.course()), (0, {"N": ["DONE"], "H": ["DONE"]}, ["H held", "N held"]))
        self.assertEqual(subprocess.run(["flock", "-n", self.lock, "true"]).returncode, 0)
        self.assertIn("H is DONE already", self.run_arms("H", "N")[2])
        self.assertEqual(len(self.course()), 2)

    def test_an_arm_that_dies_says_so_and_does_not_hold_the_card(self):
        self.docker('[[ "$arm" == H ]] && kill -9 $$; touch "$L/DONE"')
        self.assertEqual(self.run_arms("H", "N")[1], {"H": ["FAILED"], "N": ["DONE"]})
        self.assertEqual(self.course(), ["H held", "N held"])

    def test_a_card_in_use_or_an_arm_without_its_checks_is_refused(self):
        self.docker('touch "$L/DONE"')
        self.put("nvidia-smi", "echo 5000")
        self.assertEqual(self.run_arms("N")[1]["N"], ["FAILED"])
        os.remove(os.path.join(self.p, "data", "GATES_OK-H"))
        self.assertEqual(self.run_arms("H")[0], 2)
        self.assertEqual(self.run_arms("control")[0], 2)
        self.assertFalse(os.path.exists(os.path.join(self.p, "course")))


class ProbeNight(unittest.TestCase):
    """`run_probes.sh` with stand-ins for docker, the launcher and the record keeper; probe_watch.py is the real one."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.p, self.bin = os.path.join(d.name, "r8.1", "probes"), os.path.join(d.name, "bin")
        self.copy = os.path.join(self.p, "repo", "tools", "gpu-train")
        for folder in (self.copy, self.bin, *(os.path.join(self.p, n) for n in ("data", "record", "starter"))):
            os.makedirs(folder)
        for name in ("run_probes.sh", "probe_watch.py"):
            shutil.copy(os.path.join(HERE, name), os.path.join(self.p, "starter"))
        self.record = os.path.join(d.name, "record.log")
        self.write(self.record, self.log())
        self.write(os.path.join(self.bin, "docker"), '#!/bin/bash\n[[ "$1" == ps ]] && { [[ -e "%s/up" ]] && echo 1; exit 0; }\n[[ "$1" == stop ]] && touch "%s/stopped"\nexit 0\n' % (self.p, self.p))
        self.write(os.path.join(self.bin, "by_hand.sh"), f'echo "$*" >> "{self.p}/by_hand"\n')
        self.env = {**os.environ, "GPU_TRAIN_DIR": d.name, "PATH": f"{self.bin}:{os.environ['PATH']}", "CONTROL_LOG": self.record, "PAUSE": "0", "EVERY": "0.1",
                    "BY_HAND": os.path.join(self.bin, "by_hand.sh"), "GOING": "1"}

    @staticmethod
    def write(path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, 0o755)

    @staticmethod
    def log(off=0.0, n=20, each=9.4, loss=None):
        return "".join(f"[x] rank0: step={i}/1200 loss={loss if loss and i == n else format(.4 + i / 100 + (off if i > 2 else 0), '.4f')} ce=0.3 ctc=6.5 lr={i * 5e-7:g} "
                       f"gnorm=nan elapsed_s={i * each:.1f} epoch=0\n" for i in range(1, n + 1))

    def launcher(self, logs, run="true"):
        """logs: {arm: what its log says}; run: what `launch_probes.sh run ARM` does."""
        for arm, text in logs.items():
            self.write(os.path.join(self.bin, "log-" + arm), text)
        self.write(os.path.join(self.copy, "launch_probes.sh"), f'''P="{self.p}"
if [[ "$1" == smoke ]]; then L="$P/logs/smoke-$2"; mkdir -p "$L"; cp "{self.bin}/log-$2" "$L/smoke-$2.log"; touch "$L/DONE"; echo "smoke $2" >> "$P/course"; exit; fi
arm="$2"; L="$P/logs/probe-$arm"; mkdir -p "$L"; echo "run $arm" >> "$P/course"; {run}\n''')

    def night(self, *words):
        done = subprocess.run(["bash", os.path.join(self.p, "starter", "run_probes.sh"), *words], env=self.env, capture_output=True, text=True, timeout=60)
        course = os.path.join(self.p, "course")
        with contextlib.suppress(FileNotFoundError):
            with open(course) as f:
                return done.returncode, done.stdout + done.stderr, f.read().split("\n")[:-1]
        return done.returncode, done.stdout + done.stderr, []

    def test_nothing_starts_when_the_controls_steps_are_not_those_of_the_record(self):
        self.launcher({"control": self.log(.02), "N": self.log(.05)})
        status, said, course = self.night("try", "N")
        self.assertEqual((status, course), (1, ["smoke control"]))
        self.assertIn("not the control's steps", said)
        self.assertFalse(os.path.exists(os.path.join(self.p, "TRIED-control")))

    def test_an_arm_with_the_controls_steps_is_no_arm(self):
        self.launcher({"control": self.log(.0009), "N": self.log(.0009)})
        status, said, course = self.night("try", "N")
        self.assertEqual((status, course), (1, ["smoke control", "smoke N"]))
        self.assertIn("other prompts and the same steps", said)

    def test_an_arm_starts_only_when_all_is_there(self):
        self.launcher({"control": self.log(), "N": self.log(.05), "H": self.log(.05)}, 'touch "$L/DONE"')
        self.assertEqual(self.night("try", "N", "H")[0], 0)
        need = ["YES-N", "KEPT_OUT-N", "record/N-before.json", "data/GATES_OK-N"]
        for i, name in enumerate(need):
            status, said, course = self.night("go", "N")
            self.assertEqual((status, "run N" in course), (2, False))
            self.assertIn(name + " is missing", said)
            self.write(os.path.join(self.p, name), "x")
        self.assertEqual(self.night("go", "H", "N")[0], 2)
        self.assertNotIn("run N", self.night("go", "H", "N")[2])              # one arm that is not ready holds the call back, not half of it
        status, said, course = self.night("go", "N")
        self.assertEqual((status, course[-1]), (0, "run N"))
        with open(os.path.join(self.p, "by_hand")) as f:
            self.assertEqual(f.read(), "after N\n")

    def ready(self):
        for arm in "HN":
            for name in ("TRIED-control", f"TRIED-{arm}", f"YES-{arm}", f"KEPT_OUT-{arm}", f"record/{arm}-before.json", f"data/GATES_OK-{arm}"):
                self.write(os.path.join(self.p, name), "x")

    WELL = 'touch "$L/DONE"'

    def whole_night(self, logs, run=WELL, ready="HN", judge="", **env):
        """night_probes.sh from the first to the last line; returns (its last word, what the launcher was asked, the whole course, judged?)."""
        for name in ("night_probes.sh",):
            shutil.copy(os.path.join(HERE, name), os.path.join(self.p, "starter"))
        for arm in ready:
            for name in (f"YES-{arm}", f"KEPT_OUT-{arm}", f"record/{arm}-before.json", f"data/GATES_OK-{arm}"):
                self.write(os.path.join(self.p, name), "x")
        self.write(os.path.join(self.bin, "by_hand.sh"), f'echo x > "{self.p}/record/$2-$1.json"\n')
        self.write(os.path.join(self.bin, "judge.sh"), f'echo "$#" > "{self.p}/judged"\n{judge}\n')
        mark = os.path.join(self.p, "other.log")
        self.write(mark, "DONE judge\nCARD FREE nib3-script 23:59 well\n")
        self.launcher(logs, run)
        done = subprocess.run(["bash", os.path.join(self.p, "starter", "night_probes.sh")], capture_output=True, text=True, timeout=90, env={
            **self.env, "NIGHT": "1", "MARK_LOG": mark, "JUDGE": os.path.join(self.bin, "judge.sh"), "AGAIN": "0", **env})

        def read(name):
            with contextlib.suppress(FileNotFoundError), open(os.path.join(self.p, name)) as f:
                return f.read().strip()
            return ""
        return read("NIGHT"), read("course").split("\n"), done.stdout + done.stderr, read("judged")

    ALIKE = property(lambda self: {"control": self.log(.0009), "N": self.log(.05), "H": self.log(.05)})

    def test_the_night_when_all_is_well(self):
        end, course, said, judged = self.whole_night(self.ALIKE)
        self.assertEqual((end, course, judged), ("DONE: both arms and the judging", ["smoke control", "smoke N", "smoke H", "run H", "run N"], "4"), said)

    def test_the_night_when_the_judging_dies_or_hangs(self):
        lock = os.path.join(self.env["GPU_TRAIN_DIR"], "gpu1.lock")
        for judge, words in (("exit 7", "ended with 7, the lock is free"), (f"flock '{lock}' sleep 60", "ended with 124, the lock is free")):
            with self.subTest(words):
                self.setUp()
                judge = judge.replace(lock, os.path.join(self.env["GPU_TRAIN_DIR"], "gpu1.lock"))
                began = time.time()
                end, course, said, judged = self.whole_night(self.ALIKE, judge=judge, JUDGE_SECONDS="2", LET_GO="0.5")
                self.assertIn(words, end, said)
                self.assertTrue(end.startswith("STOPPED: both arms are DONE"))
                self.assertEqual((course[-2:], judged), (["run H", "run N"], "4"))
                self.assertLess(time.time() - began, 40)

    def test_the_night_when_the_control_differs(self):
        end, course, said, judged = self.whole_night({**self.ALIKE, "control": self.log(.02)})
        self.assertTrue(end.startswith("STOPPED: the 20 steps of the control"), said)
        self.assertEqual((course, judged), (["smoke control"], ""))

    def test_the_night_when_the_first_steps_did_not_end(self):
        """The card was in use after all: the steps are tried again, three times in all."""
        for bad, last in ((1, "DONE"), (3, "STOPPED: the 20 steps of the control and of N, status 3")):
            with self.subTest(bad):
                self.setUp()
                self.launcher({})
                self.write(os.path.join(self.bin, "docker"), "#!/bin/bash\nexit 0\n")
                real = self.launcher

                def failing(logs, run, real=real, bad=bad):
                    real(logs, run)
                    path = os.path.join(self.copy, "launch_probes.sh")
                    with open(path) as f:
                        text = f.read()
                    self.write(path, f'if [[ "$1 $2" == "smoke control" ]]; then echo x >> "{self.p}/tries"; [[ "$(wc -l < "{self.p}/tries")" -gt {bad} ]] || exit 4; fi\n' + text)
                with unittest.mock.patch.object(self, "launcher", failing):
                    end, course, said, _ = self.whole_night(self.ALIKE)
                self.assertTrue(end.startswith(last), said)
                self.assertEqual(course[0], "smoke control" if bad == 1 else "")

    def test_the_night_when_h_is_not_ready_or_only_later(self):
        end, course, said, judged = self.whole_night(self.ALIKE, ready="N")
        self.assertEqual((end, course, judged), ("STOPPED: H is not DONE; no judging", ["smoke control", "smoke N", "run N"], ""), said)
        self.assertIn("H is not ready: YES-H is missing", said)

    def test_the_night_when_h_gets_ready_while_n_runs(self):
        later = " ".join(f'echo x > "$P/{n}";' for n in ("YES-H", "KEPT_OUT-H", "record/H-before.json", "data/GATES_OK-H"))
        end, course, said, judged = self.whole_night(self.ALIKE, f'[[ "$arm" == N ]] && {{ {later} }}; {self.WELL}', ready="N")
        self.assertEqual((end, course, judged), ("DONE: both arms and the judging", ["smoke control", "smoke N", "run N", "smoke H", "run H"], "4"), said)

    def test_the_night_when_a_run_dies(self):
        end, course, said, judged = self.whole_night(self.ALIKE, f'[[ "$arm" == H ]] && {{ echo dead > "$L/FAILED"; exit 1; }}; {self.WELL}')
        self.assertEqual((end, course[-2:], judged), ("STOPPED: H is not DONE; no judging", ["run H", "run N"], ""), said)
        self.assertIn("N: DONE", said)

    def test_the_night_without_the_line_of_the_job_before(self):
        clock = (time.time() + 86400 - 3600)                                  # an hour ago: only tomorrow
        env = {"MARK": "NEVER", "UNTIL": time.strftime("%H:%M", time.localtime(clock))}
        with self.assertRaises(subprocess.TimeoutExpired), unittest.mock.patch.object(subprocess, "run", lambda *a, timeout=None, _run=subprocess.run, **k: _run(*a, timeout=2, **k)):
            self.whole_night(self.ALIKE, **env)
        self.assertFalse(os.path.exists(os.path.join(self.p, "course")))
        with contextlib.suppress(FileNotFoundError):                          # the wait above was cut off, that is no end of a night
            os.remove(os.path.join(self.p, "NIGHT"))
        time.sleep(1)                                                         # its last `sleep` still holds the lock of the night
        soon = time.localtime(time.time() + 1.5)
        end, course, said, _ = self.whole_night(self.ALIKE, MARK="NEVER", UNTIL=time.strftime("%H:%M:%S", soon))
        self.assertTrue(end.startswith("DONE"), said)
        self.assertIn("has come without the line", said)

    def test_a_sick_run_is_stopped_and_the_next_one_starts(self):
        self.ready()
        for sick, words in ((self.log(loss="nan"), "no number at step 20"), (self.log(each=20), "20.0 s a step")):
            with self.subTest(words):
                self.write(os.path.join(self.bin, "sick"), sick)
                self.launcher({}, f'''if [[ "$arm" == N ]]; then touch "$L/DONE"; exit; fi
rm -f "$P/stopped"; cp "{self.bin}/sick" "$L/probe-H.log"; touch "$P/up"; for i in $(seq 100); do [[ -e "$P/stopped" ]] && break; sleep .1; done; rm -f "$P/up"; echo phase=train > "$L/FAILED"''')
                status, said, course = self.night("go", "H", "N")
                self.assertEqual((status, course[-2:]), (0, ["run H", "run N"]))
                self.assertIn("H: STOPPED", said)
                self.assertTrue(os.path.exists(os.path.join(self.p, "stopped")))            # and docker was told so
                self.assertIn(words, said)
                self.assertIn("H: FAILED (phase=train)", said)
                self.assertIn("N: DONE", said)

    def test_what_is_well_and_what_is_not(self):
        logs = os.path.join(self.p, "logs", "probe-N")
        self.assertTrue(probe_watch.well(logs, 18.8)[0])
        self.write(os.path.join(logs, "probe-N.log"), self.log(n=205).replace("elapsed_s=1889.4", "elapsed_s=1889.4"))
        self.assertEqual(probe_watch.well(logs, 18.8), (True, "step 205, loss 2.45, 9.4 s a step"))
        self.assertEqual(probe_watch.well(logs, 18.8, time.time() + 14 * 60)[0], True)
        self.assertEqual(probe_watch.well(logs, 18.8, time.time() + 16 * 60), (False, "nothing written for 16 minutes"))
        self.assertFalse(probe_watch.same(self.record, os.path.join(self.p, "none.log"))[0])
        for off, want in ((0, True), (.0029, True), (.004, False), (.02, False)):      # the mean of all twenty, two of them are the same
            self.write(os.path.join(self.p, "a.log"), self.log(off))
            self.assertEqual(probe_watch.same(os.path.join(self.p, "a.log"), self.record)[0], want, off)
        for old, new in (("loss=0.4100", "loss=0.4110"), ("lr=5e-06", "lr=6e-06")):     # the first step, before any training; the learning rate of step 10
            self.assertIn(old, self.log())
            self.write(os.path.join(self.p, "a.log"), self.log().replace(old, new))
            self.assertFalse(probe_watch.same(os.path.join(self.p, "a.log"), self.record)[0], new)


class StockNight(unittest.TestCase):
    """`night_stock.sh` with run_probes.sh and probe_watch.py as they are, and stand-ins for docker, the launcher, the records and the judging."""
    write, log = staticmethod(ProbeNight.write), staticmethod(ProbeNight.log)

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root, self.p, self.bin = d.name, os.path.join(d.name, "r8.1", "stock"), os.path.join(d.name, "bin")
        for name in ("night_stock.sh", "run_probes.sh", "probe_watch.py"):
            os.makedirs(os.path.join(self.p, "starter"), exist_ok=True)
            shutil.copy(os.path.join(HERE, name), os.path.join(self.p, "starter"))
        self.write(os.path.join(self.bin, "docker"), "#!/bin/bash\nexit 0\n")
        self.write(os.path.join(self.bin, "by_hand.sh"), f'echo x > "{self.p}/record/$2-$1.json"\n')
        self.write(os.path.join(self.bin, "other.sh"), f'echo "${{SET:-unset}} ${{NIGHT:-unset}}" > "{self.root}/other"\n')
        self.write(os.path.join(self.root, "mark"), "CARD FREE nib3-script\n")
        self.write(os.path.join(self.bin, "steps"), self.log())

    def ready(self, *arms):
        for arm in arms:
            for name in (f"YES-{arm}", f"KEPT_OUT-{arm}", f"record/{arm}-before.json", f"data/GATES_OK-{arm}"):
                self.write(os.path.join(self.p, name), "x")

    def night(self, run='touch "$L/DONE"', smoke="", judge="", **env):
        self.write(os.path.join(self.bin, "judge.sh"), f'echo judge $1 $4 $7 >> "{self.p}/course"\n{judge}\n')
        self.write(os.path.join(self.p, "repo", "tools", "gpu-train", "launch_probes.sh"), f'''P="{self.p}"; [[ "$SET" == stock ]] || exit 9
if [[ "$1" == smoke ]]; then L="$P/logs/smoke-$2"; mkdir -p "$L"; echo "smoke $2" >> "$P/course"; arm="$2"; {smoke or ":"}; cp "{self.bin}/steps" "$L/smoke-$2.log"; touch "$L/DONE"; exit; fi
arm="$2"; L="$P/logs/probe-$arm"; mkdir -p "$L"; echo "run $arm" >> "$P/course"; {run}\n''')
        done = subprocess.run(["bash", os.path.join(self.p, "starter", "night_stock.sh")], capture_output=True, text=True, timeout=90, env={
            **os.environ, "GPU_TRAIN_DIR": self.root, "PATH": f"{self.bin}:{os.environ['PATH']}", "NIGHT": "1", "MARK_LOG": os.path.join(self.root, "mark"), "PAUSE": "0", "EVERY": "0.1",
            "AGAIN": "0", "LET_GO": "0", "GRACE": "2", "BY_HAND": os.path.join(self.bin, "by_hand.sh"), "JUDGE": os.path.join(self.bin, "judge.sh"), "OTHER": os.path.join(self.bin, "other.sh"), **env})

        def read(path):
            with contextlib.suppress(FileNotFoundError), open(path) as f:
                return f.read().strip()
            return ""
        return read(os.path.join(self.p, "NIGHT")), read(os.path.join(self.p, "course")).split("\n"), done.stdout + done.stderr, read(os.path.join(self.root, "other"))

    def test_all_three_in_their_order_and_the_first_two_are_judged_first(self):
        self.ready("B", "D", "A")
        end, course, said, other = self.night()
        self.assertEqual((end, other), ("DONE: B, D, A and their judging", ""), said)
        self.assertEqual(course, ["smoke B", "run B", "smoke D", "run D", "judge B D", "smoke A", "run A", "judge A"])

    def test_a_waits_after_the_judging_while_the_hold_file_is_there_but_not_for_ever(self):
        for judge, least, words in ((f'( sleep 2; rm "{{p}}/HOLD-A" ) > /dev/null 2>&1 &', 1, "HOLD-A is gone"), ("", 3, "the time is over")):
            with self.subTest(words):
                self.setUp()
                self.ready("B", "D", "A")
                self.write(os.path.join(self.p, "HOLD-A"), "context-set\n")
                self.write(os.path.join(self.p, "HOLD-B"), "nobody holds B\n")
                end, course, said, _ = self.night('date +%s > "$P/at-$arm"; touch "$L/DONE"', judge=f'[[ "$1" == A ]] || date +%s > "{self.p}/at-judge"; ' + judge.replace("{p}", self.p), HOLD_MOST="30" if judge else "3")
                self.assertEqual(course, ["smoke B", "run B", "smoke D", "run D", "judge B D", "smoke A", "run A", "judge A"], said)
                self.assertIn(words, said)
                self.assertNotIn("B is held", said)
                at = {}
                for name in ("judge", "A"):
                    with open(os.path.join(self.p, "at-" + name)) as f:
                        at[name] = int(f.read())
                self.assertGreaterEqual(at["A"] - at["judge"], least)
                self.assertLess(at["A"] - at["judge"], 20)

    def test_an_arm_that_is_ready_later_is_taken_later(self):
        self.ready("D")
        later = " ".join(f'mkdir -p "$P/data"; echo x > "$P/{n}";' for n in ("YES-B", "KEPT_OUT-B", "record/B-before.json", "data/GATES_OK-B"))
        end, course, said, _ = self.night(f'[[ "$arm" == D ]] && {{ {later} }}; touch "$L/DONE"')
        self.assertEqual(course, ["smoke D", "run D", "smoke B", "run B", "judge B D"], said)
        self.assertTrue(end.startswith("STOPPED: DONE are B D; judged are B D"), end)
        self.assertIn("A lacks YES-A", said)

    def test_a_run_that_dies_gives_way_and_the_others_are_judged(self):
        self.ready("B", "D", "A")
        end, course, said, _ = self.night('[[ "$arm" == B ]] && { echo dead > "$L/FAILED"; exit 1; }; touch "$L/DONE"')
        self.assertEqual(course, ["smoke B", "run B", "smoke D", "run D", "judge D", "smoke A", "run A", "judge A"], said)
        self.assertTrue(end.startswith("STOPPED: DONE are D A"), end)

    def test_sick_first_steps_keep_an_arm_from_starting(self):
        self.ready("B", "D", "A")
        self.write(os.path.join(self.bin, "nan"), self.log(loss="nan"))
        end, course, said, _ = self.night(smoke=f'[[ "$arm" == B ]] && {{ cp "{self.bin}/nan" "$L/smoke-B.log"; touch "$L/DONE"; exit; }}')
        self.assertNotIn("run B", course, said)
        self.assertEqual(course[1:3], ["smoke D", "run D"])
        self.assertIn("B does not start", said)

    def test_h_and_n_take_the_card_only_when_none_could_start(self):
        end, course, said, other = self.night()
        self.assertTrue(end.startswith("STOPPED: no arm from the stock model could start"), said)
        self.assertEqual((course, other), ([""], "unset unset"))

    def test_a_judging_that_dies_or_hangs_does_not_stop_the_next_arm(self):
        for judge, words in (("exit 7", "ended with 7, the lock is free"), ("sleep 60", "ended with 124, the lock is free")):
            with self.subTest(words):
                self.setUp()
                self.ready("B", "D", "A")
                end, course, said, _ = self.night(judge=judge, JUDGE_SECONDS="1")
                self.assertIn(words, said)
                self.assertEqual(course[-3:], ["smoke A", "run A", "judge A"])
                self.assertIn("a judging failed", end)


class PromptArms(unittest.TestCase):
    """prompt_arms.py: B is D with the useless prompts out, A has none, and nothing else differs."""
    D = [dict(row=0, use=0, check="a", ts=True, kind="both", list=["x", "y"], said=["x"], text="t", text_kind="other", ids=[1]),
         dict(row=1, use=0, check="b", ts=False, kind="list", list=["z"], said=[], ids=[2]), dict(row=2, use=0, check="c", ts=False, kind="text", text="t", text_kind="real", ids=[3])]
    B = [dict(row=0, use=0, check="a", ts=True, kind="list", list=["x", "y"], said=["x"], ids=[1]), dict(row=1, use=0, check="b", ts=False, kind="none"), D[2]]

    def test_what_is_equal_and_what_is_refused(self):
        prompt_arms.check(self.D, self.B)
        none = [prompt_arms.without_prompt(x) for x in self.D]
        self.assertEqual({prompt_arms.common(x) for x in (self.D, self.B, none)}, {prompt_arms.common(self.D)})
        self.assertEqual(none[0], dict(row=0, use=0, check="a", ts=True, kind="none"))
        for n, change, words in ((0, {"ts": False}, "another row"), (1, dict(self.D[1]), "does not help"), (0, {"list": ["x"]}, "another list"), (0, {"list": None, "kind": "none"}, "another list"),
                                 (2, {"text": None}, "missing"), (1, dict(kind="text", text="t", text_kind="real", ids=[4]), "nowhere"), (1, {"ids": [5]}, "do not agree"),
                                 (0, dict(text="t", text_kind="other"), "does not help")):
            bad = [dict(x) for x in self.B]
            bad[n] = {k: v for k, v in {**bad[n], **change}.items() if v is not None}
            with self.assertRaisesRegex(SystemExit, f"line {n + 1}: .*{words}"):
                prompt_arms.check(self.D, bad)
        with self.assertRaises(SystemExit):
            prompt_arms.check(self.D, self.B[:2])

    def test_what_is_learnt_beside_which_prompt(self):
        tokens = {0: 5, 1: 7, 2: 11}
        self.assertEqual(prompt_arms.beside(self.D, [0, 1, 2], tokens), {"a prompt that helps": (2, 16), "a useless prompt": (2, 12)})
        self.assertEqual(prompt_arms.beside(self.B, [0, 1], tokens), {"a prompt that helps": (1, 5), "no prompt": (1, 7)})


class Probes(unittest.TestCase):
    """probe_prompts.py: the control's own prompts, and what N and H make of them."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = d.name
        self.tok = load_processor().tokenizer
        self.rows = [dict(audio=f"/x/{i}.wav", text=f"第 {i} 句話", duration=2.0, src="cv17") for i in range(120)] + [
            dict(audio=f"/long/{i}.wav", text="很長的一句話" * 40, duration=29.0, src="cv17") for i in range(20)]
        self.words, self.live = [f"Term{i}" for i in range(80)], ", ".join(f"Term{i}" for i in range(49))

    def lines(self):
        return list(probe_prompts.own_draw(trainer, self.tok, self.rows, self.words, self.live))

    def test_the_trainer_sees_the_very_tokens_of_its_own_draw(self):
        lines = self.lines()
        self.assertEqual({x["kind"] for x in lines}, {"none", "list", "text"})
        path = os.path.join(self.d, "p.jsonl")
        joined.write_jsonl(path, lines)
        make = lambda **more: trainer.WhisperASRDataset(self.rows, types.SimpleNamespace(tokenizer=self.tok), label_seed=0, **more)  # noqa: E731
        old = make(timestamp_fraction=.5, prompt_fraction=.5, term_vocab=self.words, live_text=self.live)
        new = make(row_prompts=rp.RowPrompts(path, self.rows), epoch_of=lambda: 0)
        for i, r in enumerate(self.rows):
            self.assertEqual(old.decoder_example(i, r["duration"]), new.decoder_example(i, r["duration"]))

    def test_n_has_the_texts_and_time_stamps_but_no_list(self):
        lines = self.lines()
        without = [probe_prompts.without_lists(x) for x in lines]
        self.assertEqual({x["kind"] for x in without}, {"none", "text"})
        for x, y in zip(lines, without):
            self.assertEqual((x["row"], x["check"], x["ts"]), (y["row"], y["check"], y["ts"]))
            self.assertEqual(y, x if x["kind"] != "list" else {k: x[k] for k in ("row", "use", "check", "ts")} | {"kind": "none"})


class Seams(unittest.TestCase):
    def test_a_space_between_latin_and_chinese_only_when_asked(self):
        texts = ["用的是", "GPU", "跑 loss", "function 好", "嗎"]
        self.assertEqual(joined.join_texts(texts), "用的是GPU跑 loss function 好嗎")
        parts = joined.join_parts(texts, spaced=True)
        self.assertEqual("".join(parts), "用的是 GPU 跑 loss function 好嗎")
        self.assertEqual(len(parts), 5)

    def test_the_times_are_those_of_the_joined_sound(self):
        import numpy as np
        clips, pauses = [np.ones(16000, "f4") * .1, np.ones(8000, "f4") * .1, np.ones(4000, "f4") * .1], [0.0, 0.5, 0.0]
        times = joined.piece_times([len(c) for c in clips], pauses)
        self.assertEqual(times, [(0.0, 1.0), (1.5, 2.0), (2.0, 2.25)])
        self.assertEqual(len(joined.join_audio(clips, pauses, 1)) / 16000, times[-1][1])


# a small dictionary: 公式 and 攻勢 sound the same, 公事 has another tone, 工程 another syllable
DICT = "\n".join(f"{w} {w} [{p}] /x/" for w, p in (
    ("公", "gong1"), ("式", "shi4"), ("攻", "gong1"), ("勢", "shi4"), ("史", "shi3"), ("公式", "gong1 shi4"), ("攻勢", "gong1 shi4"),
    ("公史", "gong1 shi3"), ("天", "tian1"), ("氣", "qi4"), ("天氣", "tian1 qi4"), ("模型", "mo2 xing2"), ("模", "mo2"), ("型", "xing2"),
    ("測試", "ce4 shi4"), ("測", "ce4"), ("試", "shi4"), ("資料", "zi1 liao4"), ("資", "zi1"), ("料", "liao4"), ("檔案", "dang4 an4"),
    ("檔", "dang4"), ("案", "an4"), ("機器", "ji1 qi4"), ("機", "ji1"), ("器", "qi4"), ("學習", "xue2 xi2"), ("學", "xue2"), ("習", "xi2"),
    # the word has a light tone that its last character does not have by itself
    ("東", "dong1"), ("西", "xi1"), ("咚", "dong1"), ("東西", "dong1 xi5"), ("咚西", "dong1 xi5")))
SENTENCES = ["這個公式很長", "天氣很好", "模型在測試", "資料放在檔案", "機器在學習", "學習這個模型", "檔案打不開", "測試資料很多", "公式寫錯了", "機器壞了", "攻勢開始",
             "公史記下", "咚西是什麼"]


class Prompts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.processor = load_processor()
        cls.tokens = rp.Tokens(cls.processor.tokenizer)

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = d.name
        # every word may be listed, and the rare kind of list comes often enough to be seen
        for name, value in (("COMMON", 0), ("OFTEN", 99), ("LISTS", (("none", .2), ("near", .2), ("same", .6)))):
            self.addCleanup(setattr, rp, name, getattr(rp, name))
            setattr(rp, name, value)
        lexicon = hc.Lexicon(hc.parse_cedict(DICT.splitlines()))
        with open(os.path.join(self.d, "counts"), "w", encoding="utf-8") as f:
            f.writelines(f"{w}\t{100 - i}\n" for i, w in enumerate(w for w in lexicon.readings if len(w) == 2))
        self.words = rp.Words(os.path.join(self.d, "counts"), lexicon, ["檔案"])
        self.words.learn(SENTENCES)
        self.lexicon = lexicon
        self.lectures = {"week1_1": {n: f"第{n}句講的是別的事情" for n in range(1, 60)}}
        self.rows = [dict(audio=f"/cv/{i}.wav", text=t, duration=3.0, src="cv17") for i, t in enumerate(SENTENCES * 4)]
        self.rows += [dict(audio=lecture(n), text=self.lectures["week1_1"][n], duration=2.0, src="ntuml") for n in range(30, 50)]
        self.rows += [dict(audio=f"/u/20261201-10000{i}-000.wav", text=f"第 {i} 段口述，用 Docker 測試。", duration=6.0, src="user")
                      for i in range(5)] * 2

    def builder(self, **more):
        return rp.Builder(self.rows, self.words, self.tokens, self.lectures, ["Kafka", "Docker"], ["Kafka", "Redis"],
                          judged=["第20句講的是別的事情"], **more)

    def test_both_engines_begin_a_prompt_their_way(self):
        encode = self.tokens.encode
        self.assertEqual(self.tokens.prompt("甲, 乙", "前文", "faster-whisper"), encode(" 甲, 乙") + encode(" 前文"))
        self.assertEqual(self.tokens.prompt("甲, 乙", "前文", "whisper.cpp"), encode("甲, 乙 前文"))

    def test_the_list_stays_whole_and_the_text_loses_its_old_end(self):
        words, text = ", ".join(["Kubernetes"] * 30), "".join(f"第{i}句" for i in range(60))
        for style in ("whisper.cpp", "faster-whisper"):
            ids, kept = self.tokens.fit(words, text, style)
            self.assertLessEqual(len(ids), 223)
            self.assertTrue(text.endswith(kept) and 0 < len(kept) < len(text))
            self.assertIn(words, self.processor.tokenizer.decode(ids))

    def test_exactly_the_same_sound_is_no_decoy_and_another_tone_is(self):
        self.assertTrue(self.words.sounds_said("攻勢", "這個公式很長"))
        self.assertFalse(self.words.sounds_said("公式", "這個公式很長"))
        self.assertFalse(self.words.sounds_said("公史", "這個公式很長"))
        self.words.near_taken = {}
        self.assertEqual({self.words.near("公式", "這個公式很長", random.Random(i)) for i in range(9)}, {"公史"})

    def test_what_every_use_says_about_itself_is_true(self):
        b, kinds = self.builder(), collections.Counter()
        for use in range(20):
            for i, row in enumerate(self.rows):
                x = b.use(i, row, use)
                kinds[x["kind"]] += 1
                kinds[x.get("list_kind"), x.get("text_kind")] += 1
                for w in x.get("list", ()):
                    self.assertEqual(w in x["said"], rp.said(w, row["text"]), (w, row["text"]))
                    self.assertNotIn("檔案", w)                        # a name that judges the model
                    self.assertEqual(self.words.sounds_said(w, row["text"]), x["list_kind"] == "same" and w in x["near"], w)
                if x.get("list_kind") == "spoken":
                    self.assertTrue(x["said"])
                elif x.get("list_kind") in ("none", "near", "same"):
                    self.assertEqual(x["said"], [])
                if x.get("list_kind") == "same":
                    self.assertEqual(len(x["near"]), 1)
                self.assertNotIn("檔案", x.get("text", ""))
                self.assertNotIn("第20句", x.get("text", ""))           # a sentence of the judging set
                if x.get("text_kind") == "real" and row["src"] == "ntuml":
                    n = int(row["text"][1:3])
                    before = "".join(self.lectures["week1_1"][k] for k in range(1, n))
                    self.assertTrue(before.endswith(x["text"]))
                if x.get("text_kind") in ("other", "shared") and len(row["text"]) >= 3:
                    self.assertNotIn(rp.letters(row["text"]), rp.letters(x["text"]))
                if x.get("text_kind") == "shared":                      # also when a long list has cut the text
                    self.assertTrue(any(rp.said(w, x["text"]) for w, _ in self.words.listable(row["text"])))
                self.assertLessEqual(len(x.get("ids", ())), 223)
        for want in ("none", "list", "text", "both"):
            self.assertGreater(kinds[want], 20)
        self.assertTrue({"real", "shared", "other"} <= {k[1] for k in kinds if isinstance(k, tuple)})
        self.assertTrue({"spoken", "near", "same", "none", "live"} <= {k[0] for k in kinds if isinstance(k, tuple)})

    def test_an_everyday_word_is_no_list_word(self):
        self.words.learn([f"天氣{c}公式" if i < 3 else f"天氣{c}" for i, c in enumerate("甲乙丙丁戊己庚辛壬癸子")])
        self.assertEqual([w for w, _ in self.words.of("天氣跟公式都好")], ["公式"])

    def test_a_person_lists_names_and_nouns_and_no_sentence(self):
        for text in ("成功路", "國立臺北教育大學", "台中市環中東路", "新營交流道", "成功路。"):
            self.assertTrue(list_words.is_name(rp.bare_label(text)), text)
        for text in ("相信開放政府", "決定回車站", "走回頭路", "補個眠", "台灣數位", "我在成功路", "路", "彩虹龍門關渡大橋"):
            self.assertFalse(list_words.is_name(text), text)
        for word, rank, senses, want in (
                ("竊盜", 30000, [("qie4 dao4", "theft")], "plain"), ("區塊鏈", 30000, [("qu1", "(computing) blockchain")], "rare"),
                ("折射率", 30000, [("zhe2", "refractive index")], "rare"), ("下午茶", 30000, [("xia4", "afternoon tea")], "plain"),
                ("大法官", 30000, [("da4", "grand justice (law)")], "rare"), ("晚餐", 9000, [("wan3", "dinner")], "common"),
                ("書店", 4999, [("shu1", "bookstore")], None), ("往前", 30000, [("wang3", "onward"), ("wang3", "to move forwards")], None),
                ("精準", 30000, [("jing1", "accurate; exact")], None), ("什麼時候", 30000, [("x", "time")], None), ("托皮", 30000, None, None),
                ("宜蘭", 400, [("Yi2 lan2", "city in Taiwan")], "name"), ("宜蘭", 299, [("Yi2 lan2", "city in Taiwan")], None),
                ("哈利", 7000, [("Ha1 li4", "Harry")], None), ("聖誕節", 7000, [("Sheng4 dan4", "Christmas")], None), ("華人", 7000, [("Hua2 ren2", "ethnic Chinese person")], None), ("日方", 7000, [("Ri4 fang1", "the Japanese side")], None),
                ("中美", 7000, [("Zhong1 mei3", "Central America")], None), ("美國", 7000, [("Mei3 guo2", "United States")], "name"), ("湯姆", 7000, [("Tang1 mu3", "Tom (name)")], None),
                ("大衛", 7000, [("Da4 wei4", "(name) David")], None), ("三月", 400, [("San1 yue4", "March")], None), ("十月", 400, [("Shi2 yue4", "tenth month")], None),
                ("資源", 30000, [("Zi1 yuan2", "a county"), ("zi1 yuan2", "resource")], "plain")):
            self.assertEqual(list_words.kind_of(word, senses, rank), want, word)
        self.assertEqual([w for w in ("gradient", "BERT", "best", "e128", "V100") if list_words.is_term(w)], ["gradient", "BERT", "V100"])

    def test_the_list_words_come_from_the_counts_and_the_dictionary(self):
        def put(name, text, opened=open):
            path = os.path.join(self.d, name)
            with opened(path, "wt", encoding="utf-8") as f:
                f.write(text)
            return path
        argv = ["--word-counts", put("c", "# note\n檔案\t3\n網頁\t9\n往前\t5\n宜蘭\t1\n"), "--cedict", put(
            "d.gz", "# note\n網頁 网页 [wang3 ye4] /web page/CL:個|个[ge4]/\n往前 往前 [wang3 qian2] /to move forwards/\n檔案 档案 [dang4 an4] /file/\n"
                    "宜蘭 宜兰 [Yi2 lan2] /city/\n", gzip.open), "--out", os.path.join(self.d, "w")]
        with contextlib.redirect_stdout(io.StringIO()), unittest.mock.patch.multiple(list_words, COMMONEST=2, TOO_COMMON=0, NAMES_FROM=0):
            self.assertEqual(list_words.main(argv), 0)
        self.assertEqual(list_words.read_kinds(os.path.join(self.d, "w")), {"網頁": "common", "檔案": "plain", "宜蘭": "name"})

    def test_only_what_a_person_would_list_stands_on_a_list(self):
        words = rp.Words(os.path.join(self.d, "counts"), self.lexicon, ["檔案"], kinds={
            "公式": "common", "公史": "plain", "檔案": "name", "模型": "rare", "資料": "rare"})
        words.learn(["成功路", "學習這個模型", "我們到成功路", *(f"{c}有資料" for c in "甲乙丙丁")])
        self.assertEqual(dict(words.listable("公式跟模型在成功路用 BERT 開檔案")), {"模型": "rare", "BERT": "Latin", "成功路": "name"})
        # a term is whole: no "gradient" of "gradient descent"; of another run only the known terms in it
        for text, want in (("用 supervised learning train", ["supervised learning"]), ("用 relu sigmoid", []), ("a survey", []), ("用 Learning Rate Decay 跟 learning rate", ["Learning Rate Decay", "learning rate"]),
                           ("yeah 跟 problem", []), ("ReLU", ["ReLU"]),("用 gradient descent 做", ["gradient descent"]), ("調 learning rate 跟 loss", ["learning rate", "loss"]), ("the best 模型", ["模型"]),
                           ("best 的", []), ("train one two three four", []), ("a b", [])):
            self.assertEqual([w for w, _ in words.listable(text)], want, text)
        self.assertIsNone(words.same("這個公式很長", random.Random(0)))    # 攻勢 is no list word here
        self.assertIsNone(words.near("公式", "這個公式很長", random.Random(0)))    # nor 公史: it stands in none of the labels
        words.learn(["這是公史", "這個公式"])
        words.near_taken = {}
        self.assertIsNone(words.near("公式", "這個公式很長", random.Random(0)))    # and now it does, but it is a plain word
        words.kinds["公史"] = "rare"
        words.learn(["這是公史", "這個公式"])
        words.near_taken = {}
        self.assertEqual(words.near("公式", "這個公式很長", random.Random(0)), "公史")
        with unittest.mock.patch.object(rp, "OFTEN", 3):                # rare in the encyclopaedia, but we say it often
            words.learn([*(f"{c}有資料" for c in "甲乙丙丁"), *(f"{c}有模型" for c in "甲乙丙")])
            self.assertEqual(dict(words.listable("資料跟模型")), {"模型": "rare"})

    def test_a_name_is_whole_and_a_piece_of_something_else_is_none(self):
        path = os.path.join(self.d, "places")
        words = ("新北", "北投", "長安", "和政", "政府", "克萊", "花蓮", "桃園", "桃園市", "市民", "人民")
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(f"{w}\t{100 - i}\n" for i, w in enumerate(words))
        words = rp.Words(path, self.lexicon, kinds=dict.fromkeys(("新北", "長安", "和政", "克萊", "花蓮", "桃園", "桃園市"), "name"))
        words.learn(["第一句"])
        for text, want in (("去新北投", []), ("去新北找", ["新北"]), ("台北市長安西路二段", ["長安西路"]), ("人民和政府", []), ("柏克萊的事", []), ("叫克萊的人", ["克萊"]),
                           ("去花蓮玩", ["花蓮"]), ("花蓮港線", ["花蓮港線"]), ("跟桃園市民說", []), ("住桃園市的人", ["桃園市"]), ("到長安", ["長安"]),
                           ("在桃園市市立的", []), ("克萊數字", []), ("去桃園鎮鄉", []), ("去長安鎮玩", ["長安鎮"]), ("國立長安", []), ("市立桃園市", [])):
            self.assertEqual([w for w, _ in words.listable(text)], want, text)

    def test_another_spelling_of_a_said_word_is_no_decoy(self):
        for word, text, want in (("台北市", "臺北市長安西路", True), ("老板", "這位老闆", True), ("台南", "臺北市", False), ("soft-max", "用 softmax 算", True),
                                 ("softmax", "用 soft max 算", True), ("network", "兩個 networks", True), ("loss", "很 lossy", False), ("Kafka", "講 kafka", True)):
            self.assertEqual(rp.said_somehow(word, text), want, (word, text))
        self.rows += [dict(audio=f"/cv/v{i}.wav", text=t, duration=3.0, src="cv17") for i, t in enumerate(["台東路", "臺東路", "我到臺東路"] * 20)]
        b, seen = self.builder(), collections.Counter()
        for u in range(300):
            x = b.use(len(self.rows) - 1, self.rows[-1], u)
            seen["said"] += "臺東路" in x.get("list", ())
            self.assertNotIn("台東路", x.get("list", ()))
        self.assertGreater(seen["said"], 0)
        bad = self.sense([{"row": len(self.rows) - 1, "use": 0, "ts": False, "list": ["台東路", "天氣"]}])
        self.assertEqual(bad["counts"]["listed words that are said in another spelling"], 1)

    def test_a_choice_of_the_recipe_brings_its_own_limits(self):
        limits = {"recipe": {"fewer_lists": 1, "joined": 0.04, "short_windows": 0.5}, "limits": {"x": [0, 1]}, "fewer_lists": {"1": {"y": [1, 2]}, "2": {"y": [5, 6]}},
                  "joined": {"0.04": {"z": [3, 4]}}}
        self.assertEqual(data_sense.limits_of(limits), {"x": [0, 1], "y": [1, 2], "z": [3, 4]})
        for change, words in (({"joined": 0.01}, "no limits for joined 0.01"), ({"joined": 0}, "together"), ({"short_windows": 0}, "together"), ({"fewer_lists": 3}, "no limits for fewer_lists 3")):
            with self.assertRaisesRegex(SystemExit, words):
                data_sense.limits_of({**limits, "fewer_lists": {**limits["fewer_lists"], "3": {}}, "recipe": {**limits["recipe"], **change}})
        with open(os.path.join(HERE, "data_sense_r81.json"), encoding="utf-8") as f:
            whole = json.load(f)
        self.assertEqual((whole["recipe"]["joined"], whole["recipe"]["short_windows"]), (0, 0))      # the maintainer's decision of 2026-12-24
        for joined_rows, short in ((0.04, 0.5), (0, 0)):
            self.assertGreater(len(data_sense.limits_of({**whole, "recipe": {**whole["recipe"], "joined": joined_rows, "short_windows": short}})), 55)
        with self.assertRaisesRegex(SystemExit, "does not say which lists"):
            data_sense.limits_of({**whole, "recipe": {"joined": 0, "short_windows": 0}})
        with open(os.path.join(HERE, "data_sense_r81.json"), encoding="utf-8") as f:
            self.assertGreater(len(data_sense.limits_of(json.load(f))), 20)

    def test_the_loss_learned_under_a_prompt_that_cannot_help(self):
        i, k = (next(i for i, r in enumerate(self.rows) if r["text"] == t) for t in ("這個公式很長", "天氣很好"))
        uses = [{"row": i, "use": 0, "ts": False, "list": ["公式", "資料"]}, {"row": k, "use": 0, "ts": False, "list": ["公式"], "text": "資料很多"}, {"row": i, "use": 1, "ts": False}]
        self.sense([])
        got = data_sense.count(self.rows, uses, data_sense.Truth(self.rows, os.path.join(self.d, "lectures.jsonl")), size=len, passes=1.5)
        self.assertEqual(got["counts"]["loss tokens"], 7 + 5 + 7)          # six and four characters, and an end each
        self.assertEqual((got["counts"]["loss tokens under a list without a said word"], got["counts"]["loss tokens under a text that does not help"]), (5, 5))
        self.assertAlmostEqual(got["shares"]["cv17: loss tokens under a list without a said word, of 100 of all"], 100 * 5 / 19, places=2)
        self.assertEqual(got["counts"]["loss tokens, whole training"], round(19 * 1.5 / 2))
        helps = [{"row": i, "use": 0, "ts": False, "text": "公式錯了", "text_kind": "shared"}]
        got = data_sense.count(self.rows, helps, data_sense.Truth(self.rows, os.path.join(self.d, "lectures.jsonl")), kinds={"公式": "rare"}, size=len)
        self.assertEqual((got["counts"]["texts that help"], got["counts"]["loss tokens under a text that does not help"]), (1, 0))

    def test_fewer_lists_by_one_factor_in_every_source(self):
        user = next(r for r in self.rows if r["src"] == "user")
        for fewer in (1, 2, 3):
            b = self.builder(fewer=fewer)
            for row, has, lists, texts in ((self.rows[0], .05, .34, .28), (self.rows[0], .5, .34, .28), (user, .6, .45, .60)):
                b.listable[b.voice(row)] = has
                (own, helps), (rest, none) = b.shares(row, [("公式", "rare")]), b.shares(row, [])
                mean = [has * x + (1 - has) * y for x, y in zip(own, rest)]
                self.assertAlmostEqual(sum(mean), 1)
                self.assertGreater(min(*own, *rest), 0)                    # and some useless ones stay everywhere
                self.assertAlmostEqual(mean[1] + mean[3], lists / fewer)
                self.assertAlmostEqual(mean[2] + mean[3], texts / (1 if row is user else fewer))
                useful = has * (own[1] + own[3]) * helps / (lists / fewer)
                self.assertLessEqual(useful, rp.SAID_NEVER_OVER + 1e-9)
                self.assertAlmostEqual(useful, min(.16 * fewer, .33, has * .45 / (lists / fewer)))

    def test_a_prompt_has_the_characters_that_the_program_writes(self):
        for text, want in (("台東路", "臺東路"), ("文件", "文件"), ("甲后線", "甲后線"), ("兄台在天台山的舞台", "兄台在天台山的舞臺"), ("郭台銘講台語", "郭台銘講臺語"),
                           ("爲了裏面的祕密", "為了裡面的秘密"), ("一起參選裡長", "一起參選里長"), ("在這裡長大", "在這裡長大"), ("晴空萬裡", "晴空萬里"), ("千萬裡面", "千萬裡面"),
                           ("一鍋濃鬱的粥", "一鍋濃郁的粥"), ("鬱金香", "鬱金香"), ("政冶革命興社會革命", "政治革命與社會革命"), ("政冶地位", "政治地位"), ("臺中捷運綠綫", "臺中捷運綠線"),
                           ("如何控制内容", "如何控制內容"), ("老樹企鵝烏鴉", "老樹企鵝烏鴉"),("里長、萬里、岳飛、游錫堃", "里長、萬里、岳飛、游錫堃")):
            self.assertEqual(one_form.one_form(text), want)
        self.rows += [dict(audio=f"/cv/w{i}.wav", text=t, duration=3.0, src="cv17") for i, t in enumerate(["台東路", "我到台東路去", "這裡沒有"] * 20)]
        b, seen = self.builder(), collections.Counter()
        for u in range(400):
            x = b.use(len(self.rows) - 1, self.rows[-1], u)               # as a decoy and in a text: 臺
            seen["decoy"] += "臺東路" in x.get("list", ())
            self.assertNotIn("台東路", x.get("list", ()))
            self.assertNotIn("台東路", x.get("text", ""))
            x = b.use(len(self.rows) - 2, self.rows[-2], u)               # said: as the label writes it
            seen["said"] += "台東路" in x.get("said", ())
            self.assertNotIn("臺東路", x.get("list", ()))
        self.assertGreater(min(seen["decoy"], seen["said"]), 0)
        b, plain = self.builder(form=rp.AsTheyAre.write), collections.Counter()        # a list whose labels stay as they are
        for u in range(400):
            x = b.use(len(self.rows) - 1, self.rows[-1], u)
            plain.update(w for w in x.get("list", ()) if w in ("台東路", "臺東路"))
        self.assertEqual(set(plain), {"台東路"})
        b, alike = self.builder(), collections.Counter()                       # one that sounds alike too
        with unittest.mock.patch.object(rp, "LISTS", (("near", 1),)), unittest.mock.patch.object(self.words, "near", lambda *_: "台東"):
            for u in range(200):
                alike.update(b.use(0, self.rows[0], u).get("near", ()))
        self.assertEqual(set(alike), {"臺東"})
        with unittest.mock.patch.object(self.words, "_alike", lambda word: ["台東", "公史"]):
            self.assertEqual(self.words._fit("公式", "臺東的公式"), ["公史"])       # said, in another spelling

    def test_a_latin_word_has_one_spelling_in_labels_and_lists(self):
        for text, want in (("用 bert 跟 gan", "用 BERT 跟 GAN"), ("gpt-3 的 transformer", "GPT-3 的 Transformer"), ("a organ in the beginning", "a organ in the beginning"),
                           ("pre-bert berth", "pre-bert berth"), ("用 google colab 跑", "用 Google Colab 跑"), ("用 python 的 numpy 算 pm2.5", "用 Python 的 NumPy 算 PM2.5"), ("加到 ai 上面", "加到 ai 上面"), ("vtas api's", "vtas API's"), ("Bert 說", "Bert 說")):
            self.assertEqual(one_form.names_right(text), want)
        path, out, summary = (os.path.join(self.d, n) for n in ("m", "o", "s"))
        joined.write_jsonl(path, [dict(self.rows[0], text="用 bert"), dict(self.rows[-1], text="用 bert")])
        with contextlib.redirect_stdout(io.StringIO()):
            one_form.main(["--mix", path, "--out", out, "--summary", summary])
        self.assertEqual([r["text"] for r in joined.read_jsonl(out)], ["用 BERT", "用 bert"])                    # never the user's own label
        self.rows += [dict(audio=lecture(300 + i), text=t, duration=2.0, src="ntuml") for i, t in enumerate(["講 PyTorch 的事"] * 4 + ["講 pytorch 的事"])]
        b, seen = self.builder(), collections.Counter()
        self.assertEqual(self.words.listable("講 PyTorch 的事"), [("PyTorch", "Latin")])
        self.assertEqual(self.words.listable("講 pytorch 的事"), [])
        for u in range(300):
            for i in (0, len(self.rows) - 1, len(self.rows) - 2):
                seen.update(w for w in b.use(i, self.rows[i], u).get("list", ()) if w.lower() == "pytorch")
        self.assertEqual(set(seen), {"PyTorch"})
        b.vocabulary, own = ["pytorch"], collections.Counter()                 # the user's list in another spelling than our labels
        user = next(i for i, r in enumerate(self.rows) if r["src"] == "user")
        for u in range(200):
            own.update(w for w in b.use(user, self.rows[user], u).get("list", ()) if w.lower() == "pytorch")
        self.assertEqual(set(own), {"PyTorch"})
        b.live, kinds = ["kafka", "Redis"], collections.Counter()              # the user's real list, but not where the label writes one of its words otherwise
        for text in ("講 Kafka 的事", "講別的事"):
            for u in range(200):
                kinds[text, b.use(user, dict(self.rows[user], text=text), u).get("list_kind")] += 1
        self.assertEqual((kinds["講 Kafka 的事", "live"], kinds["講別的事", "live"] > 0), (0, True))
        # a word of the user's list that our public labels write otherwise, also one that no list would take from them
        self.rows += [dict(audio=lecture(310), text="一個 problem", duration=2.0, src="ntuml")]
        b, where = rp.Builder(self.rows, self.words, self.tokens, self.lectures, ["Problem", "Docker"], ["Problem", "Redis"]), collections.Counter()
        for u in range(400):
            for i in (0, user):
                x = b.use(i, self.rows[i], u)
                where.update((i, x["list_kind"] == "live", w) for w in x.get("list", ()) if w in ("Problem", "Redis"))
        self.assertEqual({k for k in where if k[0] == 0}, {(0, True, "Redis")})
        self.assertTrue({(user, True, "Problem"), (user, False, "Problem")} <= set(where))
        # the other clips of the lectures, whose words are decoys and whose texts stand before
        manifest = os.path.join(self.d, "all.jsonl")
        joined.write_jsonl(manifest, [dict(audio=lecture(1), text="用 bert 跟 gan", duration=2.0)])
        self.assertEqual(rp.read_lectures(manifest, rp.AsTheyAre), {"week1_1": {1: "用 bert 跟 gan"}})
        plain_tables = types.SimpleNamespace(write=lambda text, clip, letters=True: text)
        self.assertEqual(rp.read_lectures(manifest, plain_tables), {"week1_1": {1: "用 BERT 跟 GAN"}})
        got = self.sense([{"row": len(self.rows) - 2, "use": 0, "ts": False, "list": ["PyTorch", "公式"]}, {"row": 0, "use": 0, "ts": False, "list": ["PYTORCH"]}])["counts"]
        self.assertEqual((got["listed Latin words that the label writes otherwise"], got["listed Latin words that other public labels write otherwise"]), (1, 1))

    def test_the_labels_get_one_form_and_keep_the_old_one_beside_it(self):
        path, out, summary = (os.path.join(self.d, n) for n in ("m", "o", "s"))
        rows = [dict(self.rows[0], text="我在台北"), dict(self.rows[1], text="臺北"), dict(self.rows[2], text="兄台")]
        joined.write_jsonl(path, rows)
        with contextlib.redirect_stdout(io.StringIO()):
            one_form.main(["--mix", path, "--out", out, "--summary", summary])
            new = joined.read_jsonl(out)
            self.assertEqual([r["text"] for r in new], ["我在臺北", "臺北", "兄台"])
            self.assertEqual([r.get("label_before") for r in new], ["我在台北", None, None])
            with open(summary, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["labels by pair"], {"台 臺": 1})
            one_form.main(["--mix", path, "--out", out, "--summary", summary, "--off"])
        self.assertEqual(joined.read_jsonl(out), rows)

    def test_nearly_alike_is_one_beginning_or_one_end(self):
        dictionary = "\n".join(f"{w} {w} [{p}] /x/" for w, p in (("孟子", "meng4 zi3"), ("梅子", "mei2 zi5"), ("蒙子", "meng2 zi3"), ("中東", "zhong1 dong1"), ("重點", "zhong4 dian3"),
                                                                   ("終點", "zhong1 dian3"), ("東點", "dong1 dian3"), ("動點", "dong4 dian3"), ("宗同", "zong1 tong2")))
        lexicon = hc.Lexicon(hc.parse_cedict(dictionary.splitlines()))
        w = rp.Words(os.path.join(self.d, "counts"), lexicon)
        share = lambda a, b: bool(set(w._keys(lexicon.readings[a][0].syllables)) & set(w._keys(lexicon.readings[b][0].syllables)))
        for a, b, want in (("孟子", "梅子", True), ("重點", "終點", True), ("東點", "重點", True), ("中東", "重點", True),("孟子", "蒙子", True), ("中東", "動點", False),
                           ("中東", "宗同", False)):          # zh and z are two sounds here, though an accent merges them
            self.assertEqual(share(a, b), want, (a, b))

    def test_a_long_unrelated_text_is_speech_that_goes_on(self):
        b, rng, long, short = self.builder(), random.Random(3), [], []
        self.rows[0]["text"] = "這個公式很長"
        everything = "".join(rp.letters(self.lectures["week1_1"][n]) for n in sorted(self.lectures["week1_1"]))
        for _ in range(300):
            long.append(rp.letters(b.other_text(self.rows[0], 150, rng)) in everything)
            short.append(b.other_text(self.rows[0], 30, rng))
        self.assertAlmostEqual(sum(long) / len(long), rp.SPEECH, delta=0.1)
        for t in short:                                                 # whole sentences, one to three
            self.assertLessEqual(len(t), rp.SPEECH_OVER)
            self.assertTrue(any(t.startswith(s) for s in b.pool["public"]) and any(t.endswith(s) for s in b.pool["public"]))
        uses = [{"row": 0, "use": 0, "ts": False, "text_kind": "other", "text": t} for t in (
            "".join(self.lectures["week1_1"][n] for n in range(3, 12)), "天氣很好" * 30)]
        self.assertEqual(self.sense(uses)["shares"]["cv17: long unrelated texts of 100 that are speech that goes on"], 50)

    def test_no_word_is_a_decoy_of_more_than_a_few_labels(self):
        self.rows += [dict(audio=f"/cv/m{i}.wav", text=f"{c}要去成功路", duration=3.0, src="cv17") for i, c in enumerate("甲乙丙丁戊己庚辛壬癸子丑")]
        self.rows += [dict(audio="/cv/n.wav", text="成功路", duration=3.0, src="cv17")]
        self.assertEqual(sum("成功路" in found for found in self.builder().decoys["public", False]), rp.SAME_WORD)

    def test_clips_with_a_said_term_stand_there_more_often_with_a_list_each_time(self):
        rows = [dict(audio=lecture(300), text="這裡有 Gradient 跟公式", duration=2.0, src="ntuml"), dict(audio=lecture(301), text="沒有英文", duration=2.0, src="ntuml"),
                *self.rows]
        many = [dict(audio=lecture(400 + i), text="這裡有 Gradient 跟公式", duration=2.0, src="ntuml") for i in range(9)] + [
            dict(audio=lecture(500), text="這裡只有公式", duration=2.0, src="ntuml")]
        self.assertEqual(set(collections.Counter(r["audio"] for r in more_rows.more_rows(many, self.words)).items()), {(r["audio"], 2) for r in many[:9]})
        extra = more_rows.more_rows(rows, self.words)
        count = collections.Counter(r["audio"] for r in extra)
        self.assertEqual(count[lecture(300)], 2)
        self.assertNotIn(lecture(301), count)
        self.assertEqual({r["src"] for r in extra}, {"ntuml", "user"})
        self.assertEqual(set(count[r["audio"]] for r in rows if r["src"] == "user"), {1, 2})
        self.assertTrue(all(r["again"] for r in extra))
        self.rows = rows + extra
        b, helps = self.builder(), collections.Counter()
        self.assertEqual(b.listable, rp.Builder(rows, self.words, self.tokens, self.lectures, [], []).listable)      # the others are drawn as before
        for u in range(300):
            x = b.use(len(rows), extra[0], u)
            self.assertIn(x["kind"], ("list", "both"))
            helps[bool(x["said"])] += 1
        self.assertAlmostEqual(helps[True] / 300, rp.AGAIN_HELPS, delta=0.1)

    def test_a_label_gives_itself_away_seldom_and_never_when_it_has_another_word(self):
        self.words = rp.Words(os.path.join(self.d, "counts"), self.lexicon, ["檔案"], kinds={"公式": "rare", "資料": "rare"})
        b, rng = self.builder(), random.Random(5)
        for text, want in (("資料呢", 1), ("公式資料", 1), ("資料", rp.WHOLE), ("你好", 0)):
            self.assertEqual(b.chance(text), want, msg=text)
            self.assertAlmostEqual(sum(bool(b.words_of_use(text, rng)) for _ in range(4000)) / 4000, want, delta=0.03, msg=text)

    def test_a_text_whose_shared_word_the_list_pushed_out_is_an_unrelated_one(self):
        b, row = self.builder(), self.rows[0]
        kept, lost = 0, 0
        long = ([f"Kubernetes{i}" for i in range(40)], "none", [], "terms")
        with unittest.mock.patch.object(rp, "SHARED", 1), unittest.mock.patch.object(b, "list_for", lambda *_: long), \
                unittest.mock.patch.object(b, "shared_text", lambda *_: ("公式在前面" + "天氣很好" * 45, "公式")):
            for u in range(300):
                x = b.use(0, row, u)
                if x.get("text"):
                    there = "公式" in x["text"]
                    self.assertEqual(x["text_kind"], "shared" if there else "other")
                    kept, lost = kept + there, lost + (not there)
        self.assertGreater(min(kept, lost), 5, (kept, lost))
        # a long word that the list has cut in two: what is left of it could be copied all the same
        name, cut = "烏日文心北屯線", 0
        row = dict(row, text="臺中捷運" + name)
        for more in range(60, 180):
            with unittest.mock.patch.object(rp, "SHARED", 1), unittest.mock.patch.object(b, "list_for", lambda *_: long), \
                    unittest.mock.patch.object(b, "shared_text", lambda *_, n=more: (name + ("天氣很好" * 45)[:n], name)):
                for u in range(10):
                    x = b.use(0, row, u, "some")
                    if x.get("text_kind") == "other" and x["text"].endswith((name + ("天氣很好" * 45)[:more])[-3:]):
                        cut += x["text"][0] in name
                        self.assertFalse(rp.copies(row["text"], x["text"]), x["text"])
                        self.assertEqual(tuple(b.tokens.prompt(", ".join(x.get("list", ())), x["text"], x["style"])), tuple(x["ids"]))
        self.assertGreater(cut, 0)
        only, gone = self.builder(texts="helping"), 0                          # where only texts that help stay, such a rest goes too
        with unittest.mock.patch.object(rp, "SHARED", 1), unittest.mock.patch.object(only, "list_for", lambda *_: long), \
                unittest.mock.patch.object(only, "shared_text", lambda *_: ("公式在前面" + "天氣很好" * 45, "公式")):
            for u in range(200):
                x = only.use(0, self.rows[0], u)
                self.assertIn(x.get("text_kind"), (None, "shared"))
                if x["kind"] == "list":
                    gone += 1
                    self.assertEqual(tuple(b.tokens.prompt(", ".join(x["list"]), "", x["style"])), tuple(x["ids"]))
        self.assertGreater(gone, 20)

    def test_no_made_text_can_be_copied_instead_of_listening(self):
        for label, text, word, want in (("臺中捷運烏日文心北屯線", "萬事如意烏日文心北屯線", "", True), ("臺中捷運烏日文心北屯線", "萬事如意烏日文心北屯線", "烏日文心北屯線", False),
                                        ("柏林運輸公司發言人回應", "柏林運輸公司。發言人則回應", "柏林", True), ("我在臺北市買書", "他在臺北市買車", "臺北市", False),
                                        ("用 gradient descent 來做", "講 gradient descent 的事", "", False), ("a b c d e f", "x a B c, d e f", "", True)):
            self.assertEqual(rp.copies(label, text, word), want, (label, text))
            self.assertEqual(data_sense.in_both(label, text, word), want, (label, text))
        self.rows = [dict(audio=f"/cv/{i}.wav", text=t, duration=3.0, src="cv17") for i, t in enumerate(["公式就在這個大房間裡", "公式就在這個大箱子裡", "他說公式很難", *["天氣很好"] * 40] * 5)]
        b, seen = self.builder(), collections.Counter()
        with unittest.mock.patch.object(rp, "SHARED", 1):
            for u in range(200):
                x = b.use(0, self.rows[0], u)
                seen[x.get("text_kind")] += 1
                self.assertNotIn("大箱子", x.get("text", ""))
                self.assertEqual("shared" in x, x.get("text_kind") == "shared")
        self.assertGreater(seen["shared"], 5)
        uses = [{"row": 0, "use": 0, "ts": False, "text_kind": k, "text": "公式就在這個大箱子裡"} for k in ("shared", "other", "real")]
        got = self.sense(uses)
        self.assertEqual(got["counts"]["made texts with six in a row of the label"], 2)
        self.assertEqual(got["shares"]["real texts of 100 with six in a row of the label"], 100)

    def test_no_word_that_sounds_alike_comes_much_more_often_than_the_others(self):
        self.assertTrue(self.words.near_taken)
        self.words.near_taken = {"公史": .25}
        got = sum(self.words.near("公式", "這個公式很長", random.Random(i)) == "公史" for i in range(400))
        self.assertAlmostEqual(got / 400, .25, delta=.07)
        groups = {("a",): 900, ("a", "b"): 300, ("b", "c"): 60, ("c", "d", "a"): 90, ("e",): 50, ("d",): 40}
        taken, seen, rng = rp.Words._even(groups), collections.Counter(), random.Random(0)
        for g, n in groups.items():
            for _ in range(10 * n):
                seen[next((w for w in rng.sample(g, len(g)) if rng.random() < taken[w]), None)] += 1
        del seen[None]
        mean = sum(seen.values()) / 5
        self.assertLess(max(seen.values()), 1.2 * mean * 1.06, seen)            # 6 % for the draw itself
        self.assertEqual(taken["e"], 1)

    def test_useless_prompts_can_be_taken_out_and_nothing_else_changes(self):
        make = lambda **more: rp.Builder(self.rows, self.words, self.tokens, self.lectures, [], [], **more)  # noqa: E731
        mixed, helping, none, only_texts = make(), make(lists="helping", texts="helping"), make(lists="none", texts="none"), make(lists="none")
        seen = collections.Counter()
        for i, row in enumerate(self.rows):
            for u in range(8):
                a, b, c, d = (x.use(i, row, u) for x in (mixed, helping, none, only_texts))
                self.assertEqual({x["ts"] for x in (a, b, c, d)}, {a["ts"]})
                self.assertEqual((c["kind"], "ids" in c, "list" in d), ("none", False, False))
                seen["mixed", bool(a.get("list")) and not a["said"]] += 1
                if b.get("list"):
                    self.assertTrue(b["said"])
                    self.assertEqual(b["list"], a["list"])
                else:
                    self.assertFalse(a.get("said"))
                    self.assertFalse({"list_kind", "list_form", "near", "said"} & set(b))
                self.assertIn(b.get("text_kind"), (None, "real", "shared"))
                seen["kept", b.get("text_kind")] += 1
                if a.get("text_kind") == "real" and not a.get("list"):
                    self.assertEqual((b["text"], b["ids"]), (a["text"], a["ids"]))
        self.assertGreater(min(seen["mixed", True], seen["kept", "real"]), 20, seen)
        with open(os.path.join(HERE, "data_sense_r81.json"), encoding="utf-8") as f:
            whole = json.load(f)
        for change in ({"lists": "none"}, {"texts": "helping"}, {"lists": "other", "texts": "other"}):
            with self.assertRaisesRegex(SystemExit, "no limits for lists"):
                data_sense.limits_of({**whole, "recipe": {**whole["recipe"], **change}})
        self.assertEqual({k: len(data_sense.limits_of({**whole, "recipe": {**whole["recipe"], "lists": k, "texts": k}})) for k in rp.KEEP_PROMPTS}, {"mixed": 62, "helping": 43, "none": 17})
        self.assertEqual(len(data_sense.limits_of({**whole, "recipe": {**whole["recipe"], "lists": "idle", "texts": "helping"}})), 48)

    def test_idle_keeps_the_helping_lists_and_half_as_many_useless_ones(self):
        """In every voice alike; the lists are those of the mixed recipe, and what has no useless list is as in the helping one."""
        self.rows = [dict(audio=f"/{src}/{i}.wav", text="" if src == "nonspeech" else "公式呢" if i % every == 0 else "你好嗎", duration=3.0, src=src)
                     for src, every in (("cv17", 1), ("cv25", 6), ("nonspeech", 1)) for i in range(120)]
        mixed, helping, idle = self.builder(), self.builder(lists="helping", texts="helping"), self.builder(lists="idle", texts="helping")
        seen = collections.Counter()
        for i, row in enumerate(self.rows):
            for u in range(60):
                a, b, c = (x.use(i, row, u) for x in (mixed, helping, idle))
                if c.get("list") and not c["said"]:
                    self.assertEqual((c["list"], c["list_kind"], b.get("list")), (a["list"], a["list_kind"], None))
                    self.assertNotEqual(c.get("text_kind"), "other")
                else:
                    self.assertEqual(c, b)
                for name, x in (("mixed", a), ("idle", c)):
                    if x.get("list"):
                        seen[name, row["src"], bool(x["said"])] += 1
        for voice in ("cv17", "cv25"):
            self.assertGreater(seen["idle", voice, True], 100)
            self.assertAlmostEqual(seen["idle", voice, False] / seen["idle", voice, True], rp.IDLE, delta=0.15, msg=str(seen))
        self.assertAlmostEqual(seen["idle", "nonspeech", False] / seen["mixed", "nonspeech", False], rp.IDLE_SILENT, delta=0.03)

    def test_the_two_forms_of_a_list(self):
        """One as the maintainer's, nearly all Latin; a said word is of the script of its form; the maintainer's words only where they may stand."""
        self.lectures = {"week1_1": {n: f"第{n}句用 Term{n}x 講別的事情" for n in range(1, 200)}}
        self.rows += [dict(audio=lecture(300), text="這裡有 Gradient 跟公式", duration=2.0, src="ntuml")]
        b, seen = self.builder(had_terms=lambda row: row["src"] == "user"), collections.Counter()
        for i in (0, len(self.rows) - 1, 60 if self.rows[60]["src"] == "ntuml" else 55, len(self.rows) - 2):
            row = self.rows[i]
            for u in range(150):
                x = b.use(i, row, u)
                listed = x.get("list") or []
                if not listed or x["list_kind"] == "live":
                    continue
                latin = [w for w in listed if w.isascii()]
                if x["list_form"] == "terms":                               # the few Chinese words of this fixture do not fill a list of the other form
                    self.assertGreater(len(latin), 0.8 * len(listed))
                seen[row["src"], x["list_form"], bool(x["said"])] += 1
                self.assertTrue(all(w.isascii() == (x["list_form"] == "terms") for w in x["said"]))
                if row["src"] != "user":
                    self.assertNotIn("Kafka", listed)
                seen["Kafka"] += "Kafka" in listed
        self.assertFalse(seen["cv17", "terms", True])
        for want in (("cv17", "terms", False), ("cv17", "names", True), ("ntuml", "terms", True), ("ntuml", "names", True), "Kafka"):
            self.assertGreater(seen[want], 0, want)

    def test_a_list_seldom_holds_the_whole_label(self):
        self.rows = [dict(audio=f"/cv/{i}.wav", text="成功路" if i % 2 else f"{c}到成功路", duration=3.0, src="cv17")
                     for i, c in enumerate("甲乙丙丁戊己庚辛壬癸" * 10)]
        others = [dict(audio=f"/cv/o{i}.wav", text=t, duration=3.0, src="cv25") for i, t in enumerate(SENTENCES)]
        self.rows += others                                             # a text needs a sentence without the label
        b, whole, part = self.builder(), collections.Counter(), collections.Counter()
        self.assertAlmostEqual(b.listable["cv17", False], 0.5 + 0.5 * rp.WHOLE)
        for u in range(60):
            for i, row in enumerate(self.rows[:-len(others)]):
                x = b.use(i, row, u)
                (whole if i % 2 else part)[bool(x.get("said")) if x.get("list") else None] += 1
        self.assertGreater(whole[True], 0)
        self.assertLess(whole[True] / (whole[True] + part[True]), 0.2)
        kinds = whole + part                                            # and the shares of the voice stay
        self.assertAlmostEqual((kinds[True] + kinds[False]) / sum(kinds.values()), 0.34, delta=0.03)
        self.assertAlmostEqual(kinds[True] / (kinds[True] + kinds[False]), rp.SAID_LISTS, delta=0.04)

    def test_a_voice_with_few_words_to_list_has_fewer_lists_that_help(self):
        b, row = self.builder(), self.rows[0]
        for has in (0.05, 0.2, 0.9):
            b.listable["cv17", False] = has
            (own, helps), (rest, none) = b.shares(row, [("公式", "rare")]), b.shares(row, [])
            self.assertEqual(none, 0)
            for i, share in enumerate(rp.KINDS["public"]):                 # over the voice nothing changes
                self.assertAlmostEqual(has * own[i] + (1 - has) * rest[i], share)
            self.assertLessEqual(own[1] + own[3], rp.LISTS_MOST + 1e-9)
            self.assertLessEqual(helps, rp.HELP_MOST)
            self.assertAlmostEqual(has * (own[1] + own[3]) * helps / 0.34, min(rp.SAID_LISTS, has * 0.45 / 0.34))

    def test_the_gate_counts_answers_given_away_and_sentences_on_a_list(self):
        rows = [dict(self.rows[0], text=t) for t in ("成功路", "我到成功路去玩", "相信開放政府")]
        uses = [{"row": 0, "use": 0, "ts": False, "list": ["成功路", "天氣"]}, {"row": 1, "use": 0, "ts": False, "list": ["成功路", "相信開放政府"]}]
        got = data_sense.count(rows, uses, data_sense.Truth(rows, self.sense([], rows) and os.path.join(self.d, "lectures.jsonl")), kinds={"天氣": "common"})
        self.assertEqual(got["shares"]["cv17: of 100 lists with a said word, with the whole label"], 50)
        self.assertEqual(got["shares"]["cv17: of 100 said words, the whole label"], 50)
        self.assertEqual(got["counts"]["listed words that are a whole label and no name"], 1)
        self.assertEqual((got["counts"]["listed words, names"], got["counts"]["listed words that are said, names"], got["counts"]["listed words, other"]), (2, 2, 1))
        self.assertEqual(got["shares"]["listed words that are not said: of 100, commoner nouns"], 50)
        self.assertEqual(got["shares"]["listed words that are said: of 100, names"], 100)
        self.assertEqual(got["shares"]["cv17: lists of 100 with a said word, mostly Chinese"], 100)
        # a text that is called shared: 「成功路」 helps, 「我到」 or a commoner noun does not
        for text, plain in (("從成功路走", 0), ("我到了", 1)):
            got = data_sense.count(rows, [{"row": 1, "use": 0, "ts": False, "text": text, "text_kind": "shared"}], data_sense.Truth(rows, os.path.join(self.d, "lectures.jsonl")), kinds={"天氣": "common"})
            self.assertEqual((got["counts"]["texts called shared that share no name, term or rare noun"], got["counts"]["texts that help"]), (plain, 1 - plain))

    def test_a_judged_sentence_that_lies_across_two_clips_is_seen(self):
        b = rp.Builder(self.rows, self.words, self.tokens, self.lectures, [], ["Kafka"], judged=["別的事情第31句講的"])
        self.assertTrue(b.holds_judged("是別的事情。第31句講的是"))
        self.assertFalse(b.holds_judged("是別的事情。第32句講的是"))
        row = next(r for r in self.rows if r["text"].startswith("第33句"))
        for i in range(200):
            text, *_ = b.text_for(row, random.Random(i), 2.0)
            self.assertNotIn("別的事情第31句講的", rp.letters(text))

    def test_the_dev_set_judges_the_training_prompts_too(self):
        """Its clips are taken out of the lectures, whose sentences are the texts before."""
        with open(os.path.join(HERE, "pipeline_r81.sh"), encoding="utf-8") as f:
            text = f.read().replace("\\\n", " ")
        for what in ("row_prompts.py\" --mix \"$DATA/train_mix.jsonl\" --uses 2", "data_sense.py\" --mix"):
            line = next(x for x in text.splitlines() if what in x)
            self.assertIn('"${JUDGED[@]}" "$DATA/dev.jsonl"', line[line.rindex("--judged"):])
        self.assertLess(text.index("build_dev_r81.py\" --dev"), text.index("row_prompts.py\" --mix"))
        rows, dev, count = (next(x for x in text.splitlines() if what in x) for what in ("--uses 2", "--uses 1", "data_sense.py\" --mix"))
        self.assertIn('--lists "$LISTS" --texts "$TEXTS"', rows)        # the recipe is for the training rows, the dev set keeps mixed prompts
        self.assertNotIn("$LISTS", dev)
        self.assertIn('--limits "$LIMITS"', count)
        # PROMPTS=... writes the recipe and its limits beside the list, and each choice has limits
        code = text[text.index("python3 -c '\nimport json, sys") + len("python3 -c '"):]
        code = code[:code.index("'")]
        for prompts, want in (("", ("mixed", "mixed")), ("helping", ("helping", "helping")), ("idle", ("idle", "helping")), ("none", ("none", "none"))):
            with tempfile.TemporaryDirectory() as d:
                out = os.path.join(d, "limits.json")
                done = subprocess.run([sys.executable, "-c", code, os.path.join(HERE, "data_sense_r81.json"), prompts, out, HERE], capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stderr)
                with open(out, encoding="utf-8") as f:
                    got = json.load(f)["recipe"]
            self.assertEqual((got["lists"], got["texts"]), want)

    def test_a_long_piece_of_what_is_judged_is_seen_a_short_one_not(self):
        text = "一二三四五六七八九十甲乙丙丁戊己庚辛壬癸子丑寅卯"
        b = rp.Builder(self.rows, self.words, self.tokens, self.lectures, [], ["Kafka"], judged=[text])
        self.assertEqual([b.holds_judged("前" + text[2:2 + n]) for n in (19, 20)], [False, True])
        b = rp.Builder(self.rows, self.words, self.tokens, self.lectures, [], ["Kafka"], corpus=[text])
        self.assertEqual([b.holds_judged("前" + text[2:2 + n]) for n in (11, 12)], [False, True])

    def test_a_list_helps_every_voice_equally_often(self):
        """However many rows of a voice have a word that a list could hold."""
        self.rows = [dict(audio=f"/cv/{src}{i}.wav", text="公式呢" if i % every == 0 else "你好嗎", duration=3.0, src=src)
                     for src, every in (("cv17", 1), ("cv25", 2)) for i in range(200)]
        b, said = self.builder(), collections.defaultdict(list)
        self.assertEqual((b.listable["cv17", False], b.listable["cv25", False]), (1, 0.5))
        for u in range(10):
            for i, row in enumerate(self.rows):
                x = b.use(i, row, u)
                if x.get("list"):
                    said[row["src"]].append(bool(x["said"]))
        for src in ("cv17", "cv25"):
            self.assertGreater(len(said[src]), 500)
            self.assertAlmostEqual(sum(said[src]) / len(said[src]), rp.SAID_LISTS, delta=0.07)

    def test_no_other_list_has_the_sound_of_what_is_said(self):
        self.rows += [dict(audio=f"/cv/x{i}.wav", text="攻勢開始", duration=3.0, src="cv17") for i in range(40)]
        b, row, kinds = self.builder(), self.rows[0], collections.Counter()
        for u in range(600):
            x = b.use(0, row, u)
            kinds[x.get("list_kind"), "攻勢" in x.get("list", ())] += 1
        self.assertEqual({k for k, there in kinds if there}, {"same"})
        self.assertGreater(kinds["spoken", False], 20)

    def test_the_word_of_equal_sound_is_the_rarer_one(self):
        for text, want in (("這個公式很長", "攻勢"), ("這個攻勢很強", None), ("公式不是攻勢", None), ("天氣很好", None), ("買東西", None)):
            self.assertEqual({self.words.same(text, random.Random(i)) for i in range(5)}, {want}, text)

    def test_a_judged_row_goes_with_all_its_copies_and_a_strange_digest_is_refused(self):
        rows, check = [self.rows[0], self.rows[1], self.rows[0]], rp.check_of(self.rows[0])
        self.assertEqual(leave_out.leave_out(rows, {check}), [self.rows[1]])
        for wrong_rows, checks in ((rows, {check, "0" * 12}), (rows, set()), ([*rows, dict(self.rows[0], text="別的")], {check})):
            with self.assertRaises(SystemExit):
                leave_out.leave_out(wrong_rows, checks)

    def test_the_gate_sees_a_seam_that_glues_and_not_a_label_that_is_so(self):
        row = dict(audio="/j/1.flac", src="joined", joined_from="cv17", pieces=2, duration=15.0, text="宅D很好GPU")
        for cut, glued in (([[0, 1, "宅D"], [1, 2, "很好"]], 1), ([[0, 1, "宅D"], [1, 2, " 很好"]], 0)):
            self.assertEqual(self.sense([], [dict(row, segments=cut)])["counts"]["joined rows with Han and Latin glued"], glued)

    def test_the_users_recording_before_only_within_two_minutes(self):
        b = self.builder()
        first, second = dict(self.rows[-5]), dict(self.rows[-4])
        self.assertEqual(b.real_text(first, 100), "")
        self.assertEqual(b.real_text(second, 100), first["text"])
        self.assertEqual(b.real_text(dict(second, audio="/u/20261201-100201-000.wav"), 5), self.rows[-1]["text"])
        self.assertEqual(b.real_text(dict(second, audio="/u/20261201-100205-000.wav"), 5), "")

    def test_the_copies_and_the_passes_differ_and_it_is_the_same_next_time(self):
        b, again = self.builder(), self.builder()
        i, k = len(self.rows) - 5, len(self.rows) - 10
        self.assertEqual(self.rows[i], self.rows[k])
        uses = [b.use(n, self.rows[n], u) for n in (i, k) for u in range(6)]
        self.assertGreater(len({json.dumps({q: v for q, v in x.items() if q not in ("row", "use")}, sort_keys=True) for x in uses}), 6)
        self.assertEqual(uses[3], again.use(i, self.rows[i], 3))

    def write(self, rows, uses=2):
        path = os.path.join(self.d, "prompts.jsonl")
        b = self.builder()
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(b.use(i, r, u), ensure_ascii=False) + "\n" for u in range(uses) for i, r in enumerate(rows))
        return path

    def test_the_trainer_uses_the_side_file_and_the_inner_time_stamps(self):
        rows = self.rows[:4] + [dict(audio="/j/0.flac", src="joined", joined_from="cv17", pieces=3, duration=15.0,
                                     text="天氣很好用 GPU 跑機器壞了",
                                     segments=[[0.0, 4.0, "天氣很好"], [4.001, 9.5, "用 GPU 跑"], [9.9, 15.0, "機器壞了"]])]
        prompts, epoch = rp.RowPrompts(self.write(rows, 8), rows), [0]
        data = trainer.WhisperASRDataset(rows, types.SimpleNamespace(tokenizer=self.processor.tokenizer),
                                         epoch_of=lambda: epoch[0], row_prompts=prompts)
        pairs = collections.Counter()
        for epoch[0] in range(8):
            for i, r in enumerate(rows):
                ts, ids = prompts.get(i, epoch[0])
                pairs[verify.check_use(self.processor.tokenizer, r, *data.decoder_example(i, r["duration"]), ts, list(ids))] += 1
        self.assertEqual(set(pairs), {0, 1, 3})
        self.assertEqual(prompts.get(2, 9), prompts.get(2, 1))
        self.assertGreater(len({prompts.get(2, e) for e in range(8)}), 3)
        ids = trainer.build_label_ids(self.processor.tokenizer, rows[4]["text"], 15.0, True, segments=rows[4]["segments"])
        self.assertEqual(self.processor.tokenizer.decode(ids[2:-1], decode_with_timestamps=True),
                         "<|0.00|>天氣很好<|4.00|><|4.00|>用 GPU 跑<|9.50|><|9.90|>機器壞了<|15.00|>")

    def test_a_side_file_of_another_list_is_refused(self):
        path = self.write(self.rows)
        with self.assertRaises(SystemExit):
            rp.RowPrompts(path, self.rows[1:] + self.rows[:1])
        with self.assertRaises(SystemExit):
            rp.RowPrompts(path, [*self.rows, self.rows[0]])

    def test_without_the_side_file_the_seams_change_nothing(self):
        """r8's own drawing: a row that has `segments` gives the tokens of the same row without them."""
        plain = [{k: v for k, v in r.items()} for r in self.rows[:20]]
        more = [dict(r, segments=[[0.0, 1.0, r["text"]]]) for r in plain]
        sets = [trainer.WhisperASRDataset(x, types.SimpleNamespace(tokenizer=self.processor.tokenizer), timestamp_fraction=0.5,
                                          prompt_fraction=0.5, term_vocab=["甲", "乙", "丙"], live_text="甲, 乙") for x in (plain, more)]
        for i in range(20):
            self.assertEqual(sets[0].decoder_example(i, 3.0), sets[1].decoder_example(i, 3.0))

    # the gate --------------------------------------------------------------------------------------
    def sense(self, uses, rows=None):
        manifest = os.path.join(self.d, "lectures.jsonl")
        with open(manifest, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(dict(audio=lecture(n), text=" ".join(t), duration=2.0), ensure_ascii=False) + "\n"
                         for n, t in self.lectures["week1_1"].items())
        rows = rows or self.rows
        return data_sense.count(rows, uses, data_sense.Truth(rows, manifest), ["第20句講的是別的事情"], self.lexicon, ["心流"])

    def test_a_name_that_judges_is_in_no_text_not_even_across_two_words(self):
        self.words.forbidden = ("心流",)
        b = self.builder()
        self.assertTrue(b.holds_judged("到市中心，流動很快"))
        self.assertFalse(b.holds_judged("到市中心，再流動"))
        for x, n in (({"text": "到市中心，流動很快"}, 1), ({"list": ["資料", "心流"]}, 1), ({"text": "到市中心", "list": ["流動"]}, 0)):
            got = self.sense([{"row": 0, "use": 0, "ts": False, **x}])["counts"]
            self.assertEqual((got["prompts with a name that judges the model"], got["labels with a name that judges the model"]), (n, 0))
        rows = [dict(self.rows[0], text="這就是心流")]
        self.assertEqual(self.sense([], rows)["counts"]["labels with a name that judges the model"], 1)

    NOT_ON_PURPOSE = "listed words with exactly the sound of something else that is said, more than one or not on purpose"

    def test_the_gate_finds_help_and_its_absence(self):
        b = self.builder()
        good = self.sense([b.use(i, r, u) for u in range(20) for i, r in enumerate(self.rows)])
        self.assertAlmostEqual(good["shares"]["cv17: lists of 100 with a said word"], 100 * rp.SAID_LISTS, delta=8)
        self.assertGreater(good["shares"]["ntuml: texts of 100 that help"], 30)
        self.assertEqual(good["counts"]["texts with a judged sentence"], 0)
        self.assertEqual(good["counts"][self.NOT_ON_PURPOSE], 0)
        self.assertGreater(good["counts"]["lists with a word that sounds exactly like something else that is said"], 0)
        for kind, share in (("none", 25), ("both", 30)):
            self.assertAlmostEqual(good["shares"][f"ntuml: uses of 100, {kind}"], share, delta=12)
        # planted: r8's fault, a judged sentence, and a decoy with the sound of what is said
        i = next(i for i, r in enumerate(self.rows) if r["text"] == "這個公式很長")
        bad = self.sense([{"row": i, "use": 0, "ts": False, "list": ["攻勢", "天氣"], "text": "第20句講的是別的事情"}])
        self.assertEqual(bad["shares"]["list: rows of 100 with a said word"], 0)
        self.assertEqual(bad["shares"]["text: of 100 that help"], 0)
        self.assertEqual(bad["counts"]["texts with a judged sentence"], 1)
        self.assertEqual(bad["counts"][self.NOT_ON_PURPOSE], 1)
        self.assertEqual(bad["shares"]["cv17: uses of 100, both"], 100)

    def test_a_real_text_is_known_by_its_place_not_by_its_label(self):
        i = next(i for i, r in enumerate(self.rows) if r["text"] == "第33句講的是別的事情")
        for text, real in (("第31句講的是別的事情第32句講的是別的事情", 1), ("第34句講的是別的事情", 0)):
            got = self.sense([{"row": i, "use": 0, "ts": False, "text": text, "text_kind": "real"}])
            self.assertEqual(got["counts"]["texts that really came before"], real)

    def test_the_status_says_whether_all_is_inside(self):
        path = self.write(self.rows)
        mix, limits = os.path.join(self.d, "mix.jsonl"), os.path.join(self.d, "limits.json")
        with open(mix, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in self.rows)
        self.sense([])                                               # writes the lectures' manifest
        manifest = os.path.join(self.d, "lectures.jsonl")
        for low, status in ((10, 0), (99, 1)):
            with open(limits, "w", encoding="utf-8") as f:
                json.dump({"limits": {"list: rows of 100 with a said word": [low, None]}}, f)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(data_sense.main(["--mix", mix, "--prompts", path, "--lectures", manifest, "--judged", manifest,
                                                  "--limits", limits, "--out", os.path.join(self.d, "out.json")]), status)
        self.assertFalse(data_sense.judge({"shares": {}, "counts": {}}, {"limits": {"a number nobody counted": [0, 1]}})[0][-1])


class DryRun(unittest.TestCase):
    """The trainer's own main() on a tiny model with everything r8.1 switches on: it runs, it resumes bit for bit,
    it says the dev loss by part, and it refuses another side file."""
    setUpClass = classmethod(smoke.MainSmoke.setUpClass.__func__)
    setUp, argv, cpu_standins = smoke.MainSmoke.setUp, smoke.MainSmoke.argv, smoke.MainSmoke.cpu_standins
    train, adapter, ckpt_root = smoke.MainSmoke.train, smoke.MainSmoke.adapter, smoke.MainSmoke.ckpt_root

    def side_file(self, name, manifest, uses, seed):
        """Prompts by hand: every third use none, a list, a text; time stamps on every other one."""
        rows, path = joined.read_jsonl(manifest), os.path.join(self.data, name)
        encode = self.processor.tokenizer.encode
        with open(path, "w", encoding="utf-8") as f:
            for u in range(uses):
                for i, r in enumerate(rows):
                    k = (i + u + seed) % 3
                    x = dict(row=i, use=u, check=rp.check_of(r), ts=(i + u) % 2 == 0, kind=("none", "list", "text")[k])
                    if k:
                        x["ids"] = encode((" 甲乙, 丙丁", " 前面說過的話")[k - 1], add_special_tokens=False)
                    f.write(json.dumps(x) + "\n")
        return path

    def test_it_runs_resumes_and_tells_the_parts(self):
        manifest = os.path.join(self.data, "manifest.jsonl")
        rows = joined.read_jsonl(manifest)
        rows[3].update(src="joined", pieces=2, segments=[[0, .4, rows[3]["text"][:3]], [.5, 1, rows[3]["text"][3:]]])
        joined.write_jsonl(manifest, rows)
        dev = os.path.join(self.data, "dev.jsonl")
        joined.write_jsonl(dev, [dict(r, part=p) for p in ("cv", "long") for r in rows[:4]])
        more = {"--row-prompts": self.side_file("p.jsonl", manifest, 2, 0), "--dev-manifest": dev, "--dev-loss-every": "2",
                "--dev-row-prompts": self.side_file("d.jsonl", dev, 1, 0), "--keep-best-dev": None, "--keep-checkpoints": "3",
                "--ctc-weight": "0.1", "--ctc-norm": "frames", "--short-window-share": "0.5", "--spec-augment": None}
        self.train("straight", **more)
        with self.assertRaises(smoke.Crash):
            self.train("resumed", crash_after=3, **more)
        self.train("resumed", **more)
        a, b = self.adapter("straight"), self.adapter("resumed")
        self.assertTrue(all((a[k] == b[k]).all() for k in a))
        with open(os.path.join(self.tmp, "logs", "straight.log"), encoding="utf-8") as f:
            log = f.read()
        self.assertIn("row prompts: ", log)
        self.assertNotIn("fraction requested", log)
        for part in ("dev_ce_cv=", "dev_ce_long=", "dev_ce_cv_short=", "dev_ce_short="):
            self.assertIn(part, log)
        self.assertEqual(sum(n.startswith("ckpt-") for n in os.listdir(self.ckpt_root("straight"))), 3)
        self.train("other", **{**more, "--max-steps": "2"})
        with self.assertRaises(SystemExit) as refused:
            self.train("other", **{**more, "--row-prompts": self.side_file("q.jsonl", manifest, 2, 1)})
        self.assertEqual(refused.exception.code, 3)

    def test_a_dev_set_with_the_old_prompts_is_refused(self):
        manifest = os.path.join(self.data, "manifest.jsonl")
        with self.assertRaises(SystemExit) as refused, contextlib.redirect_stderr(io.StringIO()):
            self.train("x", **{"--row-prompts": self.side_file("p.jsonl", manifest, 1, 0), "--dev-manifest": manifest})
        self.assertEqual(refused.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
