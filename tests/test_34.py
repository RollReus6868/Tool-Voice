"""3.4 without Qt: pronunciation dictionary, [pause]/speed tags, checks, loudness, fingerprints, Excel columns,
VoxCPM2 requests and installer, batch worker (called directly, signals collected)."""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ci_annotations  # noqa: E402

ci_annotations.install()

import excel_io  # noqa: E402
import media  # noqa: E402
import omni  # noqa: E402
import providers  # noqa: E402
import quality  # noqa: E402
import speech  # noqa: E402
import timings  # noqa: E402
from utils import split_text  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="tts_34_test_"))
DIRS = (("ROOT", ""), ("ENV_DIR", "env"), ("MODELS_DIR", "models"), ("VOICES_DIR", "voices"), ("TOOLS_DIR", "tools"),
        ("MARKER", "install.json"), ("VOX_MARKER", "voxcpm.json"))
_SAVED: dict = {}


def setUpModule():
    for name, sub in DIRS:
        _SAVED[name] = getattr(omni, name)
        setattr(omni, name, TMP / "omni" / sub if sub else TMP / "omni")
    _SAVED["fake"] = os.environ.get("TTS_OMNI_FAKE")
    os.environ["TTS_OMNI_FAKE"] = "1"


def tearDownModule():
    omni.ENGINE.stop()
    for name, _sub in DIRS:
        setattr(omni, name, _SAVED[name])
    if _SAVED["fake"] is None:
        os.environ.pop("TTS_OMNI_FAKE", None)
    else:
        os.environ["TTS_OMNI_FAKE"] = _SAVED["fake"]
    shutil.rmtree(TMP, ignore_errors=True)


def audio(name: str, expr: str, *args) -> str:
    path = str(TMP / name)
    subprocess.run([media.find_ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", expr, *args, path], check=True)
    return path


class DictionaryTests(unittest.TestCase):
    ENTRIES = [
        {"term": "Nebuchadnezzar", "say": "neb-uh-kuhd NEZ-er", "lang": "en"},
        {"term": "read", "say": "reed"}, {"term": "read", "say": "red", "before": "have, has"},
        {"term": "St.", "say": "Saint", "after": "Louis"}, {"term": "GIF", "say": "jiff", "voice": "v1"},
        {"term": "GIF", "say": "ghif"}, {"term": "umm", "say": ""}, {"term": "Zion", "say": "ZY-un", "on": False},
    ]

    def say(self, text, lang="en-US", voice=""):
        return speech.prepare(text, speech.Lexicon(self.ENTRIES, lang, voice)).spoken

    def test_whole_words_any_case_and_punctuation(self):
        self.assertEqual(self.say("nebuchadnezzar's army."), "neb-uh-kuhd NEZ-er's army.")
        self.assertEqual(self.say("thread, bread, reading"), "thread, bread, reading")
        self.assertEqual(self.say("Zion"), "Zion")                          # switched off
        self.assertEqual(self.say("well umm yes"), "well  yes")

    def test_context_beats_plain_and_language_and_voice_scopes(self):
        self.assertEqual(self.say("I read. They have read."), "I reed. They have red.")
        self.assertEqual(self.say("St. Louis on Main St. today"), "Saint Louis on Main St. today")
        self.assertEqual(self.say("Nebuchadnezzar", "es-ES"), "Nebuchadnezzar")
        self.assertEqual((self.say("a GIF", voice="v1"), self.say("a GIF", voice="v2")), ("a jiff", "a ghif"))
        lx = speech.Lexicon(self.ENTRIES, "", "")                          # voice language = auto
        self.assertTrue(lx.skipped_in("King Nebuchadnezzar") and not lx.skipped_in("hello"))

    def test_tags_and_inline_override_are_left_alone(self):
        self.assertEqual(self.say("[read] [laughter] [[read]] read [pause 1s]"), "[read] [laughter] read reed [pause 1s]")

    def test_scripts_without_spaces_and_accents(self):
        lx = speech.Lexicon([{"term": "摩西", "say": "MO"}, {"term": "Jesús", "say": "he-SUS"}], "")
        self.assertEqual(speech.prepare("说摩西是", lx).spoken, "说MO是")
        self.assertEqual(speech.prepare("Jesu\u0301s dijo", lx).spoken, "he-SUS dijo")     # decomposed accent

    def test_garbage_is_ignored(self):
        self.assertEqual(speech.clean_entries([None, 5, {}, {"term": "  "}, {"term": "a", "say": None}])[0]["say"], "")
        self.assertEqual(speech.clean_entries("x"), [])
        self.assertEqual(speech.prepare("(a+b)* c", speech.Lexicon([{"term": "(a+b)*", "say": "x"}])).spoken, "x c")

    def test_word_timings_go_back_to_the_written_words(self):
        p = speech.prepare("King Nebuchadnezzar's men have read it.", speech.Lexicon(self.ENTRIES, "en"))
        spoken = [[w, i * 1.0, i + 1.0] for i, w in enumerate(speech.words_of(p.spoken))]
        back = speech.restore_words(spoken, p)
        self.assertEqual([w[0] for w in back], ["King", "Nebuchadnezzar's", "men", "have", "read", "it."])
        self.assertEqual(back[1][1:], [1.0, 3.0])                           # both spoken words together
        whisper = [["King", 0, 1], ["Nebuchadnezzar's", 1, 2], ["men", 2, 3], ["have", 3, 4], ["read", 4, 5], ["it.", 5, 6]]
        self.assertEqual([w[0] for w in speech.restore_words(whisper, p)], [w[0] for w in whisper])
        self.assertEqual(speech.restore_words([], p), [])
        self.assertEqual(speech.restore_words([["x"]], p), [["x"]])          # malformed: returned as it was

    def test_big_dictionary_is_compiled_once_per_batch(self):
        entries = speech.clean_entries([{"term": f"Name{i}", "say": f"Naym {i}"} for i in range(500)])
        with mock.patch.object(speech, "Lexicon", wraps=speech.Lexicon) as made:
            for i in range(50):
                p = speech.prepare(f"King Name{i} rose.", speech.lexicon_for(entries, "en", "v"))
                self.assertEqual(p.spoken, f"King Naym {i} rose.")
            speech.lexicon_for(entries, "en", "other voice")
            speech.lexicon_for(list(entries), "en", "v")                    # another snapshot: compiled again
        self.assertEqual(made.call_count, 3)

    def test_file_round_trip_and_merge(self):
        for ext in ("xlsx", "csv"):
            f = str(TMP / f"dict.{ext}")
            speech.export_file(f, self.ENTRIES + [{"term": "=1+1", "say": "two"}])
            got = speech.import_file(f)
            self.assertEqual([(e["term"], e["say"], e["lang"], e["before"]) for e in got][:3],
                             [("Nebuchadnezzar", "neb-uh-kuhd NEZ-er", "en", ""), ("read", "reed", "", ""),
                              ("read", "red", "", "have, has")])
            self.assertEqual(got[-1]["term"], "=1+1")
        merged, added, replaced = speech.merge_entries(self.ENTRIES, [{"term": "READ", "say": "ree"}, {"term": "new", "say": "n"}])
        self.assertEqual((added, replaced, len(merged)), (1, 1, len(self.ENTRIES) + 1))


class PlanTests(unittest.TestCase):
    def plan(self, text, **kw):
        return [(p.text, p.pause, p.speed) for p in speech.plan(text, **kw)]

    def test_pause_forms(self):
        self.assertEqual(self.plan("a [pause 1.5s] b[pause 500ms]c [nghỉ 1,5s] d [pause] e [pause 700] f"),
                         [("a", 1.5, 1.0), ("b", .5, 1.0), ("c", 1.5, 1.0), ("d", .35, 1.0), ("e", .7, 1.0), ("f", 0.0, 1.0)])
        self.assertEqual(self.plan("[pause 2s]Hi[pause 99s]"), [("", 2.0, 1.0), ("Hi", 10.0, 1.0)])
        self.assertEqual(self.plan("Yes [pause 1s]. No"), [("Yes.", 1.0, 1.0), ("No", 0.0, 1.0)])
        self.assertEqual(self.plan("[pauses] [B EY1 S] ok"), [("[pauses] [B EY1 S] ok", 0.0, 1.0)])

    def test_speed_tags(self):
        self.assertEqual(self.plan("a [slow]b [fast]c[/fast] d[/slow] e"),
                         [("a", 0.0, 1.0), ("b", 0.0, .85), ("c", 0.0, 1.15), ("d", 0.0, .85), ("e", 0.0, 1.0)])
        self.assertEqual(self.plan("[chậm]b"), [("b", 0.0, .85)])
        self.assertEqual(self.plan("x[/slow] y"), [("x y", 0.0, 1.0)])

    def test_empty(self):
        self.assertEqual((self.plan(""), self.plan(" . "), self.plan("[slow][/slow]")), ([], [], []))

    def test_with_pauses_at_punctuation(self):
        o = {**omni.PAUSE_DEFAULTS, "pause_enabled": True, "pause_paragraph": 1.2}
        split = lambda run, last: omni.split_pauses(run, o, last)  # noqa: E731
        self.assertEqual(self.plan("One, two.\n\nThree. [pause 2s] Four. [slow]Five.[/slow] Six.", split=split),
                         [("One,", .25, 1.0), ("two.", 1.2, 1.0), ("Three.", 2.0, 1.0), ("Four.", .5, 1.0),
                          ("Five.", .5, .85), ("Six.", 0.0, 1.0)])

    def test_split_text_keeps_tags_and_abbreviations_together(self):
        self.assertEqual(split_text('He met Dr. Smith today. "Go now." Then [pause 1s] he left', 30),
                         ["He met Dr. Smith today.", '"Go now." Then [pause 1s] he', "left"])
        text = "Primera frase larga aquí. ¿Segunda? " * 60
        parts = split_text(text, 200)
        self.assertTrue(all(len(p) <= 200 for p in parts))
        self.assertEqual("".join("".join(parts).split()), "".join(text.split()))


class CompareTests(unittest.TestCase):
    TEXT = "Dios nos llama a ser generosos con todos, y a compartir lo que tenemos hoy."

    def heard(self, s):
        return speech.compare([self.TEXT], s.split())

    def test_clean_reading_and_small_differences(self):
        self.assertEqual(self.heard("dios nos llama a ser generosos con todos y a compartir lo que tenemos hoy"), [])
        self.assertEqual(self.heard("Dios nos yama a ser jenerosos con todos y a compartir lo que tenemos hoy"), [])
        self.assertEqual(speech.compare(["In 1995 there were 1,200 men"], "in nineteen ninety five there were twelve hundred men".split()), [])

    def test_the_ten_de_bug(self):
        self.assertIn("“ten de” ở đầu", self.heard("ten de Dios nos llama a ser generosos con todos y a compartir lo que tenemos hoy")[0])

    def test_missing_words_wrong_text_and_silence(self):
        self.assertIn("thiếu", self.heard("Dios nos llama a ser generosos lo que tenemos hoy")[0])
        self.assertTrue(any("chỉ khớp" in w or "thêm" in w for w in self.heard("completely different words were said here instead of it")))
        self.assertEqual(self.heard(""), ["không nghe thấy lời nào"])

    def test_dictionary_spelling_counts_as_right(self):
        self.assertEqual(speech.compare(["King Nebuchadnezzar went up", "King neb-uh-kuhd NEZ-er went up"],
                                        "King Nebuchadnezzar went up".split()), [])
        self.assertEqual(speech.compare(["你好世界"], ["anything"]), [])


class QualityTests(unittest.TestCase):
    def test_finds_silence_clipping_and_nothing_in_a_good_file(self):
        good = audio("good.mp3", "sine=f=300:duration=4,volume=0.3")
        r = quality.analyze(good, text="x" * 50)
        self.assertEqual(r["warnings"], [])
        self.assertAlmostEqual(r["seconds"], 4, delta=.1)
        gap = audio("gap.mp3", "sine=f=300:duration=6,volume='if(between(t,2,4.5),0,1)':eval=frame")
        self.assertIn("im lặng 2.", quality.analyze(gap)["warnings"][0])
        self.assertEqual(quality.analyze(gap, longest_pause=2.5)["warnings"], [])        # a chosen pause is no fault
        self.assertIn("vỡ tiếng", quality.analyze(audio("clip.wav", "sine=f=300:duration=2,volume=30"))["warnings"][0])
        self.assertIn("gần như không có tiếng", quality.analyze(audio("mute.mp3", "anullsrc=d=2"))["warnings"][0])

    def test_length_against_text(self):
        f = audio("len.mp3", "sine=f=300:duration=3,volume=0.3")
        self.assertIn("thiếu chữ", quality.analyze(f, text="a" * 200)["warnings"][0])
        self.assertIn("đọc thừa", quality.analyze(audio("len2.mp3", "sine=f=300:duration=20,volume=0.3"), text="a" * 40)["warnings"][0])

    def test_broken_file_never_raises(self):
        bad = TMP / "bad.mp3"
        bad.write_bytes(b"not audio")
        self.assertEqual(len(quality.analyze(str(bad))["warnings"]), 1)
        self.assertIsNone(quality.level(str(bad), -14.0))
        self.assertIsNone(quality.mp3_params(str(bad)))

    def test_levels_reach_the_target_and_keep_the_length(self):
        for name, vol in (("quiet.mp3", 0.4), ("loud.mp3", 0.9)):
            f = audio(name, f"sine=f=300:duration=4,volume={vol}", "-ar", "24000")
            before = media.probe_duration(f)
            self.assertIsNotNone(quality.level(f, -16.0))
            self.assertAlmostEqual(quality.measure(f)[0], -16.0, delta=1.0)
            self.assertAlmostEqual(media.probe_duration(f), before, delta=.06)
            self.assertEqual(quality.mp3_params(f), (24000, 1))
        self.assertEqual([p.name for p in TMP.glob(".*level-tmp*")], [])
        self.assertIsNone(quality.loudness_target("off"))
        self.assertEqual(quality.loudness_target("-14"), -14.0)

    def test_outliers(self):
        self.assertEqual(set(quality.outliers({0: -20, 1: -21, 2: -20.5, 3: -9, 4: None})), {3})
        self.assertEqual(quality.outliers({0: -20, 1: -5}), {})

    def test_mixed_formats_merge_at_the_right_speed(self):
        a = audio("m1.mp3", "sine=duration=2", "-ar", "24000", "-ac", "1")
        b = audio("m2.mp3", "sine=duration=3", "-ar", "48000", "-ac", "1")
        c = audio("m3.mp3", "sine=duration=1", "-ar", "44100", "-ac", "1")
        out = str(TMP / "mixed.mp3")
        media.merge_audio_files([a, b, c], out)
        self.assertAlmostEqual(media.probe_duration(out), 6.0, delta=.3)
        self.assertEqual(quality.mp3_params(out)[0], 48000)


class FingerprintTests(unittest.TestCase):
    KW = dict(provider="Inworld", voice_id="v", model="m", speed=1.0)

    def test_changes_with_what_matters_only(self):
        a = timings.fingerprint("Hello  world", **self.KW)
        self.assertEqual(a, timings.fingerprint("Hello world", **self.KW))
        for change in ({"voice_id": "w"}, {"model": "n"}, {"speed": 1.1}, {"extra": "warm"}):
            self.assertNotEqual(a, timings.fingerprint("Hello world", **{**self.KW, **change}))
        self.assertNotEqual(a, timings.fingerprint("Hello world!", **self.KW))

    def test_kept_in_mp3_next_to_the_timings_and_in_mp4(self):
        f = audio("fp.mp3", "sine=duration=1")
        self.assertIsNone(timings.read_source(f))
        words = [["xin", 0.0, .5], ["chào=;#", .5, 1.0]]
        self.assertTrue(timings.tag(f, {timings.SOURCE_TAG: "1:abc", timings.TAG: timings.payload(words, "whisper")}))
        self.assertEqual(timings.read_source(f), "1:abc")
        self.assertEqual(timings.read(f)["words"], words)
        mp4 = str(TMP / "fp.mp4")
        media.make_video(f, mp4, size=(320, 240), comment=f"{timings.SOURCE_TAG}=1:abc")
        self.assertEqual(timings.read_source(mp4), "1:abc")


class ExcelTests(unittest.TestCase):
    def book(self, rows, name="b.xlsx"):
        from openpyxl import Workbook
        wb = Workbook()
        for r in rows:
            wb.active.append(r)
        path = str(TMP / name)
        wb.save(path)
        return path

    def test_tasks_names_voice_and_speed(self):
        b = excel_io.Workbook(self.book([["id", "text", "voice", "speed"], [1, "a", "Nam", 0.9], [1, "b", None, "110%"],
                                         [2, "", "x", 1], [None, "c", "", None]]))
        t = excel_io.tasks(b.rows("Sheet"), 2, 1, 3, 4)
        self.assertEqual([(x["row_no"], x["filename"], x["voice_name"], x["speed_raw"]) for x in t],
                         [(2, "1", "Nam", "0.9"), (3, "1_2", "", "110%"), (5, "0003", "", "")])
        self.assertNotIn("voice_name", excel_io.tasks(b.rows("Sheet"), 2)[0])
        self.assertEqual(b.headers("Sheet"), ["id", "text", "voice", "speed"])

    def test_same_name_thousands_of_times_is_fast(self):
        import time
        rows = [("n", "t")] + [("same", f"row {i}") for i in range(20000)]
        t0 = time.time()
        t = excel_io.tasks(rows, 2, 1)
        self.assertEqual((t[0]["filename"], t[-1]["filename"]), ("same", "same_20000"))
        self.assertLess(time.time() - t0, 3)

    def test_file_is_closed_and_changes_are_seen(self):
        path = self.book([["text"], ["a"]], "c.xlsx")
        b = excel_io.Workbook(path)
        b.rows("Sheet")
        os.replace(path, path + ".moved")            # would fail on Windows while the file is open
        self.assertTrue(b.changed())

    def test_speed_and_voice_lookup(self):
        self.assertEqual([excel_io.parse_speed(v) for v in (1.1, "1,1", "1.1x", "110%", "", None)], [1.1] * 4 + [None] * 2)
        for bad in ("nhanh", "0", 9):
            with self.assertRaises(ValueError):
                excel_io.parse_speed(bad)
        voices = [{"local_name": "Giọng  Nam", "provider_voice_id": "abc"}]
        self.assertTrue(excel_io.find_voice("giọng nam", voices) and excel_io.find_voice("ABC", voices))
        self.assertIsNone(excel_io.find_voice("khác", voices))


class InworldPiecesTests(unittest.TestCase):
    """[pause] with an Inworld voice: separate requests, exact silence, timings on the right place."""

    def test_pause_speed_dictionary_and_timings(self):
        tone = Path(audio("iw.mp3", "sine=f=300:duration=1", "-ar", "44100")).read_bytes()
        sent = []

        class Resp:
            status_code, text = 200, ""

            def __init__(self, n):
                self.n = n

            def json(self):
                return {"audioContent": base64.b64encode(tone).decode(), "usage": {"processedCharactersCount": 5},
                        "timestampInfo": {"wordAlignment": {"words": sent[self.n]["text"].split(),
                                                            "wordStartTimeSeconds": [0.1, 0.5], "wordEndTimeSeconds": [0.4, 0.9]}}}

        p = providers.build_provider("Inworld", {"inworld_api_key": "k"}, {"_lexicon": [{"term": "Joe", "say": "Jo"}]})
        p.session.close()
        p.session = mock.Mock()
        p.session.request.side_effect = lambda m, u, **kw: sent.append(dict(kw["json"])) or Resp(len(sent) - 1)
        out = str(TMP / "iw_out.mp3")
        p.synthesize("Hi Joe [pause 2s] [slow]bye now[/slow]", "v", out, model="inworld-tts-2", language="en-US")
        self.assertEqual([s["text"] for s in sent], ["Hi Jo", "bye now"])
        self.assertEqual(sent[1]["audioConfig"]["speakingRate"], .85)
        self.assertAlmostEqual(media.probe_duration(out), 4.0, delta=.15)
        self.assertEqual([w[0] for w in p.word_timings], ["Hi", "Joe", "bye", "now"])
        self.assertAlmostEqual(p.word_timings[2][1], 3.1, delta=.1)
        self.assertEqual(p.chars_used, 10)
        sent.clear()
        p.synthesize("Hi Joe", "v", out, model="inworld-tts-2")              # nothing special: the plain way, lossless
        self.assertEqual(Path(out).read_bytes(), tone)
        with self.assertRaises(providers.ProviderError):
            p.synthesize("[pause 1s]", "v", out)


class LocalPiecesTests(unittest.TestCase):
    def setUp(self):
        self.sample = audio("sample.wav", "sine=duration=4,volume='if(gt(t,3.5),0,1)':eval=frame")
        self.reqs = []
        real = omni.ENGINE.request
        patcher = mock.patch.object(omni.ENGINE, "request",
                                    side_effect=lambda r, **kw: self.reqs.append(dict(r)) or real(r, **kw))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_voxcpm_clone_read_tempo_and_whisper_without_omnivoice(self):
        p = providers.build_provider("VoxCPM2", {}, {"word_timings": True})
        vid = p.clone_voice(self.sample, "x", ref_text="Hello there.")
        self.assertTrue(vid.startswith("vx_") and omni.voice_wav(vid).is_file() and not omni.voice_prompt(vid).exists())
        self.assertEqual((p.last_ref_text, self.reqs), ("Hello there.", []))         # cloning needs no model at all
        out = str(TMP / "vox.mp3")
        opts = {**omni.vox_options({"vx_num_step": 16, "vx_seed": 7}), "ref_text": "Hello there."}
        p.synthesize("One two three four five six seven eight. [pause 1s] Nine.", vid, out, speed=1.25, language="es", options=opts)
        tts = [r for r in self.reqs if r["cmd"] == "vox_tts"]
        self.assertEqual((len(tts), tts[0]["num_step"], tts[0]["seed"], tts[0]["ref_text"], tts[0]["language"]),
                         (2, 16, 7, "Hello there.", "es"))
        first = max(.4, min(3.0, len(tts[0]["text"]) * .03)) / 1.25
        self.assertAlmostEqual(media.probe_duration(out), first + 1.0 + .4 / 1.25, delta=.12)
        self.assertEqual(quality.mp3_params(out)[0], 48000)
        self.assertTrue(self.reqs[-1]["cmd"] == "align" and self.reqs[-1]["asr_only"])
        self.assertTrue(p.word_timings)
        omni.delete_voice(vid)
        with self.assertRaises(providers.ProviderError):
            p.synthesize("a", vid, out)

    def test_natural_silence_counts_into_the_pause(self):
        """The engine leaves 0.3 s of quiet at both ends of every piece; the gap must still be the chosen 1 s."""
        def quiet_ends(req, **_kw):
            subprocess.run([media.find_ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                            "sine=f=300:duration=1.6,volume='if(between(t,0.3,1.3),1,0)':eval=frame", "-ar", "24000",
                            "-ac", "1", req["out"]], check=True)
            return {"ok": True}
        omni.ENGINE.request.side_effect = None
        p = providers.build_provider("VoxCPM2", {}, {"word_timings": False})
        vid = p.clone_voice(self.sample, "x")
        omni.ENGINE.request.side_effect = quiet_ends
        out = str(TMP / "gap_exact.mp3")
        for pause in (1.0, 0.2):
            p.synthesize(f"a [pause {pause}s] b", vid, out)
            wav = str(TMP / "gap_exact.wav")
            media.to_wav(out, wav)
            with wave.open(wav) as w:
                rate, data = w.getframerate(), w.readframes(w.getnframes())
            from array import array
            a = array("h", data)
            loud = [max(a[i:i + rate // 100]) > 500 for i in range(0, len(a), rate // 100)]
            inner = loud[loud.index(True):len(loud) - loud[::-1].index(True)]
            self.assertAlmostEqual(inner.count(False) / 100, pause, delta=.05)

    def test_voxcpm_has_its_own_pauses(self):
        cfg = {"ov_pause_enabled": True, "ov_pause_period": 2.0, "vx_pause_comma": 0.6}
        o = omni.vox_options(cfg)
        self.assertEqual((o["pause_enabled"], o["pause_period"], o["pause_comma"]), (False, 0.5, 0.6))
        o = omni.vox_options({**cfg, "vx_pause_enabled": True})
        p = providers.build_provider("VoxCPM2", {}, {"word_timings": False})
        vid = p.clone_voice(self.sample, "x")
        self.reqs.clear()
        out = str(TMP / "vox_pause.mp3")
        p.synthesize("Gold, pearls. Silk.", vid, out, options=o)
        self.assertEqual([r["text"] for r in self.reqs if r["cmd"] == "vox_tts"], ["Gold,", "pearls.", "Silk."])
        # fake engine: max(0.4, …) s per piece at 48 kHz + 0.6 after "," + 0.5 after "."
        self.assertAlmostEqual(media.probe_duration(out), 1.2 + 0.6 + 0.5, delta=.12)

    def test_seed_travels_only_when_set(self):
        self.assertNotIn("seed", omni.tts_request("a", "o", options=omni.gen_options({})))
        self.assertEqual(omni.tts_request("a", "o", options=omni.gen_options({"ov_seed": 5}))["seed"], 5)
        self.assertNotIn("seed", omni.tts_request("a", "o", options=omni.gen_options({"ov_seed": 5}))["config"])

    def test_fixed_length_drops_the_tags(self):
        p = providers.build_provider("OmniVoice", {}, {"word_timings": False})
        vid = p.clone_voice(self.sample, "x", ref_text="a b")
        self.reqs.clear()
        p.synthesize("a [pause 1s] b", vid, str(TMP / "fix.mp3"), options={"duration": 2.0})
        self.assertEqual([r["text"] for r in self.reqs], ["a b"])


class VoxInstallTests(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("TTS_OMNI_FAKE", None)
        omni.ENV_DIR.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(omni.ROOT, ignore_errors=True))

    def installed(self):
        omni.env_python().parent.mkdir(parents=True, exist_ok=True)
        omni.env_python().write_text("")
        omni.MARKER.write_text("{}")

    def test_adds_to_the_existing_engine_without_touching_its_versions(self):
        self.installed()
        self.assertFalse(omni.is_vox_installed())
        ran = []

        def step(cmd, log, cancelled, what):
            ran.append(cmd)
            return 'VOX_OK {"voxcpm": "2.0.3", "torch": "2.8.0"}'
        with mock.patch.object(omni, "ensure_uv", return_value="uv"), mock.patch.object(omni, "_run_step", side_effect=step), \
                mock.patch.object(omni, "install") as full:
            info = omni.install_vox(lambda _m: None)
        full.assert_not_called()
        self.assertEqual(info["voxcpm"], "2.0.3")
        self.assertIn("--no-deps", ran[0])
        self.assertFalse(any("--upgrade" in c or "torch" in " ".join(c[4:]) for c in ran[:2]))
        self.assertTrue(omni.is_vox_installed())
        hub = omni.MODELS_DIR / "hub"
        for m in ("models--openbmb--VoxCPM2", "models--k2-fsa--OmniVoice"):
            (hub / m).mkdir(parents=True)
        omni.uninstall_vox()
        self.assertFalse(omni.is_vox_installed())
        self.assertTrue(omni.is_installed() and (hub / "models--k2-fsa--OmniVoice").is_dir())
        self.assertFalse((hub / "models--openbmb--VoxCPM2").exists())

    def test_installs_the_engine_first_and_reports_a_broken_install(self):
        with mock.patch.object(omni, "ensure_uv", return_value="uv"), mock.patch.object(omni, "_run_step", return_value="boom"), \
                mock.patch.object(omni, "install", side_effect=lambda *a, **k: self.installed()) as full, \
                mock.patch.object(omni, "unsupported_reason", return_value=""):
            with self.assertRaises(omni.ProviderError):
                omni.install_vox(lambda _m: None)
        full.assert_called_once()
        self.assertFalse(omni.is_vox_installed())


class WorkerTests(unittest.TestCase):
    """BatchWorker.run() called directly in this thread (no event loop needed: direct connections)."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import workers
        cls.workers = workers

    def run_batch(self, tasks, out, *, config=None, skip=True, force=False, fmt="mp3", merge=False, provider="VoxCPM2"):
        made, notes, states, logs = [], {}, {}, []
        outer = self

        class Fake:
            timings_engine, word_timings, chars_used = "", None, 0

            def synthesize(self, text, vid, path, **kw):
                made.append((text, vid, kw["speed"], kw["options"].get("seed")))
                self.prepared = speech.prepare(text)
                shutil.copyfile(outer.tone, path)

        self.tone = audio("wtone.mp3", "sine=f=300:duration=2,volume=0.3")
        voice = {"uid": "u", "provider": provider, "provider_voice_id": "v", "language": "en"}
        with mock.patch.object(self.workers, "build_provider", side_effect=lambda *a, **k: Fake()):
            w = self.workers.BatchWorker(tasks=tasks, voice=voice, model="m", speed=1.0, out_dir=str(out), fmt=fmt,
                                         video={}, threads=2, skip_existing=skip, merge_all=merge, merge_name="all",
                                         secrets={}, config={"check_audio": True, "redo_changed": True, **(config or {})}, force=force)
            from PyQt6.QtCore import Qt
            direct = Qt.ConnectionType.DirectConnection
            w.row_status.connect(lambda i, s, d: states.__setitem__(i, (s, d)), direct)
            w.row_note.connect(lambda i, n: notes.__setitem__(i, n), direct)
            w.log.connect(logs.append, direct)
            done = []
            w.finished_summary.connect(done.append, direct)
            w.run()
        return made, states, notes, done[0], logs

    @staticmethod
    def task(i, text, **kw):
        return {"row_no": i + 1, "text": text, "filename": f"{i}", **kw}

    def test_skip_reads_only_changed_rows(self):
        out = TMP / "w1"
        texts = ["the first line of text", "the second line of text", "the third line of text"]
        made, *_ = self.run_batch([self.task(i, t) for i, t in enumerate(texts)], out)
        self.assertEqual(len(made), 3)
        self.assertTrue(all(seed for *_x, seed in made))                    # a known seed even when "random"
        texts[1] = "the second line, corrected"
        made, states, *_ = self.run_batch([self.task(i, t) for i, t in enumerate(texts)], out)
        self.assertEqual([m[0] for m in made], [texts[1]])
        self.assertEqual([states[i][0] for i in range(3)], ["skipped", "ok", "skipped"])
        tasks = [self.task(0, texts[0], speed=1.1)]
        self.assertEqual(len(self.run_batch(tasks, out)[0]), 1)             # other speed
        self.assertEqual(len(self.run_batch(tasks, out)[0]), 0)
        lex = {"_lexicon": speech.clean_entries([{"term": "first", "say": "furst"}])}
        self.assertEqual(len(self.run_batch(tasks, out, config=lex)[0]), 1)  # the dictionary changed this row
        self.assertEqual(len(self.run_batch(tasks, out, config=lex, force=True)[0]), 1)
        texts[1] = "again another text"
        off = {"redo_changed": False}
        self.assertEqual(len(self.run_batch([self.task(1, texts[1])], out, config=off)[0]), 0)

    def test_files_of_older_versions_are_still_skipped(self):
        out = TMP / "w2"
        out.mkdir()
        shutil.copyfile(audio("old.mp3", "sine=duration=1"), out / "0.mp3")
        self.assertEqual(self.run_batch([self.task(0, "anything")], out)[0], [])

    def test_mp4_only_is_recognised_too(self):
        out = TMP / "w3"
        self.assertEqual(len(self.run_batch([self.task(0, "video text here")], out, fmt="mp4")[0]), 1)
        self.assertEqual(len(self.run_batch([self.task(0, "video text here")], out, fmt="mp4")[0]), 0)
        self.assertEqual(len(self.run_batch([self.task(0, "video text changed")], out, fmt="mp4")[0]), 1)

    def test_own_voice_and_notes(self):
        own = {"uid": "z", "provider": "Inworld", "provider_voice_id": "other", "language": ""}
        long = "word " * 80                                                  # 2 s of tone is far too short for this
        tasks = [self.task(0, "short text", voice=own, model="x", options={}), self.task(1, long)]
        made, states, notes, summary, logs = self.run_batch(tasks, TMP / "w4", merge=True)
        self.assertEqual({m[1] for m in made}, {"other", "v"})
        self.assertIsNone(next(m[3] for m in made if m[1] == "other"))       # Inworld gets no seed
        self.assertEqual(list(notes), [1])
        self.assertEqual((summary["ok"], summary["notes"], len(summary["merged"])), (2, 1, 1))
        self.assertTrue(any("nên nghe lại" in x for x in logs))

    def test_checks_and_level_never_fail_a_row(self):
        with mock.patch.object(quality, "_analyze", side_effect=RuntimeError("x")), \
                mock.patch.object(quality, "measure", return_value=None):
            _m, states, _n, summary, _l = self.run_batch([self.task(0, "some text")], TMP / "w5", config={"loudness": "-14"})
        self.assertEqual((states[0][0], summary["error"]), ("ok", 0))

    def test_whisper_comparison(self):
        with mock.patch.object(self.workers.omni.ENGINE, "request", return_value={"text": "ten de some plain text here"}):
            _m, _s, notes, _d, _l = self.run_batch([self.task(0, "Some plain text here.")], TMP / "w6", config={"check_words": True})
        self.assertIn("đọc thêm", notes[0][0])


class EngineSourceTests(unittest.TestCase):
    def test_both_engine_files_compile_and_the_fake_speaks_vox(self):
        for f in ("omni_server.py", "vox_engine.py"):
            path = omni.resource(f"engine/{f}")
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        out = str(TMP / "fake.wav")
        res = omni.ENGINE.request({"cmd": "vox_tts", "model": "m", "text": "xin chào", "out": out})
        with wave.open(out) as w:
            self.assertEqual(w.getframerate(), 48000)
        self.assertEqual(json.loads(json.dumps(res))["echo"]["cmd"], "vox_tts")


if __name__ == "__main__":
    unittest.main()
