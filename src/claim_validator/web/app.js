const state = { policy: null, claim: null, history: [] };

class ApiError extends Error {
  constructor(status, title, detail, retryAfter) {
    super(detail || title);
    this.status = status;
    this.title = title;
    this.detail = detail;
    this.retryAfter = retryAfter;
  }
}

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new ApiError(0, "Cannot reach the server", "Check that the service is running and try again.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(
      response.status,
      body?.title || `Request failed (${response.status})`,
      body?.detail || "",
      response.headers.get("retry-after"),
    );
  }
  return body;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : String(child));
  }
  return node;
}

function fill(node, ...children) {
  node.replaceChildren(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
}

function show(node, visible) {
  node.hidden = !visible;
}

function showError(box, error) {
  fill(box);
  if (!error) return show(box, false);
  const lines = [el("strong", {}, error.title)];
  if (error.detail) lines.push(error.detail);
  if (error.status === 503) {
    const wait = error.retryAfter ? ` in about ${error.retryAfter} seconds` : "";
    lines.push(el("div", {}, `Nothing was stored. Try again${wait}.`));
  }
  box.append(...lines);
  show(box, true);
}

function copyButton(text) {
  const button = el("button", { type: "button" }, "Copy");
  button.addEventListener("click", async () => {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
    setTimeout(() => { button.textContent = "Copy"; }, 1200);
  });
  return button;
}

function idLine(id) {
  return el("span", { class: "id-line" }, el("span", { class: "mono" }, id), copyButton(id));
}

function definitionList(pairs) {
  const list = el("dl", { class: "facts" });
  for (const [term, value] of pairs) {
    if (value === null || value === undefined || value === "") continue;
    list.append(el("dt", {}, term), el("dd", {}, value));
  }
  return list;
}

function money(value) {
  if (!value) return null;
  const amount = Number(value.amount).toLocaleString(undefined, { minimumFractionDigits: 2 });
  return `${value.currency} ${amount}`;
}

function formatValue(value) {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "boolean") return value ? "yes" : "no";
  return String(value);
}

function humanize(text) {
  return text.replaceAll("_", " ").replace(/^\w/, (c) => c.toUpperCase());
}

function warnings(list) {
  if (!list?.length) return null;
  return el("ul", { class: "warn-list" }, list.map((w) => el("li", {}, w)));
}

// --- policy and claim panels -----------------------------------------------------------

const PROVENANCE = {
  official_record: "Official record",
  claim_form: "Claim form",
  narrative: "Narrative",
  policyholder_statement: "Policyholder's statement",
};

const OPERATORS = {
  "==": "is",
  "!=": "is not",
  "<": "is below",
  "<=": "is at most",
  ">": "is above",
  ">=": "is at least",
  in: "is one of",
  not_in: "is none of",
  contains: "includes",
};

function panel(kind) {
  const root = document.getElementById(`${kind}-panel`);
  return {
    root,
    inputs: root.querySelector(".inputs"),
    replace: root.querySelector(".replace"),
    form: root.querySelector(".doc-form"),
    status: root.querySelector(".doc-form .status"),
    error: root.querySelector(".error"),
    summary: root.querySelector(".summary"),
  };
}

function collapseInputs(kind, collapsed) {
  const p = panel(kind);
  show(p.inputs, !collapsed);
  show(p.replace, collapsed);
}

function articles(list) {
  return list.length ? list.map((a) => `Art. ${a}`).join(", ") : "none";
}

function renderPolicy(policy) {
  const { summary } = panel("policy");
  const period = policy.summary.period;
  fill(
    summary,
    definitionList([
      ["Policy number", el("span", { class: "big" }, policy.policy_number || "not found")],
      ["Period", period.start || period.end ? `${period.start || "?"} to ${period.end || "?"}` : null],
      ["Deductible", money(policy.summary.deductible)],
      ["Coverage", articles(policy.summary.coverage_articles)],
      ["Exclusions", articles(policy.summary.exclusion_articles)],
      ["Id", idLine(policy.id)],
    ]),
    warnings(policy.warnings),
  );
  show(summary, true);
}

function policyCheck(claim) {
  const policy = state.policy;
  if (!policy) {
    const matches = claim.matching_policies || [];
    if (!matches.length) return el("span", { class: "status" }, "No stored policy has this number.");
    return el(
      "ul",
      { class: "match-list" },
      matches.map((p) =>
        el(
          "li",
          {},
          el("span", { class: "mono" }, p.id),
          el("button", { type: "button", class: "link", onclick: () => openStored("policy", p.id) }, "Use this policy"),
        ),
      ),
    );
  }
  if (claim.policy_number && claim.policy_number === policy.policy_number) {
    return el("span", { class: "check ok" }, "Matches the selected policy");
  }
  return el(
    "span",
    { class: "check bad" },
    `Does not match the selected policy (${policy.policy_number || "no number"})`,
  );
}

function renderClaim(claim) {
  const { summary } = panel("claim");
  fill(
    summary,
    definitionList([
      ["Claim number", el("span", { class: "big" }, claim.claim_number || "not found")],
      ["Policy number", claim.policy_number || "not found"],
      ["Policy check", policyCheck(claim)],
      ["Extracted", `${claim.summary.fact_count} facts, ${claim.summary.damage_items} damage item(s)`],
      ["Id", idLine(claim.id)],
    ]),
    warnings(claim.warnings),
  );
  show(summary, true);
}

function factLabel(name) {
  const [group, ...rest] = name.split(".");
  return { group: humanize(group), label: humanize(rest.join(" ") || group) };
}

function quoteCell(source) {
  if (!source?.quote) return el("span", { class: "missing" }, "No quote");
  return [
    el("span", { class: "quote" }, source.quote),
    source.verification === "unverified"
      ? el("span", { class: "sub unverified" }, "not found in the claim text")
      : null,
  ];
}

function renderFactsReview(facts) {
  if (!facts) return el("p", { class: "empty" }, "Read or open a claim to see its facts.");
  const groups = new Map();
  for (const f of facts.facts) {
    const { group } = factLabel(f.name);
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(f);
  }
  const rows = [];
  for (const [group, list] of groups) {
    rows.push(el("tr", { class: "group" }, el("th", { colspan: "4" }, group)));
    for (const f of list) {
      rows.push(
        el(
          "tr",
          {},
          el("td", {}, factLabel(f.name).label, el("span", { class: "sub" }, f.name)),
          el("td", {}, formatValue(f.value), f.unit ? ` ${f.unit}` : ""),
          el("td", {}, PROVENANCE[f.provenance] || humanize(f.provenance)),
          el("td", {}, quoteCell(f.source)),
        ),
      );
    }
  }
  const items = facts.damage_items.map((d) =>
    el(
      "tr",
      {},
      el("td", {}, d.description),
      el("td", {}, humanize(d.subject)),
      el("td", { class: "num" }, d.estimate ? `EUR ${Number(d.estimate).toLocaleString()}` : "not stated"),
      el("td", {}, PROVENANCE[d.provenance] || humanize(d.provenance)),
      el("td", {}, quoteCell(d.source)),
    ),
  );
  return [
    el(
      "div",
      { class: "table-scroll" },
      el(
        "table",
        { class: "facts-table" },
        el("colgroup", {}, el("col", { class: "name" }), el("col", { class: "value" }), el("col", { class: "from" }), el("col")),
        el("thead", {}, el("tr", {}, el("th", {}, "Fact"), el("th", {}, "Value"), el("th", {}, "Taken from"), el("th", {}, "Wording in the claim"))),
        el("tbody", {}, rows),
      ),
    ),
    el("h4", {}, "Damage items"),
    items.length
      ? el(
          "div",
          { class: "table-scroll" },
          el(
            "table",
            {},
            el("thead", {}, el("tr", {}, el("th", {}, "Item"), el("th", {}, "Type"), el("th", { class: "num" }, "Estimate"), el("th", {}, "Taken from"), el("th", {}, "Wording in the claim"))),
            el("tbody", {}, items),
          ),
        )
      : el("p", { class: "empty" }, "No damage items were extracted."),
  ];
}

function describeElement(e) {
  if (e.kind === "group") {
    return el(
      "li",
      {},
      el("span", { class: "op" }, e.op === "any_of" ? "Any of" : "All of"),
      el("ul", { class: "cond" }, e.items.map(describeElement)),
    );
  }
  const computed = e.kind === "computable";
  return el(
    "li",
    {},
    e.description,
    el("span", { class: `how ${computed ? "computed" : "judged"}` }, computed ? "checked against facts" : "judged by the model"),
    computed
      ? el("span", { class: "sub" }, `${e.fact} ${OPERATORS[e.operator] || e.operator} ${formatValue(e.value)}`)
      : null,
  );
}

const CLAUSE_KINDS = { coverage: "Coverage", exclusion: "Exclusion", condition: "Condition" };

function renderClausesReview(structured) {
  if (!structured) return el("p", { class: "empty" }, "Read or open a policy to see how its clauses were read.");
  return structured.clauses.map((c) =>
    el(
      "div",
      { class: "clause-card" },
      el(
        "div",
        { class: "head" },
        el("span", { class: "article" }, c.article ? `Art. ${c.article}` : c.clause_id),
        c.title,
        el("span", { class: "kind" }, CLAUSE_KINDS[c.kind] || c.kind),
      ),
      c.text && c.text !== c.title ? el("p", { class: "text" }, c.text) : null,
      c.condition
        ? el("ul", { class: "cond" }, describeElement(c.condition))
        : el("p", { class: "empty" }, "No condition: the clause is not evaluated."),
      c.subjects?.length ? el("p", { class: "sub" }, `Pays for: ${c.subjects.map(humanize).join(", ")}`) : null,
      c.kind === "coverage" && !c.subjects?.length
        ? el("p", { class: "sub" }, "Pays for a service, not for damage items")
        : null,
      c.applies_to_subjects?.length
        ? el("p", { class: "sub" }, `Excludes: ${c.applies_to_subjects.map(humanize).join(", ")}`)
        : null,
    ),
  );
}

function renderReview() {
  fill(document.getElementById("review-facts"), renderFactsReview(state.claim?.detail?.facts));
  fill(document.getElementById("review-clauses"), renderClausesReview(state.policy?.detail?.structured));
  show(document.getElementById("review"), Boolean(state.claim || state.policy));
}

async function loadDetail(kind, record) {
  try {
    return await api(`/${kind === "policy" ? "policies" : "claims"}/${record.id}`);
  } catch {
    return null;
  }
}

async function setSelected(kind, record) {
  record.detail = await loadDetail(kind, record);
  state[kind] = record;
  if (kind === "policy") renderPolicy(record);
  if (state.claim) renderClaim(state.claim);
  collapseInputs(kind, true);
  renderReview();
  updateSelection();
}

async function openStored(kind, id) {
  const { error } = panel(kind);
  showError(error, null);
  try {
    const record = await api(`/${kind === "policy" ? "policies" : "claims"}/${encodeURIComponent(id.trim())}`);
    await setSelected(kind, record);
  } catch (e) {
    showError(error, e);
  }
}

function setupTabs(container, scope = container) {
  const tabs = container.querySelectorAll("[role=tab]");
  for (const tab of tabs) {
    tab.addEventListener("click", () => {
      for (const t of tabs) t.setAttribute("aria-selected", String(t === tab));
      for (const body of scope.querySelectorAll(".tab-body")) {
        body.hidden = body.dataset.body !== tab.dataset.tab;
      }
    });
  }
}

function setupDrop(form) {
  const drop = form.querySelector(".drop");
  const input = drop.querySelector("input");
  const label = drop.querySelector(".drop-label");
  const original = label.textContent;
  const update = () => { label.textContent = input.files[0]?.name || original; };
  input.addEventListener("change", update);
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => {
    e.preventDefault();
    drop.classList.remove("over");
    if (e.dataTransfer.files.length) {
      input.files = e.dataTransfer.files;
      update();
    }
  });
}

function setupPanel(kind) {
  const { root, form, status, error, replace } = panel(kind);
  const endpoint = kind === "policy" ? "/policies" : "/claims";
  setupTabs(form);
  setupDrop(form);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    showError(error, null);
    const pasting = form.querySelector("[data-tab=text]").getAttribute("aria-selected") === "true";
    let options;
    if (pasting) {
      const content = form.elements.text.value.trim();
      if (!content) return showError(error, { title: "Nothing to read", detail: "Paste the document text first." });
      options = {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content, content_type: "text/markdown" }),
      };
    } else {
      const file = form.elements.file.files[0];
      if (!file) return showError(error, { title: "No file chosen", detail: "Choose or drop a file first." });
      const data = new FormData();
      data.append("file", file);
      options = { method: "POST", body: data };
    }

    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    status.textContent = "Reading document. This can take up to a minute.";
    try {
      const record = await api(endpoint, options);
      await setSelected(kind, record);
      status.textContent = "";
    } catch (e) {
      status.textContent = "";
      showError(error, e);
    } finally {
      button.disabled = false;
    }
  });

  replace.addEventListener("click", () => collapseInputs(kind, false));

  root.querySelector(".open-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const value = event.target.elements.id.value;
    if (value.trim()) openStored(kind, value);
  });
}

function updateSelection() {
  const { policy, claim } = state;
  const text = document.getElementById("selection");
  if (policy && claim) {
    text.textContent = `Validate claim ${claim.claim_number || claim.id} against policy ${policy.policy_number || policy.id}.`;
  } else {
    text.textContent = policy ? "Read or open a claim to validate." : claim ? "Read or open a policy to validate." : "Read or open a policy and a claim to validate.";
  }
  document.getElementById("validate").disabled = !(policy && claim);
}

// --- result -------------------------------------------------------------------------

const EXPLANATIONS = {
  COVERED: "The claim falls under a coverage clause and no exclusion applies.",
  NOT_COVERED: "The claim is outside coverage, or an exclusion applies.",
  PARTIAL: "Some damage items are covered and others are not.",
  UNCERTAIN:
    "The documents do not support a reliable conclusion either way. This is a deliberate outcome, not a failure: the notes below say what is unclear and what would resolve it.",
};

const SEVERITY_ORDER = { critical: 0, warning: 1, info: 2 };

function section(title, ...content) {
  return [el("h4", {}, title), ...content];
}

function renderCoverage(list) {
  if (!list.length) return el("p", { class: "empty" }, "No coverage clause applies.");
  return list.map((c) =>
    el(
      "div",
      { class: "clause" },
      el("div", { class: "head" }, el("span", { class: "article" }, c.article ? `Art. ${c.article}` : "Clause"), c.title),
      c.text && c.text !== c.title ? el("p", {}, c.text) : null,
    ),
  );
}

function renderExclusions(list) {
  if (!list.length) return el("p", { class: "empty" }, "No exclusion applies.");
  return list.map((x) =>
    el(
      "div",
      { class: "clause" },
      el(
        "div",
        { class: "head" },
        el("span", { class: "article" }, x.article ? `Art. ${x.article}` : "Exclusion"),
        el("span", { class: `tag ${x.status}` }, x.status === "APPLIES" ? "Applies" : "May apply"),
      ),
      el("p", {}, x.text),
      el("p", { class: "reasoning" }, x.reasoning),
    ),
  );
}

function renderDeductible(deductible) {
  if (!deductible) return el("p", { class: "empty" }, "Not applicable.");
  return definitionList([
    ["Amount", money(deductible)],
    ["Waived", deductible.waived ? "yes" : "no"],
    ["Basis", deductible.basis],
  ]);
}

function renderItems(title, items) {
  if (!items?.length) return null;
  return section(
    title,
    el(
      "table",
      {},
      el("thead", {}, el("tr", {}, el("th", {}, "Item"), el("th", { class: "num" }, "Estimate"), el("th", {}, "Reason"))),
      el("tbody", {}, items.map((i) => el("tr", {}, el("td", {}, i.description), el("td", { class: "num" }, i.estimate ?? ""), el("td", {}, i.reason)))),
    ),
  );
}

function renderNotes(notes) {
  if (!notes.length) return el("p", { class: "empty" }, "No notes.");
  const sorted = [...notes].sort((a, b) => SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity]);
  return el(
    "ul",
    { class: "notes" },
    sorted.map((n) =>
      el(
        "li",
        { class: n.severity },
        el("span", { class: "code" }, `${n.severity}: ${humanize(n.code.toLowerCase())}`),
        el("span", { class: "message" }, n.message),
      ),
    ),
  );
}

function renderEvidence(evidence) {
  if (!evidence.length) return el("p", { class: "empty" }, "No evidence quoted.");
  return el(
    "div",
    { class: "table-scroll" },
    el(
      "table",
      {},
      el("thead", {}, el("tr", {}, el("th", {}, "Source"), el("th", {}, "Reference"), el("th", {}, "Quote"), el("th", {}, "Supports"), el("th", {}, "Check"))),
      el(
        "tbody",
        {},
        evidence.map((e) =>
          el(
            "tr",
            {},
            el("td", {}, humanize(e.source)),
            el("td", { class: "nowrap" }, e.reference),
            el("td", {}, el("span", { class: "quote" }, e.quote)),
            el("td", {}, humanize(e.supports)),
            el("td", { class: e.verification === "unverified" ? "unverified" : null }, humanize(e.verification)),
          ),
        ),
      ),
    ),
  );
}

function renderFactors(factors) {
  return el(
    "table",
    {},
    el("tbody", {}, Object.entries(factors).map(([k, v]) => el("tr", {}, el("td", {}, humanize(k)), el("td", { class: "num" }, v.toFixed(2))))),
  );
}

function renderTechnical(result) {
  const m = result.metadata;
  return el(
    "details",
    {},
    el("summary", {}, "Technical details"),
    definitionList([
      ["Validation", idLine(m.validation_id)],
      ["Claim", el("span", { class: "mono" }, m.claim_id)],
      ["Policy", el("span", { class: "mono" }, m.policy_id)],
      ["Model", m.model],
      ["Challenger", m.challenger_model || "not used"],
      ["Prompts", m.prompt_version],
      ["Engine", m.engine_version],
      ["Time", `${new Date(m.created_at).toLocaleString()}, ${m.latency_ms} ms`],
    ]),
    el("h4", {}, "Rule trace"),
    el("ol", { class: "trace" }, m.rule_trace.map((step) => el("li", {}, step))),
    el("details", {}, el("summary", {}, "Raw response"), el("pre", { class: "raw" }, JSON.stringify(result, null, 2))),
  );
}

function renderResult(result) {
  const box = document.getElementById("result");
  const c = result.confidence;
  const banner = el(
    "div",
    { class: `banner ${result.decision}` },
    el("p", { class: "decision" }, result.decision.replace("_", " ")),
    el("p", { class: "explain" }, EXPLANATIONS[result.decision]),
    el(
      "div",
      { class: "meta" },
      el(
        "span",
        {},
        `Confidence: ${c.level.toLowerCase()} (${c.score.toFixed(2)})`,
        el("span", { class: "meter", role: "presentation" }, el("span", { style: `width: ${Math.round(c.score * 100)}%` })),
      ),
      el("span", { class: result.requires_human_review ? "review" : null }, result.requires_human_review ? "Needs human review" : "No review required"),
    ),
  );

  const attention = result.notes.filter((n) => n.severity !== "info");
  const other = result.notes.filter((n) => n.severity === "info");
  const main = el(
    "div",
    { class: "result-main" },
    section("What needs attention", attention.length ? renderNotes(attention) : el("p", { class: "empty" }, "Nothing flagged.")),
    section("Coverage", renderCoverage(result.applicable_coverage)),
    section("Exclusions", renderExclusions(result.applicable_exclusions)),
    renderItems("Covered items", result.covered_items),
    renderItems("Not covered items", result.uncovered_items),
  );
  const side = el(
    "aside",
    { class: "result-side" },
    section("Deductible", renderDeductible(result.deductible)),
    section("Confidence factors", renderFactors(c.factors)),
    other.length ? section("Other notes", renderNotes(other)) : null,
  );
  const full = el(
    "div",
    { class: "result-full" },
    section("Evidence", renderEvidence(result.evidence)),
    renderTechnical(result),
  );
  const body = [el("div", { class: "result-grid" }, main, side), full];

  fill(box, banner, body);
  show(box, true);
  history.replaceState(null, "", `#${result.metadata.validation_id}`);
}

function renderHistory() {
  const list = document.getElementById("history-list");
  fill(list, 
    ...state.history.map((h) =>
      el(
        "li",
        {},
        el("button", { type: "button", class: "link", onclick: () => openValidation(h.id) }, `${h.decision.replace("_", " ")}`),
        ` - claim ${h.claim} - ${h.time}`,
      ),
    ),
  );
  show(document.getElementById("history"), state.history.length > 0);
}

async function openValidation(id) {
  const error = document.getElementById("validate-error");
  showError(error, null);
  try {
    renderResult(await api(`/validations/${encodeURIComponent(id)}`));
  } catch (e) {
    showError(error, e);
  }
}

async function validate() {
  const button = document.getElementById("validate");
  const status = document.getElementById("validate-status");
  const error = document.getElementById("validate-error");
  showError(error, null);
  button.disabled = true;
  status.textContent = "Validating. This can take up to a minute.";
  try {
    const result = await api("/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ claim_id: state.claim.id, policy_id: state.policy.id }),
    });
    renderResult(result);
    state.history.unshift({
      id: result.metadata.validation_id,
      decision: result.decision,
      claim: state.claim.claim_number || state.claim.id,
      time: new Date().toLocaleTimeString(),
    });
    renderHistory();
    document.getElementById("result").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (e) {
    showError(error, e);
  } finally {
    status.textContent = "";
    updateSelection();
  }
}

setupPanel("policy");
setupPanel("claim");
setupTabs(document.getElementById("review-tabs"), document.getElementById("review"));
document.getElementById("validate").addEventListener("click", validate);
if (location.hash.startsWith("#val_")) openValidation(location.hash.slice(1));
