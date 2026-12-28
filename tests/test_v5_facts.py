"""CPU-only regression checks for the stateless evidence projection."""

import copy
import hashlib
import itertools
import json
import unittest
from unittest.mock import patch

from sumeru5.facts import KEY, extract, render, resolve, tables, verify, verify_sources


def target(**overrides):
    row = dict(run="trial-42", version="a", scope="full", metric="hits", unit="visits")
    row.update(overrides)
    return row


def source(event, value, **overrides):
    return extract(event, json.dumps(target(value=value, **overrides)))[0]


class ParseFacts(unittest.TestCase):
    def test_json_reference(self):
        facts = [target(value=i, run=f"r{i}") for i in range(3)]
        for doc, expected in [
            (facts[0], [""]),
            (facts, ["/0", "/1", "/2"]),
            ({"facts": facts}, [f"/facts/{i}" for i in range(3)]),
        ]:
            text = json.dumps(doc, indent=2)
            rows = extract(76, text)
            self.assertEqual([f["refs"][0]["pointer"] for f in rows], expected)
            self.assertTrue(
                all(
                    f["refs"][0]["sha256"] == hashlib.sha256(text.encode()).hexdigest()
                    for f in rows
                )
            )

    def test_no_guessing_at_surrounding_prose(self):
        self.assertEqual(extract("f", "補測通過3次，整輪還沒有重跑。"), [])
        self.assertEqual(extract("f", "people,scene\n1,2"), [])
        self.assertEqual(extract("f", '[{"value":3}]'), [])
        self.assertEqual(extract("f", json.dumps(target(value=3, site="Lab A"))), [])

    def test_display_only_table(self):
        raw = "報告\n| 等級 | 容量 | 依據 |\n| --- | ---: | :--- |\n| 10 | 4 | 試驗 |\n| 20 | 5 | 推估 |\n"
        self.assertEqual(extract("report", raw), [])
        (tab,) = tables("report", raw)
        self.assertEqual(tab["headers"], ["等級", "容量", "依據"])
        self.assertEqual(tab["rows"][1]["cells"], ["20", "5", "推估"])
        ref = tab["rows"][1]["ref"]
        self.assertEqual(raw[ref["start"] : ref["end"]], "| 20 | 5 | 推估 |\n")

    def test_csv_multiline(self):
        text = (
            "run,version,scope,metric,unit,value,status\r\n"
            'a,b,c,d,e,"a,\r\n中文",reported\r\n'
            "x,b,c,d,e,0,observed\r\n"
        )
        rows = extract("r", text)
        self.assertEqual(rows[0]["value"], "a,\r\n中文")
        first, second = (r["refs"][0] for r in rows)
        self.assertEqual((first["line"], first["last_line"], second["line"]), (2, 3, 4))
        self.assertEqual(text[second["start"] : second["end"]], "x,b,c,d,e,0,observed\r\n")

    def test_markdown_bad_width_never_shifts_cells(self):
        text = (
            "Before\n\n| run | version | scope | metric | unit | value | status |\n"
            "| --- | --- | --- | --- | --- | --- | --- |\n"
            "| n\\|m | f | weekend | stock | kg | 23 | inferred |\n"
            "| X | f | weekend | stock | 5 | observed |\n"
            "| Y | f | weekend | stock | kg | | not_run |\n\nAfter"
        )
        issues = []
        rows = extract(7, text, issues=issues)
        self.assertEqual([r["run"] for r in rows], ["n|m", "Y"])
        self.assertEqual([r["refs"][0]["line"] for r in rows], [5, 7])
        self.assertEqual(issues[0]["ref"]["line"], 6)
        self.assertEqual(rows[0]["value"], 23)
        self.assertEqual(rows[1]["status"], "not_run")

    def test_tsv_explicit_columns(self):
        text = "批號\t版本\t範圍\t量測\t單位\t讀數\n試驗\t01\t局部\t耗時\t秒\t0.9"
        columns = dict(zip(text.splitlines()[0].split("\t"), (*KEY, "value")))
        (row,) = extract("t", text, columns=columns)
        self.assertEqual(row["value"], 0.9)
        self.assertEqual(row["version"], "01")
        self.assertEqual(tables("t", text)[0]["format"], "tsv")
        columns["量測"] = "run"
        self.assertEqual(extract("t", text, columns=columns), [])

    def test_malformed_or_ambiguous_rejected(self):
        raw = json.dumps(target(value=3))
        for text in [
            raw.replace('"value": 3', '"value":0,"value":3'),
            raw.replace("3}", "2e999}"),
            raw.replace("3}", "1.10000000000000001}"),
            raw.replace("3}", "NaN}"),
            raw.replace("3}", '"\\udabc"}'),
            "run,version,scope,metric,unit,value,value\ntrial,1,a,b,c,3,9",
            json.dumps(target(value=[], status="observed")),
            json.dumps(target(value=0, status="not_run")),
            json.dumps(target(value=2, status="unknown")),
            json.dumps(target(value=None, status="observed")),
            json.dumps(target(value=1, unit=" ")),
            json.dumps(target(value=1, metric={})),
            json.dumps(target(value=1, status=[])),
        ]:
            issues = []
            self.assertEqual(extract("d", text, issues=issues), [], text)
            self.assertTrue(issues, text)


class Projection(unittest.TestCase):
    def test_scope_and_absence(self):
        whole, repeat, future = target(), target(version="b", scope="sample"), target(version="b")
        facts = [
            source("t", 0),
            source("s", 3, version="b", scope="sample"),
            source("f", None, version="b", status="not_run"),
        ]
        wanted = [whole, repeat, future, target(version="c")]
        for order in itertools.permutations(facts):
            rows = resolve([*order, *order], wanted)
            self.assertEqual([r["value"] for r in rows], [0, 3, None, None])
            self.assertEqual(
                [r["status"] for r in rows], ["observed", "observed", "not_run", "unknown"]
            )
            self.assertEqual([len(r["refs"]) for r in rows], [1, 1, 1, 0])
            self.assertTrue(verify(facts, rows, wanted)["ok"])

    def test_conflict_preserves_all_sources(self):
        facts = [source("a", 3), source("b", 2), source("c", 3), source("d", 3, status="inferred")]
        (row,) = resolve(facts)
        self.assertEqual(row["status"], "conflict")
        self.assertIsNone(row["value"])
        self.assertEqual(len(row["refs"]), 4)
        self.assertEqual(len(row["alternatives"]), 3)
        self.assertEqual(resolve(reversed(facts)), [row])
        self.assertFalse(verify(facts, [facts[0]])["ok"])
        self.assertTrue(verify(facts, [row])["ok"])

    def test_untrusted_rendering_and_detachment(self):
        facts = [source("a", "untrusted\n![hi](file:1)|<hr>", metric="a|b")]
        rows = resolve(facts)
        table = render(rows)
        self.assertEqual(table.count("\n"), 2)
        self.assertNotIn("<hr>", table)
        self.assertNotIn("![", table)
        self.assertEqual(table.splitlines()[2].count("|"), 9)
        rows[0]["refs"][0]["event_id"] = "forged"
        self.assertEqual(facts[0]["refs"][0]["event_id"], "a")
        self.assertFalse(verify(facts, rows)["ok"])

    def test_reused_event_must_not_change(self):
        with self.assertRaises(ValueError):
            resolve([source("same", 0), source("same", 1)])

    def test_typed_mismatch(self):
        orig = [source("a", 0)]
        for value in [False, 0.0, "0", None]:
            claim = resolve(orig)
            claim[0]["value"] = value
            self.assertFalse(verify(orig, claim)["ok"])

    def test_lost_or_reassigned_source(self):
        facts = [source("a", 3), source("b", 3, scope="pilot")]
        wanted = [target(), target(scope="pilot")]
        answers = resolve(facts, wanted)
        self.assertFalse(verify(facts, answers[:1], wanted)["ok"])
        self.assertFalse(verify(facts, answers + answers, wanted)["ok"])
        self.assertFalse(verify(facts, [], wanted)["ok"])
        self.assertFalse(verify(facts, ["I think so"], wanted)["ok"])
        self.assertFalse(verify(facts, answers, wanted[:1])["ok"])
        self.assertTrue(verify(facts, reversed(answers), wanted)["ok"])
        answers[0]["refs"] = answers[1]["refs"]
        self.assertFalse(verify(facts, answers, wanted)["ok"])

    def test_reparse_not_cached_claim(self):
        text = json.dumps(target(value=5))
        claims = resolve(extract(1, text))
        self.assertTrue(verify_sources([(1, text)], claims, [target()])["ok"])
        self.assertFalse(verify_sources([(1, text + "\n")], claims, [target()])["ok"])
        self.assertFalse(verify_sources([(1, text), (2, "{")], claims, [target()])["ok"])
        self.assertFalse(verify_sources([], claims, [target()])["ok"])

    def test_verifier_independent_of_projection(self):
        receipts = [("e1", json.dumps(target(value=1))), ("e2", json.dumps(target(value=3)))]
        claims = resolve([r for eid, text in receipts for r in extract(eid, text)])
        with (
            patch("sumeru5.facts.resolve", side_effect=AssertionError("must not call")),
            patch("sumeru5.facts._index", side_effect=AssertionError("must not call")),
        ):
            self.assertTrue(verify_sources(receipts, claims, [target()])["ok"])
            bad = copy.deepcopy(claims)
            bad[0]["alternatives"][0]["value"] = 2
            self.assertFalse(verify_sources(receipts, bad, [target()])["ok"])
            bad = copy.deepcopy(claims)
            bad[0]["alternatives"][0]["refs"] = bad[0]["alternatives"][1]["refs"]
            self.assertFalse(verify_sources(receipts, bad, [target()])["ok"])
            bad = copy.deepcopy(claims)
            bad[0]["value"] = 2
            self.assertFalse(verify_sources(receipts, bad, [target()])["ok"])
            bad = copy.deepcopy(claims)
            bad[0]["refs"].pop()
            self.assertFalse(verify_sources(receipts, bad, [target()])["ok"])

    def test_empty_evidence_does_not_prove_zero(self):
        empty = resolve([], [target()])
        self.assertTrue(verify([], empty, [target()])["ok"])
        self.assertFalse(verify([], empty)["ok"])
        self.assertFalse(verify_sources([], empty, [target()])["ok"])
        empty[0].update(status="observed", value=0)
        self.assertFalse(verify([], empty, [target()])["ok"])

    def test_dimensions_never_bleed(self):
        permutations = itertools.product(*[range(n) for n in [7, 3, 4, 4, 3]])
        keys = [dict(zip(KEY, map(str, p))) for p in permutations]
        raw = json.dumps([dict(k, value=i) for i, k in enumerate(keys)])
        facts = extract("inventory", raw)
        self.assertEqual(len(facts), 1008)
        answers = resolve(facts, keys)
        self.assertEqual([r["value"] for r in answers], list(range(len(keys))))
        self.assertTrue(verify_sources([("inventory", raw)], answers, keys)["ok"])
        for field in KEY:
            other = copy.deepcopy(answers[0])
            other[field] = "not-present"
            self.assertFalse(verify(facts[:1], [other], keys[:1])["ok"])


if __name__ == "__main__":
    unittest.main()
