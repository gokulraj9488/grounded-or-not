"""Tests for possible omissions, described under "Possible omissions" in
README.md: reference sentences about the same things as the question or the
answer that the answer does not state.

Each test pairs a sentence that must be listed with one that must not: a fact
the answer does state, and a policy fact that has nothing to do with the
question. The question is context for this check only; nothing in it is
checked as a claim.
"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # lets the tests run from any folder, not only the project root

from grounded import NOT_ADDRESSED, NUMBER_LEFT_OUT, PARTLY_USED, SUPPORTED, check  # noqa: E402

POLICY = (ROOT / "examples" / "policy.md").read_text(encoding="utf-8-sig")
TABLET = json.loads((ROOT / "examples" / "omission.json").read_text(encoding="utf-8-sig"))
LAMP = json.loads((ROOT / "examples" / "supported.json").read_text(encoding="utf-8-sig"))
RESTOCKING = "Opened electronics are accepted, but they are subject to a 15% restocking fee."
GIFT_CARDS = "Gift cards, downloadable software, and personalized items cannot be returned."
REFUND_TIME = "Refunds are processed within 5-7 business days after we receive the returned item."


class PossibleOmissions(unittest.TestCase):
    def omissions(self, answer, question=""):
        return [(o.sentence, o.kind) for o in check(POLICY, answer, question).omissions]

    def test_a_relevant_sentence_the_answer_leaves_out_is_listed(self):
        # The question says the tablet was opened. The answer gets the window,
        # the receipt and the refund right and never mentions the restocking fee.
        report = check(POLICY, TABLET["answer"], TABLET["question"])
        self.assertEqual([c.verdict for c in report.claims], [SUPPORTED] * 3)
        self.assertEqual([(o.sentence, o.kind) for o in report.omissions], [(RESTOCKING, NOT_ADDRESSED)])
        self.assertEqual(report.omissions[0].reason, 'shares "electronics" with the answer and "opened" with the '
                                                     'question; the answer states 15% of its key terms')
        self.assertEqual(report.to_dict()["omissions"],
                         [{"sentence": RESTOCKING, "kind": NOT_ADDRESSED, "reason": report.omissions[0].reason}])

    def test_a_fact_the_answer_states_is_not_an_omission(self):
        # The lamp answer states the receipt rule, the refund time and the refund
        # method, each of which is the evidence for one of its claims.
        report = check(POLICY, LAMP["answer"], LAMP["question"])
        self.assertIn("A receipt or order number is required for every return.", [c.evidence for c in report.claims])
        self.assertEqual(report.omissions, [])
        # Stated in other words than the reference, with the number: still not an omission.
        self.assertEqual(self.omissions("Refunds are processed after we receive the returned item. "
                                        "It takes 5-7 business days."), [])

    def test_an_unrelated_policy_fact_is_not_an_omission(self):
        # Gift cards, exchanges and shipping charges are in the policy, but
        # nothing in the tablet question or answer is about them.
        listed = [sentence for sentence, _ in self.omissions(TABLET["answer"], TABLET["question"])]
        self.assertEqual(listed, [RESTOCKING])
        self.assertNotIn(GIFT_CARDS, listed)
        # The same sentence is listed when the question is about gift cards and
        # the answer says nothing about them.
        self.assertEqual(self.omissions("Most items can be returned within 30 days of delivery.",
                                        "Can I return a gift card?"), [(GIFT_CARDS, NOT_ADDRESSED)])
        self.assertEqual(self.omissions("Gift cards cannot be returned.", "Can I return a gift card?"), [])

    def test_without_a_question_relevance_comes_from_the_answer_alone(self):
        # Nothing in the tablet answer says "opened", so without the question
        # the restocking fee is not found: the checker says nothing rather than guess.
        self.assertEqual(self.omissions(TABLET["answer"]), [])
        report = check(POLICY, "Most items can be returned within 30 days of delivery.", "Can I return a gift card?")
        self.assertIn('"gift", "cards" with the question', report.omissions[0].reason)

    def test_the_question_is_context_and_is_not_checked(self):
        with_question = check(POLICY, TABLET["answer"], "Gift cards can be returned, right?")
        without = check(POLICY, TABLET["answer"])
        self.assertEqual([(c.claim, c.verdict) for c in with_question.claims],
                         [(c.claim, c.verdict) for c in without.claims])
        self.assertEqual(with_question.verdict, "grounded")

    def test_a_sentence_used_only_in_part_is_listed(self):
        # The claim matches the first clause; the second one, the fee, is left out.
        self.assertEqual(self.omissions("Opened electronics are accepted."), [(RESTOCKING, PARTLY_USED)])
        self.assertEqual(check(POLICY, "Opened electronics are accepted.").omissions[0].reason,
                         'the answer uses only part of this sentence and leaves out "they are subject to a 15% '
                         'restocking fee"')
        self.assertEqual(self.omissions("Opened electronics are accepted with a 15% restocking fee."), [])
        # The rule without its exception.
        shipping = "Customers pay for return shipping unless the item arrived damaged or defective."
        self.assertIn((shipping, PARTLY_USED), self.omissions("Customers pay for return shipping."))
        self.assertNotIn((shipping, PARTLY_USED),
                         self.omissions("Customers pay for return shipping unless the item arrived damaged."))

    def test_a_number_the_answer_leaves_out_is_listed(self):
        report = check(POLICY, "Refunds are processed after we receive the returned item.")
        self.assertEqual([(o.sentence, o.kind) for o in report.omissions], [(REFUND_TIME, NUMBER_LEFT_OUT)])
        self.assertEqual(report.omissions[0].reason,
                         'the answer uses this sentence but leaves out the number "5-7 business days"')
        self.assertEqual(self.omissions("Refunds are processed within 5-7 business days after we receive it."), [])

    def test_a_number_left_out_is_quoted_as_the_reference_writes_it(self):
        report = check(POLICY, "Opened electronics are accepted but have a restocking fee.", "Opened electronics?")
        self.assertEqual([(o.sentence, o.kind) for o in report.omissions], [(RESTOCKING, NUMBER_LEFT_OUT)])
        self.assertEqual(report.omissions[0].reason, 'the answer uses this sentence but leaves out the number "15%"')
        report = check(POLICY, "A prepaid return label is deducted from the refund.")
        self.assertEqual([o.reason for o in report.omissions],
                         ['the answer uses this sentence but leaves out the number "$6.95"'])

    def test_a_reference_sentence_without_key_terms_is_skipped(self):
        # "Yes." has nothing the answer could leave out. A version divided by
        # the weight of its key terms, zero, and crashed.
        report = check("Yes. Items ship free.", "Items ship free.")
        self.assertEqual(([c.verdict for c in report.claims], report.omissions), ([SUPPORTED], []))
        report = check("Yes. Gift cards cannot be returned. Refunds take 5 days.", "Refunds take 5 days.",
                       "Can I return a gift card?")
        self.assertEqual([(o.sentence, o.kind) for o in report.omissions], [("Gift cards cannot be returned.", NOT_ADDRESSED)])

    def test_a_sentence_the_reference_repeats_is_listed_once(self):
        reference = ("Gift cards cannot be returned. Refunds take 5 days. Gift cards cannot be returned. "
                     "Shipping is free.")
        report = check(reference, "Refunds take 5 days.", "Can I return a gift card?")
        self.assertEqual([(o.sentence, o.kind) for o in report.omissions], [("Gift cards cannot be returned.", NOT_ADDRESSED)])

    def test_contradicted_and_weakly_matched_claims_get_no_omission_note(self):
        # The verdict already says what is wrong with these; a note about what
        # they leave out would only add noise.
        self.assertEqual(self.omissions("Refunds are processed within 24 hours after we receive the returned item."),
                         [])
        self.assertEqual(self.omissions("We will email you a free prepaid return label."), [])
        self.assertEqual(self.omissions("Our headphones have 40 hours of battery life."), [])


if __name__ == "__main__":
    unittest.main()
