"""Tests. ExampleCases runs the examples, as the brief asks. Rules and
KnownLimitations pin behaviour that README.md describes, so a change to it is
noticed. test_rules.py has the regression tests for each check, and
test_omissions.py the tests for possible omissions."""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # lets the tests run from any folder, not only the project root

from grounded import CONTRADICTED, SUPPORTED, UNCERTAIN, UNSUPPORTED, check, split_sentences  # noqa: E402

EXAMPLES = ROOT / "examples"
POLICY = (EXAMPLES / "policy.md").read_text(encoding="utf-8-sig")


class ExampleCases(unittest.TestCase):
    def test_every_example_gets_its_expected_verdicts(self):
        paths = sorted(EXAMPLES.glob("*.json"))
        self.assertTrue({"supported", "unsupported", "mixed", "omission"} <= {p.stem for p in paths},
                        "examples/ must contain supported.json, unsupported.json, mixed.json and omission.json")
        for path in paths:
            with self.subTest(example=path.stem):
                case = json.loads(path.read_text(encoding="utf-8-sig"))
                reference = (EXAMPLES / case["reference"]).read_text(encoding="utf-8-sig")
                report = check(reference, case["answer"], case.get("question", ""))

                # Every claim, in order, with the verdict written in the case file.
                got = [(c.claim, c.verdict) for c in report.claims]
                expected = [(e["claim"], e["verdict"]) for e in case["expected_claims"]]
                self.assertEqual(got, expected)
                self.assertEqual(report.verdict, case["expected_verdict"])
                self.assertEqual(report.skipped, case["expected_skipped"])

                # Every possible omission, in reference order, with its kind.
                self.assertEqual([(o.sentence, o.kind) for o in report.omissions],
                                 [(e["sentence"], e["kind"]) for e in case["expected_omissions"]])

                # The required cases must really show what their names say.
                verdicts = {c.verdict for c in report.claims}
                if path.stem == "supported":
                    self.assertEqual(verdicts, {SUPPORTED})
                elif path.stem == "unsupported":
                    self.assertEqual(verdicts, {UNSUPPORTED})
                elif path.stem == "mixed":
                    self.assertTrue({SUPPORTED, UNSUPPORTED} <= verdicts, verdicts)
                elif path.stem == "omission":
                    self.assertEqual(verdicts, {SUPPORTED})  # nothing wrong is said; something is left out
                    self.assertTrue(report.omissions)

    def test_readme_command_prints_the_output_shown_in_the_readme(self):
        result = subprocess.run(
            [sys.executable, "grounded.py", "--case", "examples/mixed.json"],
            cwd=ROOT, capture_output=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        readme = (ROOT / "README.md").read_text(encoding="utf-8-sig")
        shown = re.search(r"```\n(Case: mixed\n.*?)\n```", readme, re.DOTALL)
        self.assertIsNotNone(shown, "README.md has no sample output block for the mixed case")
        self.assertEqual(result.stdout.rstrip("\n"), shown.group(1))


class Rules(unittest.TestCase):
    """Rules described under "How it works" in README.md."""

    def test_line_breaks_split_the_reference_but_not_the_answer(self):
        reference = ("Electronics must be returned within 15 days of delivery\n"
                     "Refunds are issued to the original payment method\n"
                     "Opened electronics are accepted, but they are subject\n"
                     "to a 15% restocking fee\n")
        self.assertEqual(split_sentences(reference), [
            "Electronics must be returned within 15 days of delivery",
            "Refunds are issued to the original payment method",
            "Opened electronics are accepted, but they are subject to a 15% restocking fee",
        ])
        # This false claim mixes the first two lines. While lines without full
        # stops were joined into one sentence, that sentence covered it: supported.
        result = check(reference, "Refunds must be returned within 15 days.").claims[0]
        self.assertEqual((result.verdict, result.evidence),
                         (UNCERTAIN, "Electronics must be returned within 15 days of delivery"))

        # In an answer, a line break does not end a claim. Cut in two, the second
        # half ("60 days of delivery.") would be supported by the rule for
        # damaged items, and the whole answer would come out grounded.
        claims = check(POLICY, "Electronics can be returned within\n60 days of delivery.").claims
        self.assertEqual([(c.claim, c.verdict) for c in claims],
                         [("Electronics can be returned within 60 days of delivery.", CONTRADICTED)])

    def test_amounts_are_compared_within_one_currency(self):
        reference = "Delivery to Ireland costs 12 euros. A return label costs \u20b9150."  # rupee sign
        cases = [
            ("Delivery to Ireland costs \u20ac12.", SUPPORTED),     # euro sign, the same amount
            ("Delivery to Ireland costs \u20ac15.", CONTRADICTED),  # euro sign, another amount
            ("Delivery to Ireland costs 15\u20ac.", CONTRADICTED),  # the sign after the number
            ("Delivery to Ireland costs 15 euros.", CONTRADICTED),
            ("Delivery to Ireland costs $12.", UNSUPPORTED),        # another currency: the reference never says it
            ("A return label costs 200 rupees.", CONTRADICTED),     # the reference uses the rupee sign
        ]
        for answer, verdict in cases:
            with self.subTest(answer=answer):
                self.assertEqual(check(reference, answer).claims[0].verdict, verdict)
        # A sign after a number belongs to that number, not to the next one ("127 euros").
        self.assertEqual(check("Delivery costs 12\u20ac 7 days a week.", "Delivery costs 12 euros.").claims[0].verdict,
                         SUPPORTED)

    def test_negation_is_counted_per_clause(self):
        cases = [
            # One negation in each clause: negated, like the policy's "cannot be returned".
            ("You can't return gift cards, and you can't return downloadable software.", SUPPORTED),
            ("Neither gift cards nor downloadable software can be returned.", SUPPORTED),
            ("Gift cards cannot be returned and neither can personalized items.", SUPPORTED),
            # An answer particle is not part of the claim's negation.
            ("Unfortunately no, final-sale items cannot be returned.", SUPPORTED),
            # Two negations in one clause cancel out: these state requirements.
            ("You cannot return an item that is not in its original packaging.", SUPPORTED),
            ("You can't return an item without a receipt or order number.", SUPPORTED),
            # One negation, against "A receipt or order number is required for every return."
            ("Returns are accepted without a receipt.", CONTRADICTED),
        ]
        for answer, verdict in cases:
            with self.subTest(answer=answer):
                self.assertEqual(check(POLICY, answer).claims[0].verdict, verdict)


class KnownLimitations(unittest.TestCase):
    """Pins the WRONG verdicts listed under "Known limitation" in README.md.

    The checker compares words, not meaning, so these answers get a verdict a
    person would not give. The test asserts what the checker returns today, so
    the limitation stays visible and any change in this behaviour is noticed.
    If a change fixes one of them, update this test and the README together.
    """

    def test_wrong_verdicts_listed_in_readme(self):
        label = "A prepaid return label costs $6.95, which is refunded."
        cases = [
            # (reference, answer, verdict the checker gives today, the verdict a person would give)
            (POLICY, label, SUPPORTED,
             "contradicted: the policy says the $6.95 is deducted from the refund"),
            (POLICY, "Your money goes back to the card you paid with.", UNSUPPORTED,
             "supported: a paraphrase of 'Refunds are issued to the original payment method.'"),
            ("The caretaker repairs the elevator and the main door.", "You repair the elevator.", SUPPORTED,
             "contradicted: the caretaker does, but 'caretaker' is not a word the who check knows"),
        ]
        for reference, answer, verdict_today, right_verdict in cases:
            with self.subTest(answer=answer, right_verdict=right_verdict):
                self.assertEqual([c.verdict for c in check(reference, answer).claims], [verdict_today])

        # The README quotes the evidence and the reason for the first case.
        result = check(POLICY, label).claims[0]
        self.assertEqual(result.evidence, "A prepaid return label costs $6.95, which is deducted from the refund.")
        self.assertEqual(result.reason, "all key terms found; no check found a difference")


if __name__ == "__main__":
    unittest.main()
