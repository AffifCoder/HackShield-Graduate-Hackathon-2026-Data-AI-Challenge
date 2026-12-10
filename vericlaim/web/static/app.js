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
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}
const $ = (id) => document.getElementById(id);
const fmtEur = (v) => v == null ? "-" : `${Number(v).toLocaleString("fr-FR")} €`;
const pct = (v) => `${Math.round(v * 100)} %`;
const plural = (n, one, many) => `${n} ${n > 1 ? many : one}`;

const SOURCE = { form: "Formulaire", pdf: "Devis", image: "Photo", audio: "Appel", contract: "Police" };
const STATUS_FILE = {
  ok: ["ok", "Lue"], missing: ["alert", "Absente"], unreadable: ["alert", "Illisible"],
  unsupported_type: ["alert", "Format non supporté"], unsupported: ["alert", "Format non supporté"],
  extraction_failed: ["alert", "Illisible"], low_quality: ["warn", "Inexploitable"],
};
const TYPES = {
  collision: "Collision", accident: "Accident", mechanical_failure: "Panne mécanique",
  theft: "Vol", glass_breakage: "Bris de glace",
};

let trace = null;
let current = 0;

// ---------------------------------------------------------------- steps --
const STEPS = [
  {
    key: "ingest", name: "Dossier reçu",
    result: (t) => {
      const bad = t.ingest.files.filter((f) => f.status !== "ok").length;
      return [plural(t.ingest.files.length, "pièce", "pièces") + (bad ? `, ${plural(bad, "problème", "problèmes")}` : ""), bad ? "warn" : "ok"];
    },
    render: renderIngest,
  },
  {
    key: "agents", name: "Agents spécialistes",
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
    key: "checks", name: "Contrôles",
    result: (t) => {
      const bad = t.checks.list.filter((c) => !c.ok).length;
      return bad ? [plural(bad, "incohérence", "incohérences"), "alert"] : ["Tout est cohérent", "ok"];
    },
    render: renderChecks,
  },
  {
    key: "fraud", name: "Score de fraude",
    result: (t) => [`${t.fraud.score.toFixed(2)} · ${t.fraud.band_label}`,
      { low: "ok", review: "warn", high: "alert" }[t.fraud.band]],
    render: renderFraud,
  },
  {
    key: "arbiter", name: "Arbitre aveugle",
    result: (t) => {
      if (!t.decision) return ["Non appelé", "alert"];
      const cl = t.decision.citations.filter(isClause);
      return [`Cite ${cl.join(", ") || "aucune clause"}`, "info"];
    },
    render: renderArbiter,
  },
  {
    key: "decision", name: "Décision",
    result: (t) => {
      const d = t.decision;
      if (!d) return [t.error_state || "Erreur", "alert"];
      const label = d.route === "automatic"
        ? d.decision_label + (d.amount != null ? ` · ${fmtEur(d.amount)}` : "")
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
function expectedTone(text) {
  const t = (text || "").toLowerCase();
  if (t.includes("fraude")) return "alert";
  if (t.includes("humaine")) return "warn";
  if (t.startsWith("non couvert")) return "info";
  return "ok";
}
function detailHead(i, title) {
  return h("div", { class: "detail-head" }, h("span", { class: "num" }, i), h("h2", {}, title));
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
      box.append(h("button", { type: "button", class: "demo", "data-key": d.key, onclick: () => runDemo(d) },
        h("span", { class: `dot ${expectedTone(d.expected)}`, "aria-hidden": "true" }),
        h("span", { class: "t" }, d.title),
        h("span", { class: "e" }, d.expected)));
    }
  } catch (e) {
    list.replaceChildren(h("p", { class: "muted" }, "Impossible de charger les dossiers."));
  }
}

function startRun(group, title, claimId, expected) {
  showView("follow", true);
  $("empty").hidden = true;
  $("run").hidden = false;
  $("claim-group").textContent = group;
  $("claim-title").textContent = title;
  $("claim-meta").replaceChildren(h("span", { class: "pill mono" }, claimId || "…"), h("span", { class: "pill" }, "Instruction en cours…"));
  const exp = $("claim-expected");
  exp.hidden = !expected;
  exp.replaceChildren(h("b", {}, "Résultat attendu : "), expected || "");
  $("pipeline").replaceChildren();
  $("detail").replaceChildren(h("p", { class: "muted" }, "Instruction du dossier…"));
}

function showTrace(t) {
  trace = t;
  const f = trace.ingest.form;
  $("claim-meta").replaceChildren(
    h("span", { class: "pill mono" }, trace.claim_id),
    h("span", { class: "pill" }, TYPES[f["Type"]] || f["Type"] || "Type inconnu"),
    h("span", { class: "pill" }, `Incident du ${f["Date de l'incident"] || "?"}`),
    h("span", { class: "pill" }, `Police ${f["Police"] || "?"}`));
  drawPipeline();
  showStep(0);
  refreshQueueCount();
}

async function runDemo(d) {
  document.querySelectorAll(".demo").forEach((b) =>
    b.setAttribute("aria-current", b.dataset.key === d.key ? "true" : "false"));
  startRun(d.group, d.title, d.claim_id, d.expected);
  const r = await fetch(`/api/demos/${encodeURIComponent(d.key)}/run`, { method: "POST" });
  if (!r.ok) {
    $("detail").replaceChildren(h("p", {}, "L'instruction a échoué."));
    return;
  }
  showTrace(await r.json());
}

function drawPipeline() {
  const ol = $("pipeline");
  ol.replaceChildren();
  STEPS.forEach((s, i) => {
    const [res, tone] = s.result(trace);
    const mark = tone === "ok" ? "✓" : (tone === "warn" || tone === "alert") ? "!" : String(i + 1);
    const btn = h("button", { type: "button", class: `step ${tone}`, onclick: () => showStep(i),
      "aria-label": `Étape ${i + 1}, ${s.name} : ${res}` },
      h("span", { class: "dot", "aria-hidden": "true" }, mark),
      h("span", { class: "n" }, `Étape ${i + 1}`),
      h("span", { class: "name" }, s.name),
      h("span", { class: "res" }, res));
    ol.append(h("li", {}, btn));
  });
  // light the steps up one after the other: the order the claim goes through
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  [...ol.querySelectorAll("li")].forEach((li, i) => {
    const on = () => { li.querySelector(".step").classList.add("lit"); li.classList.add("done"); };
    reduce ? on() : setTimeout(on, 120 + i * 220);
  });
}

function showStep(i) {
  current = i;
  document.querySelectorAll(".step").forEach((b, j) => {
    if (j === i) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
  });
  $("detail").replaceChildren(...STEPS[i].render(trace).flat(Infinity).filter(Boolean));
  $("prev").disabled = i === 0;
  $("next").disabled = i === STEPS.length - 1;
  $("stepcount").textContent = `Étape ${i + 1} sur ${STEPS.length}`;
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

// ---------------------------------------------------------------- damage photos --
const SEVERITY_FR = { minor: "légère", moderate: "moyenne", severe: "importante", unknown: "non estimée" };
// a photo seen by the local damage model: outlines drawn, with a switch to the original
function damagePhoto(f, p) {
  const img = h("img", { class: "thumb damage", src: p.annotated, alt: `Photo ${f.name} avec les dommages détectés` });
  let showing = "annotated";
  const toggle = h("button", { type: "button", class: "linkbtn", onclick: () => {
    showing = showing === "annotated" ? "original" : "annotated";
    img.src = showing === "annotated" ? p.annotated : p.url;
    toggle.textContent = showing === "annotated" ? "Voir la photo d'origine" : "Voir les dommages détectés";
  } }, "Voir la photo d'origine");
  const dets = p.detections || [];
  return h("div", { class: "dmg" },
    img,
    h("div", { class: "dmg-bar" },
      h("span", { class: "dmg-model" }, "Modèle local YOLO · VehiDE"), toggle),
    dets.length
      ? h("ul", { class: "dmg-list" }, dets.map((d) =>
        h("li", {}, h("span", { class: `swatch t-${d.type}`, "aria-hidden": "true" }), h("b", {}, d.label),
          h("span", { class: "muted" }, ` ${Math.round(d.confidence * 100)} % · ${String(d.area_pct).replace(".", ",")} % de la photo`))))
      : h("p", { class: "muted dmg-none" }, "Aucun dommage détecté au seuil de confiance de 25 % : cela ne prouve pas l'absence de dommage."),
    dets.length ? h("p", { class: "dmg-sev" }, "Gravité estimée : ", h("b", {}, SEVERITY_FR[p.severity] || p.severity)) : null);
}

// ---------------------------------------------------------------- 1. claim received --
function filePreview(f) {
  const p = f.preview || {};
  if (p.kind === "image" && p.annotated) return damagePhoto(f, p);
  if (p.kind === "image") return h("img", { class: "thumb", src: p.url, alt: `Photo ${f.name}` });
  if (p.kind === "text") return h("pre", { class: "doc" }, p.text);
  if (p.kind === "transcript") {
    return h("ul", { class: "transcript" }, p.lines.map((l) =>
      h("li", { class: l.used ? "used" : "skip" },
        l.speaker ? h("span", { class: "who" }, `${l.speaker} :`) : null,
        l.text,
        h("span", { class: "tag" }, l.used ? "retenu" : "ignoré"))));
  }
  if (p.kind === "sound") {
    return h("div", {}, h("audio", { controls: true, src: p.url, style: "width:100%" }),
      h("p", { class: "muted", style: "font-size:13px;margin-top:6px" },
        "Enregistrement sans transcription : aucun modèle de transcription n'est configuré."));
  }
  const msg = { missing: "Fichier absent du dossier.", binary: "Fichier binaire : contenu illisible.",
    unreadable: "Fichier illisible." }[p.kind] || "Aperçu indisponible.";
  return h("div", { class: "placeholder" }, msg);
}

function renderIngest(t) {
  const formRows = Object.entries(t.ingest.form).map(([k, v]) =>
    h("tr", {}, h("th", {}, k), h("td", {}, v == null || v === "" ? h("span", { class: "muted" }, "(non renseigné)") : String(k === "Type" ? (TYPES[v] || v) : v))));
  return [
    detailHead(1, "Dossier reçu"),
    h("p", { class: "lead" }, "Ce que l'assuré a envoyé : le formulaire de déclaration et les pièces jointes. " +
      "Chaque pièce est vérifiée (présente, lisible, format accepté) avant d'aller plus loin."),
    h("div", { class: "grid2" },
      h("div", { class: "card" }, h("h4", {}, "Formulaire de déclaration"), h("table", { class: "kv" }, formRows)),
      h("div", {},
        h("div", { class: "col-label" }, `Pièces jointes (${t.ingest.files.length})`),
        t.ingest.files.length ? h("div", { class: "files" }, t.ingest.files.map((f) => {
          const [tone, label] = STATUS_FILE[f.status] || ["warn", f.status];
          return h("div", { class: "file" },
            h("div", { class: "head" }, h("span", { class: "nm" }, f.name), h("span", { class: `badge ${tone}` }, label)),
            h("div", { class: "body" }, filePreview(f)));
        })) : h("div", { class: "placeholder" }, "Aucune pièce jointe."))),
  ];
}

// ---------------------------------------------------------------- 2. agents --
function evItem(e) {
  const problem = e.attributes && (e.attributes.attachment_status || e.attributes.analysis === "unavailable");
  return h("div", { class: `ev${problem ? " problem" : ""}` }, h("span", { class: "id" }, e.id), e.claim);
}

function renderAgents(t) {
  const cards = t.agents.filter((a) => a.evidences.length || a.files.length).map((a) => {
    const inputs = a.key === "policy"
      ? [h("div", { class: "placeholder" }, `Registre des polices, police ${t.ingest.form["Police"] || "?"}`)]
      : a.key === "form"
        ? [h("div", { class: "placeholder" }, "Champs du formulaire et liste des pièces")]
        : a.files.map((i) => {
          const f = t.ingest.files[i];
          return h("div", {}, h("div", { class: "mono muted", style: "margin-bottom:6px" }, f.name), filePreview(f));
        });
    return h("div", { class: "card" },
      h("div", { class: "agent-head" },
        h("h4", {}, `Agent ${a.name}`),
        h("span", { class: "role" }, a.role, a.ms != null ? h("span", { class: "ms" }, `${a.ms.toFixed(1)} ms`) : null)),
      h("div", { class: "agent" },
        h("div", {}, h("div", { class: "col-label" }, "Ce qu'il lit"), inputs),
        h("div", { class: "arrow", "aria-hidden": "true" }, "→"),
        h("div", {}, h("div", { class: "col-label" }, `Ce qu'il produit · ${plural(a.evidences.length, "preuve", "preuves")}`),
          a.evidences.length ? a.evidences.map(evItem) : h("div", { class: "placeholder" }, "Aucune preuve produite"))));
  });
  return [
    detailHead(2, "Agents spécialistes"),
    h("p", { class: "lead" }, "Chaque agent lit un seul type de pièce et le traduit en preuves courtes. " +
      "Les agents formulaire, devis, photos et appel travaillent en parallèle ; aucun ne décide."),
    cards,
  ];
}

// ---------------------------------------------------------------- 3. evidence --
function renderEvidence(t) {
  const rows = t.evidences.map((e) => h("tr", { "data-ev": e.id },
    h("td", { class: "id" }, e.id),
    h("td", {}, h("span", { class: "src" }, SOURCE[e.source] || e.source)),
    h("td", {}, e.claim),
    h("td", { class: "num-cell" }, h("span", { class: "conf", title: pct(e.confidence) }, h("span", { style: `width:${Math.round(e.confidence * 100)}%` })),
      pct(e.confidence))));
  return [
    detailHead(3, "EvidenceStore"),
    h("p", { class: "lead" }, "Toutes les preuves au même endroit. Chacune porte un identifiant : la décision ne pourra citer " +
      "que ces identifiants et les clauses du contrat, ce qui la rend vérifiable."),
    h("div", { class: "table-wrap" }, h("table", { class: "evs" },
      h("thead", {}, h("tr", {}, h("th", {}, "Identifiant"), h("th", {}, "Source"), h("th", {}, "Preuve"), h("th", {}, "Confiance"))),
      h("tbody", {}, rows))),
  ];
}

// ---------------------------------------------------------------- 4. checks --
function renderChecks(t) {
  return [
    detailHead(4, "Contrôles de cohérence"),
    h("p", { class: "lead" }, "Les pièces sont comparées entre elles : dates, montants, zone du dommage, ce qui est dit au téléphone. " +
      "Une contradiction ne bloque pas le dossier à elle seule : elle alimente le score de fraude et la décision."),
    h("ul", { class: "checks" }, t.checks.list.map((c) => h("li", { class: c.ok ? "good" : "bad" },
      h("span", { class: "mark", "aria-hidden": "true" }, c.ok ? "✓" : "!"),
      h("div", {}, h("b", {}, c.label), h("span", { class: "sr-only" }, c.ok ? " : conforme" : " : problème"),
        c.issues.map((x) => h("div", {}, x)))))),
    t.checks.other.length ? h("p", { class: "muted", style: "margin-top:10px" }, t.checks.other.join(" ; ")) : null,
  ];
}

// ---------------------------------------------------------------- 5. fraud --
function renderFraud(t) {
  const [low, high] = t.fraud.thresholds;
  const s = t.fraud.score;
  const gauge = h("div", { class: "gauge" },
    h("div", { class: "value" }, s.toFixed(2), h("small", {}, `/ 1 · risque ${t.fraud.band_label}`)),
    h("div", { class: "bar", role: "img", "aria-label": `Score ${s.toFixed(2)} sur 1` },
      h("span", { style: `width:${low * 100}%;background:#cdebd8` }),
      h("span", { style: `width:${(high - low) * 100}%;background:#fbe1b0` }),
      h("span", { style: `width:${(1 - high) * 100}%;background:#f6c3bd` })),
    h("div", { class: "marker" }, h("i", { style: `left:${Math.min(100, s * 100)}%` })),
    h("div", { class: "scale" },
      h("span", { style: "left:0" }, "0 · faible"),
      h("span", { style: `left:${low * 100}%;transform:translateX(-50%)` }, `${low} · à examiner`),
      h("span", { style: `left:${high * 100}%;transform:translateX(-50%)` }, `${high} · élevé`),
      h("span", { style: "right:0" }, "1")));
  const signals = t.fraud.signals.length ? t.fraud.signals.map((sg) => h("div", { class: `signal${sg.material ? " material" : ""}` },
    h("div", { class: "sig-top" }, h("b", {}, sg.explanation), h("span", { class: "w" }, `+${Number(sg.weight).toFixed(2)}`)),
    h("div", { class: "wbar" }, h("span", { style: `width:${Math.min(100, sg.weight * 100 / 0.4)}%` })),
    sg.material ? h("span", { class: "badge alert" }, "Contradiction matérielle : revue fraude (C-04)") : null,
    h("div", { class: "chips" }, sg.evidence_ids.map(evChip))))
    : [h("div", { class: "placeholder" }, "Aucun signal : rien dans le dossier ne justifie une vérification supplémentaire.")];
  return [
    detailHead(5, "Score de fraude"),
    h("p", { class: "lead" }, "Chaque signal ajoute un poids et cite les preuves qui le fondent. " +
      "Le score oriente le dossier ; il n'accuse personne et ne refuse jamais un dossier à lui seul."),
    gauge,
    h("h3", { class: "subhead" }, `Signaux détectés (${t.fraud.signals.length})`),
    signals,
  ];
}

// ---------------------------------------------------------------- 6. arbiter --
function renderArbiter(t) {
  const d = t.decision;
  if (!d) return [detailHead(6, "Arbitre aveugle"), h("p", {}, "L'arbitre n'a pas été appelé : " + (t.errors || []).join(" ; "))];
  const clauses = d.citations.filter(isClause);
  const evs = d.citations.filter((c) => !isClause(c));
  const attempts = d.attempts > 1
    ? `${d.attempts} sorties produites : les précédentes citaient des éléments inexistants et ont été rejetées.`
    : "Toutes les citations existent : sortie acceptée à la première tentative.";
  return [
    detailHead(6, "Arbitre aveugle"),
    h("div", { class: "callout" }, h("span", {}, "L'arbitre ne voit ni les photos, ni le devis, ni l'appel : seulement l'EvidenceStore " +
      "et les clauses du contrat. Il applique des règles fixes et doit citer ce qui fonde sa décision.")),
    d.review_reasons.length ? h("div", { class: "card" }, h("h4", {}, "Pourquoi le dossier n'est pas décidé automatiquement"),
      h("ul", { class: "reasons" }, d.review_reasons.map((r) => h("li", { class: "mono" }, r)))) : null,
    retrievalCard(t, clauses),
    h("div", { class: "grid2", style: "margin-top:14px" },
      h("div", {}, h("div", { class: "col-label" }, "Clauses citées"),
        clauses.map((c) => h("div", { class: "clause-card", "data-clause": c },
          h("h5", {}, `${c} · ${(t.clauses[c] || {}).title || ""}`), h("p", {}, (t.clauses[c] || {}).text || "")))),
      h("div", {}, h("div", { class: "col-label" }, "Preuves citées"), h("div", { class: "chips" }, evs.map(evChip)),
        h("div", { class: "col-label", style: "margin-top:18px" }, "Vérification des citations"), h("p", {}, attempts))),
  ];
}

// the clause search over the whole contract, and its second opinion
function retrievalCard(t, cited) {
  const r = t.retrieval;
  if (!r || !r.hits.length) return null;
  const mismatch = (t.decision.review_reasons || []).some((x) => x.startsWith("clause_retrieval_mismatch"));
  const max = Math.max(...r.hits.map((x) => x.score), 1e-9);
  const coverage = cited.filter((c) => c === "C-01" || c === "C-02");
  const verdict = !r.hybrid
    ? "Recherche par mots seulement (modèles indisponibles) : pas de second avis."
    : mismatch
      ? `La recherche ne confirme pas la clause de garantie citée : le dossier part chez un gestionnaire.`
      : coverage.length
        ? `Second avis : la clause de garantie citée (${coverage.join(", ")}) figure parmi les ${r.top} clauses les plus proches. Confirmé.`
        : "La décision ne repose pas sur une clause de garantie : pas de second avis nécessaire.";
  return h("div", { class: `card retrieval${mismatch ? " bad" : ""}`, style: "margin-top:14px" },
    h("div", { class: "agent-head" },
      h("h4", {}, `Recherche dans le contrat · ${r.total} clauses`),
      h("span", { class: "role" }, r.hybrid ? "BM25 + bge-m3 + reranker" : "BM25", h("span", { class: "ms" }, `${Math.round(r.ms)} ms`))),
    h("p", { class: "muted", style: "font-size:13.5px;margin-bottom:10px" },
      "Texte recherché : ", h("i", {}, `« ${r.query} »`)),
    h("ol", { class: "hits" }, r.hits.map((x, i) =>
      h("li", { class: cited.includes(x.clause_id) ? "cited" : "" },
        h("span", { class: "rank" }, String(i + 1)),
        h("span", { class: "cid" }, x.clause_id),
        h("span", { class: "ttl" }, x.title),
        h("span", { class: "hbar", "aria-hidden": "true" }, h("span", { style: `width:${Math.max(3, 100 * x.score / max)}%` })),
        cited.includes(x.clause_id) ? h("span", { class: "badge ok" }, "citée") : null))),
    h("p", { class: `second ${mismatch ? "bad" : ""}` }, verdict),
    r.note ? h("p", { class: "muted", style: "font-size:12.5px" }, r.note) : null);
}

// ---------------------------------------------------------------- 7. decision --
function renderDecision(t) {
  const d = t.decision;
  if (!d) {
    return [detailHead(7, "Décision"), h("div", { class: "verdict alert" }, h("span", { class: "icon" }, "!"),
      h("div", {}, h("div", { class: "big" }, `Dossier non instruit (${t.error_state})`),
        h("div", { class: "why" }, (t.errors || []).join(" ; "))))];
  }
  const tone = verdictTone(d);
  const icon = { ok: "✓", info: "✕", warn: "!", alert: "!" }[tone];
  return [
    detailHead(7, "Décision"),
    t.review_id ? h("div", { class: "queue-note" },
      h("span", {}, "Le système ne décide pas seul ce dossier : il est placé dans la file de revue d'un gestionnaire."),
      h("a", { class: "btn ghost", href: "#revue" }, "Ouvrir la file de revue →")) : null,
    h("div", { class: `verdict ${tone}` },
      h("span", { class: "icon", "aria-hidden": "true" }, icon),
      h("div", {},
        h("div", { class: "big" }, d.decision_label),
        h("div", { class: "route" }, d.route_label + (d.error_state ? ` · ${stateLabel(d.error_state)}` : "")),
        d.amount != null ? h("div", { class: "amount" }, `Montant éligible : ${fmtEur(d.amount)}`) : null,
        h("div", { class: "why" }, d.explanation),
        h("div", { class: "chips" }, d.citations.map(evChip)))),
    h("h3", { class: "subhead" }, "Courrier à l'assuré"),
    h("pre", { class: "letter" }, d.letter),
  ];
}

// readable names for the pipeline error states (the code stays visible on hover)
const STATE_LABELS = {
  invalid_input: "pièce manquante ou invalide",
  low_quality: "pièce de qualité insuffisante",
  extraction_failed: "lecture d'une pièce impossible",
  citation_invalid: "citation invalide",
  needs_human_review: "examen humain requis",
};
function stateLabel(code) { return STATE_LABELS[code] || code; }

// ---------------------------------------------------------------- views --
const VIEWS = { declarer: "declare", suivre: "follow", revue: "review" };
const HERO = {
  declare: ["Espace assuré", "Déclarer un sinistre",
    "Renseignez l'incident et joignez vos pièces : le dossier est instruit dès l'envoi."],
  follow: ["Espace sinistres", "Le système instruit le dossier",
    "Sept étapes visibles, de la lecture des pièces à une décision qui cite ses preuves et le contrat."],
  review: ["Espace gestionnaire", "File de revue",
    "Les dossiers que le système ne décide pas seul. Le gestionnaire tranche, avec un motif écrit."],
};
function showView(name, setHash) {
  const [eyebrow, title, lead] = HERO[name];
  $("hero-eyebrow").textContent = eyebrow;
  $("hero-title").textContent = title;
  $("hero-lead").textContent = lead;
  for (const v of ["declare", "follow", "review"]) {
    const el = $(`view-${v}`);
    el.hidden = false;
    el.classList.toggle("view-hidden", v !== name);
  }
  document.querySelectorAll(".tabs a").forEach((a) =>
    a.dataset.view === name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  if (setHash) {
    const hash = Object.keys(VIEWS).find((k) => VIEWS[k] === name);
    if (location.hash !== `#${hash}`) history.replaceState(null, "", `#${hash}`);
  }
  if (name === "review") loadReview();
  window.scrollTo(0, 0);
}
function route() { showView(VIEWS[location.hash.slice(1)] || "follow"); }
window.addEventListener("hashchange", route);

// ---------------------------------------------------------------- 1. declare --
async function loadPolicies() {
  const sel = $("f-policy");
  try {
    const list = await (await fetch("/api/policies")).json();
    sel.replaceChildren(...list.map((p) => h("option", { value: p.policy_id },
      `${p.policy_id} · ${(p.coverage || []).join(", ") || "aucune garantie"} · franchise ${p.deductible_eur ?? "?"} € · ${p.effective_from || "?"} au ${p.effective_to || "?"}`)),
      h("option", { value: "POL-INCONNUE" }, "POL-INCONNUE · police absente du registre"));
    const def = list.find((p) => p.policy_id === "POL-AUD-001");
    if (def) sel.value = def.policy_id;
  } catch (e) {
    sel.replaceChildren(h("option", { value: "" }, "Registre indisponible"));
  }
  $("f-date").value = new Date().toISOString().slice(0, 10);
}

document.querySelectorAll("#claim-form input[type=file]").forEach((inp) =>
  inp.addEventListener("change", () => {
    const out = document.querySelector(`.drop-files[data-for="${inp.name}"]`);
    out.textContent = [...inp.files].map((f) => f.name).join(", ");
  }));

$("claim-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const form = ev.target;
  const err = $("form-error");
  err.hidden = true;
  if (!form.incident_date.value) {
    err.textContent = "La date de l'incident est obligatoire.";
    err.hidden = false;
    form.incident_date.focus();
    return;
  }
  const data = new FormData(form);
  for (const [k, v] of [...data.entries()]) {
    if (v instanceof File && !v.name) data.delete(k);  // empty file inputs
  }
  if (!form.amount.value) data.delete("amount");
  const btn = $("submit");
  btn.disabled = true;
  btn.textContent = "Envoi en cours…";
  try {
    const r = await fetch("/api/claims", { method: "POST", body: data });
    const body = await r.json();
    if (!r.ok) throw new Error(body.detail || "Envoi refusé.");
    document.querySelectorAll(".demo").forEach((b) => b.setAttribute("aria-current", "false"));
    startRun("Votre déclaration", "Déclaration en ligne", body.claim_id, null);
    showTrace(body);
  } catch (e) {
    err.textContent = typeof e.message === "string" ? e.message : "Envoi impossible.";
    err.hidden = false;
  } finally {
    btn.disabled = false;
    btn.textContent = "Envoyer la déclaration";
  }
});

// ---------------------------------------------------------------- 3. review --
const ROUTE_BADGE = { fraud_review: ["alert", "Revue fraude"], human_review: ["warn", "Revue humaine"] };
const DONE_BADGE = { approve: "ok", refuse: "alert", more_info: "warn" };

async function refreshQueueCount() {
  try {
    const list = await (await fetch("/api/review")).json();
    const n = list.filter((x) => x.status === "pending").length;
    const c = $("queue-count");
    c.hidden = n === 0;
    c.textContent = n;
  } catch (e) { /* the count is a hint only */ }
}

async function loadReview() {
  const box = $("review-list");
  let list;
  try {
    list = await (await fetch("/api/review")).json();
  } catch (e) {
    box.replaceChildren(h("p", { class: "muted" }, "File indisponible."));
    return;
  }
  const pending = list.filter((x) => x.status === "pending");
  const done = list.filter((x) => x.status !== "pending");
  const c = $("queue-count");
  c.hidden = pending.length === 0;
  c.textContent = pending.length;
  box.replaceChildren(...[
    h("div", { class: "section-label" }, `En attente (${pending.length})`),
    pending.length ? pending.map(reviewCard) : h("div", { class: "empty-queue" },
      "Aucun dossier en attente. Instruisez un dossier qui part en revue (onglet 2) pour le voir arriver ici."),
    done.length ? h("div", { class: "section-label" }, `Traités (${done.length})`) : null,
    done.map(reviewCard),
  ].flat().filter(Boolean));
}

function reviewCard(x) {
  const [tone, label] = ROUTE_BADGE[x.route] || ["info", x.route];
  const pending = x.status === "pending";
  const card = h("div", { class: `rv ${pending ? `pending ${tone}` : "done"}` },
    h("div", { class: "rv-top" },
      h("h3", {}, h("span", { class: "claim" }, x.claim_id), x.title),
      h("span", { class: "rv-tags" }, h("span", { class: `badge ${tone}` }, label),
        h("span", { class: "pill mono" }, `fraude ${Number(x.fraud_score || 0).toFixed(2)}`))),
    h("p", { class: "why" }, x.explanation),
    x.reasons.length ? h("p", { class: "meta" }, "Motifs du système : ", h("span", { class: "mono" }, x.reasons.join(", "))) : null,
    h("p", { class: "meta" }, `Reçu le ${x.created_at}`));
  const open = h("button", { type: "button", class: "btn ghost", onclick: () => openReview(x) }, "Ouvrir le dossier");
  if (!pending) {
    card.append(h("div", { class: "rv-outcome" },
      h("span", {}, h("span", { class: `badge ${DONE_BADGE[x.status] || "info"}` }, x.status_label),
        ` le ${x.decided_at} · `, h("i", {}, x.note)), open));
    return card;
  }
  const note = h("textarea", { rows: "2", "aria-label": `Motif pour ${x.claim_id}`, placeholder: "Motif de la décision (obligatoire)" });
  const msg = h("p", { class: "form-error", role: "alert", hidden: true });
  const act = (action) => async () => {
    msg.hidden = true;
    const r = await fetch(`/api/review/${x.id}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, note: note.value }),
    });
    if (!r.ok) {
      msg.textContent = (await r.json()).detail || "Action refusée.";
      msg.hidden = false;
      return;
    }
    loadReview();
  };
  card.append(h("div", { class: "rv-act" }, note,
    h("div", { class: "rv-btns" }, open,
      h("button", { type: "button", class: "btn ok", onclick: act("approve") }, "Approuver"),
      h("button", { type: "button", class: "btn danger", onclick: act("refuse") }, "Refuser"),
      h("button", { type: "button", class: "btn neutral", onclick: act("more_info") }, "Demander des pièces"))), msg);
  return card;
}

async function openReview(x) {
  startRun("File de revue", x.title, x.claim_id, null);
  const r = await fetch(`/api/review/${x.id}`);
  if (!r.ok) { $("detail").replaceChildren(h("p", {}, "Dossier introuvable.")); return; }
  showTrace(await r.json());
  showStep(STEPS.length - 1);
}

$("clear-queue").addEventListener("click", async () => {
  if (!confirm("Vider la file de revue (dossiers en attente et traités) ?")) return;
  await fetch("/api/review", { method: "DELETE" });
  loadReview();
});

loadDemos();
loadPolicies();
refreshQueueCount();
route();
