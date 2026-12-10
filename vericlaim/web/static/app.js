"use strict";

// Every piece of text from a claim goes through textContent (never innerHTML).
function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}
const $ = (id) => document.getElementById(id);
const fmtEur = (v) => v == null ? "-" : `${Number(v).toLocaleString("fr-FR")} EUR`;
const pct = (v) => `${Math.round(v * 100)} %`;

const SOURCE = { form: "Formulaire", pdf: "Devis", image: "Photo", audio: "Appel", contract: "Police" };
const STATUS_FILE = {
  ok: ["ok", "lue"], missing: ["alert", "absente"], unreadable: ["alert", "illisible"],
  unsupported_type: ["alert", "format non supporte"], unsupported: ["alert", "format non supporte"],
  extraction_failed: ["alert", "illisible"], low_quality: ["warn", "inexploitable"],
};

let trace = null;
let demo = null;
let current = 0;

// ---------------------------------------------------------------- steps --
const STEPS = [
  {
    key: "ingest", name: "Dossier recu",
    result: (t) => {
      const bad = t.ingest.files.filter((f) => f.status !== "ok").length;
      return [`${t.ingest.files.length} piece(s)${bad ? `, ${bad} probleme(s)` : ""}`, bad ? "warn" : "ok"];
    },
    render: renderIngest,
  },
  {
    key: "agents", name: "Agents specialistes",
    result: (t) => {
      const active = t.agents.filter((a) => a.evidences.length).length;
      return [`${active} agents, ${t.evidences.length} preuves`, "ok"];
    },
    render: renderAgents,
  },
  {
    key: "evidence", name: "EvidenceStore",
    result: (t) => [`${t.evidences.length} preuves citables`, t.evidences.length ? "ok" : "alert"],
    render: renderEvidence,
  },
  {
    key: "checks", name: "Controles",
    result: (t) => {
      const bad = t.checks.list.filter((c) => !c.ok).length;
      return bad ? [`${bad} incoherence(s)`, "alert"] : ["tout est coherent", "ok"];
    },
    render: renderChecks,
  },
  {
    key: "fraud", name: "Score de fraude",
    result: (t) => [`${t.fraud.score.toFixed(2)} : ${t.fraud.band_label}`,
      { low: "ok", review: "warn", high: "alert" }[t.fraud.band]],
    render: renderFraud,
  },
  {
    key: "arbiter", name: "Arbitre aveugle",
    result: (t) => {
      if (!t.decision) return ["non appele", "alert"];
      const cl = t.decision.citations.filter(isClause);
      return [`cite ${cl.join(", ") || "aucune clause"}`, "info"];
    },
    render: renderArbiter,
  },
  {
    key: "decision", name: "Decision",
    result: (t) => {
      const d = t.decision;
      if (!d) return [t.error_state || "erreur", "alert"];
      const label = d.route === "automatic"
        ? d.decision_label + (d.amount != null ? `, ${fmtEur(d.amount)}` : "")
        : d.route_label;
      return [label, verdictTone(d)];
    },
    render: renderDecision,
  },
];

function isClause(c) { return /^C-\d+$/.test(c); }
function verdictTone(d) {
  if (d.route === "fraud_review") return "alert";
  if (d.route === "human_review") return "warn";
  return d.decision === "covered" ? "ok" : "info";
}

// ---------------------------------------------------------------- demos --
async function loadDemos() {
  const list = $("demo-list");
  try {
    const demos = await (await fetch("/api/demos")).json();
    list.replaceChildren();
    let group = null, box = null;
    for (const d of demos) {
      if (d.group !== group) {
        group = d.group;
        box = h("div", { class: "demo-group" }, h("h3", {}, group));
        list.append(box);
      }
      box.append(h("button", {
        type: "button", class: "demo", "data-key": d.key,
        onclick: () => runDemo(d),
      }, h("span", { class: "t" }, d.title), h("span", { class: "e" }, d.expected)));
    }
  } catch (e) {
    list.replaceChildren(h("p", { class: "muted" }, "Impossible de charger les dossiers."));
  }
}

async function runDemo(d) {
  demo = d;
  document.querySelectorAll(".demo").forEach((b) =>
    b.setAttribute("aria-current", b.dataset.key === d.key ? "true" : "false"));
  $("empty").hidden = true;
  $("run").hidden = false;
  $("claim-group").textContent = d.group;
  $("claim-title").textContent = d.title;
  $("claim-meta").textContent = `${d.claim_id} : traitement en cours...`;
  $("claim-expected").replaceChildren(h("b", {}, "Attendu : "), d.expected);
  $("pipeline").replaceChildren();
  $("detail").replaceChildren(h("p", { class: "muted" }, "Traitement du dossier..."));
  const r = await fetch(`/api/demos/${encodeURIComponent(d.key)}/run`, { method: "POST" });
  if (!r.ok) {
    $("detail").replaceChildren(h("p", {}, "Le traitement a echoue."));
    return;
  }
  trace = await r.json();
  const f = trace.ingest.form;
  $("claim-meta").textContent =
    `${trace.claim_id} - ${f["Type"] || "type inconnu"} - incident du ${f["Date de l'incident"] || "?"}`;
  drawPipeline();
  showStep(0);
}

function drawPipeline() {
  const ol = $("pipeline");
  ol.replaceChildren();
  STEPS.forEach((s, i) => {
    const [res, tone] = s.result(trace);
    const btn = h("button", { type: "button", class: `step ${tone}`, onclick: () => showStep(i) },
      h("span", { class: "n" }, `Etape ${i + 1}`),
      h("span", { class: "name" }, s.name),
      h("span", { class: "res" }, res));
    ol.append(h("li", {}, btn));
  });
  // light the steps up one after the other: the order the claim goes through
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  [...ol.querySelectorAll(".step")].forEach((b, i) =>
    reduce ? b.classList.add("lit") : setTimeout(() => b.classList.add("lit"), 120 + i * 220));
}

function showStep(i) {
  current = i;
  document.querySelectorAll(".step").forEach((b, j) => {
    if (j === i) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
  });
  const panel = $("detail");
  panel.replaceChildren(...STEPS[i].render(trace).flat(Infinity).filter(Boolean));
  $("prev").disabled = i === 0;
  $("next").disabled = i === STEPS.length - 1;
  $("stepcount").textContent = `Etape ${i + 1} sur ${STEPS.length}`;
}
$("prev").addEventListener("click", () => current > 0 && showStep(current - 1));
$("next").addEventListener("click", () => current < STEPS.length - 1 && showStep(current + 1));

// jump to an evidence row or a clause from anywhere
function evChip(id) {
  const clause = isClause(id);
  return h("button", { type: "button", class: `chip${clause ? " clause" : ""}`, title: clause ? "Voir la clause" : "Voir la preuve",
    onclick: () => clause ? focusClause(id) : focusEvidence(id) }, id);
}
function focusEvidence(id) {
  showStep(STEPS.findIndex((s) => s.key === "evidence"));
  const row = document.querySelector(`tr[data-ev="${CSS.escape(id)}"]`);
  if (row) { row.scrollIntoView({ block: "center", behavior: "smooth" }); flash(row); }
}
function focusClause(id) {
  showStep(STEPS.findIndex((s) => s.key === "arbiter"));
  const card = document.querySelector(`[data-clause="${CSS.escape(id)}"]`);
  if (card) { card.scrollIntoView({ block: "center", behavior: "smooth" }); flash(card); }
}
function flash(el) { el.classList.add("flash"); setTimeout(() => el.classList.remove("flash"), 1800); }

// ---------------------------------------------------------------- render: files --
function filePreview(f) {
  const p = f.preview || {};
  if (p.kind === "image") return h("img", { class: "thumb", src: p.url, alt: `Photo ${f.name}` });
  if (p.kind === "text") return h("pre", { class: "doc" }, p.text);
  if (p.kind === "transcript") {
    return h("ul", { class: "transcript" }, p.lines.map((l) =>
      h("li", { class: l.used ? "used" : "skip" },
        l.speaker ? h("span", { class: "who" }, `${l.speaker} :`) : null,
        l.text,
        h("span", { class: "tag" }, l.used ? "(retenu)" : "(ignore)"))));
  }
  if (p.kind === "sound") {
    return h("div", {}, h("audio", { controls: true, src: p.url, style: "width:100%" }),
      h("p", { class: "muted", style: "font-size:13px;margin-top:6px" },
        "Enregistrement sans transcription : aucun modele de transcription n'est configure."));
  }
  const msg = { missing: "Fichier absent du dossier.", binary: "Fichier binaire : contenu illisible.",
    unreadable: "Fichier illisible." }[p.kind] || "Apercu indisponible.";
  return h("div", { class: "placeholder" }, msg);
}

function renderIngest(t) {
  const formRows = Object.entries(t.ingest.form).map(([k, v]) =>
    h("tr", {}, h("th", {}, k), h("td", {}, v == null || v === "" ? h("span", { class: "muted" }, "(vide)") : String(v))));
  return [
    h("h3", {}, "1. Dossier recu"),
    h("p", { class: "lead" }, "Ce que l'assure a envoye : le formulaire de declaration et les pieces jointes. " +
      "Chaque piece est verifiee (presente, lisible, format accepte) avant d'aller plus loin."),
    h("div", { class: "grid2" },
      h("div", { class: "card" }, h("h4", {}, "Formulaire de declaration"), h("table", { class: "kv" }, formRows)),
      h("div", {},
        h("div", { class: "col-label" }, `Pieces jointes (${t.ingest.files.length})`),
        h("div", { class: "files" }, t.ingest.files.map((f) => {
          const [tone, label] = STATUS_FILE[f.status] || ["warn", f.status];
          return h("div", { class: "file" },
            h("div", { class: "head" }, h("span", { class: "nm" }, f.name), h("span", { class: `badge ${tone}` }, label)),
            h("div", { class: "body" }, filePreview(f)));
        })))),
  ];
}

// ---------------------------------------------------------------- render: agents --
function evItem(e) {
  const problem = e.attributes && (e.attributes.attachment_status || e.attributes.analysis === "unavailable");
  return h("div", { class: `ev${problem ? " problem" : ""}` },
    h("span", { class: "id" }, e.id), e.claim);
}

function renderAgents(t) {
  const cards = t.agents.filter((a) => a.evidences.length || a.files.length).map((a) => {
    const inputs = a.key === "policy"
      ? [h("div", { class: "placeholder" }, `Registre des polices (policies.json), police ${t.ingest.form["Police"] || "?"}`)]
      : a.key === "form"
        ? [h("div", { class: "placeholder" }, "Champs du formulaire et liste des pieces")]
        : a.files.map((i) => {
          const f = t.ingest.files[i];
          return h("div", {}, h("div", { class: "mono muted", style: "margin-bottom:4px" }, f.name), filePreview(f));
        });
    return h("div", { class: "card" },
      h("div", { class: "agent-head" },
        h("h4", {}, `Agent ${a.name}`),
        h("span", { class: "muted", style: "font-size:13px" }, a.role + (a.ms != null ? ` (${a.ms.toFixed(1)} ms)` : ""))),
      h("div", { class: "agent" },
        h("div", {}, h("div", { class: "col-label" }, "Ce qu'il lit"), inputs),
        h("div", { class: "arrow", "aria-hidden": "true" }, "→"),
        h("div", {}, h("div", { class: "col-label" }, `Ce qu'il produit (${a.evidences.length} preuves)`),
          a.evidences.length ? a.evidences.map(evItem) : h("div", { class: "placeholder" }, "Aucune preuve produite"))));
  });
  return [
    h("h3", {}, "2. Agents specialistes"),
    h("p", { class: "lead" }, "Chaque agent lit un seul type de piece et le traduit en preuves courtes. " +
      "Les agents formulaire, devis, photos et appel travaillent en parallele ; aucun ne decide."),
    cards,
  ];
}

// ---------------------------------------------------------------- render: evidence --
function renderEvidence(t) {
  const rows = t.evidences.map((e) => h("tr", { "data-ev": e.id },
    h("td", { class: "id" }, e.id),
    h("td", {}, SOURCE[e.source] || e.source),
    h("td", {}, e.claim),
    h("td", {}, h("span", { class: "conf", title: pct(e.confidence) }, h("span", { style: `width:${Math.round(e.confidence * 100)}%` })),
      pct(e.confidence))));
  return [
    h("h3", {}, "3. EvidenceStore"),
    h("p", { class: "lead" }, "Toutes les preuves au meme endroit. Chacune a un identifiant : la decision ne pourra citer " +
      "que ces identifiants et les clauses du contrat, ce qui la rend verifiable."),
    h("table", { class: "evs" },
      h("thead", {}, h("tr", {}, h("th", {}, "Identifiant"), h("th", {}, "Source"), h("th", {}, "Preuve"), h("th", {}, "Confiance"))),
      h("tbody", {}, rows)),
  ];
}

// ---------------------------------------------------------------- render: checks --
function renderChecks(t) {
  return [
    h("h3", {}, "4. Controles de coherence"),
    h("p", { class: "lead" }, "Les pieces sont comparees entre elles : dates, montants, zone du dommage, ce qui est dit au telephone. " +
      "Une contradiction ne bloque pas le dossier par elle-meme : elle alimente le score de fraude et la decision."),
    h("ul", { class: "checks" }, t.checks.list.map((c) => h("li", { class: c.ok ? "good" : "bad" },
      h("span", { class: "mark", "aria-hidden": "true" }, c.ok ? "✓" : "!"),
      h("div", {}, h("b", {}, c.label), h("span", { class: "sr-only" }, c.ok ? " : conforme" : " : probleme"),
        c.issues.map((x) => h("div", {}, x)))))),
    t.checks.other.length ? h("p", { class: "muted" }, t.checks.other.join(" ; ")) : null,
  ];
}

// ---------------------------------------------------------------- render: fraud --
function renderFraud(t) {
  const [low, high] = t.fraud.thresholds;
  const s = t.fraud.score;
  const gauge = h("div", { class: "gauge" },
    h("div", { class: "value" }, s.toFixed(2), h("span", { class: "muted", style: "font-size:15px;font-weight:500" }, ` / 1  (${t.fraud.band_label})`)),
    h("div", { class: "bar", role: "img", "aria-label": `Score ${s.toFixed(2)} sur 1` },
      h("span", { style: `width:${low * 100}%;background:#cfe9d6` }),
      h("span", { style: `width:${(high - low) * 100}%;background:#f6e2a6` }),
      h("span", { style: `width:${(1 - high) * 100}%;background:#f5c4bf` })),
    h("div", { class: "marker" }, h("i", { style: `left:${Math.min(100, s * 100)}%` })),
    h("div", { class: "scale" },
      h("span", { style: "left:0" }, "0 : faible"),
      h("span", { style: `left:${low * 100}%;transform:translateX(-50%)` }, `${low} : a examiner`),
      h("span", { style: `left:${high * 100}%;transform:translateX(-50%)` }, `${high} : eleve`),
      h("span", { style: "right:0" }, "1")));
  const signals = t.fraud.signals.length ? t.fraud.signals.map((sg) => h("div", { class: `signal${sg.material ? " material" : ""}` },
    h("div", { class: "sig-top" }, h("b", {}, sg.explanation), h("span", { class: "w" }, `+${Number(sg.weight).toFixed(2)}`)),
    h("div", { class: "wbar" }, h("span", { style: `width:${Math.min(100, sg.weight * 100 / 0.4)}%` })),
    sg.material ? h("span", { class: "badge alert" }, "Contradiction materielle : revue fraude (C-04)") : null,
    h("div", { class: "chips" }, sg.evidence_ids.map(evChip))))
    : [h("p", { class: "muted" }, "Aucun signal : rien dans le dossier ne justifie une verification supplementaire.")];
  return [
    h("h3", {}, "5. Score de fraude"),
    h("p", { class: "lead" }, "Chaque signal ajoute un poids et cite les preuves qui le fondent. " +
      "Le score oriente le dossier ; il n'accuse personne et ne refuse jamais un dossier a lui seul."),
    gauge,
    h("h4", { style: "margin-bottom:8px" }, `Signaux (${t.fraud.signals.length})`),
    signals,
  ];
}

// ---------------------------------------------------------------- render: arbiter --
function renderArbiter(t) {
  const d = t.decision;
  if (!d) return [h("h3", {}, "6. Arbitre aveugle"), h("p", {}, "L'arbitre n'a pas ete appele : " + (t.errors || []).join(" ; "))];
  const clauses = d.citations.filter(isClause);
  const evs = d.citations.filter((c) => !isClause(c));
  const attempts = d.attempts > 1
    ? `${d.attempts} sorties produites : les precedentes citaient des elements inexistants et ont ete rejetees.`
    : "Toutes les citations existent : sortie acceptee a la premiere tentative.";
  return [
    h("h3", {}, "6. Arbitre aveugle"),
    h("div", { class: "callout" }, "L'arbitre ne voit ni les photos, ni le devis, ni l'appel : seulement l'EvidenceStore " +
      "et les clauses du contrat. Il applique des regles fixes et doit citer ce qui fonde sa decision."),
    d.review_reasons.length ? h("div", { class: "card" }, h("h4", {}, "Pourquoi le dossier n'est pas decide automatiquement"),
      h("ul", { class: "reasons" }, d.review_reasons.map((r) => h("li", { class: "mono" }, r)))) : null,
    h("div", { class: "grid2", style: "margin-top:12px" },
      h("div", {}, h("div", { class: "col-label" }, "Clauses citees"),
        clauses.map((c) => h("div", { class: "clause-card", "data-clause": c },
          h("h5", {}, `${c} : ${(t.clauses[c] || {}).title || ""}`), h("p", {}, (t.clauses[c] || {}).text || "")))),
      h("div", {}, h("div", { class: "col-label" }, "Preuves citees"), h("div", { class: "chips" }, evs.map(evChip)),
        h("div", { class: "col-label", style: "margin-top:16px" }, "Verification des citations"), h("p", {}, attempts))),
  ];
}

// ---------------------------------------------------------------- render: decision --
function renderDecision(t) {
  const d = t.decision;
  if (!d) return [h("h3", {}, "7. Decision"), h("div", { class: "verdict alert" }, h("div", { class: "big" }, `Dossier non traite (${t.error_state})`),
    h("div", { class: "why" }, (t.errors || []).join(" ; ")))];
  return [
    h("h3", {}, "7. Decision"),
    h("div", { class: `verdict ${verdictTone(d)}` },
      h("div", { class: "big" }, d.decision_label),
      h("div", { class: "route" }, d.route_label + (d.error_state ? ` (${d.error_state})` : "")),
      d.amount != null ? h("div", { class: "amount" }, `Montant eligible : ${fmtEur(d.amount)}`) : null,
      h("div", { class: "why" }, d.explanation),
      h("div", { class: "chips" }, d.citations.map(evChip))),
    h("h4", { style: "margin-bottom:8px" }, "Courrier a l'assure"),
    h("pre", { class: "letter" }, d.letter),
  ];
}

loadDemos();
