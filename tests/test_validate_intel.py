#!/usr/bin/env python3
"""validate_intel 回歸測試：事件判讀 JSON 的 schema/enum 守門與 JSONL 封存。"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from validate_intel import (  # noqa: E402
    ArchiveError,
    REQUIRED_FIELDS,
    analyze_items,
    archive_items,
    load_taxonomy,
    main,
    validate_taxonomy,
)


def _item(**overrides) -> dict:
    base = {
        "title": "TSMC raises US investment commitments",
        "source_url": "https://example.com/a",
        "source_tier": 3,
        "event_type": "capex",
        "regions": ["US", "TW"],
        "industries": ["semiconductor"],
        "taiwan_segments": ["晶圓代工"],
        "impact_direction": "轉單",
        "facts": "投資承諾上調至約 2,650 億美元（兩家媒體交叉一致）。",
        "so_what": "供給端對地緣壁壘的回應，產能分配地理改變。",
        "views": "美銀分析師認為將施壓同業跟進。",
        "investment_angle": "先進製程供給集中度升高，關注晶圓代工鏈段的議價結構。",
        "collaboration_angle": "產能落地以年計，先承諾者取得優先順位。",
        "next_signal": "後續法說會的美國落地進度說明。",
    }
    base.update(overrides)
    return base


def _codes(items):
    return {f.code for f in analyze_items(items, load_taxonomy())}


def _has_fatal(items):
    return any(f.severity == "FATAL" for f in analyze_items(items, load_taxonomy()))


def _findings(items):
    return analyze_items(items, load_taxonomy())


def _run_main(argv):
    """跑 main()，吞掉 stderr；回傳 exit code。測試在意的是不 traceback。"""
    with contextlib.redirect_stderr(io.StringIO()):
        return main(argv)


def _run_main_capture(argv):
    """跑 main()，吞掉 stderr；回傳 (exit code, stdout)。"""
    out = io.StringIO()
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(out):
        code = main(argv)
    return code, out.getvalue()


class TestSchema(unittest.TestCase):
    def test_valid_item_passes(self):
        self.assertEqual(analyze_items([_item()], load_taxonomy()), [])

    def test_missing_required_field_is_fatal(self):
        item = _item()
        del item["taiwan_segments"]
        self.assertIn("MISSING_FIELD", _codes([item]))
        self.assertTrue(_has_fatal([item]))

    def test_missing_so_what_is_fatal(self):
        # 三問框架的 So what? 是必填欄——只有事實沒有判讀的 item 不能入庫
        item = _item()
        del item["so_what"]
        self.assertIn("MISSING_FIELD", _codes([item]))

    def test_unknown_segment_is_fatal(self):
        self.assertIn("BAD_ENUM", _codes([_item(taiwan_segments=["不存在的鏈段"])]))

    def test_segment_from_other_chain_still_valid(self):
        # taxonomy 是全域 enum：ai_server 的鏈段配 semiconductor 產業不算錯（跨鏈事件常見）
        self.assertEqual(analyze_items([_item(taiwan_segments=["散熱"])], load_taxonomy()), [])

    def test_unknown_event_type_is_fatal(self):
        self.assertIn("BAD_ENUM", _codes([_item(event_type="gossip")]))

    def test_unknown_region_is_fatal(self):
        self.assertIn("BAD_ENUM", _codes([_item(regions=["Mars"])]))

    def test_unknown_impact_direction_is_fatal(self):
        self.assertIn("BAD_ENUM", _codes([_item(impact_direction="必漲")]))

    def test_bad_tier_is_fatal(self):
        self.assertIn("BAD_TIER", _codes([_item(source_tier=4)]))
        self.assertIn("BAD_TIER", _codes([_item(source_tier="3")]))

    def test_non_http_url_is_fatal(self):
        self.assertIn("BAD_URL", _codes([_item(source_url="ftp://x")]))

    def test_empty_list_field_is_fatal(self):
        self.assertIn("EMPTY_LIST", _codes([_item(taiwan_segments=[])]))


class TestStockRedline(unittest.TestCase):
    def test_tw_ticker_in_angle_warns(self):
        findings = analyze_items(
            [_item(investment_angle="關注 2330 的表現")], load_taxonomy()
        )
        codes = {f.code for f in findings}
        self.assertIn("TICKER_HINT", codes)
        self.assertFalse(any(f.severity == "FATAL" for f in findings))

    def test_year_not_flagged_as_ticker(self):
        self.assertNotIn(
            "TICKER_HINT",
            _codes([_item(investment_angle="2026 年產能落地前的鏈段結構。")]),
        )

    def test_ticker_outside_angle_fields_not_flagged(self):
        # 紅線只守兩個 angle 欄；facts 引述行情本來就會出現代號
        self.assertNotIn("TICKER_HINT", _codes([_item(facts="台積電（2330）單日下跌 7%。")]))


class TestArchive(unittest.TestCase):
    def test_archive_appends_and_dedupes_by_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "intel_log.jsonl")
            first = archive_items([_item(), _item(source_url="https://example.com/b")], path)
            self.assertEqual(first, 2)
            again = archive_items([_item(), _item(source_url="https://example.com/c")], path)
            self.assertEqual(again, 1)
            with open(path, encoding="utf-8") as fh:
                lines = [json.loads(ln) for ln in fh if ln.strip()]
            self.assertEqual(len(lines), 3)
            self.assertEqual(
                {ln["source_url"] for ln in lines},
                {"https://example.com/a", "https://example.com/b", "https://example.com/c"},
            )


class TestTaxonomy(unittest.TestCase):
    def test_taxonomy_loads_with_both_chains(self):
        tax = load_taxonomy()
        self.assertIn("semiconductor", tax["industries"])
        self.assertIn("ai_server", tax["industries"])
        self.assertIn("晶圓代工", tax["all_segments"])
        self.assertIn("散熱", tax["all_segments"])


class TestMalformedItem(unittest.TestCase):
    """item 本身不是物件——型別閘須在任何欄位存取前擋下，不得拋例外。"""

    def test_non_object_item_is_bad_item(self):
        for bad in ([], ["x"], "not a dict", None, 42, 3.14):
            with self.subTest(value=bad):
                findings = _findings([bad])
                self.assertEqual({f.code for f in findings}, {"BAD_ITEM"})
                self.assertTrue(all(f.severity == "FATAL" for f in findings))


class TestMalformedFieldType(unittest.TestCase):
    """欄位型別錯誤一律 BAD_TYPE，且不得讓後續 enum 比對炸開。"""

    def test_event_type_as_list_is_bad_type_not_crash(self):
        # list 不可雜湊，型別閘若沒攔住，_check_enums 的 set 比對會炸 TypeError
        findings = _findings([_item(event_type=["capex"])])
        self.assertEqual({f.code for f in findings}, {"BAD_TYPE"})
        self.assertTrue(all(f.severity == "FATAL" for f in findings))

    def test_non_string_scalar_fields_are_bad_type(self):
        for field, value in (("facts", None), ("so_what", {}), ("title", 123)):
            with self.subTest(field=field, value=value):
                findings = _findings([_item(**{field: value})])
                self.assertIn("BAD_TYPE", {f.code for f in findings})
                self.assertTrue(all(f.severity == "FATAL" for f in findings))

    def test_list_field_elements_must_be_non_empty_strings(self):
        for regions in ([123], ["", "US"]):
            with self.subTest(regions=regions):
                findings = _findings([_item(regions=regions)])
                self.assertIn("BAD_TYPE", {f.code for f in findings})
                self.assertTrue(all(f.severity == "FATAL" for f in findings))


class TestEmptyString(unittest.TestCase):
    def test_blank_string_fields_are_empty_str(self):
        # 純空白視同空——只填空格的欄位不算有判讀
        for field, value in (("facts", ""), ("so_what", "   "), ("investment_angle", "")):
            with self.subTest(field=field, value=repr(value)):
                findings = _findings([_item(**{field: value})])
                self.assertIn("EMPTY_STR", {f.code for f in findings})
                self.assertTrue(all(f.severity == "FATAL" for f in findings))


class TestSourceTierGate(unittest.TestCase):
    def test_bool_true_is_bad_tier(self):
        # bool 是 int 子類，isinstance(True, int) 為真且 True == 1，最容易漏的一格
        findings = _findings([_item(source_tier=True)])
        self.assertIn("BAD_TIER", {f.code for f in findings})
        self.assertTrue(all(f.severity == "FATAL" for f in findings))

    def test_non_int_and_out_of_range_tiers_are_bad_tier(self):
        for tier in ("1", 0, 4):
            with self.subTest(tier=tier):
                findings = _findings([_item(source_tier=tier)])
                self.assertIn("BAD_TIER", {f.code for f in findings})
                self.assertTrue(all(f.severity == "FATAL" for f in findings))


class TestMainInputErrors(unittest.TestCase):
    """輸入層的三種壞法都須是乾淨的 exit 1，不得吐 traceback。"""

    def test_missing_file_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_run_main([os.path.join(tmp, "nope.json")]), 1)

    def test_invalid_json_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "broken.json")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write('[{"title": "缺結尾')
            self.assertEqual(_run_main([path]), 1)

    def test_top_level_dict_exits_1(self):
        # schema 是 array of items；頂層給物件是常見手誤
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "obj.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(_item(), fh)
            self.assertEqual(_run_main([path]), 1)


class TestArchiveCorruption(unittest.TestCase):
    """檔案庫本身壞掉時拒絕追加——在壞檔上疊寫只會擴大損害。"""

    def test_corrupt_line_raises_archive_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "intel_log.jsonl")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"source_url": "https://example.com/a"}) + "\n")
                fh.write("這行不是 JSON\n")
            with self.assertRaises(ArchiveError):
                archive_items([_item(source_url="https://example.com/z")], path)

    def test_non_object_line_raises_archive_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "intel_log.jsonl")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("[1, 2, 3]\n")
            with self.assertRaises(ArchiveError):
                archive_items([_item(source_url="https://example.com/z")], path)


class TestIndexIsolation(unittest.TestCase):
    """回歸：item[10] 出錯不得讓 item[1] 的驗證被誤認為已覆蓋。

    舊測試以子字串比對 "item[1]" 判定，會被 "item[10]" 誤命中而假性通過。
    這裡改比對 "item[1]." 前綴，並用只有跑完型別閘才會產出的 TICKER_HINT 當證據。
    """

    def test_item_1_fully_validated_when_item_10_is_broken(self):
        items = [_item(source_url=f"https://example.com/{i}") for i in range(11)]
        items[1] = _item(source_url="https://example.com/1", investment_angle="關注 2330 的鏈段位置")
        items[10] = _item(source_url="https://example.com/10", regions=[])

        findings = _findings(items)

        def by_prefix(prefix):
            return [f for f in findings if f.message.startswith(prefix)]

        # item[10] 只該有 EMPTY_LIST，且不得把 item[1] 的訊息一起吃進來
        broken = by_prefix("item[10].")
        self.assertEqual({f.code for f in broken}, {"EMPTY_LIST"})

        # item[1] 跑完型別閘後才會做 angle 檢查——TICKER_HINT 在，代表沒被中斷
        first = by_prefix("item[1].")
        self.assertEqual({f.code for f in first}, {"TICKER_HINT"})
        self.assertTrue(all(f.severity == "WARN" for f in first))

        # 全體只有 item[10] 是 FATAL
        self.assertEqual([f.code for f in findings if f.severity == "FATAL"], ["EMPTY_LIST"])


class TestPrintSchema(unittest.TestCase):
    """--print-schema 是外部協作者的欄位契約來源，須與 REQUIRED_FIELDS／taxonomy 同步。"""

    def _schema(self):
        code, out = _run_main_capture(["--print-schema"])
        self.assertEqual(code, 0)
        return json.loads(out)

    def test_print_schema_exits_0_with_json_stdout(self):
        code, out = _run_main_capture(["--print-schema"])
        self.assertEqual(code, 0)
        self.assertIsInstance(json.loads(out), dict)

    def test_required_fields_match_source_of_truth(self):
        # 契約直接來自 REQUIRED_FIELDS，順序也一併固定
        self.assertEqual(self._schema()["required_fields"], list(REQUIRED_FIELDS))

    def test_enums_expose_five_non_empty_lists(self):
        enums = self._schema()["enums"]
        expected = {"event_type", "regions", "industries", "taiwan_segments", "impact_direction"}
        self.assertEqual(set(enums), expected)
        for key in sorted(expected):
            with self.subTest(enum=key):
                self.assertIsInstance(enums[key], list)
                self.assertTrue(enums[key])

    def test_field_types_cover_exactly_required_fields(self):
        # 少一欄，協作者就少了型別線索；多一欄，代表 REQUIRED_FIELDS 改了而契約沒跟上
        self.assertEqual(set(self._schema()["field_types"]), set(REQUIRED_FIELDS))


class TestMissingPathArg(unittest.TestCase):
    def test_no_path_without_print_schema_exits_2(self):
        # argparse 的 parser.error 走 SystemExit(2)，與驗證失敗的 return 1 不同層
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                main([])
        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------
# taxonomy 自己：鏈段角色座標系的指派表
# --------------------------------------------------------------------------

def _tax(**overrides):
    """處理過的 taxonomy（load_taxonomy 的輸出形狀），可逐鍵覆蓋。"""
    base = {
        "all_segments": {"晶圓代工", "記憶體"},
        "segment_roles": {"scale_anchor": {"label": "規模錨點型"}},
        "segment_role_assignments": {"晶圓代工": "scale_anchor", "記憶體": ""},
        "segment_role_assignment_basis": {"晶圓代工": "量體與不可替代性", "記憶體": ""},
    }
    base.update(overrides)
    return base


def _tax_codes(tax):
    return {f.code for f in validate_taxonomy(tax)}


class TaxonomyRoleTableTests(unittest.TestCase):
    def test_real_taxonomy_is_valid(self):
        self.assertEqual(validate_taxonomy(load_taxonomy()), [])

    def test_blank_assignment_is_legal(self):
        """未指派是合法狀態——角色是人工判定，工具不代填。"""
        self.assertEqual(validate_taxonomy(_tax()), [])

    def test_missing_segment_is_fatal(self):
        """漏列一段與未指派不是同一件事：漏列是沒人知道它要判，而那一段會從總表消失。"""
        codes = _tax_codes(_tax(segment_role_assignments={"晶圓代工": ""}))
        self.assertIn("ROLE_TABLE_INCOMPLETE", codes)

    def test_unknown_segment_is_fatal(self):
        codes = _tax_codes(
            _tax(segment_role_assignments={"晶圓代工": "", "記憶體": "", "不存在的段": ""})
        )
        self.assertIn("ROLE_TABLE_UNKNOWN_SEGMENT", codes)

    def test_unknown_role_value_is_fatal(self):
        codes = _tax_codes(_tax(segment_role_assignments={"晶圓代工": "no_such_role", "記憶體": ""}))
        self.assertIn("BAD_ROLE", codes)

    def test_non_string_role_is_fatal(self):
        codes = _tax_codes(_tax(segment_role_assignments={"晶圓代工": None, "記憶體": ""}))
        self.assertIn("BAD_ROLE", codes)

    def test_missing_tables_are_fatal(self):
        codes = _tax_codes(_tax(segment_roles={}, segment_role_assignments=None))
        self.assertIn("BAD_TAXONOMY", codes)

    def test_basis_keys_must_match_assignments(self):
        """少一格依據，就是有一個指派沒人知道憑什麼。"""
        codes = _tax_codes(_tax(segment_role_assignment_basis={"晶圓代工": "量體"}))
        self.assertIn("ROLE_BASIS_MISMATCH", codes)

    def test_assigned_role_without_basis_is_fatal(self):
        """**填好的格子與算出來的格子長得一樣**，依據是唯一分得開的東西。"""
        codes = _tax_codes(_tax(segment_role_assignment_basis={"晶圓代工": "  ", "記憶體": ""}))
        self.assertIn("ROLE_WITHOUT_BASIS", codes)

    def test_unassigned_segment_needs_no_basis(self):
        """未指派的格子不必有依據——沒判的東西沒有依據可寫。"""
        tax = _tax(
            segment_role_assignments={"晶圓代工": "", "記憶體": ""},
            segment_role_assignment_basis={"晶圓代工": "", "記憶體": ""},
        )
        self.assertEqual(validate_taxonomy(tax), [])

    def test_missing_basis_table_is_fatal(self):
        codes = _tax_codes(_tax(segment_role_assignment_basis=None))
        self.assertIn("BAD_TAXONOMY", codes)
