"""Audio-plan and classification rules for the transcode station."""
import unittest

from station import config, scan, worker

CFG = config.load("/nonexistent.toml")
FB = CFG["profiles"]["feature_bluray"]
FD = CFG["profiles"]["feature_dvd"]
EX = CFG["profiles"]["extra_dvd"]


def track(idx, codec, ch, lang="eng", title="", default=False, br=0):
    return {"idx": idx, "codec": codec, "channels": ch, "lang": lang,
            "title": title, "default": default, "bitrate": br}


def info(audio, height=1080):
    return {"duration": 7200, "width": 1920, "height": height,
            "vcodec": "h264", "field_order": "progressive",
            "audio": audio, "n_sub": 1, "kbps": 30000}


def roles(plan):
    return [(e["src"]["idx"], e["role"]) for e in plan]


class AudioPlan(unittest.TestCase):
    def test_bluray_truehd_kept_plus_compat(self):
        i = info([track(0, "truehd", 8, default=True, br=4_000_000),
                  track(1, "ac3", 6, br=640_000),
                  track(2, "ac3", 6, lang="spa"),
                  track(3, "ac3", 2, title="Director's Commentary")])
        self.assertEqual(roles(worker.audio_plan(FB, i)),
                         [(0, "main"), (0, "compat"), (3, "commentary")])
        cmd = " ".join(worker.build_cmd(CFG, i, FB, "/x.mkv", "/x.part"))
        self.assertIn("-c:a:0 copy", cmd)
        self.assertIn("-c:a:1 eac3", cmd)
        self.assertIn("-ac:a:1 6", cmd)  # 7.1 compat downmixes to 5.1
        self.assertIn("-c:a:2 aac", cmd)

    def test_dvd_ac3_main_no_compat(self):
        i = info([track(0, "ac3", 6, default=True, br=448_000),
                  track(1, "dts", 6, br=768_000),
                  track(2, "ac3", 2, title="Commentary")], height=480)
        self.assertEqual(roles(worker.audio_plan(FD, i)),
                         [(0, "main"), (2, "commentary")])

    def test_dvd_dts_only_main_gets_compat(self):
        i = info([track(0, "dts", 6, default=True)], height=480)
        self.assertEqual([e["role"] for e in worker.audio_plan(FD, i)],
                         ["main", "compat"])

    def test_main_pick_skips_commentary_and_foreign(self):
        i = info([track(0, "ac3", 2, title="Commentary"),
                  track(1, "ac3", 6, lang="fra", default=True),
                  track(2, "ac3", 6)])
        self.assertEqual(worker.pick_main(i["audio"])["idx"], 2)

    def test_old_probe_data_still_works(self):
        old = {"duration": 100, "height": 480, "width": 720,
               "vcodec": "mpeg2video", "field_order": "tt", "n_sub": 0,
               "audio": [{"idx": 0, "codec": "ac3", "channels": 6,
                          "lang": "eng"},
                         {"idx": 1, "codec": "ac3", "channels": 2,
                          "lang": "spa"}]}
        self.assertEqual([e["role"] for e in worker.audio_plan(FD, old)],
                         ["main"])

    def test_extra_keeps_one_english_track(self):
        i = info([track(0, "ac3", 6, lang="spa"),
                  track(1, "ac3", 6, title="Surround 5.1")],
                 height=480)
        plan = worker.audio_plan(EX, i)
        self.assertEqual(roles(plan), [(1, "extra")])
        # Downmixed to stereo: source surround title must not carry over.
        cmd = " ".join(worker.build_cmd(CFG, i, EX, "/x.mkv", "/x.part"))
        self.assertIn("title=Stereo", cmd)
        self.assertNotIn("Surround 5.1", cmd)

    def test_descriptive_and_score_kept(self):
        i = info([track(0, "ac3", 6, default=True),
                  track(1, "aac", 2, title="Descriptive Audio"),
                  track(2, "flac", 2, title="Isolated Score")])
        self.assertEqual([e["role"] for e in worker.audio_plan(FB, i)],
                         ["main", "descriptive", "score"])


class Classify(unittest.TestCase):
    def kinds(self, entries):
        scan.classify(entries, CFG)
        return {e["path"]: e["kind"] for e in entries}

    @staticmethod
    def entry(path, dur, extra=False):
        return {"path": path, "info": {"duration": dur},
                "extra_named": extra}

    def test_duration_and_sibling_rules(self):
        e = self.entry
        kinds = self.kinds([
            e("/m/Film/film.mkv", 7200), e("/m/Film/fragment.mkv", 180),
            e("/m/Film/making.mkv", 2700), e("/m/Film/cut2.mkv", 6600),
            e("/m/Short/short.mkv", 900), e("/m/Tiny/tiny.mkv", 300),
            e("/m/Film/extras/x.mkv", 7200, True)])
        self.assertEqual(kinds["/m/Film/film.mkv"], "feature")
        self.assertEqual(kinds["/m/Film/fragment.mkv"], "extra")
        self.assertEqual(kinds["/m/Film/making.mkv"], "extra")
        self.assertEqual(kinds["/m/Film/cut2.mkv"], "feature")
        self.assertEqual(kinds["/m/Short/short.mkv"], "feature")
        self.assertEqual(kinds["/m/Tiny/tiny.mkv"], "extra")
        self.assertEqual(kinds["/m/Film/extras/x.mkv"], "extra")


if __name__ == "__main__":
    unittest.main()
