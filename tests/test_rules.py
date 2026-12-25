"""Regression tests for the checks described under "How it works" in README.md.

Each test pins answers that an earlier, words-only version of the checker
handled badly, most often by calling a false claim supported. Next to them are similar
claims that must keep their verdict, so that a check does not raise false
alarms on claims that agree with the reference.
"""

import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # lets the tests run from any folder, not only the project root

from grounded import (  # noqa: E402
    CONTRADICTED, SUPPORTED, UNCERTAIN, UNSUPPORTED, check, split_claims, split_sentences,
)

POLICY = (ROOT / "examples" / "policy.md").read_text(encoding="utf-8-sig")
GYM = ("Annual members can reserve the quiet room up to 2 weeks in advance. "
       "Annual members cannot cancel during the first 3 months. "
       "Between June 1 and August 31, we close the space 2 hours early on Fridays. "
       "You pay for any damage you cause to desks or equipment.")
REFUND_RULE = "Refunds are processed within 5-7 business days after we receive the returned item."
LABEL = "A prepaid return label costs $6.95, which is deducted from the refund."
# Documents whose sides are not "we" and "you" but members, tenants, employees, ...
BUILDING = ("The building manager repairs the elevator and the main door. Members may bring one guest per visit. "
            "Guest passes are sold at the front desk for $10.")
LEASE = ("The tenant pays the deposit to the landlord before moving in. "
         "The landlord returns the deposit within 14 days after the lease ends.")
TRAVEL = ("Employees book flights through the travel portal. Managers approve trips that cost more than $1,500 "
          "before they are booked. The company card must be used for all hotel bookings.")
EXPENSES = ("The company pays for employee travel costs. "
            "Employees must submit receipts to the manager within 30 days.")


class CheckerTest(unittest.TestCase):
    def assertVerdicts(self, reference, cases):
        """cases: (answer, verdict), or (answer, [verdict of each claim])."""
        for answer, expected in cases:
            expected = expected if isinstance(expected, list) else [expected]
            with self.subTest(answer=answer):
                self.assertEqual([c.verdict for c in check(reference, answer).claims], expected)


class WhoDoesOrPays(CheckerTest):
    def test_another_side_doing_it_contradicts_the_claim(self):
        result = check(POLICY, "We pay for return shipping.").claims[0]
        self.assertEqual(result.verdict, CONTRADICTED)
        self.assertEqual(result.evidence,
                         "Customers pay for return shipping unless the item arrived damaged or defective.")
        self.assertEqual(result.reason, 'who differs: the answer says "we", the reference says "customers"')
        self.assertVerdicts(POLICY, [
            ("Return shipping is paid by us.", CONTRADICTED),
            ("Customers cover return shipping for damaged or defective items.", CONTRADICTED),
            # The same side as the reference: still supported.
            ("You pay for return shipping.", SUPPORTED),
            ("We cover return shipping for damaged or defective items.", SUPPORTED),
            ("Return shipping for damaged items is covered by us.", SUPPORTED),
        ])
        self.assertVerdicts(GYM, [
            ("We pay for any damage you cause to desks or equipment.", CONTRADICTED),
            ("You pay for any damage you cause to equipment.", SUPPORTED),
        ])

    def test_a_side_named_by_a_role_noun_is_compared_too(self):
        # Members, employees, tenants, landlords and managers name the sides of
        # other kinds of document. A version that knew only "we", "you" and
        # "customers" called every contradicted claim below supported.
        result = check(BUILDING, "You repair the elevator.").claims[0]
        self.assertEqual((result.verdict, result.reason),
                         (CONTRADICTED, 'who differs: the answer says "you", the reference says "manager"'))
        self.assertVerdicts(BUILDING, [
            ("We may bring one guest per visit.", CONTRADICTED),
            ("You may bring one guest per visit.", SUPPORTED),
            ("We repair the elevator.", SUPPORTED),
            # "Guest" names no side here: it says what kind of pass.
            ("We sell guest passes at the front desk for $10.", SUPPORTED),
        ])
        self.assertVerdicts(LEASE, [
            ("You return the deposit within 14 days after the lease ends.", CONTRADICTED),
            ("You pay the deposit to the landlord before moving in.", SUPPORTED),
        ])
        self.assertVerdicts(TRAVEL, [
            ("We book flights through the travel portal.", CONTRADICTED),
            ("You approve trips over $1,500.", CONTRADICTED),
            ("You book flights through the travel portal.", SUPPORTED),
            ("You must use the company card for all hotel bookings.", SUPPORTED),
        ])

    def test_a_singular_noun_before_a_verb_names_the_side_doing_it(self):
        # "The company pays" names the company as the payer, while "the member
        # card" and "guest passes" name nobody. A version that read only plural
        # nouns as actors called the reversed payer below supported.
        result = check(EXPENSES, "Employees pay for travel costs.").claims[0]
        self.assertEqual((result.verdict, result.reason),
                         (CONTRADICTED, 'who differs: the answer says "employees", the reference says "company"'))
        self.assertVerdicts(EXPENSES, [
            ("Employee travel costs are paid by the company.", SUPPORTED),
            ("The company pays employees' travel costs.", SUPPORTED),
            ("Employees must submit receipts to the manager within 30 days.", SUPPORTED),
            ("The manager must submit receipts to employees within 30 days.", UNCERTAIN),  # both sides named
        ])
        self.assertVerdicts(LEASE, [
            ("The deposit is paid by the landlord.", CONTRADICTED),
            ("The deposit is paid by us.", CONTRADICTED),
            ("The deposit is paid by the tenant.", SUPPORTED),
        ])
        # A possessive names no actor, and a noun before another noun is a modifier.
        self.assertVerdicts("The company pays employees' travel costs.",
                            [("Employees' travel costs are paid by the company.", SUPPORTED)])
        self.assertVerdicts("Guest passes are sold at the front desk.",
                            [("We sell guest passes at the front desk.", SUPPORTED)])
        self.assertVerdicts("Store credit is issued for returns without a receipt.",
                            [("You get store credit for returns without a receipt.", SUPPORTED)])

    def test_two_differences_that_may_cancel_out_are_left_to_a_person(self):
        # "We don't pay" against "customers pay": who and negation both differ,
        # which together roughly agree. A single verdict would be a guess.
        result = check(POLICY, "We don't pay for return shipping.").claims[0]
        self.assertEqual(result.verdict, UNCERTAIN)
        self.assertIn("these differences may cancel out", result.reason)


class Exceptions(CheckerTest):
    def test_a_claim_about_the_exception_is_not_supported_by_the_rule(self):
        result = check(POLICY, "Customers pay for return shipping for damaged items.").claims[0]
        self.assertEqual((result.verdict, result.reason), (UNCERTAIN, 'the reference makes an exception '
                                                           '("unless the item arrived damaged or defective") '
                                                           'that may apply here'))
        self.assertVerdicts(POLICY, [
            # The second claim is about damaged items through the sentence it comes from.
            ("Damaged items can be returned within 60 days, and the customer pays for return shipping.",
             [SUPPORTED, UNCERTAIN]),
            # The rule with its exception: still supported.
            ("Customers pay for return shipping unless the item arrived damaged.", SUPPORTED),
        ])


class Scope(CheckerTest):
    def test_all_only_and_no_need_the_same_scope_in_the_reference(self):
        result = check(POLICY, "All items can be returned within 30 days of delivery.").claims[0]
        self.assertEqual((result.verdict, result.reason),
                         (UNCERTAIN, 'scope differs: the answer says "all", the reference says "most"'))
        self.assertVerdicts(POLICY, [
            ("We cover return shipping on all returns.", UNCERTAIN),  # only for damaged or defective items
            ("Gift cards are the only items that cannot be returned.", UNCERTAIN),
            ("You can return most items within 30 days of delivery.", SUPPORTED),
        ])
        self.assertVerdicts(GYM, [("No member can cancel during the first 3 months.", UNCERTAIN)])
        # "Every month" says how often, not that the claim covers every case.
        self.assertVerdicts("Members pay $120 each month.", [("Members pay $120 every month.", SUPPORTED)])


class Qualifiers(CheckerTest):
    def test_a_different_or_missing_qualifier_is_not_supported(self):
        self.assertVerdicts(GYM, [
            ("Standard members can reserve the quiet room up to 2 weeks in advance.", UNCERTAIN),
            ("Annual members can reserve the quiet room up to 2 weeks in advance.", SUPPORTED),
        ])
        self.assertVerdicts(POLICY, [
            ("Electronics are subject to a 15% restocking fee.", UNCERTAIN),  # only opened electronics are
            ("Opened electronics are subject to a 15% restocking fee.", SUPPORTED),
        ])

    def test_an_opposite_word_contradicts(self):
        result = check(POLICY, "Unopened electronics are subject to a 15% restocking fee.").claims[0]
        self.assertEqual((result.verdict, result.reason),
                         (CONTRADICTED, 'opposite words: the answer says "unopened", the reference says "opened"'))
        # Pairs from the OPPOSITES list. "Added" used to be just an unknown word,
        # and the claim passed on the 77% of its key terms that the sentence has.
        result = check(POLICY, "A prepaid return label costs $6.95, which is added to the refund.").claims[0]
        self.assertEqual((result.verdict, result.reason),
                         (CONTRADICTED, 'opposite words: the answer says "added", the reference says "deducted"'))
        self.assertVerdicts(POLICY, [
            ("A receipt is optional for returns.", CONTRADICTED),
            ("A receipt is required for returns.", SUPPORTED),
        ])
        self.assertVerdicts("The maximum stay is 3 nights. Tax is included in the price.", [
            ("The minimum stay is 3 nights.", CONTRADICTED),
            ("Tax is excluded from the price.", CONTRADICTED),
            ("Tax is included in the price.", SUPPORTED),
        ])


class Restrictions(CheckerTest):
    def test_a_claim_that_drops_a_limiting_phrase_is_left_to_a_person(self):
        result = check("The product is free for students.", "The product is free.").claims[0]
        self.assertEqual((result.verdict, result.reason),
                         (UNCERTAIN, 'the reference limits this ("for students"), the answer does not'))
        self.assertVerdicts("The product is free for students.", [("The product is free for students.", SUPPORTED)])
        self.assertVerdicts(POLICY, [
            ("We cover return shipping.", UNCERTAIN),  # only for damaged or defective items
            ("We cover return shipping for damaged items.", SUPPORTED),
        ])
        self.assertVerdicts(GYM, [("Annual members cannot cancel.", UNCERTAIN)])  # during the first 3 months
        self.assertVerdicts("Returns are accepted only with a receipt.", [("Returns are accepted.", UNCERTAIN)])
        # "For" also introduces a purpose, a period or a price, which limit nothing.
        self.assertVerdicts("Parcels are held for up to 7 days.", [("Parcels are held for up to one week.", SUPPORTED)])
        self.assertVerdicts("Annual members pay $1,200 for the year.", [("Annual members pay $1,200.", SUPPORTED)])
        self.assertVerdicts("Exchanges are available for free.", [("Exchanges are available.", SUPPORTED)])


class LimitsAndOrder(CheckerTest):
    def test_after_and_at_most_are_not_within_and_at_least(self):
        result = check(POLICY, "Most items can be returned after 30 days of delivery.").claims[0]
        self.assertEqual((result.verdict, result.reason), (CONTRADICTED, 'limit differs: the answer says '
                                                           '"after 30 days", the reference says "within 30 days"'))
        self.assertVerdicts(POLICY, [("Electronics must be returned more than 15 days after delivery.", CONTRADICTED)])
        self.assertVerdicts("Passwords must be at least 12 characters.", [
            ("Passwords must be at most 12 characters.", CONTRADICTED),
            ("Passwords must be at least 12 characters.", SUPPORTED),
        ])

    def test_before_is_not_after(self):
        self.assertVerdicts(POLICY, [
            ("Refunds are processed before we receive the returned item.", CONTRADICTED),
            ("Refunds are processed after we receive the returned item.", SUPPORTED),
        ])
        rent = "Tenants must pay rent by the 5th of each month. A late fee of $50 applies after that."
        self.assertVerdicts(rent, [
            ("A late fee of $50 applies before that.", CONTRADICTED),
            ("A late fee of $50 applies after that.", SUPPORTED),
        ])


class Numbers(CheckerTest):
    def test_units_and_number_words_are_converted(self):
        self.assertVerdicts("Items must be returned within 14 days of delivery.", [
            ("Items must be returned within two weeks of delivery.", SUPPORTED),
            ("Items must be returned within three weeks of delivery.", CONTRADICTED),
        ])
        self.assertVerdicts("Items can be returned within 31 days.", [
            ("Items can be returned within thirty-one days.", SUPPORTED),
        ])
        self.assertVerdicts("The late fee is 0.5% of the balance.", [
            ("The late fee is .5% of the balance.", SUPPORTED),
            ("The late fee is 5% of the balance.", CONTRADICTED),
        ])
        self.assertVerdicts("The drug must be taken twice daily.", [
            ("The drug must be taken once daily.", CONTRADICTED),
            ("The drug must be taken twice daily.", SUPPORTED),
        ])

    def test_business_days_and_hours_are_not_calendar_days(self):
        self.assertVerdicts(POLICY, [
            ("Electronics must be returned within 15 business days of delivery.", UNCERTAIN),
            ("Refunds are processed within 7 hours after we receive the returned item.", CONTRADICTED),
        ])

    def test_a_value_inside_a_range_is_not_the_range(self):
        self.assertVerdicts(POLICY, [
            ("Refunds are processed within 5 business days after we receive the returned item.", UNCERTAIN),
            ("Refunds are processed within 6 business days after we receive the returned item.", UNCERTAIN),
            # "Within 7" follows from "within 5-7".
            ("Refunds are processed within 7 business days after we receive the returned item.", SUPPORTED),
            ("Refunds take between 5 and 7 business days after we receive the returned item.", SUPPORTED),
        ])

    def test_a_claim_with_a_number_is_compared_with_a_sentence_that_states_one(self):
        # "Refunds" is the only key term, and the most specific sentence with it
        # is "Original shipping charges are not refundable.": comparing with that
        # one would report a negation clash instead of the number.
        for answer, verdict in (("Refunds take 5 days.", UNCERTAIN), ("Refunds take 20 days.", CONTRADICTED)):
            with self.subTest(answer=answer):
                result = check(POLICY, answer).claims[0]
                self.assertEqual((result.verdict, result.evidence), (verdict, REFUND_RULE))

    def test_currency_codes_are_currencies(self):
        self.assertVerdicts("Delivery costs USD 12.", [
            ("Delivery costs USD 15.", CONTRADICTED),
            ("Delivery costs 12 dollars.", SUPPORTED),
            ("Delivery costs $12.", SUPPORTED),
        ])

    def test_a_count_written_as_a_word_is_a_number(self):
        # "Three" was a stopword, so "three guests" matched "one guest".
        self.assertVerdicts("Each member may bring one guest per visit.", [
            ("Each member may bring three guests per visit.", UNSUPPORTED),
            ("Each member may bring 1 guest per visit.", SUPPORTED),
            ("Each member may bring a guest per visit.", SUPPORTED),
        ])
        self.assertVerdicts("Members get two free guest passes per month.", [
            ("Members get 2 free guest passes per month.", SUPPORTED),
            ("Members get three free guest passes per month.", UNSUPPORTED),
        ])
        self.assertVerdicts(POLICY, [
            ("Refunds are processed within five to seven business days after we receive the returned item.",
             SUPPORTED),
            # "One" against "a": a sentence without a count does not contradict a count of one.
            ("One receipt or order number is required for every return.", SUPPORTED),
        ])

    def test_a_limit_or_rough_value_that_fits_the_reference_is_not_a_contradiction(self):
        self.assertVerdicts(LABEL, [
            # True, but less exact than the reference: left to a person.
            ("The prepaid label costs less than $10.", UNCERTAIN),
            ("The prepaid label costs more than $5.", UNCERTAIN),
            ("The prepaid label costs between $6 and $7.", UNCERTAIN),
            ("The prepaid label costs about $7.", UNCERTAIN),
            # False.
            ("The prepaid label costs less than $5.", CONTRADICTED),
            ("The prepaid label costs about $10.", CONTRADICTED),
            ("The prepaid label costs between $8 and $9.", CONTRADICTED),
        ])

    def test_two_numbers_in_one_claim_may_be_about_two_things(self):
        # The sentence about electronics states only "15 days"; "30 days" may be
        # about the other items, so this true claim is not called contradicted.
        result = check(POLICY, "Electronics must be returned within 15 days of delivery and other items "
                               "within 30 days.").claims[0]
        self.assertEqual(result.verdict, UNCERTAIN)
        self.assertIn('but the answer also says "15 days", so it may be about two things', result.reason)
        self.assertVerdicts(POLICY, [
            # Neither number is the reference's: still a contradiction.
            ("Electronics must be returned within 20 days of delivery and other items within 30 days.",
             CONTRADICTED),
            # "December" falls in the period, and "February 28" differs from "January 31".
            ("Orders delivered in December can be returned until February 28.", CONTRADICTED),
        ])

    def test_dollar_signs_with_a_country_prefix_and_short_unit_names_are_read(self):
        self.assertVerdicts(POLICY, [
            ("A prepaid return label costs US$6.95, which is deducted from the refund.", SUPPORTED),
            ("A prepaid return label costs US$7.95, which is deducted from the refund.", CONTRADICTED),
            ("Refunds are processed within 24 hrs after we receive the returned item.", CONTRADICTED),
        ])
        self.assertVerdicts(GYM, [
            ("Annual members can reserve the quiet room up to 2 wks in advance.", SUPPORTED),
        ])

    def test_an_uncertain_verdict_also_names_a_number_the_sentence_lacks(self):
        result = check("The joining fee is $50 and is not refundable.", "The joining fee is 50 euros.").claims[0]
        self.assertEqual(result.verdict, UNCERTAIN)
        self.assertTrue(result.reason.endswith('the matching reference sentence does not mention "50 euros"'),
                        result.reason)

    def test_dates_are_compared_as_dates(self):
        self.assertVerdicts(POLICY, [
            ("Orders delivered between November 15 and December 31 can be returned until January 15 "
             "of the following year.", CONTRADICTED),
            ("Orders delivered on December 20 can be returned until January 31 of the following year.", SUPPORTED),
            # A whole month inside the period.
            ("Orders delivered in December can be returned until January 31 of the following year.", SUPPORTED),
        ])
        self.assertVerdicts(GYM, [
            ("The space closes 2 hours early on Fridays in December.", CONTRADICTED),
            ("We close the space 2 hours early on Fridays between June 1 and August 31.", SUPPORTED),
        ])
        # A period with another end date is left to a person; another start date is a different period.
        sale = "The sale runs between November 15 and December 31."
        result = check(sale, "The sale runs between November 15 and December 30.").claims[0]
        self.assertEqual((result.verdict, result.reason),
                         (UNCERTAIN, 'the answer says "November 15 to December 30", the reference gives a period, '
                                     '"November 15 to December 31"'))
        self.assertVerdicts(sale, [
            ("The sale runs from November 15 to December 31.", SUPPORTED),
            ("The sale runs between November 1 and December 31.", CONTRADICTED),
        ])


class WordOrder(CheckerTest):
    def test_names_that_trade_places_are_left_to_a_person(self):
        result = check("Alice owes Bob $100.", "Bob owes Alice $100.").claims[0]
        self.assertEqual(result.verdict, UNCERTAIN)
        self.assertEqual(result.reason,
                         'word order differs: the answer says "bob owes alice", the reference says it the other way round')
        self.assertVerdicts("Alice owes Bob $100.", [("Alice owes Bob $100.", SUPPORTED)])

    def test_the_two_ends_of_a_clause_that_trade_places_are_left_to_a_person(self):
        # The neighbour check misses this one: "car" sits between the names.
        result = check("Alice sold the car to Bob.", "Bob sold the car to Alice.").claims[0]
        self.assertEqual((result.verdict, result.reason),
                         (UNCERTAIN, 'word order differs: the answer says "bob ... alice", '
                                     'the reference says it the other way round'))
        self.assertVerdicts("Alice sold the car to Bob.", [("Alice sold the car to Bob.", SUPPORTED)])
        # Extra words in the reference ("before moving in") do not hide the swap.
        self.assertVerdicts(LEASE, [
            ("The landlord pays the deposit to the tenant.", UNCERTAIN),
            ("The tenant pays the deposit to the landlord.", SUPPORTED),
        ])
        # Reordered, not swapped.
        self.assertVerdicts(POLICY, [("Items must be in their original packaging and unused.", SUPPORTED)])
        # The passive voice reverses the ends without swapping the roles.
        self.assertVerdicts("The tenant pays for repairs.", [("Repairs are paid for by the tenant.", SUPPORTED)])
        self.assertVerdicts("The manager approves the budget.", [("The budget is approved by the manager.", SUPPORTED)])
        self.assertVerdicts("Refunds are issued by the store within 5 days.",
                            [("The store issues refunds within 5 days.", SUPPORTED)])


class Thresholds(CheckerTest):
    def test_the_share_of_key_terms_found_sets_the_verdict(self):
        # 75% or more: supported; from 40% to 75%: uncertain; below 40%: unsupported.
        for answer, coverage, verdict in (
            ("Exchanges for a different size are free in our shops.", 0.75, SUPPORTED),
            ("Refunds are issued to the original card.", 0.71, UNCERTAIN),
            ("Gift cards cannot be returned at the store.", 0.66, UNCERTAIN),
            ("A receipt is required for store credit.", 0.45, UNCERTAIN),
            ("Items must be unused, clean and tagged.", 0.38, UNSUPPORTED),
        ):
            with self.subTest(answer=answer):
                result = check(POLICY, answer).claims[0]
                self.assertEqual((result.coverage, result.verdict), (coverage, verdict))


class Negation(CheckerTest):
    def test_conditions_and_requirements_are_not_negated_claims(self):
        self.assertVerdicts(POLICY, [
            ("Gift cards cannot be returned and downloadable software cannot be returned.", SUPPORTED),
        ])
        self.assertVerdicts("Customers can return items within 30 days.", [
            ("If you're not happy with it, you can return it within 30 days.", SUPPORTED),
        ])
        self.assertVerdicts("Items can be returned if they are unused.", [
            ("You can't return items unless they are unused.", SUPPORTED),
        ])

    def test_a_negated_word_that_the_reference_does_not_use_is_left_to_a_person(self):
        # True paraphrases of "... are free". The words-only version called them
        # contradicted because only one side has a negation word.
        self.assertVerdicts(POLICY, [("We don't charge for exchanges of a different size.", UNCERTAIN)])
        self.assertVerdicts("The product is free for students.", [
            ("The product costs nothing for students.", UNCERTAIN),
        ])

    def test_each_fact_of_a_compound_sentence_is_checked(self):
        # Read as one claim, every word of the first answer is in the policy,
        # and the words-only version called it supported.
        self.assertVerdicts(POLICY, [
            ("Gift cards can be returned but downloadable software cannot.", [CONTRADICTED, SUPPORTED]),
            ("Most items can be returned within 30 days, and refunds are processed within 5-7 business days "
             "after we receive them.", [SUPPORTED, SUPPORTED]),
            # A list stays one claim.
            ("Gift cards, downloadable software, and personalized items cannot be returned.", SUPPORTED),
        ])

    def test_a_tag_question_is_checked_as_a_statement(self):
        self.assertVerdicts(POLICY, [
            ("Gift cards can be returned, right?", CONTRADICTED),
            ("Gift cards can't be returned, right?", SUPPORTED),
        ])
        self.assertEqual(check(POLICY, "Can gift cards be returned?").skipped, ["Can gift cards be returned?"])


class Splitting(unittest.TestCase):
    def test_sentences_end_after_closing_quotes_and_before_any_capital(self):
        self.assertEqual(split_claims("Refunds take 5 days. \u201cGift cards cannot be returned.\u201d Refunds take 20 days."),
                         ["Refunds take 5 days.", "\u201cGift cards cannot be returned.\u201d", "Refunds take 20 days."])
        self.assertEqual(split_claims("Gift cards cannot be returned. \u00c9lan members can return items within 90 days."),
                         ["Gift cards cannot be returned.", "\u00c9lan members can return items within 90 days."])
        self.assertEqual(split_claims("Per Dr. Smith, gift cards cannot be returned."),
                         ["Per Dr. Smith, gift cards cannot be returned."])

    def test_lines_without_words_are_not_sentences(self):
        text = "Gift cards cannot be returned.\n---\n***\nRefunds are issued to the original payment method."
        self.assertEqual(split_sentences(text),
                         ["Gift cards cannot be returned.", "Refunds are issued to the original payment method."])
        with self.assertRaises(ValueError):
            check("---\n\n***", "Gift cards cannot be returned.")


class LongInput(unittest.TestCase):
    def test_long_runs_of_digits_or_spaces_are_fast(self):
        # Two patterns used to backtrack: 20,000 digits took about 20 seconds.
        for answer in ("1" * 20000, "5" + " " * 40000 + "x"):
            with self.subTest(length=len(answer)):
                start = time.perf_counter()
                check(POLICY, answer)
                self.assertLess(time.perf_counter() - start, 2.0)


if __name__ == "__main__":
    unittest.main()
