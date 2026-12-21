#!/usr/bin/env python3
"""來源准入抽樣：三態、context_key 不合併、棘輪只數「沒探過」。

**為什麼要這一支**：`sources.json` 的 `source_tiers` 按網域登錄，寫進去就給層級，
而「這個網域我們實際抓不抓得到」沒有任何紀錄。`sec.gov` 一直登錄著第一層，
在 User-Agent 補上聯絡信箱之前它一律回 403——**登錄表上看不出任何異狀**。

這裡驗的是那支工具不會用三種方式假綠：把別條網路的成功算成這條的、
把「沒探過」算成「沒問題」、把「探不到」算成破棘輪（那會讓閘門天天紅而被無視）。
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from fetch_evidence import DEFAULT_PROFILE, build_context_key  # noqa: E402
from source_health import (  # noqa: E402
    NEVER_PROBED_TIER1_MAX,
    _host_matches,
    check,
    label_conflicts,
    latest_by_domain,
    load_health,
    load_tier_registry,
    main,
    never_probed,
    probe_targets,
    render,
    states,
)

_CTX = build_context_key(DEFAULT_PROFILE)
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _line(domain, *, ctx=_CTX, failure=None, at="2026-09-24T00:00:00+00:00", label="net-A", tier=1):
    return {
        "domain": domain, "tier": tier, "context_key": ctx, "failure": failure,
        "probed_at": at, "network_label": label, "probe_kind": "root",
        "http_status": 200 if failure is None else 403, "text_len": 1000, "js_shell": False,
    }


class HostMatchTests(unittest.TestCase):
    def test_exact_and_subdomain_match(self):
        self.assertTrue(_host_matches("sec.gov", "sec.gov"))
        self.assertTrue(_host_matches("www.sec.gov", "sec.gov"))

    def test_suffix_lookalike_does_not_match(self):
        """`asec.gov` 不是 `sec.gov` 的子網域。用 endswith 不加點會讓它命中。"""
        self.assertFalse(_host_matches("asec.gov", "sec.gov"))
        self.assertFalse(_host_matches("notsec.gov", "sec.gov"))


class ProbeTargetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sources = os.path.join(self.tmp.name, "sources.json")
        with open(self.sources, "w", encoding="utf-8") as fh:
            json.dump({"source_profiles": {
                "real": {"url": "https://www.a.test/live"},
                "skipme": {"url": "https://www.b.test/x", "example": True},
            }}, fh)
        self.evidence = os.path.join(self.tmp.name, "evidence")
        os.makedirs(self.evidence)
        with open(os.path.join(self.evidence, "r1.json"), "w", encoding="utf-8") as fh:
            json.dump({"url": "https://www.b.test/article", "content_sha256": "a" * 64}, fh)

    def _targets(self, registry):
        return probe_targets(registry, evidence_dir=self.evidence, sources_path=self.sources)

    def test_profile_beats_evidence_and_root(self):
        got = self._targets({"a.test": 1})
        self.assertEqual(got["a.test"], ("https://www.a.test/live", "profile"))

    def test_evidence_used_when_no_profile(self):
        """b.test 只在 example profile 與證據紀錄裡出現——example 不算，證據要算。"""
        got = self._targets({"b.test": 2})
        self.assertEqual(got["b.test"], ("https://www.b.test/article", "evidence"))

    def test_root_is_last_resort(self):
        got = self._targets({"c.test": 1})
        self.assertEqual(got["c.test"], ("https://c.test/", "root"))


class LatestByDomainTests(unittest.TestCase):
    def test_other_context_key_is_not_merged(self):
        """換 UA 就是換脈絡：舊 key 的成功不可以蓋住新 key 的未知。"""
        health = [_line("x.test", ctx="OTHERKEY")]
        self.assertEqual(latest_by_domain(health, _CTX), {})

    def test_newest_wins(self):
        health = [
            _line("x.test", at="2026-01-01T00:00:00+00:00", failure="HTTP_FORBIDDEN"),
            _line("x.test", at="2026-06-01T00:00:00+00:00"),
        ]
        self.assertIsNone(latest_by_domain(health, _CTX)["x.test"]["failure"])


class StateTests(unittest.TestCase):
    def test_three_states_are_distinct(self):
        registry = {"ok.test": 1, "bad.test": 1, "unseen.test": 1}
        health = [_line("ok.test"), _line("bad.test", failure="HTTP_FORBIDDEN")]
        got = states(registry, health, _CTX)
        self.assertEqual(got["ok.test"]["state"], "ok")
        self.assertEqual(got["bad.test"]["state"], "failed")
        self.assertEqual(got["unseen.test"]["state"], "never")

    def test_never_probed_filters_by_tier(self):
        registry = {"t1.test": 1, "t3.test": 3}
        got = states(registry, [], _CTX)
        self.assertEqual(never_probed(got, tier=1), ["t1.test"])
        self.assertEqual(never_probed(got), ["t1.test", "t3.test"])


class RatchetTests(unittest.TestCase):
    def test_unprobed_tier1_breaks_ratchet(self):
        got = states({"t1.test": 1}, [], _CTX)
        problems = check(got)
        self.assertEqual(len(problems), 1)
        self.assertIn("t1.test", problems[0])

    def test_failed_probe_does_not_break_ratchet(self):
        """探不到是已知事實，不是「不知道」。算進去閘門會天天紅、然後被無視。"""
        got = states({"t1.test": 1}, [_line("t1.test", failure="EGRESS_BLOCKED")], _CTX)
        self.assertEqual(check(got), [])

    def test_unprobed_tier3_does_not_break_ratchet(self):
        got = states({"t3.test": 3}, [], _CTX)
        self.assertEqual(check(got), [])

    def test_ratchet_max_is_zero(self):
        """棘輪只准降不准升。改大這個值等於把閘門關掉，所以釘住它。"""
        self.assertEqual(NEVER_PROBED_TIER1_MAX, 0)


class LabelConflictTests(unittest.TestCase):
    def test_same_outcome_across_labels_is_not_a_conflict(self):
        health = [_line("x.test", label="A"), _line("x.test", label="B")]
        self.assertEqual(label_conflicts(health, _CTX), {})

    def test_opposite_outcome_across_labels_is_reported(self):
        health = [_line("x.test", label="A"), _line("x.test", label="B", failure="EGRESS_BLOCKED")]
        self.assertEqual(label_conflicts(health, _CTX), {"x.test": {"A": "ok", "B": "failed"}})


class RenderTests(unittest.TestCase):
    def test_never_section_and_caveats_always_present(self):
        out = render(states({"t1.test": 1}, [], _CTX))
        self.assertIn("沒探過", out)
        self.assertIn("不是「沒問題」", out)
        self.assertIn("不是另一條網路的證據", out)

    def test_conflicts_section_only_when_there_are_conflicts(self):
        state_map = states({"x.test": 1}, [_line("x.test")], _CTX)
        self.assertNotIn("不同網路上結果相反", render(state_map))
        self.assertIn("不同網路上結果相反", render(state_map, {"x.test": {"A": "ok", "B": "failed"}}))


class CliTests(unittest.TestCase):
    def test_probe_without_label_is_refused(self):
        """沒有標籤的探測會讓兩條網路的結果被當成同一件事，所以擋在參數層。

        ⚠️ **這一條刻意帶一個未登錄的網域。** 第一版寫成 `main(["--probe"])`，
        於是把標籤檢查改壞的那次突變測試**真的對 59 個網域發出了請求，並把 59 筆
        沒有標籤的結果附加到版控中的 `data/source_health.jsonl`**——已清掉。
        帶未登錄網域之後兩條路都在參數層結束、一個請求都不發，而**要判的是訊息裡
        有沒有提到 `--label`**：少了它，突變會落到「未登錄的網域」那個錯誤上，
        同樣是 SystemExit 2，**看起來跟被擋下來一模一樣**。
        ⚠️ 而斷言不可以只找 `--label` 四個字：argparse 的 usage 行本身就印著
        `[--label TEXT]`，所以那個斷言**在突變下照樣通過**（實測「NOT KILLED」）。
        要比對的是只有這個錯誤才有的那句話。
        """
        err = io.StringIO()
        with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stderr(err):
            main(["--probe", "unregistered.invalid"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("需要 --label", err.getvalue())

    def test_check_fails_on_empty_health_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = os.path.join(tmp, "none.jsonl")
            self.assertEqual(main(["--check", "--health-file", empty]), 1)


class RepoStateTests(unittest.TestCase):
    """真 repo 的閘門：第一層網域不可以有「從來沒探過」的。"""

    def test_registered_tier1_domains_have_all_been_probed(self):
        # 信箱已不寫死在程式碼裡（見 fetch_evidence.py 的 CONTACT_EMAIL）。既有的探測是在
        # 「帶信箱」的身分下做的，所以只有 FPS_CONTACT_EMAIL 設成當時那個信箱時，現行
        # context_key 才對得上那一批。對不上就一筆可比的紀錄都沒有，只能跳過。
        health = load_health()
        if not any(line.get("context_key") == _CTX for line in health):
            self.skipTest(
                "健檢檔裡沒有任何一筆是在現行 User-Agent 身分下探的"
                "（FPS_CONTACT_EMAIL 未設定，或與探測當時不同），context_key 不同即無可比對的"
                "探測紀錄。**這是「沒驗到」不是「通過」**：要驗就把 FPS_CONTACT_EMAIL 設成"
                "探測當時的信箱，或在這個身分下自己跑一次 --probe --label"
            )
        problems = check(states(load_tier_registry(), health, _CTX))
        self.assertEqual(problems, [], "\n".join(problems))

    def test_health_file_is_committed(self):
        """健檢檔不在就等於沒有紀錄，而「沒有紀錄」不可以安靜地通過。"""
        self.assertTrue(os.path.exists(os.path.join(_ROOT, "data", "source_health.jsonl")))


if __name__ == "__main__":
    unittest.main()
