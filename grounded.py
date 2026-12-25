#!/usr/bin/env python3
"""Grounded or not: check whether an AI answer is supported by a reference text.

For each claim in the answer, the checker finds the reference sentence that
contains the largest share of the claim's key terms. Then it runs a few
checks for what word overlap misses: numbers and dates, negation, who does or
pays for something, scope ("all" against "most"), qualifiers ("annual members"
against "standard members") and exceptions ("unless"). After the claims it
lists possible omissions: reference sentences about the same things as the
question or the answer that the answer does not state. It is deterministic,
needs only the Python standard library, and compares words, not meaning:
README.md explains what it can and cannot establish.

    python grounded.py --case examples/mixed.json
    python grounded.py --reference examples/policy.md --answer "Refunds take 24 hours."
    python grounded.py --reference examples/policy.md --question "Can I return a gift card?" \
        --answer "Most items can be returned within 30 days."
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, FrozenSet, List, Optional, Set, Tuple

# ---------------------------------------------------------------------------
# Verdicts and thresholds
# ---------------------------------------------------------------------------

SUPPORTED = "supported"        # one reference sentence covers the claim, and no check finds a difference
CONTRADICTED = "contradicted"  # a reference sentence on the same topic differs on one clear point
UNSUPPORTED = "unsupported"    # nothing in the reference covers the claim, or a number it states
UNCERTAIN = "uncertain"        # partial overlap, or a difference the checker cannot settle
VERDICTS = (SUPPORTED, CONTRADICTED, UNSUPPORTED, UNCERTAIN)  # the order used in all output

# "Coverage" is the share of a claim's key terms that appear in one reference
# sentence, weighted so that rare terms count more than common ones (IDF).
# Both thresholds were picked by hand on the bundled examples.
SUPPORT_THRESHOLD = 0.75  # at or above: the sentence says what the claim says
RELATED_THRESHOLD = 0.40  # below: the reference does not talk about this claim

# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

NEGATIONS = {"not", "no", "never", "none", "nothing", "nobody", "neither", "nor", "without", "non"}

# Who does or pays for something. A policy has two sides: the business that
# wrote it and the person it addresses. Pronouns are stopwords, so without this
# "We pay for return shipping" would match "Customers pay for return shipping".
BUSINESS, CUSTOMER = "business", "customer"
PARTIES = {
    "we": BUSINESS, "us": BUSINESS, "our": BUSINESS, "ours": BUSINESS, "ourselves": BUSINESS,
    "you": CUSTOMER, "your": CUSTOMER, "yours": CUSTOMER, "yourself": CUSTOMER,
    "customer": CUSTOMER, "customers": CUSTOMER, "buyer": CUSTOMER, "buyers": CUSTOMER,
}
# Nouns that name a side in other kinds of document: a gym's members, a
# company's employees, a tenant and a landlord. Unlike the words above they
# stay key terms, so that "members" still differs from "annual members".
_SIDES = {
    CUSTOMER: "member guest employee user client tenant student passenger subscriber shopper visitor "
              "traveler traveller cardholder renter resident patient applicant participant",
    BUSINESS: "company store shop seller retailer merchant landlord manager employer supervisor staff management",
}
ROLE_NOUNS = {form: side for side, nouns in _SIDES.items() for noun in nouns.split()
              for form in (noun, noun[:-1] + "ies" if noun.endswith("y") else noun + "s")}
ALL_PARTIES = {**ROLE_NOUNS, **PARTIES}
# The words that can name the side doing something ("we pay", "members pay").
# "Us" and "your" cannot ("pay us", "your refund"), except after "by" ("is
# paid by us"). A noun in the singular is often a modifier ("the member
# card", "store credit"), so it counts only after "by" ("by the landlord") or
# right before a verb the checker knows ("the landlord repairs"), see _actor.
ACTORS = {"we", "you", "customer", "customers", "buyer", "buyers"} | {n for n in ROLE_NOUNS if n.endswith("s")}
_AFTER_BY = ACTORS | {"us"} | set(ROLE_NOUNS)
# Words after a singular noun that show it is doing something: modal and
# auxiliary verbs, and verbs policies use for who does or pays for what.
# Verbs that are also common nouns after such a noun ("store returns", "guest
# passes", "student grants", "company funds") are left out on purpose.
_AUXILIARIES = set("must may can will shall should could would might is are was were has have had does do did".split())
_ACTIONS = set("""pay cover provide reimburse bear handle arrange approve submit send give receive collect deliver
    replace maintain keep hold own owe decide choose bring carry inspect notify inform agree accept reject require
    reserve retain waive absorb repair process issue""".split())
_ADVERBS = {"also", "always", "never", "usually", "normally", "typically", "generally", "only", "still", "then",
            "now", "not"}

# Scope: a claim about every case is not supported by a rule about some cases.
UNIVERSAL = {"all", "every", "each", "any", "always", "everything", "anything", "everyone", "anyone",
             "never", "none", "nobody"}
LIMITED = {"most", "some", "many", "several", "certain", "usually", "typically", "generally",
           "often", "sometimes", "mostly", "eligible", "selected"}
EXCLUSIVE = {"only", "solely", "exclusively"}
CONDITIONS = {"if", "when", "whenever", "once", "unless", "except", "provided"}

# Words that carry no policy content. Quantifiers, modal verbs and time
# prepositions are here too: the scope and number checks look at them instead.
STOPWORDS = set(
    """
    a an the and or but if then so than that this these those there here
    i me my we us our you your he him his she her it its they them their
    is are was were be been being am do does did doing done have has had having
    will would shall should can could may might must
    to of in on at by for from with into onto about over under via per as
    within after before until during through between unless except prior up
    also just only very really quite still even ever already once well back
    usually typically generally simply unfortunately
    what which who whom whose when where why how while apart excluding
    all any both each every some such other another more most many much few own
    yes ok okay sure please thanks thank sorry hope glad happy help let know
    question anything else good great news ask
    hello hi hey dear regards cheers greetings welcome goodbye bye
    get gets got getting take takes took taken make makes made go goes going went gone
    give gives gave given send sends sent need needs needed want wants use uses
    one two three four five six seven eight nine ten
    ll re ve d s t m
    """.split()
)

# Word pairs that policies use in opposite senses. A claim that swaps one for
# the other keeps every other word, so word overlap alone would support it.
OPPOSITES = [("added", "deducted"), ("increase", "decrease"), ("include", "exclude"), ("accept", "reject"),
             ("allowed", "prohibited"), ("required", "optional"), ("mandatory", "optional"), ("maximum", "minimum")]

# Irregular past forms, so "is paid by us" matches "pay".
IRREGULAR = {"paid": "pay", "bought": "buy", "sold": "sell", "spent": "spend", "kept": "keep",
             "held": "hold", "chose": "choose", "chosen": "choose", "brought": "bring", "lost": "lose"}

# Number words are read as numbers: "two weeks", "thirty-one days", "three
# guests". "One" only before a unit or as a count ("one guest"): not in "no
# one", "the one", "one of".
_ONES = "one two three four five six seven eight nine".split()
_TEENS = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
NUMBER_WORDS = {word: str(n) for n, word in enumerate(_ONES + _TEENS, 1)}
for _n, _tens in enumerate(_TENS, 2):
    NUMBER_WORDS[_tens] = str(_n * 10)
    for _m, _one in enumerate(_ONES, 1):
        NUMBER_WORDS[f"{_tens}-{_one}"] = NUMBER_WORDS[f"{_tens} {_one}"] = str(_n * 10 + _m)

# Units that make two numbers comparable, with their size in the smallest unit
# of their kind, so "two weeks" equals "14 days" and "24 hours" equals "1 day".
# Months and years are not converted to days (a month is 28 to 31 days), and
# each currency is a kind of its own, so "$12" does not match "12 euros".
UNITS = {
    "minute": ("time", 1), "hour": ("time", 60), "day": ("time", 1440), "week": ("time", 10080),
    "month": ("months", 1), "year": ("months", 12),
    "min": ("time", 1), "hr": ("time", 60), "wk": ("time", 10080), "yr": ("months", 12),  # 24 hrs
    "percent": ("percent", 1), "time": ("times", 1),
    "dollar": ("dollar", 1), "euro": ("euro", 1), "pound": ("pound", 1), "rupee": ("rupee", 1),
}
CURRENCY_SIGNS = {"$": "dollars", "\u20ac": "euros", "\u00a3": "pounds", "\u20b9": "rupees"}  # $12 -> 12 dollars
CURRENCY_CODES = {"usd": "dollars", "eur": "euros", "gbp": "pounds", "inr": "rupees"}  # USD 12 -> 12 dollars
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9,
    "oct": 10, "nov": 11, "dec": 12,
}
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December"]
# Words before a number that set a limit: "within 30 days" is at most 30 days,
# "after 30 days" and "at least 30 days" are 30 days or more.
AT_MOST = ("within", "before", "by", "until", "till", "through", "under", "up to", "no later than",
           "no more than", "at most", "less than", "fewer than", "a maximum of", "maximum of")
MORE_THAN = ("after", "beyond", "over", "more than", "longer than", "later than", "exceeding",
             "at least", "no less than", "no fewer than", "a minimum of", "minimum of")
APPROXIMATELY = ("about", "around", "approximately", "roughly")  # "about $7" against "$6.95"

_SIGNS = re.escape("".join(CURRENCY_SIGNS))  # for character classes in the patterns below
_UNIT = r"(?:business |calendar |working )?(?:%s)s?\b" % "|".join(UNITS)
_NUMBER_WORD_RE = re.compile(r"\b(%s)\b(?![\s-]+(?:hundred|thousand|million|billion)\b)"
                             % "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)))
_UNIT_AHEAD_RE = re.compile(r"[\s-]+%s" % _UNIT)
_WORD_AHEAD_RE = re.compile(r"[\s-]+([a-z]+)")
_NOT_A_COUNT_RE = re.compile(r"\b(?:no|any|the|this|that|which|each|every|some)\s+$")  # "no one", "the one"
_NOT_A_COUNT_AFTER = {"of", "another"}  # "one of them", "one another"
FREQUENCY_WORDS = {"once": "1 time", "twice": "2 times", "thrice": "3 times"}
_FREQUENCY_RE = re.compile(r"\b(once|twice|thrice)(?=\s+(?:(?:a|an|per|every|each)\s+(?:minute|hour|day|week|month|year)"
                           r"|hourly|daily|weekly|monthly|yearly|annually)\b)")  # not "once a return is approved"
_A_UNIT_RE = re.compile(r"\b(within|in|after|before|for|over|under|than|up to|about)\s+an?\s+(?=%s)" % _UNIT)
# "business" in "5-7 business days" belongs to the number, not to the topic, so
# it is not a key term (otherwise it would steer the match to the wrong sentence).
_UNIT_QUALIFIER_RE = re.compile(
    r"\b(?:business|calendar|working)\s+(?=(?:%s)s?\b)"
    % "|".join(unit for unit, (kind, _) in UNITS.items() if kind in ("time", "months"))
)
# A unit after a number belongs to the number ("30 days", "15 percent"), which
# the number check compares, so it is not a key term either.
_UNIT_AFTER_NUMBER_RE = re.compile(r"(?<=\d)(?:\s*-\s*|\s+)(?:(?:business|calendar|working)\s+)?(?:%s)s?\b"
                                   % "|".join(UNITS))
_QUANTITY_RE = re.compile(
    r"\b(?P<low>\d+(?:\.\d+)?)"                    # 30, 6.95
    r"(?:\s*(?:-|to)\s*(?P<high>\d+(?:\.\d+)?))?"  # 5-7, 5 to 7
    r"(?:\s*-\s*|\s+)?"                            # 30-day, 30 days
    r"(?P<unit>(?:business |calendar |working )?[a-z]+)?"
)
_MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))
_DATE = (r"(?:\b(?:%s)\.?\s+\d{1,2}(?:st|nd|rd|th)?\b"        # november 15, nov. 15th
         r"|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:%s)\b)"   # 15 november, 15th of november
         % (_MONTH, _MONTH))
_DATE_RE = re.compile(_DATE)
_PERIOD_RE = re.compile(r"\bbetween\s+(%s)\s+and\s+(%s)|(?:\bfrom\s+)?(%s)\s*(?:-|to|through|until|till)\s*(%s)"
                        % (_DATE, _DATE, _DATE, _DATE))
# A month on its own ("in December") is the whole month. "May" is left out: it
# is more often a verb.
_MONTH_ONLY_RE = re.compile(r"\b(%s)\b" % "|".join(m.lower() for m in MONTH_NAMES if m != "May"))
_HAS_QUANTITY_RE = re.compile(r"\d|%s" % _MONTH_ONLY_RE.pattern)  # a digit, or a month on its own
_RELATION_RE = re.compile(r"\b(%s)\s+(?:the\s+)?$" % "|".join(
    phrase.replace(" ", r"\s+") for phrase in sorted(AT_MOST + MORE_THAN + APPROXIMATELY, key=len, reverse=True)))
_TOKEN_RE = re.compile(r"[^\W\d_]+|\d+(?:\.\d+)?")  # words in any script, or numbers
_CLAUSE_TOKEN_RE = re.compile(r"[^\W\d_]+|\d+(?:\.\d+)?|,")  # the same, plus commas
_ANSWER_PARTICLE_RE = re.compile(r"^(?:yes|no|nope|yeah)(?:\s*[,.!:;]+|\s+[-\u2013\u2014]+)\s*", re.IGNORECASE)
_HEADING_RE = re.compile(r"#{1,6}(?:\s|$)")  # "## Refunds", but not "#1 rule"
_BULLET_RE = re.compile(r"^(?:[-*+\u2022]|\d+[.)])\s+")
# A possible sentence end: punctuation, any closing quotes or brackets, a space,
# then (after any opening quote) the first character of the next sentence.
_SENTENCE_END_RE = re.compile(r"[.!?]+[\"'\u201d\u2019)\]]*\s+(?=[\"'\u201c\u2018(\[]?(\w|[%s]))" % _SIGNS)
_ABBREVIATION_RE = re.compile(r"\b(?i:dr|mr|mrs|ms|prof|st|jr|sr|inc|ltd|corp|vs|e\.g|i\.e)\.$")
# "..., right?" asserts what comes before it, so it is checked, not skipped.
_TAG_QUESTION_RE = re.compile(r",\s*(?:right|correct|true|is that (?:right|correct|true)"
                              r"|[a-z]+n['\u2019]t\s+(?:it|they|you|we|there|he|she|i))\s*\?$", re.IGNORECASE)
_CURRENCY_BEFORE_RE = re.compile(  # $6.95, € 12, $5-7, but not "12€ 7"
    r"(?<![\d.])([%s])\s?(\d+(?:\.\d+)?(?:\s?(?:-|to)\s?\d+(?:\.\d+)?)?)" % _SIGNS)
_CURRENCY_AFTER_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s?([%s])" % _SIGNS)   # 12€, 12 €
_CODE_BEFORE_RE = re.compile(r"\b(%s)\s?(\d+(?:\.\d+)?)\b" % "|".join(CURRENCY_CODES))  # usd 12
_CODE_AFTER_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s?(%s)\b" % "|".join(CURRENCY_CODES))   # 12 usd
_PERCENT_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s?%")  # 15% -> 15 percent
# Ranges, written so that the number check reads them as one: "between 5 and
# 7", "between $5 and $7", "$5 to $7" and "10% to 20%" become "5-7", "$5-7", "10-20%".
_BETWEEN_RE = re.compile(r"\bbetween ([%s]?)(\d+(?:\.\d+)?)(%%?) and \1(?=\d)" % _SIGNS)
_SIGN_RANGE_RE = re.compile(r"(?<![\d.])([%s])(\d+(?:\.\d+)?) ?(?:-|to) ?\1(?=\d)" % _SIGNS)
_PERCENT_RANGE_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?) ?% ?(?:-|to) ?(?=\d+(?:\.\d+)? ?%)")
_SIGN_PREFIX_RE = re.compile(r"\b(?:us|a|au|c|ca|nz|hk|s)(?=\$ ?\d)")  # US$6.95 -> $6.95
# Where a sentence holds two facts: "...; ..." and "..., and ..." or "..., but ..."
_CLAUSE_BREAK_RE = re.compile(r";\s*|,?\s+but\s+", re.IGNORECASE)
_COMPOUND_RE = re.compile(r",\s+(?:and|but)\s+|\s+but\s+", re.IGNORECASE)
# Where one clause ends and the next begins, for counting negation words per
# clause (see _negation). Words that can start a clause after a bare "and"/"or":
_CLAUSE_STARTERS = ("i you we they he she it there can could will would shall should may might "
                    "must do does did is are was were has have had").split()
_NEGATION_SCOPE_RE = re.compile("|".join([
    r"[;:]",                # a semicolon or a colon
    r"[.!?](?=\s|$)",       # the end of a sentence
    r",?\s+but\s+",         # "..., but ..."
    r",\s*(?:and|or)\s+",   # "..., and ..." and "..., or ..."
    r"\s+nor\s+",           # "neither X nor Y"
    r"\bno,",               # an answer particle: "Unfortunately no, ..."
    r"\s+(?:and|or)\s+(?=(?:also\s+)?(?:%s)\b)" % "|".join(_CLAUSE_STARTERS),  # "... and you can't ..."
]))
# After these words a negation can complete a requirement: "you can't return
# an item that is not in its original packaging" (see _negation).
_SUBORDINATORS = {"that", "which", "who", "whom", "whose", "if", "when", "whenever", "once", "where"}
_LEADING_CONDITIONS = {"if", "when", "whenever", "once"}
# Parts of a sentence, for comparing who does what: "Customers pay for return
# shipping | the item arrived damaged or defective".
_PART_RE = re.compile(r"[,;:]|\s+(?:but|unless|except|if|when|whenever|once|after|before|until|because"
                      r"|while|where|which|who|whom|whose|that)\s+")
_EXCEPTION_RE = re.compile(r"\b(?:unless|except|excluding|apart from)\b[^,;:.!?]*", re.IGNORECASE)
# A word with a possessive apostrophe: "the landlord's agent", "employees' costs".
_POSSESSIVE_RE = re.compile(r"\b([^\W\d_]+)'(?:s\b|(?![^\W\d_]))")


def stem(word: str) -> str:
    """Strip common suffixes so that 'returned', 'returns' and 'return' match.

    It only needs to be consistent, not correct English: 'purchase' and
    'purchased' both become 'purchas'.
    """
    if len(word) <= 3:
        return word
    if word.endswith("ies"):
        word = word[:-3] + "y"
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    if word.endswith("ing") and len(word) > 5:
        word = word[:-3]
    elif word.endswith("ed") and len(word) > 4:
        word = word[:-2]
    elif word.endswith(("able", "ible")) and len(word) > 6:
        word = word[:-4]  # refundable -> refund
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeiouls":
        word = word[:-1]  # shipp -> ship
    if len(word) > 3 and word[-1] in "ey":
        word = word[:-1]  # delivery, delivered -> deliver
    return word


_OPPOSITE_STEMS = {frozenset(stem(word) for word in pair) for pair in OPPOSITES}
_ACTION_STEMS = {stem(verb) for verb in _ACTIONS}  # so that "pays", "pay" and "paid" all count
_SIGN_OF = {name: sign for sign, name in CURRENCY_SIGNS.items()}  # "dollars" -> "$"


def _number_word(match: re.Match) -> str:
    """"three" -> "3", but "one" only before a unit or as a count: "one guest",
    not "no one", "the one you bought", "one of them" or "pick one"."""
    word, end = match.group(1), match.end()
    if word == "one" and not _UNIT_AHEAD_RE.match(match.string, end):
        after = _WORD_AHEAD_RE.match(match.string, end)
        if not after or after.group(1) in _NOT_A_COUNT_AFTER or \
                _NOT_A_COUNT_RE.search(match.string, max(0, match.start() - 10), match.start()):
            return word
    return NUMBER_WORDS[word]


def _normalize(text: str) -> str:
    """Lowercase and rewrite contractions, number words, ranges, money and percentages."""
    text = " ".join(text.lower().replace("\u2019", "'").replace("\u2018", "'").split())
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)  # thousands separators: 1,000 -> 1000
    text = re.sub(r"(?<![\w.])\.(?=\d)", "0.", text)  # .5% -> 0.5%
    text = re.sub(r"[\u2013\u2014]", "-", text)  # en and em dashes
    text = re.sub(r"\bcan't\b|\bcannot\b", "can not", text)
    text = re.sub(r"\bwon't\b", "will not", text)
    text = re.sub(r"n't\b", " not", text)
    text = _NUMBER_WORD_RE.sub(_number_word, text)  # three guests -> 3 guests
    text = _SIGN_PREFIX_RE.sub("", text)
    text = _BETWEEN_RE.sub(r"\1\2-", text)
    text = _SIGN_RANGE_RE.sub(r"\1\2-", text)
    text = _PERCENT_RANGE_RE.sub(r"\1-", text)
    text = _CURRENCY_BEFORE_RE.sub(lambda m: f"{m.group(2)} {CURRENCY_SIGNS[m.group(1)]}", text)  # $6.95 -> 6.95 dollars
    text = _CURRENCY_AFTER_RE.sub(lambda m: f"{m.group(1)} {CURRENCY_SIGNS[m.group(2)]}", text)   # 12€ -> 12 euros
    text = _CODE_BEFORE_RE.sub(lambda m: f"{m.group(2)} {CURRENCY_CODES[m.group(1)]}", text)     # usd 12 -> 12 dollars
    text = _CODE_AFTER_RE.sub(lambda m: f"{m.group(1)} {CURRENCY_CODES[m.group(2)]}", text)      # 12 usd -> 12 dollars
    text = _PERCENT_RE.sub(r"\1 percent", text)
    text = _A_UNIT_RE.sub(r"\1 1 ", text)  # within a week -> within 1 week
    return _FREQUENCY_RE.sub(lambda m: FREQUENCY_WORDS[m.group(1)], text)  # twice daily -> 2 times daily


@lru_cache(maxsize=65536)
def _key_term(token: str) -> Optional[str]:
    """The stem of a word that carries content, or None for stopwords, numbers,
    negations and the words that name who does something."""
    if token[0].isdigit() or len(token) < 2 or token in NEGATIONS or token in PARTIES or token in STOPWORDS:
        return None
    term = stem(IRREGULAR.get(token, token))
    return None if term in STOPWORDS else term  # "helps" -> "help" is a stopword


def _key_terms(tokens: List[str]) -> Dict[str, str]:
    """Stem -> the first word it came from, in order of appearance."""
    terms: Dict[str, str] = {}
    for token in tokens:
        term = _key_term(token)
        if term:
            terms.setdefault(term, token)
    return terms


# ---------------------------------------------------------------------------
# Numbers and dates
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Quantity:
    values: Tuple[float, ...]        # in the smallest unit of the kind; (low, high) for a range
    kind: Optional[str]              # "time", "months", "percent", a currency, "date", or None without a unit
    text: str                        # as written, for messages: "5-7 business days", "January 31"
    qualifier: Optional[str] = None  # "business" for business or working days
    relation: Optional[str] = None   # the limit word before it: "within", "after", "up to", ...
    period: bool = False             # "between November 15 and December 31": any date inside matches


def _date(text: str) -> Optional[Tuple[int, str]]:
    """"november 15th" -> (1115, "November 15"); None if the day cannot be a date."""
    words = re.findall(r"[a-z]+|\d+", text)
    month = next(MONTHS[w] for w in words if w in MONTHS)
    day = int(next(w for w in words if w.isdigit()))
    return (month * 100 + day, f"{MONTH_NAMES[month - 1]} {day}") if 1 <= day <= 31 else None


def _quantities(normalized: str) -> List[Quantity]:
    """Numbers with their units, ranges and dates, in the order they appear."""
    found: List[Tuple[int, Quantity]] = []
    text = normalized
    if not _HAS_QUANTITY_RE.search(text):
        return []

    def relation(start: int) -> Optional[str]:
        match = _RELATION_RE.search(normalized, max(0, start - 24), start)
        return " ".join(match.group(1).split()) if match else None

    def blank(match) -> None:  # so that the day in "January 31" is not read again as a number
        nonlocal text
        text = text[:match.start()] + " " * (match.end() - match.start()) + text[match.end():]

    for match in list(_PERIOD_RE.finditer(text)):
        first, second = (match.group(1), match.group(2)) if match.group(1) else (match.group(3), match.group(4))
        start, end = _date(first), _date(second)
        if start and end:
            found.append((match.start(), Quantity((start[0], end[0]), "date",
                                                  f"{start[1]} to {end[1]}", period=True)))
            blank(match)
    for match in list(_DATE_RE.finditer(text)):
        date = _date(match.group(0))
        if date:
            found.append((match.start(), Quantity((date[0],), "date", date[1], relation=relation(match.start()))))
            blank(match)
    for match in list(_MONTH_ONLY_RE.finditer(text)):
        month = MONTHS[match.group(1)]
        found.append((match.start(), Quantity((month * 100 + 1, month * 100 + 31), "date",
                                              MONTH_NAMES[month - 1], relation=relation(match.start()), period=True)))
        blank(match)
    for match in _QUANTITY_RE.finditer(text):
        numbers = [n for n in (match.group("low"), match.group("high")) if n]
        unit = match.group("unit") or ""
        words = unit.split()
        name = words[-1] if words else ""
        name = name[:-1] if name.endswith("s") and name[:-1] in UNITS else name
        kind, size = UNITS.get(name, (None, 1))
        qualifier = "business" if kind == "time" and words[0] in ("business", "working") else None
        found.append((match.start(), Quantity(
            tuple(round(float(n) * size, 6) for n in numbers), kind,
            "-".join(numbers) + (" " + unit if kind else ""), qualifier, relation(match.start()))))
    return [quantity for _, quantity in sorted(found, key=lambda pair: pair[0])]


def _direction(relation: Optional[str]) -> Optional[str]:
    if relation is None:
        return None
    if relation in APPROXIMATELY:
        return "about"
    return "at most" if relation in AT_MOST else "more than"


def _within(value: float, low: float, high: float) -> bool:
    """Whether a date lies in a period; a period can run past December 31."""
    return low <= value <= high if low <= high else (value >= low or value <= high)


def _compare(said: Quantity, stated: Quantity) -> Optional[str]:
    """How a number in a claim compares with one in a reference sentence:
    "same"; "range" (one value against a range, at one end or inside it);
    "wider" (a month against a day in it, a range against a value in it);
    "different" (the same kind, another value); "units" (months against days);
    or None (not comparable)."""
    if said.kind is None or stated.kind is None:  # a bare number: only an exact match counts
        return "same" if set(said.values) <= set(stated.values) else None
    if said.kind != stated.kind:
        return "units" if {said.kind, stated.kind} == {"time", "months"} else None
    values = stated.values
    if stated.period and said.period:  # two periods: the same, a month inside it, a narrower one, or another
        inside = all(_within(v, *values) for v in said.values)
        if said.values == values or (inside and said.text in MONTH_NAMES):  # "in July" / "June 1 to August 31"
            return "same"
        return "range" if inside else "different"  # "November 15 to December 30" / "... to December 31"
    if stated.period:  # a date inside the period
        return "same" if all(_within(v, *values) for v in said.values) else "different"
    if said.period:  # "in December" against "December 25"
        return "wider" if _within(values[0], *said.values) else "different"
    if said.values == values:
        return "same"
    if len(values) == 2 and values[0] <= min(said.values) and max(said.values) <= values[1]:
        return "range"
    if len(said.values) == 2 and len(values) == 1:  # "5-7 days" against "7 days"
        return "wider" if said.values[0] <= values[0] <= said.values[1] else "different"
    return "different"


def _spoken(quantity: Quantity) -> str:
    """A number with its limit word, for messages: "less than 10 dollars"."""
    return f"{quantity.relation} {quantity.text}" if quantity.relation else quantity.text


def _as_written(quantity: Quantity, sentence: str) -> str:
    """The quantity as the sentence writes it, for messages that quote the
    sentence: "15%" rather than the normalised "15 percent", "$6.95" rather
    than "6.95 dollars", "three" rather than "3". The normalised text when the
    spelling is not found."""
    number, _, unit = quantity.text.partition(" ")
    forms = [quantity.text]
    if unit == "percent":
        forms = [f"{number}%", f"{number} %", quantity.text]
    elif unit in _SIGN_OF:
        forms = [f"{_SIGN_OF[unit]}{number}", f"{_SIGN_OF[unit]} {number}", quantity.text]
    elif quantity.kind is None:
        forms = [number] + [word for word, value in NUMBER_WORDS.items() if value == number]
    lowered = sentence.lower()
    return next((form for form in forms if re.search(rf"(?<![\w.]){re.escape(form)}(?![\w.])", lowered)),
                quantity.text)


def _consistent(said: Quantity, stated: Quantity) -> bool:
    """Whether a different value in a claim still fits the reference: a limit
    that the reference value meets ("less than $10" against "$6.95"), or a
    rough value within 10% ("about $7" against "$6.95")."""
    if said.kind == "date" or len(said.values) != 1 or len(stated.values) != 1:
        return False
    claimed, value = said.values[0], stated.values[0]
    said_limit, stated_limit = _direction(said.relation), _direction(stated.relation)
    if stated_limit in ("at most", "more than"):  # "within 30 days" against "within 15 days"
        return False
    if said_limit in ("at most", "more than"):
        return value <= claimed if said_limit == "at most" else value >= claimed
    return "about" in (said_limit, stated_limit) and abs(claimed - value) <= 0.1 * max(claimed, value)


def _compare_numbers(claim: List[Quantity], evidence: List[Quantity]) -> List[Tuple[str, str]]:
    """Findings for the numbers and dates of a claim, as (kind, reason) pairs:
    "conflict" (a different value of the same kind), "flip" (the same value but
    the opposite limit, "after" against "within"), "doubt" (a difference the
    checker cannot settle), or "missing" (not in the evidence at all).

    A value that differs only from a reference value that another number of
    the claim states is a doubt, not a conflict: "within 15 days and other
    items within 30 days" against "within 15 days" may be about two things."""
    table = [[(_compare(said, stated), stated) for stated in evidence] for said in claim]
    pairs = [(stated, said) for said, row in zip(claim, table) for outcome, stated in row if outcome == "same"]
    matched = [stated for stated, _ in pairs]
    findings = []
    for said, outcomes in zip(claim, table):

        def first(outcome: str, unmatched: bool = False) -> Optional[Quantity]:
            matches = [stated for o, stated in outcomes if o == outcome and not (unmatched and stated in matched)]
            same_limit = [m for m in matches if _direction(m.relation) == _direction(said.relation)]
            return (same_limit or matches or [None])[0]

        stated = first("same")
        if stated:
            if said.kind == "time" and said.qualifier != stated.qualifier:
                findings.append(("doubt", f'the answer says "{said.text}", the reference says "{stated.text}"'))
            if {_direction(said.relation), _direction(stated.relation)} == {"at most", "more than"}:
                findings.append(("flip", f'limit differs: the answer says "{said.relation} {said.text}", '
                                         f'the reference says "{stated.relation} {stated.text}"'))
        elif first("range"):
            stated = first("range")
            implied = (len(said.values) == 1 and said.values[0] == stated.values[1]
                       and _direction(said.relation) == "at most" and said.qualifier == stated.qualifier)
            if not implied:  # "within 7 days" follows from "within 5-7 days", "within 5 days" does not
                what = "period" if stated.kind == "date" else "range"
                findings.append(("doubt", f'the answer says "{said.text}", '
                                          f'the reference gives a {what}, "{stated.text}"'))
        elif first("wider"):
            findings.append(("doubt", f'the answer says "{said.text}", the reference says "{first("wider").text}"'))
        elif first("units"):
            findings.append(("doubt", f'the answer says "{said.text}", the reference says '
                                      f'"{first("units").text}" (months are not converted to days)'))
        elif first("different"):
            what = "date" if said.kind == "date" else "number"
            fits = next((stated for o, stated in outcomes if o == "different" and _consistent(said, stated)), None)
            stated = first("different", unmatched=True)
            if fits:
                findings.append(("doubt", f'the answer says "{_spoken(said)}", the reference says "{_spoken(fits)}"'))
            elif stated:
                findings.append(("conflict", f'{what} differs: the answer says "{said.text}", '
                                             f'the reference says "{stated.text}"'))
            else:  # it differs only from values that other numbers of the claim match
                stated = first("different")
                partner = next(other for value, other in pairs if value == stated)
                findings.append(("doubt", f'{what} differs: the answer says "{said.text}", the reference says '
                                          f'"{stated.text}", but the answer also says "{partner.text}", '
                                          f'so it may be about two things'))
        elif said.kind is None and said.values == (1,) and all(stated.kind for stated in evidence):
            continue  # "one box" against "a box": a count of one, where the sentence gives no count
        else:
            findings.append(("missing", f'the matching reference sentence does not mention "{said.text}"'))
    return findings


# ---------------------------------------------------------------------------
# Sentences reduced to what the checker compares
# ---------------------------------------------------------------------------


@dataclass
class Part:
    """A part of a sentence between commas and words such as "unless" or
    "after", for comparing who does what."""
    terms: Dict[str, str]
    parties: Dict[str, str]          # side -> the word that names it: {"customer": "customers"}
    actor: Optional[Tuple[str, str]]  # the side doing it, and its word: ("business", "we")
    quantities: List[Quantity]


@dataclass
class Analysis:
    text: str
    terms: Dict[str, str]          # stem -> the word it came from, for messages
    sequence: List[Optional[str]]  # each word as its key term, None (no content) or "," (a comma)
    words: List[str]               # the words themselves, in the same order
    quantities: List[Quantity]
    negated: bool                  # see _negation
    negated_terms: Set[str]        # the key terms right after its negation words
    parts: List[Part]
    universal: List[str]           # "all", "every", "never", "no" at the start ...
    limited: List[str]             # "most", "some", "usually", ...
    exclusive: List[str]           # "only", ...
    order: Dict[str, str]          # key term -> "before" or "after": "after we receive" -> {"receiv": "after"}
    exception: Optional[Tuple[str, Set[str]]]  # ("unless the item arrived damaged", terms found only there)
    conditional: bool              # contains "if", "when", "unless", ...
    sentence: str = ""             # for a clause of a reference sentence: the whole sentence
    context: Set[str] = field(default_factory=set)  # for a claim split from a sentence: the sentence's terms
    clauses: List[str] = field(default_factory=list)  # for a reference sentence: its clauses, when more than one


def _negation(normalized: str) -> Tuple[bool, Set[str]]:
    """Whether the text is negated, and the key terms its negations apply to.

    Negation words are read clause by clause. A clause with a negation word is
    negated ("X can't be returned and Y can't be returned" too), unless a second
    negation makes it a requirement: "without" before or after it, "unless", or
    a negated condition. "You can't return it without a receipt", "without a
    receipt we can't accept it", "can't be returned unless unused" and "you
    can't return an item that is not in its packaging" are not negated. Nor is
    a sentence whose only negation is inside a leading condition: "if you are
    not happy, you can return it". A negation applies to the first key term
    after it, before the next comma ("nothing" to the one before it: "costs
    nothing").
    """
    negated, targets = False, set()
    for clause in _NEGATION_SCOPE_RE.split(normalized):
        tokens = _CLAUSE_TOKEN_RE.findall(clause)
        following: List[Optional[str]] = [None] * len(tokens)  # the next key term, up to a comma
        preceding: List[Optional[str]] = [None] * len(tokens)  # the previous one
        upcoming = last = None
        for i in range(len(tokens) - 1, -1, -1):
            following[i] = upcoming
            upcoming = None if tokens[i] == "," else (_key_term(tokens[i]) or upcoming)
        for i, token in enumerate(tokens):
            preceding[i] = last
            last = None if token == "," else (_key_term(token) or last)
        leading = bool(tokens) and tokens[0] in _LEADING_CONDITIONS and "," in tokens
        condition_end = tokens.index(",") if leading else -1
        on, on_at, opener, condition, found = False, -1, "", False, set()
        for i, token in enumerate(tokens):
            if token in _SUBORDINATORS:
                condition = True
            elif token in NEGATIONS or token == "unless":
                if on and (token == "unless" or "without" in (token, opener) or condition):
                    on = False  # a requirement
                elif token != "unless":
                    on, on_at, opener = True, i, token
                    target = (preceding[i] or following[i]) if token in ("nothing", "none", "nobody") \
                        else following[i]  # "costs nothing" negates "costs"
                    found.update([target] if target else [])
        if on and on_at > condition_end:
            negated = True
            targets |= found
    return negated, targets


def _exception(text: str) -> Optional[Tuple[str, Set[str]]]:
    """'X unless Y': the words of Y that X does not use, so that a claim using
    them ("damaged items") can be recognised as being about the exception."""
    match = _EXCEPTION_RE.search(text)
    if not match:
        return None
    inside = set(_key_terms(_TOKEN_RE.findall(_normalize(match.group(0)))))
    outside = set(_key_terms(_TOKEN_RE.findall(_normalize(text[:match.start()] + " " + text[match.end():]))))
    only = inside - outside
    return (match.group(0).strip(), only) if only else None


def _acts(words: List[str], i: int) -> bool:
    """Whether the word after position i shows that words[i] does something:
    "the company pays", "the landlord must repair", "staff also approve"."""
    following = words[i + 1:i + 3]
    if following and following[0] in _ADVERBS:
        following = following[1:]
    if not following:
        return False
    word = following[0]
    return word in _AUXILIARIES or stem(IRREGULAR.get(word, word)) in _ACTION_STEMS


def _actor(words: List[str], possessive: FrozenSet[str] = frozenset()) -> Optional[Tuple[str, str]]:
    """The side doing something in a part: "by us" in "is paid by us", or else
    the first of we / you / customers / a plural noun ("members pay"), or a
    singular noun right before a verb ("the landlord repairs"). A possessive
    names no actor: in "employees' costs" and "the landlord's agent" the
    employees and the landlord do nothing."""
    for i, word in enumerate(words[:-1]):
        if word == "by":
            after = [w for w in words[i + 1:i + 4] if w not in ("the", "a", "an")][:2]
            named = next((w for w in after if w in _AFTER_BY and w not in possessive), None)  # not "by your bank"
            if named:
                return ALL_PARTIES[named], named
    for i, word in enumerate(words):
        if word not in possessive and (word in ACTORS or (word in ROLE_NOUNS and _acts(words, i))):
            return ALL_PARTIES[word], word
    return None


def _clean(normalized: str) -> str:
    """Remove the unit words that belong to numbers ("30 days"), so that they
    do not count as key terms."""
    return _UNIT_QUALIFIER_RE.sub("", _UNIT_AFTER_NUMBER_RE.sub(" ", normalized))


def analyse(text: str) -> Analysis:
    normalized = _normalize(_ANSWER_PARTICLE_RE.sub("", text.strip()))
    words = _CLAUSE_TOKEN_RE.findall(_clean(normalized))
    tokens = [w for w in words if w != ","]
    negated, negated_terms = _negation(normalized)
    parts = []
    for piece in _PART_RE.split(normalized):
        part_words = _TOKEN_RE.findall(_clean(piece))
        parties: Dict[str, str] = {}
        for word in part_words:
            if word in ALL_PARTIES:
                parties.setdefault(ALL_PARTIES[word], word)
        actor = _actor(part_words, frozenset(_POSSESSIVE_RE.findall(piece)))
        parts.append(Part(_key_terms(part_words), parties, actor, _quantities(piece)))
    universal, order = [], {}
    for i, token in enumerate(tokens):
        before, after = tokens[max(0, i - 3):i], tokens[i + 1:i + 2]
        if token in UNIVERSAL and not (token == "all" and before[-1:] == ["at"]) \
                and not (token == "any" and set(before) & NEGATIONS) \
                and not (token in ("every", "each") and after and after[0].rstrip("s") in UNITS):
            universal.append(token)  # not "at all", "not ... any" or "every month"
        elif token == "no" and i == 0:  # "No member can cancel"
            universal.append(token)
    for i, word in enumerate(words):  # "after we receive": the order of two events
        if word in ("before", "after"):
            rest = [w for w in words[i + 1:i + 3] if w not in ("the", "a", "an")]
            if not rest or rest[0][0].isdigit() or rest[0] == ",":
                continue  # "after 30 days": the number check compares it
            clause = words[i + 1:words.index(",", i) if "," in words[i:] else len(words)]
            event = next((t for t in map(_key_term, clause) if t), rest[0])  # "after we receive", "after that"
            order.setdefault(event, word)
    return Analysis(
        text=text,
        terms=_key_terms(tokens),
        sequence=["," if w == "," else _key_term(w) for w in words],
        words=words,
        quantities=_quantities(normalized),
        negated=negated,
        negated_terms=negated_terms,
        parts=parts,
        universal=universal,
        limited=[t for t in tokens if t in LIMITED],
        exclusive=[t for before, t in zip([""] + tokens, tokens) if t in EXCLUSIVE and before != "not"],
        order=order,
        exception=_exception(text),
        conditional=any(t in CONDITIONS for t in tokens),
    )


def _split_block(block: str) -> List[str]:
    """Split a paragraph at sentence ends: ". " before a capital letter, a digit
    or a currency sign, also after closing quotes, but not after "Dr." or "e.g."."""
    sentences, start = [], 0
    for match in _SENTENCE_END_RE.finditer(block):
        first = match.group(1)
        if not (first.isupper() or first.isdigit() or first in CURRENCY_SIGNS):
            continue
        piece = block[start:match.end()].strip()
        if _ABBREVIATION_RE.search(piece):
            continue
        sentences.append(piece)
        start = match.end()
    sentences.append(block[start:].strip())
    return [s for s in sentences if s]


def split_sentences(text: str, join_lines: bool = False) -> List[str]:
    """Split text into sentences, skipping Markdown headings and bullet marks.

    A blank line, a heading or a bullet ends a sentence. So does any other line
    break, unless the next line starts with a lowercase letter (a hard-wrapped
    line): a reference with one fact per line, a list or a table needs no full
    stops. With join_lines, used for answers, those other line breaks are
    joined like spaces instead (see split_claims). Lines without a letter or a
    digit ("---") are skipped.
    """
    blocks: List[str] = []
    current: List[str] = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        heading = _HEADING_RE.match(line)
        bullet = _BULLET_RE.match(line)
        if line and not heading and not re.search(r"[^\W_]", line[bullet.end():] if bullet else line):
            line = ""  # a rule such as "---" or "***"
        continues = bool(line) and not heading and not bullet and (join_lines or line[0].islower())
        if current and not continues:
            blocks.append(" ".join(current))
            current = []
        if line and not heading:
            line = line[bullet.end():] if bullet else line
            current.append(re.sub(r"\*\*|__|`", "", line))  # Markdown bold and code marks
    if current:
        blocks.append(" ".join(current))
    return [sentence for block in blocks for sentence in _split_block(block)]


def _split_compound(sentence: str) -> List[str]:
    """"A, and B" or "A but B" as two claims when B has words of its own and A
    has no other comma (so that the list "X, Y, and Z" stays whole)."""
    match = _COMPOUND_RE.search(sentence)
    if not match or sentence.endswith("?") or "," in sentence[:match.start()]:
        return [sentence]
    left, right = sentence[:match.start()].strip(), sentence[match.end():].strip()
    if len(_key_terms(_TOKEN_RE.findall(_normalize(right)))) < 2:
        return [sentence]
    return [left] + _split_compound(right)


def _claims(answer: str) -> List[Tuple[str, str]]:
    """(claim, the sentence it comes from), see split_claims."""
    return [(claim, sentence) for sentence in split_sentences(answer, join_lines=True)
            for part in sentence.split(";") if part.strip()
            for claim in _split_compound(part.strip())]


def split_claims(answer: str) -> List[str]:
    """One claim per sentence, bullet, semicolon-separated part, or fact joined
    by ", and" / ", but".

    Unlike the reference, the answer is not split at line breaks: a claim cut
    in two leaves fragments that are easier to match, such as a number on the
    next line judged without the words before it.
    """
    return [claim for claim, _ in _claims(answer)]


def _evidence_units(whole: Analysis) -> List[Analysis]:
    """A reference sentence plus its clauses when it contains ';', 'but' or
    ', and', so that "X, but not Y" can support a claim about X without a
    negation clash."""
    sentence = whole.text
    clauses = [c.strip(" ,.") for piece in _CLAUSE_BREAK_RE.split(sentence)
               for c in _split_compound(piece) if c.strip(" ,.")]
    # A clause that starts with "they" or "it" needs the rest of the sentence
    # to say what it is about, so it is not compared on its own.
    own = [c for c in clauses if c.split()[0].lower() not in ("they", "it", "this", "these", "those")]
    units = [whole] + [analyse(t) for t in (own if len(clauses) > 1 else [])]
    whole.clauses = clauses if len(clauses) > 1 else []
    for unit in units:
        unit.sentence = sentence  # evidence is always quoted as the whole sentence
    return units


# ---------------------------------------------------------------------------
# Checks after matching: each finds a "flip" (a difference that reverses the
# claim) or a "doubt" (a difference it cannot settle)
# ---------------------------------------------------------------------------

Finding = Tuple[str, str]  # ("flip" or "doubt", reason)


def _quote(words: List[str]) -> str:
    return ", ".join(f'"{w}"' for w in words)


def _check_negation(claim: Analysis, evidence: Analysis) -> List[Finding]:
    """One side is negated and the other is not. A flip only when the negated
    word is one the other side uses: "gift cards cannot be returned" against
    "gift cards can be returned", but not "we don't charge" against "free"."""
    if claim.negated == evidence.negated:
        return []
    negated, other = (evidence, claim) if evidence.negated else (claim, evidence)
    side = ("the reference sentence is negated and the claim is not" if evidence.negated
            else "the claim is negated and the reference sentence is not")
    if negated.negated_terms & other.terms.keys():
        return [("flip", f"negation differs: {side}")]
    if negated.negated_terms:
        words = [negated.terms.get(t, t) for t in sorted(negated.negated_terms)]
        where = "claim" if evidence.negated else "reference sentence"
        return [("doubt", f"negation differs ({side}), but the {where} does not mention the negated "
                          f"{'word' if len(words) == 1 else 'words'} {_quote(words)}")]
    return [("doubt", f"negation differs ({side}), but the negation applies to no key term")]


def _check_who(claim: Analysis, evidence: Analysis, weight: Callable[[str], float]) -> List[Finding]:
    """A part of the claim says what a part of the evidence says, but another
    side does it: "we pay for return shipping" against "customers pay for
    return shipping". The claim part's numbers must appear somewhere in the
    sentence, so that parts about different things are not compared."""
    for part in claim.parts:
        total = sum(weight(t) for t in part.terms)
        if not part.parties or not total:
            continue

        def share(other: Part) -> float:
            return sum(weight(t) for t in part.terms if t in other.terms) / total

        other = max(evidence.parts, key=share)
        numbers_agree = all(any(_compare(q, s) == "same" for s in evidence.quantities) for q in part.quantities)
        if share(other) < SUPPORT_THRESHOLD or not numbers_agree or not other.parties:
            continue
        if part.actor and other.actor:
            if part.actor[0] == other.actor[0]:
                continue
            said, stated = part.actor[1], other.actor[1]
            same_sides = part.parties.keys() == other.parties.keys()  # both name both sides: cannot tell
        elif not part.parties.keys() & other.parties.keys():
            said, stated = next(iter(part.parties.values())), next(iter(other.parties.values()))
            same_sides = False
        else:
            continue
        reason = f'who differs: the answer says "{said}", the reference says "{stated}"'
        if same_sides or claim.conditional:
            why = "both name both sides" if same_sides else "the answer adds a condition that may change this"
            return [("doubt", f"{reason} ({why})")]
        return [("flip", reason)]
    return []


def _opposite(a: str, b: str) -> bool:
    """"unopened" and "opened", "nonrefundable" and "refundable", or a pair
    from OPPOSITES such as "added" and "deducted"."""
    return frozenset((a, b)) in _OPPOSITE_STEMS or \
        any(x == prefix + y for x, y in ((a, b), (b, a)) for prefix in ("un", "non"))


def _check_opposites(claim: Analysis, evidence: Analysis) -> List[Finding]:
    """A word in the claim is the opposite of one in the evidence, by its prefix
    ("unopened electronics" against "opened electronics") or by the list
    OPPOSITES ("added to the refund" against "deducted from the refund")."""
    for term, word in claim.terms.items():
        if term in evidence.terms:
            continue
        for other, other_word in evidence.terms.items():
            if other not in claim.terms and (_opposite(term, other) or _opposite(word, other_word)):
                return [("flip", f'opposite words: the answer says "{word}", the reference says "{other_word}"')]
    return []


def _check_order(claim: Analysis, evidence: Analysis) -> List[Finding]:
    """"before we receive it" against "after we receive it"."""
    for term, word in claim.order.items():
        stated = evidence.order.get(term)
        if stated and stated != word:
            said = claim.terms.get(term, term)
            return [("flip", f'order differs: the answer says "{word} ... {said}", '
                             f'the reference says "{stated} ... {evidence.terms.get(term, term)}"')]
    return []


def _check_scope(claim: Analysis, evidence: Analysis) -> List[Finding]:
    """"All items" against "most items" or "annual members"; "only" that the
    evidence does not say; "some" against "all"."""
    findings = []
    if claim.universal and not evidence.universal:
        if evidence.limited:
            findings.append(("doubt", f'scope differs: the answer says "{claim.universal[0]}", '
                                      f'the reference says "{evidence.limited[0]}"'))
        else:
            extra = [w for t, w in evidence.terms.items() if t not in claim.terms]
            if extra:
                findings.append(("doubt", f'scope differs: the answer says "{claim.universal[0]}", the reference '
                                          f'sentence does not and also says {_quote(extra[:3])}'))
    elif claim.limited and evidence.universal and not set(claim.limited) & set(evidence.limited):
        findings.append(("doubt", f'scope differs: the answer says "{claim.limited[0]}", '
                                  f'the reference says "{evidence.universal[0]}"'))
    if claim.exclusive and not evidence.exclusive:
        findings.append(("doubt", f'the answer says "{claim.exclusive[0]}", the reference sentence does not'))
    return findings


_DETERMINERS = {"a", "an", "the", "all", "any", "every", "each", "no", "our", "your", "their", "its",
                "this", "these", "those"}


def _check_qualifier(claim: Analysis, evidence: Analysis) -> List[Finding]:
    """A different word right before a term both use ("standard members"
    against "annual members", "managers approve" against "employees approve"),
    or a word the evidence puts before the claim's first term that the claim
    leaves out ("electronics" against "opened electronics")."""
    before: Dict[str, Set[Optional[str]]] = {}
    previous = None
    for term in evidence.sequence:
        if term and term != ",":
            before.setdefault(term, set()).add(previous)
        previous = term if term != "," else None
    previous, first = None, True
    for i, term in enumerate(claim.sequence):
        if term and term != ",":
            others = before.get(term, {None})
            other = min(o for o in others if o) if None not in others else None
            if other and other not in claim.terms and not _opposite(other, previous or ""):
                word, stated = claim.terms[term], evidence.terms[other]
                if previous and previous not in evidence.terms:
                    return [("doubt", f'qualifier differs: the answer says "{claim.terms[previous]} {word}", '
                                      f'the reference says "{stated} {evidence.terms[term]}"')]
                if first and not claim.limited and all(w in _DETERMINERS for w in claim.words[:i]):
                    return [("doubt", f'qualifier missing: the reference says "{stated} {evidence.terms[term]}", '
                                      f'the answer says "{word}"')]
            first = False
        previous = term if term != "," else None
    return []


def _roles(analysis: Analysis) -> Dict[str, Tuple[str, str]]:
    """For each key term, the key terms right before and after it in its clause,
    as (doer, receiver): "bob owes alice" -> {"owe": ("bob", "alice")}. After
    "by" they are reversed: "alice is paid by bob" -> {"pay": ("bob", "alice")}."""
    roles: Dict[str, Tuple[str, str]] = {}
    sequence = analysis.sequence
    for i, term in enumerate(sequence):
        if not term or term == ",":
            continue
        left = next((sequence[j] for j in range(i - 1, -1, -1) if sequence[j]), None)
        right_at = next((j for j in range(i + 1, len(sequence)) if sequence[j]), None)
        right = sequence[right_at] if right_at is not None else None
        if left in (None, ",") or right in (None, ","):
            continue
        passive = "by" in analysis.words[i + 1:right_at]
        roles.setdefault(term, (right, left) if passive else (left, right))
    return roles


def _ends(analysis: Analysis, keep: Optional[Set[str]] = None) -> Dict[FrozenSet[str], Tuple[str, str]]:
    """For each clause with three or more key terms, its first and last key
    terms, keyed by the terms between them: "alice sold the car to bob" ->
    {{"sell", "car"}: ("alice", "bob")}. After "by" the two are reversed, so
    that "repairs are paid for by the tenant" reads like "the tenant pays for
    repairs". With `keep`, only those terms count, so that "... to the
    landlord before moving in" reads as "... to the landlord" when the claim
    says nothing about moving in."""
    ends: Dict[FrozenSet[str], Tuple[str, str]] = {}
    clause: List[Tuple[int, str]] = []  # (position, term)
    for i, term in enumerate(analysis.sequence + [","]):
        if term == ",":
            if len(clause) >= 3:
                (first_at, first), (last_at, last) = clause[0], clause[-1]
                passive = "by" in analysis.words[first_at:last_at]
                ends.setdefault(frozenset(t for _, t in clause[1:-1]), (last, first) if passive else (first, last))
            clause = []
        elif term and (keep is None or term in keep):
            clause.append((i, term))
    return ends


def _check_swap(claim: Analysis, evidence: Analysis) -> List[Finding]:
    """"Bob owes Alice" against "Alice owes Bob": the words on either side of
    a shared word trade places. Or the two ends of a clause do, around the
    same words in between: "Bob sold the car to Alice" against "Alice sold the
    car to Bob"."""
    words = claim.terms
    stated = _roles(evidence)
    for term, (doer, receiver) in _roles(claim).items():
        if doer != receiver and stated.get(term) == (receiver, doer):
            return [("doubt", f'word order differs: the answer says "{words[doer]} {words[term]} {words[receiver]}", '
                              f'the reference says it the other way round')]
    stated_ends = _ends(evidence, keep=set(words))
    for between, (first, last) in _ends(claim).items():
        if first != last and stated_ends.get(between) == (last, first):
            return [("doubt", f'word order differs: the answer says "{words[first]} ... {words[last]}", '
                              f'the reference says it the other way round')]
    return []


# A phrase that limits a rule to some people, cases or times. After "for" only
# a bare noun phrase counts: "for students" and "for damaged items" limit,
# "for a full refund", "for all returns", "for up to 7 days" and "for free"
# do not.
_RESTRICTION_RE = re.compile(r"\b(only|if|when|whenever|provided|as long as|during|for)\s+(.+?)"
                             r"(?=[,;:.!?]|\s+(?:unless|except|but|and|which|that|who|so|because|if|when)\b|$)",
                             re.IGNORECASE)
_NOT_A_RESTRICTION = {"a", "an", "the", "this", "that", "these", "those", "its", "their", "our", "your", "his",
                      "her", "my", "another", "each", "every", "all", "any", "most", "some", "free", "example",
                      "instance", "up", "at", "about", "around", "approximately", "roughly", "over", "under",
                      "more", "less", "no", "not", "now", "life", "ever", "good"}


def _check_restriction(claim: Analysis, evidence: Analysis) -> List[Finding]:
    """The claim restates the sentence without a phrase that limits it: "The
    product is free" against "The product is free for students"."""
    if not claim.terms.keys() <= evidence.terms.keys():
        return []
    for match in _RESTRICTION_RE.finditer(evidence.text):
        words = _TOKEN_RE.findall(_normalize(match.group(2)))
        if match.group(1).lower() == "for" and (not words or words[0][0].isdigit() or words[0] in _NOT_A_RESTRICTION):
            continue
        terms = _key_terms(_TOKEN_RE.findall(_clean(_normalize(match.group(2)))))
        if terms and not terms.keys() & claim.terms.keys():
            return [("doubt", f'the reference limits this ("{match.group(0).strip()}"), the answer does not')]
    return []


def _check_exception(claim: Analysis, evidence: Analysis) -> List[Finding]:
    """The claim is about the case that the evidence makes an exception for:
    "customers pay for return shipping for damaged items" against "customers pay
    for return shipping unless the item arrived damaged"."""
    used = claim.terms.keys() | claim.context  # "damaged items ..., and the customer pays for shipping"
    if evidence.exception and not _EXCEPTION_RE.search(claim.text) and used & evidence.exception[1]:
        return [("doubt", f'the reference makes an exception ("{evidence.exception[0]}") that may apply here')]
    return []


# ---------------------------------------------------------------------------
# Judging claims
# ---------------------------------------------------------------------------


@dataclass
class ClaimResult:
    claim: str
    verdict: str
    reason: str
    evidence: Optional[str]  # the reference sentence the claim was compared with
    coverage: float          # weighted share of the claim's key terms in that sentence


# Kinds of possible omission, see _omissions.
NOT_ADDRESSED = "not addressed"      # a sentence about the same things that the answer does not use
PARTLY_USED = "partly used"          # the answer uses one clause of the sentence and leaves out another
NUMBER_LEFT_OUT = "number left out"  # the answer uses the sentence but not a number or date it states


@dataclass
class Omission:
    sentence: str  # the reference sentence, as written
    kind: str      # NOT_ADDRESSED, PARTLY_USED or NUMBER_LEFT_OUT
    reason: str


@dataclass
class Report:
    verdict: str  # "grounded", "partially grounded", "not grounded" or "nothing to check"
    claims: List[ClaimResult]
    skipped: List[str] = field(default_factory=list)  # nothing to check, e.g. "Yes."
    omissions: List[Omission] = field(default_factory=list)  # possible omissions, in reference order
    question: str = ""  # the question given as context, so that the text report can say when there was none

    def count(self, verdict: str) -> int:
        return sum(c.verdict == verdict for c in self.claims)

    def to_dict(self) -> dict:
        counts = {v: self.count(v) for v in VERDICTS}
        return {"verdict": self.verdict, "counts": counts,
                "claims": [asdict(c) for c in self.claims], "skipped": self.skipped,
                "omissions": [asdict(o) for o in self.omissions]}


def _judge(text: str, claim: Analysis, units: List[Analysis], weight: Callable[[str], float],
           vocabulary: Set[str]) -> Tuple[ClaimResult, Analysis]:
    """The verdict for one claim, and the reference unit it was compared with."""
    total = sum(weight(t) for t in claim.terms)

    def coverage(unit: Analysis) -> float:
        return sum(weight(t) for t in claim.terms if t in unit.terms) / total

    def precision(unit: Analysis) -> float:  # the share of the unit's own terms that the claim uses
        own = sum(weight(t) for t in unit.terms)
        return sum(weight(t) for t in unit.terms if t in claim.terms) / own if own else 0.0

    scored: Dict[int, Tuple[int, int]] = {}

    def numbers(unit: Analysis) -> Tuple[int, int]:  # how many of the claim's numbers it states; agreement
        if id(unit) not in scored:
            kinds = [kind for kind, _ in _compare_numbers(claim.quantities, unit.quantities)]
            scored[id(unit)] = (len(claim.quantities) - kinds.count("missing"),
                                (unit.negated == claim.negated) + ("conflict" not in kinds and "flip" not in kinds))
        return scored[id(unit)]

    # The best unit: the highest coverage; among equals one that states more of
    # the claim's numbers, then the one with the fewest other terms (the most
    # specific), then one that agrees on negation and numbers, then the shortest.
    best_units = units
    for key in (lambda u: round(coverage(u), 9), lambda u: numbers(u)[0], lambda u: round(precision(u), 9),
                lambda u: numbers(u)[1]):
        if len(best_units) > 1:
            scores = [key(u) for u in best_units]
            top = max(scores)
            best_units = [u for u, score in zip(best_units, scores) if score == top]
    best = min(best_units, key=lambda u: len(u.text))
    score = coverage(best)
    missing = [word for term, word in claim.terms.items() if term not in best.terms]
    partial = f"partial match: {score:.0%} of key terms found (not found: {_quote(missing)})"

    def result(verdict: str, reason: str, evidence: Optional[str] = best.sentence) -> Tuple[ClaimResult, Analysis]:
        return ClaimResult(text, verdict, reason, evidence, round(score, 2)), best

    if score < RELATED_THRESHOLD:
        unknown = [word for term, word in claim.terms.items() if term not in vocabulary]
        reason = f"no reference sentence covers this claim (best match: {score:.0%} of its key terms)"
        if unknown:
            reason += f"; the reference never mentions {_quote(unknown)}"
        return result(UNSUPPORTED, reason, evidence=None)

    found = _compare_numbers(claim.quantities, best.quantities)
    conflict = next((reason for kind, reason in found if kind == "conflict"), None)
    if conflict:
        return result(CONTRADICTED, conflict)

    # One flip contradicts the claim; two may cancel out ("we don't pay"
    # against "customers pay"); a doubt means a person has to look.
    findings = [f for f in found if f[0] in ("flip", "doubt")]
    findings += (_check_negation(claim, best) + _check_who(claim, best, weight) + _check_opposites(claim, best)
                 + _check_order(claim, best) + _check_scope(claim, best) + _check_qualifier(claim, best)
                 + _check_swap(claim, best) + _check_exception(claim, best) + _check_restriction(claim, best))
    flips = [reason for kind, reason in findings if kind == "flip"]
    doubts = [reason for kind, reason in findings if kind == "doubt"]
    absent = [reason for kind, reason in found if kind == "missing"]
    if len(flips) == 1 and not doubts:
        return result(CONTRADICTED, flips[0])
    if flips or doubts:
        reasons = flips + doubts + (["these differences may cancel out"] if len(flips) > 1 else []) + absent
        return result(UNCERTAIN, "; ".join(([partial] if score < SUPPORT_THRESHOLD else []) + reasons))
    if absent:
        return result(UNSUPPORTED, absent[0])
    if score >= SUPPORT_THRESHOLD:
        share = "all key terms found" if not missing else (
            f"{score:.0%} of key terms found (not found: {_quote(missing)})")
        return result(SUPPORTED, share + "; no check found a difference")
    return result(UNCERTAIN, partial)


def _overall(results: List[ClaimResult]) -> str:
    if not results:
        return "nothing to check"
    supported = sum(r.verdict == SUPPORTED for r in results)
    if supported == len(results):
        return "grounded"
    return "partially grounded" if supported else "not grounded"


def _omissions(sentences: List[Analysis], judged: List[Tuple[ClaimResult, Analysis]], said: Analysis,
               asked: Optional[Analysis], weight: Callable[[str], float], doc_freq: Counter) -> List[Omission]:
    """Reference sentences that the answer may have left out, in three kinds.

    A sentence the answer draws on is PARTLY_USED when the claim matched one of
    its clauses and the answer states under 40% of the key terms of another
    clause ("Opened electronics are accepted" against "..., but they are
    subject to a 15% restocking fee"), or NUMBER_LEFT_OUT when the answer
    gives no number or date of the kind the sentence states ("Refunds are
    processed after we receive the item" against "... within 5-7 business
    days ..."). Contradicted and unsupported claims are left to their verdicts.

    A sentence the answer does not use is NOT_ADDRESSED when it shares rare
    key terms with the question or the answer, so that it is about the same
    things (two of them, or one that carries half of the sentence's weight,
    as in "Alcohol is never reimbursed"), and the answer states under 75% of
    its key terms. A term is rare when it appears in few reference sentences:
    at most 3 of 17, or 5 of 100. Relevance is judged by shared words only, so a sentence
    on the same subject with different words is not found, and a person has
    to decide whether a listed sentence matters.
    """
    rare_limit = max(1, round(math.log(len(sentences) + 1)))
    stated = set(said.terms)
    topic = stated | (set(asked.terms) if asked else set())
    by_text = {s.text: s for s in sentences}
    used = {unit.sentence for result, unit in judged if result.evidence}
    found: Dict[str, Omission] = {}

    def share(terms: Dict[str, str]) -> float:  # the weighted share of these terms that the answer states
        total = sum(weight(t) for t in terms)
        return sum(weight(t) for t in terms if t in stated) / total if total else 1.0

    for result, unit in judged:
        whole = by_text.get(unit.sentence)
        strong = result.verdict == SUPPORTED or (result.verdict == UNCERTAIN and result.coverage >= SUPPORT_THRESHOLD)
        if whole is None or whole.text in found or not strong:
            continue
        if unit.text != whole.text:  # the claim matched one clause: the others may say more
            rest = [(clause, analyse(clause).terms) for clause in whole.clauses if clause != unit.text]
            left_out = [clause for clause, terms in rest if len(terms) >= 2 and share(terms) < RELATED_THRESHOLD]
            if left_out:
                found[whole.text] = Omission(whole.text, PARTLY_USED, 'the answer uses only part of this sentence '
                                             f'and leaves out "{left_out[0]}"')
                continue
        if whole.exception and share(analyse(whole.exception[0]).terms) < RELATED_THRESHOLD:
            found[whole.text] = Omission(whole.text, PARTLY_USED, 'the answer uses this sentence but leaves out '
                                         f'its exception, "{whole.exception[0]}"')
            continue
        missing = [q for q in whole.quantities if q.kind and not any(_compare(a, q) for a in said.quantities)]
        if missing:
            what = "date" if missing[0].kind == "date" else "number"
            found[whole.text] = Omission(whole.text, NUMBER_LEFT_OUT, f'the answer uses this sentence but leaves '
                                         f'out the {what} "{_as_written(missing[0], whole.text)}"')

    for sentence in sentences:
        if not sentence.terms or sentence.text in used or sentence.text in found:
            continue  # "Yes.": nothing the answer could leave out
        rare = [t for t in sentence.terms if t in topic and doc_freq[t] <= rare_limit]
        rare_share = sum(weight(t) for t in rare) / sum(weight(t) for t in sentence.terms)
        if (len(rare) < 2 and rare_share < 0.5) or share(sentence.terms) >= SUPPORT_THRESHOLD:
            continue  # not clearly about the same things, or the answer states most of it
        shared = {"answer": [sentence.terms[t] for t in rare if t in stated],
                  "question": [sentence.terms[t] for t in rare if t not in stated]}
        where = " and ".join(f"{_quote(words)} with the {source}" for source, words in shared.items() if words)
        found[sentence.text] = Omission(sentence.text, NOT_ADDRESSED,
                                        f"shares {where}; the answer states {share(sentence.terms):.0%} of its key terms")
    # In reference order, and once for a sentence the reference repeats.
    return [found[text] for text in dict.fromkeys(s.text for s in sentences) if text in found]


def check(reference: str, answer: str, question: str = "") -> Report:
    """Judge every claim in `answer` against `reference`, then list possible
    omissions. `question` is context for the omissions only: it says what the
    answer should be about, and nothing in it is checked.

    Raises ValueError if the reference contains no sentences (it is empty, or
    only headings).
    """
    sentences = [analyse(s) for s in split_sentences(reference)]
    if not sentences:
        raise ValueError("the reference text contains no sentences")

    # Inverse document frequency over reference sentences: a term found in few
    # sentences ("restocking") counts more than one found in many ("return").
    # Terms the reference never uses get the highest weight.
    doc_freq = Counter(term for s in sentences for term in s.terms)
    n = len(sentences)

    def weight(term: str) -> float:
        return math.log((n + 1) / (doc_freq[term] + 1)) + 1.0

    units = [unit for s in sentences for unit in _evidence_units(s)]
    index: Dict[str, List[int]] = {}  # term -> the units that contain it
    for i, unit in enumerate(units):
        for term in unit.terms:
            index.setdefault(term, []).append(i)
    judged: List[Tuple[ClaimResult, Analysis]] = []
    skipped: List[str] = []
    for text, sentence in _claims(answer):
        tag = _TAG_QUESTION_RE.search(text)
        claim = analyse(text[:tag.start()] + "." if tag else text)
        if sentence != text:
            claim.context = set(analyse(sentence).terms)
        if (text.endswith("?") and not tag) or not claim.terms:
            skipped.append(text)  # a question or "Yes." asserts nothing to check
            continue
        shared = sorted({i for term in claim.terms for i in index.get(term, ())})
        candidates = [units[i] for i in shared] or units[:1]
        judged.append(_judge(text, claim, candidates, weight, set(doc_freq)))
    results = [result for result, _ in judged]
    omissions = _omissions(sentences, judged, analyse(answer), analyse(question) if question.strip() else None,
                           weight, doc_freq)
    return Report(_overall(results), results, skipped, omissions, question.strip())


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def format_report(report: Report) -> str:
    counts = ", ".join(f"{report.count(v)} {v}" for v in VERDICTS if report.count(v))
    lines = [f"Overall: {report.verdict.upper()}" + (f" ({counts})" if counts else "")]
    if not report.claims and not report.skipped:
        lines.append("The answer contains no sentences to check.")
    if report.claims:
        lines.append("")
    for i, r in enumerate(report.claims, 1):
        lines.append(f"{i}. [{r.verdict.upper()}] {r.claim}")
        if r.evidence:
            lines.append(f'   evidence: "{r.evidence}"')
        lines.append(f"   why: {r.reason}")
    if report.skipped:
        lines += ["", "Not checked (nothing factual to check): " + _quote(report.skipped)]
    if report.omissions:
        lines += ["", "Possible omissions (reference sentences the answer may have left out):"]
        for o in report.omissions:
            lines += [f'- [{o.kind.upper()}] "{o.sentence}"', f"  why: {o.reason}"]
    elif report.claims:
        lines += ["", "Possible omissions: none found."]
    if report.claims and not report.question:
        lines.append("No question was given, so relevance was judged from the answer alone.")
    return "\n".join(lines)


class InputError(Exception):
    """A problem with the command-line input, reported as one line on stderr."""


def _read_text(path: Path, what: str) -> str:
    """Read a UTF-8 text file. A byte-order mark, as Windows Notepad writes, is fine."""
    try:
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise InputError(f"{what} not found: {path}") from None
    except UnicodeDecodeError:
        raise InputError(f"{what} is not UTF-8 text: {path} (save it as UTF-8 and try again)") from None
    except OSError as exc:  # a folder, no permission, ...
        reason = "it is a folder, not a file" if path.is_dir() else exc.strerror
        raise InputError(f"cannot read {what} {path}: {reason}") from None


def _load_case(path: Path) -> Tuple[dict, str]:
    """Read an example case file; return the case and its reference text."""
    try:
        case = json.loads(_read_text(path, "case file"))
    except json.JSONDecodeError as exc:
        raise InputError(f"case file is not valid JSON: {path} (line {exc.lineno}: {exc.msg})") from None
    except RecursionError:
        raise InputError(f"case file is nested too deeply: {path}") from None
    if not (isinstance(case, dict) and isinstance(case.get("reference"), str)
            and isinstance(case.get("answer"), str)):
        raise InputError(f'case file must be a JSON object with text fields "reference" and "answer": {path}')
    return case, _read_text(path.parent / case["reference"], "reference file")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check whether each claim in an AI answer is supported by a reference text.")
    parser.add_argument("--case", type=Path, metavar="FILE",
                        help="an example case: JSON with a reference path and an answer")
    parser.add_argument("--reference", type=Path, metavar="FILE",
                        help="the reference document (plain text or Markdown)")
    answer_group = parser.add_mutually_exclusive_group()
    answer_group.add_argument("--answer", metavar="TEXT", help="the AI answer to check")
    answer_group.add_argument("--answer-file", type=Path, metavar="FILE",
                              help="a file containing the AI answer")
    parser.add_argument("--question", metavar="TEXT", default="",
                        help="the question the answer replies to: context for possible omissions, not checked")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)
    has_answer = args.answer is not None or args.answer_file is not None
    if args.case and (args.reference or has_answer or args.question):
        parser.error("use either --case, or --reference with --answer/--answer-file")
    if not args.case and not (args.reference and has_answer):
        parser.error("give --case FILE, or --reference FILE with --answer TEXT or --answer-file FILE")

    header: List[str] = []
    try:
        if args.case:
            case, reference = _load_case(args.case)
            answer, question = case["answer"], str(case.get("question") or "")
            header = [f"Case: {args.case.stem}", f"Question: {question or '-'}", f"Answer: {answer}", ""]
        else:
            reference = _read_text(args.reference, "reference file")
            question = args.question
            if args.answer is not None:
                answer = args.answer
            else:
                answer = _read_text(args.answer_file, "answer file")
        report = check(reference, answer, question)
    except (InputError, ValueError) as exc:  # ValueError: the reference has no sentences
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print("\n".join(header + [format_report(report)]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
