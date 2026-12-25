# Grounded or not

Checks whether an AI assistant's answer is supported by a reference document. The checker splits the answer into claims. Each claim gets a verdict (`supported`, `contradicted`, `unsupported` or `uncertain`), the reference sentence it was compared with, and a one-line reason. After the claims it lists *possible omissions*: reference sentences about the same things as the question or the answer that the answer does not state, each with the sentence itself and why it was listed.

It matches words: each claim is compared with the reference sentence that contains most of its key terms. Then a few checks look for ways a claim can use the same words and still say something else: a different number or date, a negation, another party doing or paying for something, an opposite word ("added" against "deducted"), the opposite time limit, a wider scope ("all" against "most"), a different qualifier ("standard members" against "annual members"), a dropped restriction ("free" against "free for students"), swapped roles, or the case the reference makes an exception for. It does not understand meaning, so it still makes mistakes in both directions (see [Known limitation](#known-limitation)). Treat it as a first-pass filter that shows its evidence, not as a fact checker.

It is deterministic, uses only the Python standard library, and needs no API key. The command line and local web page need no internet. The GitHub Pages version runs the same `grounded.py` in the browser through [Pyodide](https://pyodide.org/), so it needs internet on first use to download that runtime; your reference and answer are not sent to the CDN.

## Run it

There is nothing to install. It was tested with Python 3.14 and 3.12; other versions were not tried. Run the commands from the project folder (the one that contains `grounded.py`):

```
python grounded.py --case examples/mixed.json
```

Use `python3` (or `py` on Windows) if `python` is not on your path. The output:

```
Case: mixed
Question: I bought wireless headphones 10 days ago and opened them. Can I still return them, and when will I get my refund?
Answer: Yes. Electronics can be returned within 15 days of delivery. Opened electronics are accepted with a 15% restocking fee. We will email you a free prepaid return label. You can also return them at any of our retail stores. Refunds are processed within 24 hours of receiving your return.

Overall: PARTIALLY GROUNDED (2 supported, 1 contradicted, 1 unsupported, 1 uncertain)

1. [SUPPORTED] Electronics can be returned within 15 days of delivery.
   evidence: "Electronics must be returned within 15 days of delivery."
   why: all key terms found; no check found a difference
2. [SUPPORTED] Opened electronics are accepted with a 15% restocking fee.
   evidence: "Opened electronics are accepted, but they are subject to a 15% restocking fee."
   why: all key terms found; no check found a difference
3. [UNCERTAIN] We will email you a free prepaid return label.
   evidence: "A prepaid return label costs $6.95, which is deducted from the refund."
   why: partial match: 52% of key terms found (not found: "email", "free")
4. [UNSUPPORTED] You can also return them at any of our retail stores.
   why: no reference sentence covers this claim (best match: 15% of its key terms); the reference never mentions "retail", "stores"
5. [CONTRADICTED] Refunds are processed within 24 hours of receiving your return.
   evidence: "Refunds are processed within 5-7 business days after we receive the returned item."
   why: number differs: the answer says "24 hours", the reference says "5-7 business days"

Not checked (nothing factual to check): "Yes."

Possible omissions: none found.
```

To check your own text, pass a reference file and an answer, and optionally the question the answer replies to:

```
python grounded.py --reference examples/policy.md --answer "We pay for return shipping."
python grounded.py --reference examples/policy.md --question "Can I return a gift card?" --answer "Most items can be returned within 30 days of delivery."
python grounded.py --reference examples/policy.md --answer "We pay for return shipping." --json
```

The first prints `[CONTRADICTED]`, with the evidence "Customers pay for return shipping unless the item arrived damaged or defective." and the reason `who differs: the answer says "we", the reference says "customers"`. The second prints one supported claim, then under "Possible omissions" the policy's sentence about gift cards, found through "gift" and "cards" in the question. The question is context for that list only: nothing in it is checked. `--answer-file FILE` reads the answer from a file instead. Files must be UTF-8 text, plain or Markdown. `--json` prints the same result as JSON. The command exits with 0 whatever the verdict. A problem with the input, such as a missing file or a reference with no sentences, prints a one-line error; wrong options print the usage. Both exit with 2.

Or from Python:

```python
from grounded import check

report = check(reference_text, answer_text, question_text)  # the question is optional
print(report.verdict)  # "grounded", "partially grounded", "not grounded" or "nothing to check"
for claim in report.claims:
    # claim.evidence is None when no reference sentence covers 40% of the claim
    print(claim.verdict, claim.claim, claim.evidence, claim.reason)
for omission in report.omissions:
    print(omission.kind, omission.sentence, omission.reason)
```

`check()` raises `ValueError` if the reference has no sentences.

## Use the web page

```
python ui.py
```

Then open <http://127.0.0.1:8000> in a browser. The page has three inputs, with the results below them:

- **Reference**, the source of truth. Paste the text, choose **Load policy.md** for the bundled policy, or **Choose file…** to open a `.txt` or `.md` file from your computer (`.text` and `.markdown` are accepted too). The line above the text names the source: "policy.md (bundled example reference)", "notes.md (local file, 3.1 KB)" or "pasted text", with "edited here" added once you change a loaded text. You can review or edit the text before checking. A file that is empty, of another type, not UTF-8, unreadable or over the size limit gets a message under the field and is not loaded.
- **Answer**, the text to check.
- **Question** (optional), what the answer replies to. It is context for the possible omissions and is not fact-checked.

The **Example** menu fills all three from one of the bundled cases. **Check answer**, or Ctrl+Enter (⌘+Enter on a Mac) in any field, runs the check. **Clear all** empties the fields. Every control works with the keyboard, and the focused control is outlined.

The results start with a summary line: the overall verdict, the count of each verdict and the number of possible omissions. Then come two separate lists. **Claims** shows each claim with its verdict badge, the share of its key terms found, the evidence sentence and the reason, and names the sentences with nothing to check. **Possible omissions** shows each listed reference sentence with a kind badge (Not addressed, Partly used or Number left out) and the reason, says "None found" when there is nothing to list, and notes when no question was given. An empty field, a reference with no sentences or text over a limit gets a message next to the field. While a check runs the button reads "Checking…", and if the server is stopped the page says it lost contact.

`python ui.py --port 8080` uses another port (`--port 0` picks a free one). Ctrl+C in the terminal stops the server.

## Put it live for free

GitHub Pages does not run a Python server. The live version uses the same `grounded.py` in the browser through Pyodide, so it needs no paid backend or API key. On the first check, the browser downloads the pinned Pyodide runtime from jsDelivr and the checker file from this repository. The reference, answer and question stay in the browser; they are not sent to GitHub Pages or jsDelivr. The first check can take a little longer while Python starts. An internet connection and access to jsDelivr are needed for that first runtime download.

After pushing the repository to GitHub, make it public, then open **Settings → Pages** and choose **Deploy from a branch**, your default branch, and **/(root)**. The root `index.html` opens the app in `static/`. GitHub will show the site address in Pages settings. Before publishing, test the static version locally with `python -m http.server 8765` from the project folder, then open <http://127.0.0.1:8765/> and run an example. This checks the same static path Pages uses, including the browser-runtime fallback.

The local `python ui.py` version is still available and uses the local Python server. Both the local page and the live page call the same `grounded.py` checker.

The server is [`ui.py`](ui.py), built on the standard library's `http.server`, and the page is in [`static/`](static/). Text you paste or open stays on your computer:

- The server listens on 127.0.0.1, so other computers cannot reach it. It refuses requests addressed to another host name or sent by another site's page.
- A chosen file is read by the page itself, in the browser. It is not uploaded anywhere; its text goes to the local server, with the other fields, when you check an answer.
- The page's Content-Security-Policy lets it load only its own script, style sheet and icon, and talk only to this server. It loads no fonts, scripts or anything else from the internet.
- The text is checked in the server process and not stored. The terminal shows one line per request, without the text (and a traceback if the checker fails).

The page accepts up to 200,000 characters of reference, 20,000 of answer and 2,000 of question. At those sizes a check takes a few seconds; the command line has no limit.

## Run the tests

From the project folder:

```
python -m unittest -v
```

There are 67 tests in five files. A passing run ends with `OK`.

- [`tests/test_examples.py`](tests/test_examples.py) runs the examples, as the brief asks. `test_every_example_gets_its_expected_verdicts` runs every case in `examples/` with its question and compares each claim's verdict, the overall verdict, the sentences not checked and the possible omissions with the case file. It also checks that the required cases show what their names say: `supported` has only supported claims, `unsupported` only unsupported ones, `mixed` at least one of each, and `omission` only supported claims and at least one omission. `test_readme_command_prints_the_output_shown_in_the_readme` runs the command above and checks that its output is exactly the sample shown here. The other tests pin rules from [How it works](#how-it-works) and the wrong verdicts listed under [Known limitation](#known-limitation).
- [`tests/test_rules.py`](tests/test_rules.py) has the regression tests: at least one for each check below, plus the thresholds, sentence splitting and slow input. Each pairs answers that an earlier version got wrong (mostly false claims called `supported`, including several that reverse who does or pays for something) with similar claims that must keep their verdict, so a check that raises false alarms is caught too.
- [`tests/test_omissions.py`](tests/test_omissions.py) covers [possible omissions](#possible-omissions): a genuine omission, a fact the answer states, a policy fact unrelated to the question, the three kinds, checking without a question, that the question is context only, a reference sentence with nothing in it ("Yes.") and a sentence the reference repeats.
- [`tests/test_cli.py`](tests/test_cli.py) covers the command line: JSON output, answer files, `--question`, and the message and exit code for bad input.
- [`tests/test_ui.py`](tests/test_ui.py) starts the web server on a free port and checks the page (its question field, file chooser and icon), the API's answers for normal, empty and oversized input with and without a question, the examples it serves, that the limits stated on the page are the server's, that requests from other hosts or sites are refused, and that every response carries the security headers.

## Verdicts

A claim is one sentence of the answer. Bullets, `;`-separated parts and facts joined by ", and" or "but" count separately, when each part has words of its own. *Coverage* is the share of a claim's key terms found in one reference sentence, with rare terms counting more (see [How it works](#how-it-works)). The checker compares each claim with its best-covering sentence:

| Verdict | When |
|---|---|
| `supported` | The sentence covers at least 75% of the claim, and no check finds a difference. |
| `contradicted` | The sentence covers at least 40% of the claim, and either states a different number or date of the same kind (`24 hours` against `5-7 business days`), or differs on exactly one point that reverses the claim (see the checks below). |
| `unsupported` | No sentence covers 40% of the claim, or the best one lacks a number that the claim states. |
| `uncertain` | 40% to 75% coverage with no difference found, or differences the checker cannot settle. A person should look. |

The whole answer is `grounded` if every claim is supported, `not grounded` if none is, and `partially grounded` otherwise (`nothing to check` if it has no claims). Sentences with nothing to check ("Yes.", questions, "Hope this helps!") are listed as not checked. A tag question ("Gift cards can be returned, right?") is checked as the statement it contains.

## How it works

1. **Split.** The answer is split into claims as above, and the reference into sentences, with Markdown headings and lines such as `---` skipped. A sentence ends at a full stop, question mark or exclamation mark followed by a space and a capital letter, a digit or a currency sign (not after abbreviations such as "Dr." or "e.g."), at a blank line or at a bullet. In the reference, a line break also ends a sentence unless the next line starts with a lowercase letter (a hard-wrapped line), so a reference with one fact per line, a list or a table works without full stops. In the answer, other line breaks are joined, because a claim cut in two leaves fragments that are easier to match. A reference sentence that contains `;`, "but" or ", and" is also compared clause by clause. That way "X, but not Y" can support a claim about X without a negation clash.
2. **Reduce to key terms.** Lowercase the text, expand contractions (`can't` → `can not`), drop stopwords, and strip suffixes so `returned`, `returns` and `return` match. Numbers are read separately, with their units. Number words count as numbers ("three guests" is "3 guests"), but "one" only as a count, not in "no one" or "one of". `two weeks` equals `14 days` and `24 hours` (or `24 hrs`) equals `1 day`; months and years are compared only with each other, because a month is 28 to 31 days. Each currency is a kind of its own: `$`, `€`, `£` or `₹` before or after the number (`US$` counts as `$`), the words (dollars, euros, pounds, rupees) or the codes USD, EUR, GBP and INR. `5-7`, "between 5 and 7" and "$5 to $7" are ranges, and business days are kept apart from calendar days. Dates ("January 31", "15th of November"), periods ("between November 15 and December 31") and month names ("in December") are compared as dates. A date or a whole month inside a period matches it ("in July" against "between June 1 and August 31"); a period with another end date inside it is a doubt, and one that starts or ends outside it is a different date. The word before a number sets a limit: "within", "by", "up to" and "at most" against "after", "more than" and "at least". "About", "around", "approximately" and "roughly" mark a rough value.
3. **Find the best sentence.** Terms are weighted by inverse document frequency over the reference sentences. Matching a rare term ("restocking") counts for more than matching a common one ("return"). A word the reference never uses gets the highest weight, so a claim that brings in something new ("store credit") loses coverage fast. On a tie, the checker prefers the sentence that states more of the claim's numbers, then the most specific one (the fewest terms the claim does not use), then one that agrees on numbers and negation, then the shortest.
4. **Check what word overlap misses.** Each check compares the claim with that sentence and reports either a *flip*, a difference that reverses the claim, or a *doubt*, a difference it cannot settle. A different number or date makes the claim `contradicted`, except in the two number doubts of the table below. Otherwise a single flip makes it `contradicted`, and a doubt, or more than one flip, makes it `uncertain`. Two flips may cancel out: "We don't pay for return shipping" against "Customers pay for return shipping" differs in negation and in who pays, and together the two roughly agree.

| Check | Looks for | Answer / reference | Result |
|---|---|---|---|
| Numbers and dates | A different value of the same kind | "within 24 hours" / "within 5-7 business days" | `contradicted` |
| | A value inside a range, business against calendar days, months against days | "within 5 business days" / "within 5-7 business days" | `uncertain` |
| | A limit the reference value meets, or a rough value within 10% | "less than $10", "about $7" / "$6.95" | `uncertain` |
| | A second value, when the claim also states the sentence's value | "within 15 days and other items within 30 days" / "within 15 days" | `uncertain` |
| Limit | The same value with the opposite limit | "after 30 days" / "within 30 days" | `contradicted` |
| Negation | One side negated, on a word both use | "Gift cards can be returned" / "Gift cards … cannot be returned" | `contradicted` |
| | One side negated, on a word only one uses | "We don't charge for exchanges" / "Exchanges … are free" | `uncertain` |
| Who | Another side does or pays for it | "We pay for return shipping" / "Customers pay for return shipping" | `contradicted` |
| Opposite | The same word with `un-` or `non-`, or a pair from a short list | "Unopened electronics" / "Opened electronics"; "added to the refund" / "deducted from the refund" | `contradicted` |
| Order | Before against after the same event | "before we receive" / "after we receive" | `contradicted` |
| Scope | "All", "every", "no" or "only" against a narrower sentence | "All items" / "Most items" | `uncertain` |
| Qualifier | A different or missing word before a shared term | "Standard members" / "Annual members" | `uncertain` |
| Restriction | A phrase that limits the sentence, which the claim leaves out | "The product is free" / "The product is free for students" | `uncertain` |
| Word order | Neighbouring roles swapped, or the two ends of a clause swapped around the same words (after "by" the ends are read the other way round, so the passive voice is not a swap) | "Bob owes Alice" / "Alice owes Bob"; "Bob sold the car to Alice" / "Alice sold the car to Bob" | `uncertain` |
| Exception | A claim about the case the sentence excludes | "Customers pay for return shipping for damaged items" / "… unless the item arrived damaged or defective" | `uncertain` |

Negation words ("not", "no", "never", "without", …) are counted per clause. Two in the same clause cancel out, so "you can't return it without a receipt" states a requirement, and so does "can't be returned unless unused". A negation inside a leading condition ("If you're not happy with it, you can return it") does not negate the claim. A new clause starts at a semicolon, colon or full stop, at "but" or "nor", after an interjected "no," ("Unfortunately no, …"), and at "and" or "or" when a comma comes before it or a new clause clearly starts after it ("and you can't", "and neither can"). So "X can't be returned, and Y can't be exchanged" is negated.

The who check knows the two parties of a policy: the business ("we", "us", "our") and the person it addresses ("you", "your", "customers", "buyers"). It also knows nouns that name a side in other kinds of document: members, guests, employees, users, clients, tenants, students, passengers, subscribers, shoppers, visitors, travellers, cardholders, renters, residents, patients, applicants and participants on the one side; company, store, shop, seller, retailer, merchant, landlord, manager, employer, supervisor, staff and management on the other. The party doing something is the one after "by" ("is paid by us", "approved by the manager"), or else the first of "we", "you", "customers" or a plural noun ("members pay", "managers approve") in that part of the sentence, or a singular noun right before a verb ("the company pays", "the landlord must repair"). The verbs it knows are the modal and auxiliary verbs and pay, cover, provide, reimburse, bear, handle, arrange, approve, submit, send, give, receive, collect, deliver, replace, maintain, keep, hold, own, owe, decide, choose, bring, carry, inspect, notify, inform, agree, accept, reject, require, reserve, retain, waive, absorb, repair, process and issue; verbs that are also common nouns after such a word ("store returns", "guest passes") are left out. A singular noun elsewhere names no actor, because it is usually a modifier ("the member card", "store credit"), and neither does a possessive ("employees' costs", "the landlord's agent"). A noun still counts as a side when the claim names only the other one: "You repair the elevator" is contradicted by "The building manager repairs the elevator".

The opposite pairs are added/deducted, increase/decrease, include/exclude, accept/reject, allowed/prohibited, required/optional, mandatory/optional and maximum/minimum. The restriction check reads "only", "if", "when", "whenever", "provided", "as long as", "during", and "for" followed by a bare noun phrase ("for students", "for damaged or defective items"); "for a full refund", "for all returns", "for up to 7 days" and "for free" are not restrictions. It fires only when every key term of the claim is in the sentence and none of the phrase's terms is in the claim.

Everything is in [`grounded.py`](grounded.py): one file of about 1,450 lines (about 1,000 without comments, docstrings and blank lines), command line included. Each check is a short function (`_check_who`, `_check_scope`, …) with an example in its docstring.

## Possible omissions

Flagging important facts that the answer leaves out was an optional goal of the brief. After the claims are judged, the checker looks at the reference from the other direction and lists sentences the answer may have left out, in three kinds. Each comes with the exact reference sentence and a short reason.

- **Not addressed**: a sentence that no claim was compared with, which shares *rare* key terms with the question or the answer, so that it is about the same things, while the answer states under 75% of its key terms. Two shared rare terms are needed, or one that carries at least half of the sentence's weight. A term is rare when it appears in few reference sentences: at most 3 of the policy's 17 (the limit is the natural log of the sentence count, rounded). In the `omission` example, the question says the tablet was opened and the answer talks about electronics, so "Opened electronics are accepted, but they are subject to a 15% restocking fee." is listed; the gift-card and exchange rules are not, because nothing in the question or the answer shares a rare word with them.
- **Partly used**: a claim matched one clause of the sentence, and the answer states under 40% of the key terms of another clause, or of the sentence's "unless" exception. "Opened electronics are accepted." is supported by the first clause of the sentence above and leaves out the restocking fee.
- **Number left out**: the sentence was the evidence for a supported claim (or a well-matched uncertain one), it states a number or date, and the answer gives no number of that kind that matches it. "Refunds are processed after we receive the returned item." leaves out "5-7 business days".

The question is context: its key terms count as topic words for the first kind, and nothing in it is checked, so a wrong statement in the question changes no verdict. Without a question, relevance comes from the answer alone, and the page and the command line say so.

What this can and cannot establish:

- It finds relevance by shared words, so a relevant sentence written in other words is not found. A question about a "dog" does not find a sentence about "pets", and a sentence whose only shared words are common ones ("return", "item") is not listed. When nothing qualifies, the result says "none found" rather than guess.
- Every item is a *possible* omission, kept separate from the verdicts. The sentence may be relevant but unimportant for the question, and a person has to decide. In an informal check on 270 single-sentence answers that I wrote for three documents (not included here), checked without a question, 50 got at least one possible omission; most were "not addressed" sentences on the same subject, such as the rule for damaged items next to an answer about return shipping.
- Claims that are contradicted or weakly matched get no "partly used" or "number left out" note: their verdict already says what is wrong.

## Examples

[`examples/policy.md`](examples/policy.md) is a short returns policy for a fictional online store. Each case file holds the path of the reference, the customer's question (context for the omission check; the checker does not fact-check it), the assistant's answer, the expected verdict for every claim and the expected possible omissions.

| Case | The answer | Expected result |
|---|---|---|
| [`supported`](examples/supported.json) | Unopened lamp: return window, condition, receipt, refund timing and method, lightly reworded | 5 of 5 supported, no omissions |
| [`unsupported`](examples/unsupported.json) | Invents a price-matching policy that the document never mentions | 4 of 4 unsupported |
| [`mixed`](examples/mixed.json) | Opened headphones: correct window and fee, wrong refund time, invented in-store returns, and a "free" return label | 2 supported, 1 contradicted, 1 unsupported, 1 uncertain |
| [`contradicted`](examples/contradicted.json) (stretch) | Says gift cards and shipping charges are refundable, and gives electronics 30 days instead of 15 | 3 of 3 contradicted |
| [`off_topic`](examples/off_topic.json) (stretch) | Answers a returns question with headphone specifications | 3 of 3 unsupported |
| [`omission`](examples/omission.json) (stretch) | Opened tablet: window, receipt and refund method all right, nothing about the restocking fee | 3 of 3 supported, 1 possible omission |

The "free" label in `mixed` is a case that word overlap cannot settle. The claim is false (the label costs $6.95), but the words don't show it, because "free" and "$6.95" share no terms. The checker returns `uncertain` and points at the sentence with the price.

## Assumptions

- The reference is the only source of truth. A claim that is true in the real world but missing from the reference is `unsupported`.
- One sentence states one fact. A claim that combines facts from two reference sentences is compared with only the closer one, so it can come out `uncertain` or `unsupported`.
- The text is English, plain or Markdown, with English number formats (`1,000.50`, not `1.000,50`).
- The reference is a policy or similar text between a business and the person it addresses, or between two sides named by the nouns listed above. A side named in other words ("the finance team") is compared as ordinary words, so the who check does not cover it.
- I picked the thresholds (0.75 and 0.40) by hand. Every example claim's coverage is at least 0.12 away from the cut-off that decides its verdict (0.40 for contradicted and unsupported claims, 0.75 for supported ones, both for uncertain ones), so small changes to the thresholds don't flip their verdicts. The checks were developed against hand-written test claims, not answers from a real assistant, so their error rates on real answers are unknown.

## Known limitation

The checker compares words, not meaning. The worst case is a false claim marked `supported`: the claim says the opposite with the same words.

```
python grounded.py --reference examples/policy.md --answer "A prepaid return label costs $6.95, which is refunded."
```

This comes out `supported`, with the evidence "A prepaid return label costs $6.95, which is deducted from the refund." and the reason `all key terms found; no check found a difference`. Every word of the claim is in the sentence ("refunded" and "refund" share a stem), and nothing tells the checker that "deducted from the refund" is the opposite of "refunded". The list of opposite pairs catches "added" against "deducted", but a list cannot be complete.

That case and two more are pinned in the tests at their current, wrong verdicts:

| The answer says | The reference says | Checker | Should be | Why |
|---|---|---|---|---|
| "A prepaid return label costs $6.95, which is refunded." | "… which is deducted from the refund." | `supported` | `contradicted` | Opposites outside the list look like any other words (above). |
| "Your money goes back to the card you paid with." | "Refunds are issued to the original payment method." | `unsupported` | `supported` | A paraphrase. The reference never says "money", and "card" and "pay" appear only in unrelated rules (gift cards, return shipping). |
| "You repair the elevator." | "The caretaker repairs the elevator and the main door." | `supported` | `contradicted` | The who check knows "manager" and "landlord" but not "caretaker", so nothing names the other side. |

Other limitations, all from the same cause:

- `uncertain` is common. When a check sees a difference it cannot settle, it says so instead of guessing, so true paraphrases such as "We don't charge for exchanges of a different size." come out `uncertain`, not `supported`. So do true claims that are less exact than the reference ("costs less than $10" against "$6.95", "Annual members cannot cancel." against "… during the first 3 months"), and false ones that pair a right number with a wrong one ("within 15 days and other items within 45 days"). A person has to read those.
- Words match only by spelling, after suffixes are stripped. Paraphrases and synonyms are not recognised ("money" is not "payment"), and a word is never compared with a number: against "A prepaid return label costs $6.95", "Return labels are free" is `uncertain`, not `contradicted`.
- "Must", "may" and "can" are stopwords, so an obligation reads like a permission: "Electronics can be returned within 15 days of delivery." is `supported` against "Electronics must be returned within 15 days of delivery."
- Each claim is compared with one sentence, the one that shares the most of its weighted terms. When a claim shares rarer words with another sentence, it is compared with the wrong one: "We do not accept electronics returns after 15 days." is matched to "Opened electronics are accepted, but they are subject to a 15% restocking fee." and comes out `contradicted`, although the policy gives electronics 15 days.
- The checks are word lists and patterns, with gaps. The who check knows only the words listed above (the "caretaker" case in the table). The restriction check sees only phrases that start with one of its words, not a relative clause ("items that arrived damaged"), and not a phrase that shares a word with the claim ("for orders over $50" against "for orders"). The scope check knows a fixed list of words. The word-order check sees neighbouring terms or the two ends of a clause, not other rearrangements. Pronouns are not resolved, which is why a reference clause that starts with "they" or "it" is not compared on its own.
- Numbers are compared with their limit word, but not with the event they count from: "Electronics must be returned 15 days before delivery." is `supported` against "within 15 days of delivery". Months and years are not converted to days: against "within 30 days", "within a month" is `uncertain`. A number without a unit does not match one with a unit ("at least 16" against "at least 16 years old" is `unsupported`), and counts are compared only for an exact match, so "three guests" against "one guest" is `unsupported`, not `contradicted`.
- In a hard-wrapped reference, a line that does not start with a lowercase letter starts a new sentence. With "Electronics must be returned within" on one line and "15 days of delivery." on the next, a claim that repeats the sentence word for word comes out `unsupported`: its best match is the first line, which does not mention "15 days". I accepted that, because joining such lines would merge separate facts in a list without full stops, and that can make a false claim `supported`. A list whose lines start with a lowercase letter is still joined, with that risk.
- Time grows with the length of the reference times the number of claims. A 200,000-character reference with a 20,000-character answer and a question takes a few seconds; a reference of about 850,000 characters with an answer of about 175,000 characters took 91 seconds. That is why the web page limits input size.

## What I would improve next

Add an optional entailment check as a second opinion. A small local NLI (natural language inference) model, free and with no API key, would read each claim with its three best-matching reference sentences and say whether any of them entails or contradicts it, and read each unused reference sentence with the question to say whether it answers it. It targets the failures that no word list fixes: opposites outside the list, paraphrases, roles rearranged in other ways, the many claims left `uncertain`, and omissions written in other words than the question. The current checks would stay as guards for numbers, dates and parties, and the standard-library checker would stay the default when the model is not installed. Before relying on it, I would label a few hundred claims from real assistant answers and compare both versions on them, because the current checks rest on claims I wrote myself.

## Files

```
index.html               GitHub Pages entry point
grounded.py              the checker and its command line
ui.py                    the local web page's server
static/                  the page, script, style sheet, icon and static examples manifest
examples/policy.md       the reference document (a fictional store's returns policy)
examples/*.json          example cases with expected verdicts and omissions
tests/test_examples.py   the examples, the README sample and the pinned limitations
tests/test_rules.py      a regression test for each check
tests/test_omissions.py  the possible-omissions check
tests/test_cli.py        the command line
tests/test_ui.py         the web page's server
```
