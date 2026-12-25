"use strict";

// The page for grounded.check, served by ui.py. It renders the checker's JSON
// (Report.to_dict() in grounded.py). All text from the reference, the answer,
// the question and any file goes into the page with textContent, never as
// HTML. A file chosen with "Choose file" is read here, in the browser; its
// text is sent only to the local server, with the rest of the form, when you
// check an answer.

const LIMITS = { reference: 200000, answer: 20000, question: 2000 };  // the same as LIMITS in ui.py
const FILE_TYPES = [".txt", ".md", ".markdown", ".text"];
const MAX_FILE_BYTES = 1000000;  // read no more than this before counting characters
const VERDICTS = ["supported", "contradicted", "unsupported", "uncertain"];
const OVERALL = {
  "grounded": "Grounded",
  "partially grounded": "Partially grounded",
  "not grounded": "Not grounded",
  "nothing to check": "Nothing to check",
};
const KINDS = {  // kinds of possible omission, as grounded.py names them
  "not addressed": "Not addressed",
  "partly used": "Partly used",
  "number left out": "Number left out",
};

const $ = (id) => document.getElementById(id);
const form = $("form");
const reference = $("reference");
const answer = $("answer");
const question = $("question");
const checkButton = $("check");
const results = $("results");
const exampleMenu = $("example");
const fileInput = $("file");
const sourceName = $("source-name");
let examples = { references: [], cases: [] };
let source = null;  // what the reference text was loaded from, or null for pasted text
let sourceEdited = false;
let browserOnly = false;  // true on a static host such as GitHub Pages
let browserPythonPromise = null;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function capitalize(word) {
  return word.charAt(0).toUpperCase() + word.slice(1);
}

function count(n, noun) {
  return `${n.toLocaleString("en-US")} ${noun}${n === 1 ? "" : "s"}`;
}

function formatSize(bytes) {
  return bytes < 1024 ? `${bytes} bytes` : `${(bytes / 1024).toFixed(bytes < 10240 ? 1 : 0)} KB`;
}

function setFieldError(field, message) {
  const error = $(field.id + "-error");
  error.textContent = message || "";
  error.hidden = !message;
  if (message) field.setAttribute("aria-invalid", "true");
  else field.removeAttribute("aria-invalid");
}

function clearErrors() {
  for (const field of [reference, answer, question]) setFieldError(field, "");
}

function showMessage(kind, title, detail) {
  const box = el("div", "message message-" + kind);
  if (kind === "error") box.setAttribute("role", "alert");
  box.append(el("p", "message-title", title));
  if (detail) box.append(el("p", "message-detail", detail));
  results.replaceChildren(box);
}

// ---- the reference's source -------------------------------------------------

function showSource() {
  if (!reference.value.trim()) sourceName.textContent = "nothing yet";
  else if (!source) sourceName.textContent = "pasted text";
  else sourceName.textContent = source + (sourceEdited ? ", edited here" : "");
}

function setReference(text, from) {
  dropPendingCheck();  // a check started on the previous text must not show its result
  reference.value = text;
  source = from;
  sourceEdited = false;
  setFieldError(reference, "");
  showSource();
}

function loadBundled(doc) {
  setReference(doc.text, `${doc.name} (bundled example reference)`);
  showMessage("empty", `Loaded ${doc.name} as the reference.`,
    "Review or edit it, add the answer to check, then choose Check answer.");
  (answer.value.trim() ? checkButton : answer).focus();
}

async function loadFile(file) {
  const dot = file.name.lastIndexOf(".");
  const extension = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
  const fail = (message) => {
    setFieldError(reference, message);
    $("choose-file").focus();
  };
  if (!FILE_TYPES.includes(extension)) {
    return fail(`Choose a plain-text (.txt) or Markdown (.md) file. \u201c${file.name}\u201d is not one.`);
  }
  if (file.size === 0) return fail(`\u201c${file.name}\u201d is empty.`);
  if (file.size > MAX_FILE_BYTES) {
    return fail(`\u201c${file.name}\u201d is ${formatSize(file.size)}; the page accepts up to ` +
      `${count(LIMITS.reference, "character")} of reference. The command line has no limit.`);
  }
  let bytes;
  try {
    bytes = await file.arrayBuffer();
  } catch (err) {
    return fail(`\u201c${file.name}\u201d could not be read. Choose it again.`);
  }
  let text;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch (err) {
    return fail(`\u201c${file.name}\u201d is not UTF-8 text. Save it as UTF-8 and choose it again.`);
  }
  if (text.charCodeAt(0) === 0xFEFF) text = text.slice(1);  // a byte-order mark, as Windows Notepad writes
  if (!text.trim()) return fail(`\u201c${file.name}\u201d contains no text.`);
  if (text.length > LIMITS.reference) {
    return fail(`\u201c${file.name}\u201d has ${count(text.length, "character")}; the page accepts up to ` +
      `${count(LIMITS.reference, "character")}. The command line has no limit.`);
  }
  setReference(text, `${file.name} (local file, ${formatSize(file.size)})`);
  showMessage("empty", `Loaded \u201c${file.name}\u201d as the reference.`,
    "The file was read by this page and stays on this computer. Review or edit the text, add the answer, " +
    "then choose Check answer.");
  (answer.value.trim() ? checkButton : answer).focus();
}

// ---- rendering a report ---------------------------------------------------

function renderSummary(report) {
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
  if (report.claims.length) {
    const item = el("li");
    item.append(el("span", "dot omission"), document.createTextNode(count(report.omissions.length, "possible omission")));
    counts.append(item);
  }
  if (counts.children.length) summary.append(counts);
  return summary;
}

function renderClaims(report) {
  const section = el("section", "result-section claims-section");
  section.setAttribute("aria-labelledby", "claims-title");
  const title = el("h3", "", "Claims");
  title.id = "claims-title";
  title.append(el("span", "section-count", String(report.claims.length)));
  section.append(title);
  if (!report.claims.length) {
    section.append(el("p", "none", "The answer has no claims to check."));
  }
  const list = el("ol", "claims");
  for (const claim of report.claims) {
    const item = el("li", "claim claim-" + claim.verdict);
    const head = el("div", "claim-head");
    head.append(el("span", "badge " + claim.verdict, capitalize(claim.verdict)));
    head.append(el("span", "coverage", `${Math.round(claim.coverage * 100)}% of key terms found`));
    item.append(head, el("p", "claim-text", claim.claim));

    const details = el("dl", "details");
    details.append(el("dt", "", "Evidence"));
    const evidence = el("dd");
    if (claim.evidence) evidence.append(el("q", "evidence", claim.evidence));
    else evidence.append(el("span", "none", "No reference sentence covers this claim."));
    details.append(evidence, el("dt", "", "Why"), el("dd", "reason", claim.reason));
    item.append(details);
    list.append(item);
  }
  if (report.claims.length) section.append(list);
  if (report.skipped.length) {
    const skipped = el("p", "skipped");
    skipped.append(el("strong", "", "Not checked: "), document.createTextNode("nothing factual to check in " +
      report.skipped.map((s) => `\u201c${s}\u201d`).join(", ") + "."));
    section.append(skipped);
  }
  return section;
}

function renderOmissions(report, hadQuestion) {
  const section = el("section", "result-section omissions-section");
  section.setAttribute("aria-labelledby", "omissions-title");
  const title = el("h3", "", "Possible omissions");
  title.id = "omissions-title";
  title.append(el("span", "section-count", String(report.omissions.length)));
  section.append(title);
  section.append(el("p", "section-note", "Reference sentences about the same things as the question or the answer " +
    "that the answer does not state. Found by shared words, so a person has to decide whether each one matters."));
  if (!report.claims.length) {
    section.append(el("p", "none", "Nothing to compare: the answer has no claims."));
    return section;
  }
  if (!report.omissions.length) {
    section.append(el("p", "none", "None found. A sentence is listed only when it shares rare words with the " +
      "question or the answer, so a relevant sentence in other words is not found."));
  }
  const list = el("ul", "omissions");
  for (const omission of report.omissions) {
    const item = el("li", "omission");
    const head = el("div", "claim-head");
    head.append(el("span", "badge omission", KINDS[omission.kind] || capitalize(omission.kind)));
    item.append(head);
    const details = el("dl", "details");
    const sentence = el("dd");
    sentence.append(el("q", "evidence", omission.sentence));
    details.append(el("dt", "", "Reference"), sentence, el("dt", "", "Why"), el("dd", "reason", omission.reason));
    item.append(details);
    list.append(item);
  }
  if (report.omissions.length) section.append(list);
  if (!hadQuestion) {
    section.append(el("p", "section-note", "No question was given, so relevance was judged from the answer alone. " +
      "Add the question to find sentences that answer it but that the answer leaves out."));
  }
  return section;
}

function renderReport(report, hadQuestion) {
  results.replaceChildren(renderSummary(report), renderClaims(report), renderOmissions(report, hadQuestion));
}

// ---- checking -------------------------------------------------------------

let latestCheck = 0;  // only the newest check may show its result

function dropPendingCheck() {
  latestCheck += 1;
  checkButton.disabled = false;
  checkButton.textContent = "Check answer";
  results.removeAttribute("aria-busy");
}

async function runCheck() {
  const missingReference = !reference.value.trim();
  const missingAnswer = !answer.value.trim();
  setFieldError(reference, missingReference ? "Paste the reference text to check against, or load one." : "");
  setFieldError(answer, missingAnswer ? "Paste the answer to check." : "");
  setFieldError(question, "");
  if (missingReference || missingAnswer) {
    (missingReference ? reference : answer).focus();
    showMessage("error", missingReference && missingAnswer ? "A reference and an answer are needed."
      : missingReference ? "The reference is missing." : "The answer is missing.",
    "Fill in the field marked above, then check again.");
    return;
  }

  const thisCheck = ++latestCheck;
  const hadQuestion = question.value.trim() !== "";
  checkButton.disabled = true;
  checkButton.textContent = "Checking\u2026";
  results.setAttribute("aria-busy", "true");
  showMessage("loading", "Checking\u2026", "Comparing each claim with the reference on this computer.");
  try {
    const payload = { reference: reference.value, answer: answer.value, question: question.value };
    const isLocalServer = location.hostname === "127.0.0.1" || location.hostname === "localhost";
    if (browserOnly || !isLocalServer) {
      const data = await checkInBrowser(payload);
      if (thisCheck !== latestCheck) return;
      renderReport(data, hadQuestion);
      return;
    }
    const response = await fetch("/api/check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if ([404, 405, 501].includes(response.status)) {
      browserOnly = true;
      const data = await checkInBrowser(payload);
      if (thisCheck !== latestCheck) return;
      renderReport(data, hadQuestion);
      return;
    }
    let data = null;
    try {
      data = await response.json();
    } catch (err) {
      data = null;
    }
    if (thisCheck !== latestCheck) return;  // a newer check replaced this one
    if (!response.ok || !data) {
      const message = (data && data.error) || `The server answered with status ${response.status}.`;
      const field = data && ["reference", "answer", "question"].includes(data.field) ? $(data.field) : null;
      if (field) {
        setFieldError(field, message);
        field.focus();
      }
      showMessage("error", "Could not check this text.", message);
      return;
    }
    renderReport(data, hadQuestion);
  } catch (err) {
    if (thisCheck !== latestCheck) return;
    showMessage("error", "Could not check this text.", err.message || "The page lost contact with the local checker.");
  } finally {
    if (thisCheck === latestCheck) {
      checkButton.disabled = false;
      checkButton.textContent = "Check answer";
      results.removeAttribute("aria-busy");
    }
  }
}

// ---- static-host fallback -------------------------------------------------

const PYODIDE_VERSION = "314.0.8";
const PYODIDE_BASE = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;

function loadScript(url) {
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = url;
    script.onload = resolve;
    script.onerror = () => reject(new Error("Could not download the browser Python runtime. Check your connection and try again."));
    document.head.append(script);
  });
}

async function loadBrowserPython() {
  if (!browserPythonPromise) {
    browserPythonPromise = (async () => {
      showMessage("loading", "Starting the browser checker…",
        "The first check downloads a free Python runtime. Your reference and answer stay in this browser.");
      if (typeof loadPyodide !== "function") await loadScript(`${PYODIDE_BASE}pyodide.js`);
      const pyodide = await loadPyodide({ indexURL: PYODIDE_BASE });
      const sourceResponse = await fetch(new URL("../grounded.py", document.baseURI));
      if (!sourceResponse.ok) throw new Error("Could not load the checker code from this site.");
      pyodide.FS.writeFile("/grounded.py", new TextEncoder().encode(await sourceResponse.text()));
      await pyodide.runPythonAsync("import sys; sys.path.insert(0, '/'); import grounded");
      return pyodide;
    })();
  }
  try {
    return await browserPythonPromise;
  } catch (err) {
    browserPythonPromise = null;  // let the user retry after a network or load error
    throw err;
  }
}

async function checkInBrowser(payload) {
  const pyodide = await loadBrowserPython();
  pyodide.globals.set("reference_text", payload.reference);
  pyodide.globals.set("answer_text", payload.answer);
  pyodide.globals.set("question_text", payload.question);
  try {
    const json = await pyodide.runPythonAsync(
      "import json; json.dumps(grounded.check(reference_text, answer_text, question_text).to_dict(), ensure_ascii=False)");
    return JSON.parse(json);
  } catch (err) {
    if (String(err).includes("reference text contains no sentences")) {
      throw new Error("The reference has no sentences to check. Paste policy text, not just headings.");
    }
    throw new Error("The browser checker could not process this text. Try a shorter reference or answer.");
  }
}

// ---- the bundled references and examples ----------------------------------

async function loadExamples() {
  try {
    const isLocalServer = location.hostname === "127.0.0.1" || location.hostname === "localhost";
    if (!isLocalServer) {
      browserOnly = true;
      const staticResponse = await fetch(new URL("examples.json", document.baseURI));
      if (!staticResponse.ok) return;
      examples = await staticResponse.json();
    } else {
      const response = await fetch("/api/examples");
      if (!response.ok) {
        if (response.status !== 404) return;
        browserOnly = true;
        const staticResponse = await fetch(new URL("examples.json", document.baseURI));
        if (!staticResponse.ok) return;
        examples = await staticResponse.json();
      } else {
        examples = await response.json();
      }
    }
  } catch (err) {
    return;  // the buttons stay absent and the menu disabled; pasted text still works
  }
  const buttons = $("bundled-buttons");
  for (const doc of examples.references) {
    const button = el("button", "secondary", `Load ${doc.name}`);
    button.type = "button";
    button.addEventListener("click", () => loadBundled(doc));
    buttons.append(button);
  }
  for (const [i, example] of examples.cases.entries()) {
    const option = el("option", "", capitalize(example.name.replace(/_/g, " ")));
    option.value = String(i);
    exampleMenu.append(option);
  }
  exampleMenu.disabled = examples.cases.length === 0;
}

exampleMenu.addEventListener("change", () => {
  const example = examples.cases[Number(exampleMenu.value)];
  exampleMenu.value = "";
  if (!example) return;
  const doc = examples.references.find((r) => r.name === example.reference);
  const label = example.name.replace(/_/g, " ");
  setReference(doc ? doc.text : "", doc ? `${doc.name} (bundled example reference)` : null);
  answer.value = example.answer;
  question.value = example.question || "";
  clearErrors();
  showMessage("empty", `Loaded the \u201c${label}\u201d example.`,
    `${example.description} Choose Check answer to see the verdicts.`);
  checkButton.focus();
});

// ---- events ---------------------------------------------------------------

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

for (const field of [reference, answer, question]) {
  field.addEventListener("input", () => setFieldError(field, ""));
}

reference.addEventListener("input", () => {
  if (!reference.value) source = null;
  else if (source) sourceEdited = true;
  showSource();
});

$("choose-file").addEventListener("click", () => fileInput.click());

fileInput.addEventListener("change", () => {
  const file = fileInput.files[0];
  fileInput.value = "";  // so that choosing the same file again fires this event again
  if (file) loadFile(file);
});

$("clear").addEventListener("click", () => {
  setReference("", null);
  answer.value = "";
  question.value = "";
  clearErrors();
  showMessage("empty", "Cleared.", "Paste a reference and an answer, or load an example, then choose Check answer.");
  reference.focus();
});

if (/Mac|iPhone|iPad/.test(navigator.platform)) $("shortcut").textContent = "\u2318+Enter";
showSource();
loadExamples();
