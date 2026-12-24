"use strict";

// Renders the checker's JSON (Report.to_dict() in grounded.py). All text from
// the reference and the answer goes into the page with textContent, never as HTML.

const VERDICTS = ["supported", "contradicted", "unsupported", "uncertain"];
const OVERALL = {
  "grounded": "Grounded",
  "partially grounded": "Partially grounded",
  "not grounded": "Not grounded",
  "nothing to check": "Nothing to check",
};

const $ = (id) => document.getElementById(id);
const form = $("form");
const reference = $("reference");
const answer = $("answer");
const checkButton = $("check");
const results = $("results");
const exampleMenu = $("example");
const question = $("question");
let examples = [];

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function capitalize(word) {
  return word.charAt(0).toUpperCase() + word.slice(1);
}

function setFieldError(field, message) {
  const error = $(field.id + "-error");
  error.textContent = message || "";
  error.hidden = !message;
  if (message) field.setAttribute("aria-invalid", "true");
  else field.removeAttribute("aria-invalid");
}

function showMessage(kind, title, detail) {
  const box = el("div", "message message-" + kind);
  if (kind === "error") box.setAttribute("role", "alert");
  box.append(el("p", "message-title", title));
  if (detail) box.append(el("p", "message-detail", detail));
  results.replaceChildren(box);
}

function renderReport(report) {
  const summary = el("div", "summary summary-" + report.verdict.replace(/ /g, "-"));
  summary.append(el("p", "overall", OVERALL[report.verdict] || report.verdict));
  const counts = el("ul", "counts");
  for (const verdict of VERDICTS) {
    const n = report.counts[verdict];
    if (!n) continue;
    const item = el("li");
    item.append(el("span", "dot " + verdict), document.createTextNode(`${n} ${verdict}`));
    counts.append(item);
  }
  if (counts.children.length) summary.append(counts);

  const list = el("ol", "claims");
  report.claims.forEach((claim) => {
    const item = el("li", "claim claim-" + claim.verdict);
    const head = el("div", "claim-head");
    head.append(el("span", "badge " + claim.verdict, capitalize(claim.verdict)));
    head.append(el("span", "coverage", `${Math.round(claim.coverage * 100)}% of key terms found`));
    item.append(head, el("p", "claim-text", claim.claim));

    const details = el("dl", "claim-details");
    details.append(el("dt", "", "Evidence"));
    const evidence = el("dd");
    if (claim.evidence) evidence.append(el("q", "evidence", claim.evidence));
    else evidence.append(el("span", "none", "No reference sentence covers this claim."));
    details.append(evidence, el("dt", "", "Why"), el("dd", "reason", claim.reason));
    item.append(details);
    list.append(item);
  });

  const parts = [summary];
  if (report.claims.length) parts.push(list);
  else parts.push(el("p", "none", "The answer has no claims to check."));
  if (report.skipped.length) {
    const skipped = el("div", "skipped");
    skipped.append(el("h3", "", "Not checked"));
    skipped.append(el("p", "", "Nothing factual to check in: " +
      report.skipped.map((s) => `\u201c${s}\u201d`).join(", ")));
    parts.push(skipped);
  }
  results.replaceChildren(...parts);
}

let latestCheck = 0;  // only the newest check may show its result

async function runCheck() {
  const missingReference = !reference.value.trim();
  const missingAnswer = !answer.value.trim();
  setFieldError(reference, missingReference ? "Paste the reference text to check against." : "");
  setFieldError(answer, missingAnswer ? "Paste the answer to check." : "");
  if (missingReference || missingAnswer) {
    (missingReference ? reference : answer).focus();
    showMessage("error", "Both fields are needed.", "Paste a reference and an answer, then check again.");
    return;
  }

  const thisCheck = ++latestCheck;
  checkButton.disabled = true;
  checkButton.textContent = "Checking\u2026";
  results.setAttribute("aria-busy", "true");
  showMessage("loading", "Checking\u2026");
  try {
    const response = await fetch("/api/check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reference: reference.value, answer: answer.value }),
    });
    let data = null;
    try {
      data = await response.json();
    } catch (err) {
      data = null;
    }
    if (thisCheck !== latestCheck) return;  // a newer check replaced this one
    if (!response.ok || !data) {
      const message = (data && data.error) || `The server answered with status ${response.status}.`;
      const field = data && ["reference", "answer"].includes(data.field) ? $(data.field) : null;
      if (field) {
        setFieldError(field, message);
        field.focus();
      }
      showMessage("error", "Could not check this text.", message);
      return;
    }
    renderReport(data);
  } catch (err) {
    if (thisCheck !== latestCheck) return;
    showMessage("error", "Could not reach the checker.",
      "The page lost contact with the local server. Is ui.py still running in a terminal?");
  } finally {
    if (thisCheck === latestCheck) {
      checkButton.disabled = false;
      checkButton.textContent = "Check answer";
      results.removeAttribute("aria-busy");
    }
  }
}

async function loadExamples() {
  try {
    const response = await fetch("/api/examples");
    if (!response.ok) return;
    examples = await response.json();
  } catch (err) {
    return;  // the menu stays disabled; the rest of the page works
  }
  for (const [i, example] of examples.entries()) {
    const option = el("option", "", capitalize(example.name.replace(/_/g, " ")));
    option.value = String(i);
    exampleMenu.append(option);
  }
  exampleMenu.disabled = examples.length === 0;
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  runCheck();
});

form.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    runCheck();
  }
});

for (const field of [reference, answer]) {
  field.addEventListener("input", () => setFieldError(field, ""));
}

exampleMenu.addEventListener("change", () => {
  const example = examples[Number(exampleMenu.value)];
  exampleMenu.value = "";
  if (!example) return;
  reference.value = example.reference;
  answer.value = example.answer;
  setFieldError(reference, "");
  setFieldError(answer, "");
  question.textContent = example.question
    ? `The question this answer replies to (context only, not checked): ${example.question}` : "";
  question.hidden = !example.question;
  showMessage("empty", `Loaded the \u201c${example.name.replace(/_/g, " ")}\u201d example.`,
    "Choose Check answer to see the verdicts.");
  checkButton.focus();
});

$("clear").addEventListener("click", () => {
  reference.value = "";
  answer.value = "";
  setFieldError(reference, "");
  setFieldError(answer, "");
  question.hidden = true;
  showMessage("empty", "Cleared.", "Paste a reference and an answer, then choose Check answer.");
  reference.focus();
});

if (/Mac|iPhone|iPad/.test(navigator.platform)) $("shortcut").textContent = "\u2318+Enter";
loadExamples();
