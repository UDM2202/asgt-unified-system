/* Rule builder: edits conditions and actions, serialises them into hidden JSON fields on submit. */
(function () {
  "use strict";
  const form = document.getElementById("rule-form");
  if (!form) return;
  const meta = JSON.parse(document.getElementById("rule-meta").textContent);
  const triggerSelect = form.querySelector("[name=trigger_type]");
  const condHost = document.getElementById("conditions");
  const actHost = document.getElementById("actions");
  const varsHost = document.getElementById("template-vars");
  const state = {
    conditions: JSON.parse(form.querySelector("[name=conditions_json]").value || "[]"),
    actions: JSON.parse(form.querySelector("[name=actions_json]").value || "[]"),
  };

  const el = (tag, attrs = {}, ...children) => {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") node.className = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v);
    }
    children.flat().forEach((c) => node.append(c instanceof Node ? c : document.createTextNode(c)));
    return node;
  };
  const option = (value, label, selected) => el("option", { value, selected: selected ? "selected" : null }, label);
  const fields = () => meta.fields[triggerSelect.value] || [];
  const removeBtn = (label, onclick) =>
    el("button", { type: "button", class: "btn btn-ghost btn-icon !size-8 shrink-0", "aria-label": label, onclick },
      svg('<path d="m4 4 8 8M12 4l-8 8"/>'));
  function svg(path) {
    const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    s.setAttribute("width", "14"); s.setAttribute("height", "14"); s.setAttribute("viewBox", "0 0 16 16");
    s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor"); s.setAttribute("stroke-width", "1.5");
    s.setAttribute("stroke-linecap", "round"); s.innerHTML = path;
    return s;
  }

  // Value inputs: a select when the field has known choices, otherwise text.
  function valueInput(kind, value, onchange, opts = {}) {
    const choices = meta.choices[kind];
    if (choices) {
      const sel = el("select", { class: "select", "aria-label": opts.label || "Value", onchange: (e) => onchange(e.target.value) },
        option("", opts.placeholder || "Choose…", !value),
        choices.map(([v, l]) => option(v, l, v === value)));
      return sel;
    }
    if (kind === "choice") {
      return el("select", { class: "select", "aria-label": opts.label, onchange: (e) => onchange(e.target.value) },
        (opts.choices || []).map(([v, l]) => option(v, l, v === (value || opts.choices[0][0]))));
    }
    const multi = kind === "longtemplate";
    const input = el(multi ? "textarea" : "input", {
      class: multi ? "textarea !min-h-20" : "input",
      type: multi ? null : kind === "number" ? "number" : "text",
      placeholder: opts.placeholder || (kind === "labels" ? "Comma-separated" : ""),
      "aria-label": opts.label || "Value",
      oninput: (e) => onchange(e.target.value),
    });
    if (multi) input.textContent = value || ""; else input.value = value || "";
    return input;
  }

  // ------------------------------------------------------------------ Conditions
  function renderConditions() {
    condHost.replaceChildren();
    const available = fields();
    state.conditions.forEach((c, i) => {
      const f = available.find((x) => x.path === c.field) || available[0];
      if (!f) return;
      c.field = f.path;
      c.op = c.op || "equals";
      const ops = Object.entries(meta.operators).filter(([op]) => (op === "gt" ? f.kind === "number" : true));
      const noValue = meta.noValueOps.includes(c.op);
      condHost.append(
        el("div", { class: "grid grid-cols-[minmax(0,1fr)_9rem_minmax(0,1.2fr)_auto] gap-2 items-start" },
          el("select", { class: "select", "aria-label": "Field", onchange: (e) => { c.field = e.target.value; c.value = ""; renderConditions(); } },
            available.map((x) => option(x.path, x.label, x.path === c.field))),
          el("select", { class: "select", "aria-label": "Comparison", onchange: (e) => { c.op = e.target.value; renderConditions(); } },
            ops.map(([op, label]) => option(op, label, op === c.op))),
          noValue ? el("span") : valueInput(c.op === "in" ? "text" : f.kind, c.value, (v) => (c.value = v),
            { placeholder: c.op === "in" ? "Separate values with commas" : "Choose…" }),
          removeBtn("Remove condition", () => { state.conditions.splice(i, 1); renderConditions(); }))
      );
    });
    if (!available.length) condHost.append(el("p", { class: "text-sm text-ink-faint" }, "Pick a trigger first."));
  }
  form.querySelector("[data-add-condition]").addEventListener("click", () => {
    const f = fields()[0];
    if (!f) return;
    state.conditions.push({ field: f.path, op: "equals", value: "" });
    renderConditions();
  });

  // ------------------------------------------------------------------ Actions
  function renderActions() {
    actHost.replaceChildren();
    state.actions.forEach((a, i) => {
      const def = meta.actions[a.type];
      a.params = a.params || {};
      const body = el("div", { class: "grid sm:grid-cols-2 gap-3 px-4 py-4" });
      def.params.forEach((p) => {
        if (a.type === "send_whatsapp") {
          const mode = a.params.mode || "text";
          if (mode === "text" && ["template_name", "language", "template_params"].includes(p.name)) return;
          if (mode === "template" && p.name === "message") return;
        }
        const wide = ["longtemplate"].includes(p.kind) || p.name === "title";
        const input = valueInput(p.kind, a.params[p.name], (v) => {
          a.params[p.name] = v;
          if (p.name === "mode") renderActions();
        }, { label: p.label, choices: p.choices, placeholder: p.required ? "Choose…" : "Optional" });
        input.id = `a${i}-${p.name}`;
        body.append(
          el("div", { class: wide ? "sm:col-span-2" : "" },
            el("label", { class: "field-label", for: input.id }, p.label, p.required ? "" : el("span", { class: "font-normal text-ink-faint" }, " (optional)")),
            input,
            p.help ? el("p", { class: "field-help" }, p.help) : "")
        );
      });
      actHost.append(
        el("li", { class: "rounded-lg border border-line bg-surface" },
          el("div", { class: "flex items-center gap-3 px-4 h-11 border-b border-line" },
            el("span", { class: "grid place-items-center size-5 rounded-full bg-sunken text-2xs font-medium num" }, String(i + 1)),
            el("span", { class: "flex-1 text-sm font-medium" }, def.label),
            i > 0 ? el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => { [state.actions[i - 1], state.actions[i]] = [state.actions[i], state.actions[i - 1]]; renderActions(); } }, "Move up") : "",
            removeBtn(`Remove ${def.label}`, () => { state.actions.splice(i, 1); renderActions(); })),
          body)
      );
    });
  }
  const addAction = form.querySelector("[data-add-action]");
  const picker = el("select", { class: "select !w-auto !h-7 text-xs ml-1", "aria-label": "Action to add" },
    option("", "Choose an action…", true),
    Object.entries(meta.actions).map(([type, a]) => option(type, a.label)));
  addAction.replaceWith(el("div", { class: "mt-2 flex items-center gap-1 text-sm text-ink-muted" }, "Add", picker));
  picker.addEventListener("change", () => {
    if (!picker.value) return;
    state.actions.push({ type: picker.value, params: picker.value === "send_whatsapp" ? { mode: "text" } : {} });
    picker.value = "";
    renderActions();
    actHost.lastElementChild.querySelector("input, select, textarea")?.focus();
  });

  // ------------------------------------------------------------------ Template variables
  function renderVars() {
    varsHost.replaceChildren(
      ...(meta.vars[triggerSelect.value] || []).map((v) =>
        el("li", {},
          el("button", {
            type: "button",
            class: "chip h-6 font-mono hover:border-ink hover:text-ink",
            title: "Copy",
            onclick: async (e) => {
              const text = `{{ ${v} }}`;
              try { await navigator.clipboard.writeText(text); window.hubToast && window.hubToast(`Copied ${text}`); }
              catch { /* clipboard blocked: nothing to do */ }
            },
          }, v)))
    );
  }

  triggerSelect.addEventListener("change", () => {
    const valid = new Set(fields().map((f) => f.path));
    state.conditions = state.conditions.filter((c) => valid.has(c.field));
    renderConditions();
    renderVars();
  });

  form.addEventListener("submit", () => {
    form.querySelector("[name=conditions_json]").value = JSON.stringify(state.conditions);
    form.querySelector("[name=actions_json]").value = JSON.stringify(state.actions);
  });

  renderConditions();
  renderActions();
  renderVars();
})();
