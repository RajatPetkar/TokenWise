const host = acquireVsCodeApi();
const el = (id) => document.getElementById(id);
const post = (type, data = {}) => host.postMessage({ type, ...data });
const log = el("log"),
  input = el("prompt"),
  send = el("send");
let state = { mode: "auto", turns: [], editable: [] },
  busy = false,
  stream,
  configProject,
  hasDraft = false;
function node(tag, text, cls) {
  const n = document.createElement(tag);
  if (text != null) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
function button(title, fn, cls) {
  const b = node("button", title, cls);
  b.onclick = fn;
  return b;
}
function notice(text, bad = false) {
  el("notice").textContent = text;
  el("notice").hidden = !text;
  el("notice").classList.toggle("error", bad);
}
function draft(text) {
  input.value = text;
  input.focus();
  input.setSelectionRange(text.length, text.length);
}
function setMode(mode) {
  state.mode = mode;
  for (const b of document.querySelectorAll("[data-mode]"))
    b.setAttribute("aria-pressed", String(mode === b.dataset.mode));
  el("privacy").textContent =
    mode === "local"
      ? "Only local Ollama"
      : mode === "auto"
        ? "Cloud fallback possible"
        : "Sends chat to cloud";
  el("preview").hidden = mode !== "auto";
}
function setBusy(on) {
  busy = on;
  send.textContent = on ? "Stop" : "Send";
  input.readOnly = on;
  for (const b of document.querySelectorAll("button:not(#send):not(#web)"))
    b.disabled = on;
}
function renderAnswer(parent, answer) {
  const source = markdownSource(answer);
  let last = 0;
  const codes = [];
  for (const m of source.matchAll(/\x60{3}([^\n]*)\n([\s\S]*?)\r?\n\x60{3}/g)) {
    appendMarkdown(parent, source.slice(last, m.index));
    const code = m[2].replace(/\n$/, "");
    codes.push(code);
    const box = node("div", null, "codebox");
    const language = (m[1].trim() || "text").toLowerCase();
    const pre = node("pre");
    const codeNode = node("code", null, "language-" + language);
    highlightCode(codeNode, code, language);
    pre.append(codeNode);
    box.append(node("small", language, "code-language"), button("Copy code", async (event) => {
      try {
        await navigator.clipboard.writeText(code);
        event.currentTarget.textContent = "Copied";
      } catch { notice("Select the code to copy it.", true); }
    }, "codecopy"), pre);
    parent.append(box);
    last = m.index + m[0].length;
  }
  appendMarkdown(parent, source.slice(last));
  return codes[0] ?? answer;
}

function highlightCode(parent, source, language) {
  const python = language === "python" || language === "py";
  const keywords = python
    ? "and as assert async await break class continue def del elif else except False finally for from global if import in is lambda nonlocal not or pass raise return True try while with yield None self"
    : "abstract assert boolean break byte case catch char class const continue default do double else enum extends final finally float for if implements import instanceof int interface long native new package private protected public return short static strictfp super switch synchronized this throw throws transient try void volatile while var let function async await true false null undefined";
  const pattern = /(\/\/[^\n]*|#[^\n]*|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b\d+(?:\.\d+)?\b|\b[A-Za-z_$][\w$]*\b)/g;
  let last = 0;
  for (const match of source.matchAll(pattern)) {
    parent.append(document.createTextNode(source.slice(last, match.index)));
    const token = match[0];
    let cls = "";
    if (/^(?:\/\/|#|\/\*)/.test(token)) cls = "syntax-comment";
    else if (/^["'`]/.test(token)) cls = "syntax-string";
    else if (/^\d/.test(token)) cls = "syntax-number";
    else if (keywords.split(" ").includes(token)) cls = "syntax-keyword";
    else if (/^[A-Z]/.test(token)) cls = "syntax-type";
    parent.append(cls ? node("span", token, cls) : document.createTextNode(token));
    last = match.index + token.length;
  }
  parent.append(document.createTextNode(source.slice(last)));
}

function markdownSource(text) {
  const value = text.replace(/\\(\*\*)/g, "$1");
  const lines = value.split("\n"), out = [];
  let fenced = false;
  const start = (line) =>
    /^\s*(?:public|private|protected)\s+(?:(?:static|final|\w+)\s+){1,4}\w+\s*\(/.test(line) ||
    /^\s*(?:def |class |import |from |if __name__\s*==|@\w|System\.|return\b|if\s*\(|for\s*\(|while\s*\(|(?:String|boolean|int|var)\s+\w+\s*=|\/\/|\/\*)/.test(line);
  const continuation = (line) =>
    /^\s{2,}\S/.test(line) ||
    /^\s*(?:\}|\);|\}\s*else|return\b|\/\/|\/\*|\*\/|System\.|(?:String|boolean|int|var)\s+\w+\s*=)/.test(line);
  for (let i = 0; i < lines.length;) {
    if (/^\s*```/.test(lines[i])) { fenced = !fenced; out.push(lines[i++]); continue; }
    if (fenced || !start(lines[i])) { out.push(lines[i++]); continue; }
    const begin = i++;
    while (i < lines.length) {
      if (!lines[i].trim()) {
        let next = i + 1;
        while (next < lines.length && !lines[next].trim()) next++;
        if (next < lines.length && continuation(lines[next])) { i = next; continue; }
        break;
      }
      if (!continuation(lines[i])) break;
      i++;
    }
    const snippet = lines.slice(begin, i).join("\n").trimEnd();
    out.push("```" + (/^\s*(?:public|private|protected)\b/.test(snippet) ? "java" : "python"), snippet, "```");
  }
  return out.join("\n");
}

function appendMarkdown(parent, text) {
  const lines = text.replace(/\n{3,}/g, "\n\n").split("\n");
  for (let i = 0; i < lines.length;) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    const heading = line.match(/^\s*(#{1,3})\s+(.+)/);
    if (heading) {
      const h = node("h" + heading[1].length);
      inlineMarkdown(h, heading[2]); parent.append(h); i++; continue;
    }
    if (/^\s*(?:[-*+]\s+|\d+\.\s+)/.test(line)) {
      const ordered = /^\s*\d+\./.test(line), list = node(ordered ? "ol" : "ul");
      while (i < lines.length && /^\s*(?:[-*+]\s+|\d+\.\s+)/.test(lines[i])) {
        const item = node("li"); inlineMarkdown(item, lines[i++].replace(/^\s*(?:[-*+]\s+|\d+\.\s+)/, "")); list.append(item);
      }
      parent.append(list); continue;
    }
    const p = node("p", null, "prose");
    while (i < lines.length && lines[i].trim() && !/^\s*#{1,3}\s|^\s*(?:[-*+]\s+|\d+\.\s+)/.test(lines[i])) {
      if (p.childNodes.length) p.append(document.createElement("br"));
      inlineMarkdown(p, lines[i++]);
    }
    parent.append(p);
  }
}

function inlineMarkdown(parent, text) {
  const pattern = /(\*\*([^*]+)\*\*|__([^_]+)__|`([^`]+)`|\*([^*]+)\*)/g;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    parent.append(document.createTextNode(text.slice(last, match.index)));
    const strong = match[2] || match[3], inline = match[4], italic = match[5];
    const el = strong ? node("strong", strong) : inline ? node("code", inline) : node("em", italic);
    parent.append(el);
    last = match.index + match[0].length;
  }
  parent.append(document.createTextNode(text.slice(last)));
}
function display(t) {
  const a = node("article");
  a.append(node("div", t.prompt, "question"), node("strong", t.meta.model));
  const code = renderAnswer(a, t.answer);
  const meta = [
    t.meta.reason,
    t.meta.usage?.total_tokens != null
      ? t.meta.usage.total_tokens + " tokens"
      : "",
    t.meta.cost != null ? "$" + Number(t.meta.cost.toPrecision(4)) : "",
    t.edited ? "Edited" : "",
  ];
  a.append(node("small", meta.filter(Boolean).join(" · ")));
  const actions = node("div", null, "actions");
  actions.append(
      button("Copy answer", async (event) => {
      const b = event.currentTarget;
      try {
        await navigator.clipboard.writeText(t.answer);
        b.textContent = "Copied";
      } catch {
        notice("Select the text to copy it.", true);
      }
    }),
  );
  if (t.meta.task !== "memory") {
    if (t.meta.mode === "local") {
      actions.append(button("Ask cloud instead", () => post("cloudRetry", { id: t.id })));
    }
    if (code !== t.answer && code.trim()) {
      actions.append(button("Create file", () => post("createFile", { text: code })));
    }
    for (const [title, rating] of [
      ["Helpful", 1],
      ["Reject", -1],
    ]) {
      const b = button(title, () => post("feedback", { id: t.id, rating }));
      b.setAttribute("aria-pressed", String(t.rating === rating));
      actions.append(b);
    }
  }
  if (state.editable.includes(t.id)) {
    actions.append(
      button("Review edit", () => {
        const review = node("div", null, "review"),
          text = node("textarea");
        text.value = code;
        text.rows = 9;
        text.setAttribute("aria-label", "Replacement code");
        review.append(
          node("small", "Review replacement · Edit before applying"),
          text,
          button(
            "Apply edit",
            () => {
              post("apply", { id: t.id, text: text.value });
              review.remove();
              actions.hidden = false;
            },
            "primary",
          ),
          button("Cancel", () => {
            review.remove();
            actions.hidden = false;
          }),
        );
        actions.hidden = true;
        a.append(review);
        text.focus();
      }),
    );
  }
  a.append(actions);
  log.append(a);
}
function render() {
  log.replaceChildren();
  if (!state.turns.length) {
    const hero = node("div", null, "hero");
    hero.append(
      node("span", "TOKENWISE", "eyebrow"),
      node("h2", "What are you working on?"),
      node(
        "p",
        "Select code and right-click to explain or fix it. Attach a file only when you need it.",
      ),
      button("Explain selection", () => post("attach", { action: "explain" })),
      button("Fix selection", () => post("attach", { action: "fix" })),
    );
    log.append(hero);
  }
  state.turns.forEach(display);
  el("choose").textContent = state.name + " ▾";
  el("savings").textContent = state.savings;
  const attachment = state.attachment;
  el("attachment").hidden = !attachment;
  if (attachment)
    el("attachment").textContent =
      attachment.name + " · " + attachment.size.toLocaleString() + " chars  ×";
  setMode(state.mode);
  setBusy(state.busy);
  inline(state.inline);
  el("agent").textContent = state.agent ? "Agent on" : "Agent off";
  el("agent").setAttribute("aria-pressed", String(!!state.agent));
  log.scrollTop = log.scrollHeight;
}
function inline(on) {
  el("inline").textContent =
    "Local inline suggestions · " + (on ? "On" : "Off");
  el("inline").setAttribute("aria-pressed", String(on));
}
function issue(type) {
  if (busy) {
    if (type === "send") post("stop");
    return;
  }
  if (!input.value.trim()) {
    input.focus();
    return;
  }
  notice("");
  post(type, { text: input.value });
}
window.addEventListener("message", ({ data: m }) => {
  switch (m.type) {
    case "state":
      state = m;
      render();
      break;
    case "draft":
      if (m.action === "fix") draft("Fix the selected code.");
      else if (m.action === "explain") draft("Explain the selected code.");
      else input.focus();
      notice("");
      break;
    case "clear":
    case "sent":
      draft("");
      notice("");
      el("outcomes").textContent = "";
      break;
    case "busy":
      setBusy(m.busy);
      break;
    case "begin":
      log.querySelector(".hero")?.remove();
      stream = node("div", "Thinking…", "prose");
      log.append(node("div", m.prompt, "question"), stream);
      hasDraft = false;
      log.scrollTop = log.scrollHeight;
      break;
    case "delta":
      if (stream) {
        if (!hasDraft) stream.textContent = "";
        hasDraft = true;
        stream.textContent += m.part;
        log.scrollTop = log.scrollHeight;
      }
      break;
    case "stats":
      el("dot").classList.toggle("online", m.online);
      if (m.online) {
        el("savings").textContent = m.savings;
        inline(m.inline);
      } else notice("Start TokenWise on this computer, then retry.", true);
      break;
    case "outcomes": {
      const o = m.outcomes;
      el("outcomes").textContent = Object.keys(o).length
        ? (o.accepted || 0) +
          " accepted · " +
          (o.edited || 0) +
          " edited · " +
          (o.rejected || 0) +
          " rejected"
        : "";
      break;
    }
    case "notice":
    case "error":
      notice(m.text, m.type === "error");
      break;
    case "instructions":
      configProject = m.project;
      el("notes").value = m.text;
      el("share").checked = m.share;
      el("preferences").showModal();
      break;
  }
});
for (const id of ["new", "web", "history", "choose", "instructions", "inline"])
  el(id).onclick = () => post(id);
for (const b of document.querySelectorAll("[data-mode]"))
  b.onclick = () => {
    setMode(b.dataset.mode);
    post("mode", { mode: state.mode });
    notice("");
  };
el("selection").onclick = () => post("attach");
el("file").onclick = () => post("attach", { whole: true });
el("folder").onclick = () => post("attachFolder");
el("agent").onclick = () => post("agent", { enabled: !state.agent });
el("attachment").onclick = () => post("detach");
el("preview").onclick = () => issue("preview");
send.onclick = () => issue("send");
input.oninput = () => notice("");
input.onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    if (!busy) issue("send");
  }
};
el("cancel").onclick = () => el("preferences").close();
el("rules").onsubmit = (e) => {
  e.preventDefault();
  post("saveInstructions", {
    text: el("notes").value,
    share: el("share").checked,
    project: configProject,
  });
  el("preferences").close();
};
post("ready");
