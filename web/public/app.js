// Shows the recorded answers. Everything from answers.json is set as text, never as markup.

const STATUS = {
  verified_xbrl: { label: "Verified in XBRL", marks: ["M3 13.5 7.5 18 15 6", "M10.5 16.5 12 18 20.5 6"] },
  found_in_text: { label: "Found in the filing text", marks: ["M4 13.5 9.5 19 20 5"] },
  unverifiable: { label: "Unverifiable", marks: ["M5 5 19 19", "M19 5 5 19"] },
};
const MODEL_NAMES = { "anthropic:claude-haiku-5-5": "Claude Haiku 5.5" };
const SEC_HOSTS = ["www.sec.gov", "data.sec.gov"];

function el(tag, props, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c != null));
  return node;
}

// XBRL tags are one long word: let the browser break them where a new word starts.
function breakable(text) {
  const parts = text.split(/(?<=[a-z:])(?=[A-Z])/);
  return parts.flatMap((part, i) => (i ? [document.createElement("wbr"), part] : [part]));
}

function link(text, url) {
  const known = url && URL.canParse(url) && SEC_HOSTS.includes(new URL(url).hostname);
  const node = known ? el("a", { href: url, target: "_blank", rel: "noopener" }) : el("span", {});
  node.append(...breakable(text.replaceAll("..", " to ")));
  return node;
}

function tick(status) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  for (const d of STATUS[status].marks) {
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}

function lightOnly(n) {
  for (const row of document.querySelectorAll(".ties > li")) {
    row.classList.toggle("lit", row.id === `tie-${n}`);
  }
}

function figureInText(f) {
  const a = el("a", { href: `#tie-${f.n}`, className: `fig ${f.status}` }, f.text);
  a.append(el("sup", { textContent: f.n }));
  a.setAttribute("aria-label", `${f.text}, ${STATUS[f.status].label.toLowerCase()}, source ${f.n}`);
  a.addEventListener("mouseenter", () => lightOnly(f.n));
  a.addEventListener("focus", () => lightOnly(f.n));
  a.addEventListener("click", (event) => {
    event.preventDefault(); // the address keeps naming the question
    lightOnly(f.n);
    document.getElementById(`tie-${f.n}`).scrollIntoView({ block: "nearest" });
  });
  return a;
}

function answerBody(a) {
  const p = el("p", { className: "answer", lang: a.lang });
  for (const piece of a.body) {
    if (piece.figure) {
      p.append(figureInText(a.figures.find((f) => f.n === piece.figure)));
    } else if (piece.undeclared) {
      const title = "Typed by the model without declaring its source";
      p.append(el("span", { className: "fig unverifiable", textContent: piece.undeclared, title }));
    } else {
      p.append(piece.text ?? "");
    }
  }
  if (p.textContent.length > 260) p.classList.add("long");
  return p;
}

function inputRow(input, lang) {
  const row = el("li", {}, el("code", { textContent: input.name }), " ");
  if (input.text) row.append(el("span", { lang, textContent: input.text }), ", ");
  row.append(link(input.source, input.url));
  return row;
}

function sourceOf(f, lang) {
  const box = el("div", { className: "from" });
  if (f.expression) {
    box.append(el("p", {}, "Recomputed: ", el("code", { textContent: f.expression })));
    box.append(el("ul", {}, ...f.inputs.map((i) => inputRow(i, lang))));
  } else if (f.source) {
    box.append(el("p", {}, link(f.source, f.url)));
  }
  if (f.excerpt) {
    const short = f.excerpt.length > 220 ? `${f.excerpt.slice(0, 220)}…` : f.excerpt;
    box.append(el("q", { textContent: short }));
  }
  if (f.status === "unverifiable") box.append(el("p", { textContent: f.message }));
  return box;
}

function tieRow(f, lang) {
  const state = el("span", { className: `state ${f.status}` }, tick(f.status), STATUS[f.status].label);
  const what = el("div", { className: "what" }, el("strong", { lang, textContent: f.text }), state);
  const number = el("span", { className: "n", textContent: f.n });
  return el("li", { id: `tie-${f.n}` }, number, what, sourceOf(f, lang));
}

function flag(title, lines) {
  const box = el("div", { className: "flag" }, el("p", { textContent: title }));
  if (lines.length) box.append(el("ul", {}, ...lines.map((t) => el("li", { textContent: t }))));
  return box;
}

function show(a, data) {
  const parts = [el("h2", { lang: a.lang, textContent: a.question }), answerBody(a)];
  if (a.figures.length) {
    parts.push(el("ol", { className: "ties" }, ...a.figures.map((f) => tieRow(f, a.lang))));
  }
  if (a.review) parts.push(flag(a.review.note, []));
  if (a.sent_back.length) {
    parts.push(flag("The verifier sent the first draft back once:", a.sent_back));
  }
  const cost = a.usd == null ? "" : `, $${Number(a.usd).toFixed(4)}`;
  const run = `${data.modelName}, ${a.tool_calls} tool calls, ${Math.round(a.seconds)} seconds${cost}.`;
  parts.push(el("p", { className: "meta", textContent: `${run} Recorded ${data.recorded}, shown unedited.` }));
  const next = data.answers[(data.answers.indexOf(a) + 1) % data.answers.length];
  const nextLink = el("a", { href: `#${next.id}`, lang: next.lang, textContent: next.question });
  parts.push(el("p", { className: "next" }, "Next question: ", nextLink));
  document.getElementById("paper").replaceChildren(...parts);
  const box = document.getElementById("questions");
  for (const q of box.querySelectorAll(".q")) {
    if (q.hash !== `#${a.id}`) {
      q.removeAttribute("aria-current");
      continue;
    }
    q.setAttribute("aria-current", "true");
    const hidden = q.offsetTop < box.scrollTop || q.offsetTop + q.offsetHeight > box.scrollTop + box.clientHeight - 60;
    if (hidden) box.scrollTop = q.offsetTop - 60; // an answer opened from its link
  }
}

function list(data) {
  const box = document.getElementById("questions");
  let company = null;
  for (const a of data.answers) {
    if (a.company !== company) {
      company = a.company;
      box.append(el("p", { className: "company", textContent: company }));
    }
    const q = el("a", { className: "q", href: `#${a.id}`, lang: a.lang, textContent: a.question });
    if (a.outcome !== "answered") {
      const label = a.outcome === "declined" ? "Declined" : "Stopped with an error";
      q.append(el("small", { lang: "en", textContent: label }));
    }
    box.append(q);
  }
  const n = (outcome) => data.answers.filter((a) => a.outcome === outcome).length;
  const stopped = n("error") ? `, ${n("error")} stopped` : "";
  document.getElementById("count").textContent =
    `${data.answers.length} questions, chosen beforehand and asked once each: ` +
    `${n("answered")} answered, ${n("declined")} declined${stopped}. All of them are here.`;
}

async function main() {
  const paper = document.getElementById("paper");
  const response = await fetch("answers.json");
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const data = await response.json();
  data.modelName = MODEL_NAMES[data.model] ?? data.model;
  const current = () => data.answers.find((a) => `#${a.id}` === location.hash);
  list(data);
  show(current() ?? data.answers[0], data);
  addEventListener("hashchange", () => {
    const a = current();
    if (!a) return; // a link to a section, not to a question
    show(a, data);
    const top = paper.getBoundingClientRect().top;
    if (top < 0 || top > innerHeight * 0.6) paper.scrollIntoView();
  });
}

main().catch((err) => {
  const text = `The recorded answers could not be loaded (${err.message}). Reload the page to try again.`;
  document.getElementById("paper").replaceChildren(el("p", { textContent: text }));
});
