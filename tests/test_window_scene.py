"""Pure geometry, evidence and request tests. Never open or observe an actual window."""

import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from desktop_pet import desktop_dialogue as d, local_window_reader as lr
from desktop_pet.desktop_screensense import VisualLine
from desktop_pet.window_scene import Scene


def select(*rows, messages=False, focus=frozenset(), pointer=None, caret=None):
    sample = SimpleNamespace(title="", text_origin="ocr", text="", visual_lines=rows, pointer=pointer, caret=caret)
    return d.current_scene(sample, messages=messages, focus=focus)


def cell(text, x, y, w=.065, lane=""):
    return VisualLine(text, x, y, w, .025, lane)


class OneObservation(unittest.TestCase):
    def test_matrix_recovers_header_and_cells_before_menu_suppression(self):
        table = [cell(value, x, y) for y, values in
                 ((.22, ["位置", "白天", "夜间"]), (.27, ["东棚", "24℃", "18℃"]), (.32, ["西棚", "28℃", "21℃"]))
                 for x, value in zip((.32, .47, .62), values)]
        scene = select(*table, pointer=(.5, .31))
        self.assertEqual(scene.kind, "表格")
        self.assertEqual(scene.lines, ("东棚｜白天：24℃｜夜间：18℃", "西棚｜白天：28℃｜夜间：21℃"))
        self.assertEqual(scene.primary, 1)
        proof = d.fingerprint(scene.lines[1])
        table[2] = cell("黄昏", .62, .22)
        self.assertFalse(d.current_support(list(select(*table).lines), proof, ()))
        self.assertNotIn("东棚", repr(scene))

    def test_mixed_inline_and_split_measurements_keep_their_own_fields_and_signs(self):
        rows = (cell("白天：+24℃", .30, .30, .12), cell("夜里", .52, .30), cell("-3℃", .60, .30))
        self.assertEqual(select(*rows).lines, ("白天：+24℃｜夜里：-3℃",))
        self.assertEqual(select(cell("开花率 75%", .34, .4, .13), cell("发芽率85%", .54, .4, .13)).kind, "指标")
        self.assertNotEqual(select(cell("主菜单", .34, .4), cell("返回", .54, .4)).kind, "指标")
        self.assertFalse(select(*rows, cell("身份验证码", .81, .4)).lines)

    def test_aligned_indicators_form_real_pairs_not_neighbour_guesses(self):
        rows = [cell("温度", .3, .4), cell("25℃", .38, .4), cell("湿度", .53, .4), cell("46%", .61, .4)]
        self.assertEqual(select(*rows).lines, ("温度：25℃｜湿度：46%",))
        self.assertNotEqual(select(*rows[:2]).kind, "指标")
        self.assertNotEqual(select(*rows[:1], cell("返回", .37, .4), *rows[1:]).kind, "指标")
        self.assertFalse(select(*rows, cell("请核实登录验证码", .4, .85)).lines)
        # A number separated by an empty column doesn't belong to the preceding label.
        self.assertNotEqual(select(rows[0], cell("25℃", .45, .4), *rows[2:]).kind, "指标")

    def test_recover_neutral_middle_without_drafts_sidebar_or_duplicate_text(self):
        rows = [cell("先去看电影。", .39, .24, .22, "incoming"),
                cell("结果影院临时关门了。", .38, .31, .28),
                cell("那就改天。", .71, .39, .18, "outgoing"),
                cell("联系人一侧的信息", .07, .31, .18), cell("没发的草稿不在这里", .41, .9, .27),
                cell("先去看电影。", .39, .24, .22)]
        scene = select(*rows, messages=True)
        self.assertEqual(scene.lines, ("先去看电影。", "结果影院临时关门了。", "那就改天。"))
        self.assertEqual(scene.roles, ("左侧", "中部", "右侧"))
        self.assertEqual(scene.structure(list(scene.lines))["重点"], "3")
        self.assertFalse(scene.structure(["另一页"]))
        self.assertNotIn("电影", repr(scene))

    def test_multiline_message_is_read_as_a_unit_but_distinct_sides_are_not_joined(self):
        rows = (cell("原来说这周的最后", .35, .2, .34, "incoming"),
                cell("一场排练取消了。", .35, .23, .22, "incoming"),
                cell("可是通知刚改了。", .51, .26, .4, "outgoing"))
        scene = select(*rows, messages=True)
        self.assertEqual(scene.lines, ("原来说这周的最后\n一场排练取消了。", "可是通知刚改了。"))
        self.assertEqual(scene.roles, ("左侧", "右侧"))

    def test_revalidation_finds_visible_reply_after_newer_messages_without_expanding_the_prompt(self):
        rows = [cell("候场的纸船漂走了。", .38, .22, .32, "incoming")]
        rows += [cell("新消息由这里经过" + letter, .38, .28 + i * .05, .3, "incoming")
                 for i, letter in enumerate("甲乙丙丁戊己")]
        sample = SimpleNamespace(title="", text="", text_origin="ocr", visual_lines=tuple(rows))
        self.assertEqual(len(d.current_text(sample, messages=True)), 5)
        self.assertNotIn(rows[0].text, d.current_text(sample, messages=True))
        proof = dict(messages=True, reference=d.fingerprint(rows[0].text), support=())
        self.assertTrue(d.visible_support(sample, **proof))
        sample.text = "请输入验证码"
        self.assertFalse(d.visible_support(sample, **proof))
        sample.text = ""
        sample.visual_lines = tuple(rows[1:])
        self.assertFalse(d.visible_support(sample, **proof))
        sample.visual_lines += (cell(rows[0].text, .42, .92, .3, "incoming"),)
        self.assertFalse(d.visible_support(sample, **proof))

    def test_long_message_keeps_ending_instead_of_disappearing(self):
        raw = "一段需要换行的游记。" * 27 + "最后我们还是赶上了渡船。"
        scene = select(cell(raw, .34, .3, .5, "incoming"), messages=True)
        self.assertIn("赶上了渡船", scene.lines[-1])
        self.assertTrue(all(len(line) <= 230 for line in scene.lines))
        self.assertTrue(scene.roles[-1].endswith("续行"))

    def test_relative_pointer_breaks_ties_and_an_edit_caret_still_wins(self):
        first = cell("窗外的向日葵开花了。", .31, .34, .28)
        other = cell("门外的风筝飞起来了。", .68, .34, .28)
        self.assertEqual(select(first, other, pointer=(.82, .35)).lines, (other.text,))
        self.assertEqual(select(first, other, pointer=(.82, .35), caret=(.4, .35)).lines, (first.text,))


class InterpretThenWrite(unittest.TestCase):
    lines = ["聚餐说好要吃面。", "刚说今晚得加班，约到别天了。"]
    scene = Scene("消息", tuple(lines), ("左侧", "右侧"), 1)
    fact = {"性质": "计划", "依据": [2, 1], "事件": "工作耽误了面馆之约"}
    comment = {"短评": "面都还没下锅，活儿先来了。", "表达": "吐槽", "心情": "心疼", "贴切": "是"}

    def test_fact_before_voice_no_source_replay_or_route_mutation(self):
        for host in ("deepseekharness", "codex"):
            base = lr.Model(host, "deepseek-flash" if host == "deepseekharness" else "gpt-test",
                            effort="off" if host == "deepseekharness" else "high", credential="test")
            sent = []

            def endpoint(model, prompt, messages):
                sent.append((model.effort, json.loads(messages[0]["content"])))
                return self.fact if len(sent) == 1 else self.comment

            client = lr.HostWindowReader(Path("sample") / host, host)
            with (patch.object(lr.Model, "for_window", return_value=base), patch.object(lr.Model, "_request", endpoint)):
                decision = client.decide(self.lines, lambda: True, tone="", surface="message", lively=True,
                                         private=True, scene=self.scene)
            self.assertEqual(decision.reason, "speak")
            self.assertEqual(len(sent), 2)
            self.assertEqual(sent[0][0], "low" if host == "deepseekharness" else "high")
            self.assertEqual(sent[1][0], base.effort)
            self.assertEqual(tuple(map(d.fingerprint, self.lines)), (decision.reference, *decision.support))
            self.assertEqual(list(sent[0][1]["材料"].values()), self.lines)
            self.assertEqual(sent[0][1]["结构"]["分组"], {"1": "左侧", "2": "右侧"})
            self.assertEqual(set(sent[1][1]), {"性质", "小事"})
            self.assertNotIn("聚餐", str(sent[1][1]))
            self.assertNotIn("耽误", repr(decision))

    def test_qualifier_survives_in_the_private_brief_without_the_raw_messages(self):
        result = {**self.fact, "细节": "换一天碰头，没说不去了"}
        fact = d.read_fact(result, self.lines)
        payload = fact.writing_material(self.lines, private=True)
        self.assertIn("没说不去", payload["细节"])
        self.assertFalse({"依据", "结构", "材料"} & payload.keys())
        for item in self.lines:
            self.assertNotIn(item, str(payload))
        for bad in (True, "短信验证码", "这段明明已经成功了。" * 5):
            self.assertIsNone(d.read_fact({**self.fact, "细节": bad}, self.lines))
        self.assertNotIn("碰头", repr(fact))

    def test_unmarked_central_text_is_not_mistaken_for_a_speaker(self):
        scene = select(cell("窗台上的番茄熟透了。", .36, .42, .38), messages=True)
        self.assertEqual(scene.kind, "中部文字")
        self.assertEqual(scene.roles, ("中部",))
        client = lr.HostWindowReader(Path("sample") / "codex", "codex")
        with patch.object(lr.Model, "for_window") as model:
            api = model.return_value._request
            api.return_value = {"性质": "无", "事件": "", "依据": "无"}
            client.decide(list(scene.lines), lambda: True, tone="", surface="message", private=True,
                          lively=True, scene=scene)
            payload = json.loads(api.call_args.args[1][0]["content"])
            self.assertIn("未确认", payload["区域"])
            self.assertNotIn("消息", payload["区域"])

    def test_missing_or_invalid_fact_never_reaches_writer(self):
        client = lr.HostWindowReader(Path("sample") / "codex", "codex")
        for change in ({"依据": "4"}, {"依据": "1+1"}, {"性质": "无"}, {"事件": "验证码已到"},
                       {"动作": "给对方回复"}, {"性质": "已经付款"}):
            with patch.object(lr.Model, "for_window") as model:
                call = model.return_value._request
                call.return_value = {**self.fact, **change}
                result = client.decide(self.lines, lambda: True, tone="", surface="message",
                                       lively=True, private=True, scene=self.scene)
                self.assertIsNone(result.reaction)
                call.assert_called_once()
        self.assertIsNone(d.read_fact({"依据": "1", "事件": "导出已成功", "性质": "结果"}, ["导出失败。"]))

    def test_writer_cannot_change_original_evidence_or_approve_new_actions(self):
        fact = d.read_fact(self.fact, self.lines)
        for change in ({"依据": "2"}, {"操作": "打开软件"}, {"贴切": "否"}, {"心情": "安静"}):
            self.assertIsNone(d.express_fact(fact, {**self.comment, **change}, self.lines, private=True).reaction)
        self.assertNotIn("面馆", repr(fact))
        self.assertEqual(set(fact.writing_material(self.lines, private=False)["依据"]), {"1", "2"})

    def test_truncated_interpretation_applies_only_to_one_frame_then_uses_shorter_reasoning(self):
        client = lr.HostWindowReader(Path("sample") / "deepseekharness", "deepseekharness")
        base = lr.Model("deepseekharness", "deepseek-flash", effort="off", credential="test")
        calls = []

        def request(model, prompt, messages):
            calls.append(model.effort)
            if len(calls) == 1:
                raise lr.IncompleteModelOutput("output limit")
            return {"性质": "无", "事件": "", "依据": "无"}

        with (patch.object(lr.Model, "for_window", return_value=base), patch.object(lr.Model, "_request", request)):
            document = Scene("正文", tuple(self.lines))
            first = client.decide(self.lines, lambda: True, tone="", private=False, surface="document",
                                  lively=True, scene=document)
            self.assertEqual(first.reason, "unverified")
            self.assertEqual(calls, ["high"])
            self.assertTrue(client.available())
            self.assertEqual(client.last_status, "incomplete")
            fresh = Scene("正文", ("纸船刚刚下水。",))
            client.decide(list(fresh.lines), lambda: True, tone="", private=False, surface="document",
                          lively=True, scene=fresh)
            self.assertEqual(calls, ["high", "low"])
            self.assertEqual(base.effort, "off")

    def test_output_errors_are_separate_from_network_and_quota_errors(self):
        api = lr.Model("deepseekharness", "deepseek-flash", effort="off", credential="test")
        with patch("desktop_pet.provider.build_opener") as make:
            reply = make.return_value.open.return_value.__enter__.return_value
            reply.read.return_value = b'{"choices":[{"finish_reason":"length"}]}'
            with self.assertRaises(lr.IncompleteModelOutput):
                api._request("test", [])
            reply.read.return_value = b'{"choices":[{"finish_reason":"stop","message":{"content":"..."}}]}'
            with self.assertRaises(lr.InvalidModelOutput):
                api._request("test", [])

    def test_revoking_access_between_passes_discards_fact(self):
        client = lr.HostWindowReader(Path("sample") / "codex", "codex")
        with patch.object(lr.Model, "for_window") as model:
            api = model.return_value._request
            api.return_value = self.fact
            decision = client.decide(self.lines, lambda: not api.called, tone="", surface="message",
                                     lively=True, private=True, scene=self.scene)
            self.assertEqual(decision.reason, "stale")
            api.assert_called_once()
