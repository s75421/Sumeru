"""The domain labels below are absent from the runtime."""

import unittest

from sumeru.context.decision import decide


def lookup(q, *history):
    tag = "【例行檢查】"
    return decide(tag + q, [(n, tag + t) for n, t in enumerate(history, 1)]) or {}


class AttributeTests(unittest.TestCase):
    def test_unseen_names(self):
        for label in [
            "萊姆層偏移量",
            "外袋封裝方式",
            "零件紋路",
            "霧面扣具顏色",
            "DeltaWidth",
            "温湿度係数",
            "Nivåval",
        ]:
            with self.subTest(label=label):
                r = lookup(
                    f"A-125 {label} 是什麼？",
                    f"A-125 的{label}是木紋。",
                    f"A-125 的{label}改成右起 17 mm。",
                )
                self.assertEqual(r["reading"]["value"], "右起 17 mm")
                self.assertNotIn("木紋", r["context"])
                self.assertEqual(r["refs"], [2])

    def test_storage(self):
        a = "我把訂書機放在白盒子。"
        b = "訂書機改放到一樓抽屜。"
        self.assertEqual(lookup("訂書機放哪裡？", a, b)["reading"]["value"], "一樓抽屜")
        self.assertEqual(lookup("訂書機更改前放在哪？", a, b)["reading"]["value"], "白盒子")
        self.assertFalse(lookup("訂書機用哪種？", a, b).get("reading"))
        self.assertEqual(lookup("訂書機放哪裡？", a, "訂書機撤回。")["state"], "cancel")

    def test_method(self):
        self.assertEqual(
            lookup("封口用哪種？", "封口採用膠帶。", "封口改用棉線。")["reading"]["value"], "棉線"
        )
        self.assertEqual(lookup("Where is it?", "角落深度是4米。").get("reading"), None)
        fact = "P-13 Edge Type = single"
        self.assertEqual(
            lookup("What is P-13 Edge Type?", fact, "P-13 Edge Type changed to double")["reading"][
                "value"
            ],
            "double",
        )
        self.assertFalse(lookup("What is P-13 Edge Types?", fact).get("reading"))

    def test_generic_safety(self):
        a = "B-11 的鎖扣寬度是14 mm。"
        q = "B-11 鎖扣寬度多少？"
        for b in [
            "B-11 的鎖扣寬度可能改成40 mm。",
            "B-11 的鎖扣寬度是40 mm。",
            "B-11 的鎖扣寬度改成待問。",
        ]:
            with self.subTest(b=b):
                self.assertNotIn("14 mm", lookup(q, a, b).get("context", ""))
        self.assertFalse(lookup(q, a.replace("11", "110")).get("reading"))
        self.assertFalse(lookup("B-11 盒子寬度多少？", a).get("reading"))
        self.assertFalse(lookup("B-11 的鎖扣寬度改成3 mm。" + q, a).get("reading"))
        self.assertFalse(lookup("B-11 鎖扣寬度建議多少？", a).get("reading"))
        self.assertFalse(
            lookup("B-11 的鎖扣寬度和頁數是多少？", a, "B-11 的頁數是九頁。").get("reading")
        )

    def test_multiple_objects(self):
        x = "透明袋的絲線是紫色。"
        y = "黑袋的絲線是橙色。"
        self.assertFalse(lookup("絲線是什麼？", x, y).get("reading"))
        r = lookup("透明袋絲線是什麼？", x, y)
        self.assertEqual(r["reading"]["value"], "紫色")
        self.assertNotIn("橙色", r["context"])

    def test_bare_revision(self):
        answer = lookup("K-22 裝配偏角是多少？", "K-22 的裝配偏角是4度。", "改成9度。")
        self.assertEqual(answer["refs"], [1, 2])
        self.assertEqual(answer["reading"]["value"], "9度")

    def test_object_not_a_substring(self):
        self.assertFalse(lookup("幫我看紅水壺放哪裡？", "水壺放在客廳。").get("reading"))
        self.assertFalse(lookup("平衡器旋鈕的顏色是什麼？", "平衡器是A組。").get("reading"))
        self.assertFalse(lookup("What is edge mode?", "edge = blue").get("reading"))
        self.assertFalse(
            lookup("幫我看儲存路徑是什麼？", "儲存路徑是A。", "儲存路徑要改，但未決。").get(
                "reading"
            )
        )

    def test_ambiguous_update(self):
        for label in ("鑽孔間隙", "色帶寬度", "提示音量"):
            for phrase in (
                "也許改到紅區。",
                "暫時別改用B，還不確定。",
                "先不要換成黃色。",
                "不確定要改用藍色。",
            ):
                with self.subTest(label=label, phrase=phrase):
                    r = lookup(label + "是多少？", label + "是紅色。", phrase)
                    self.assertNotIn("紅色", r.get("context", ""))
        self.assertFalse(
            lookup("顏料挑哪種？", "顏料用胭脂紅。", "可能改為翠綠色。").get("reading")
        )
        self.assertEqual(lookup("紙樣在哪？", "紙樣移到老房子了。")["reading"]["value"], "老房子")
        self.assertEqual(
            lookup("What is shade mode for K-25?", "K-25 shade mode = bright.請只回收到。")[
                "reading"
            ]["value"],
            "bright",
        )

    def test_negation_is_not_a_new_field(self):
        for field in ("防水測試", "對帳", "列印"):
            for modifier in ("先別", "勿直接", "還沒決定", "未確定", "不會先", "暫時不要"):
                with self.subTest(field=field, modifier=modifier):
                    result = lookup(field + "用哪種？", field + "用甲法。", modifier + "改用乙法。")
                    self.assertFalse(result.get("reading"))
                    self.assertNotIn("甲法", result.get("context", ""))
                    self.assertNotIn("乙法", result.get("context", ""))
