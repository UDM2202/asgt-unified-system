/* ASGT Hub client behaviour. Plain JS on top of htmx; no framework. */
(function () {
  "use strict";

  // ---------------------------------------------------------------- Theme
  const media = window.matchMedia("(prefers-color-scheme: dark)");
  function applyTheme(choice) {
    const dark = choice === "dark" || (choice === "system" && media.matches);
    document.documentElement.classList.toggle("dark", dark);
    document.querySelectorAll("[data-theme-choice]").forEach((el) => {
      el.setAttribute("aria-checked", String(el.dataset.themeChoice === choice));
    });
  }
  function currentTheme() {
    return localStorage.getItem("theme") || "system";
  }
  media.addEventListener("change", () => applyTheme(currentTheme()));
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-theme-choice]");
    if (!btn) return;
    localStorage.setItem("theme", btn.dataset.themeChoice);
    applyTheme(btn.dataset.themeChoice);
  });

  // ---------------------------------------------------------------- Toasts
  function toast(message, tone) {
    const host = document.getElementById("toasts");
    if (!host || !message) return;
    const el = document.createElement("div");
    el.className = "toast";
    el.setAttribute("role", "status");
    if (tone === "error") el.classList.add("!bg-danger");
    el.textContent = message;
    host.appendChild(el);
    hideLater(el);
  }
  function hideLater(el) {
    setTimeout(() => {
      el.style.transition = "opacity 200ms";
      el.style.opacity = "0";
      setTimeout(() => el.remove(), 220);
    }, 3800);
  }
  window.hubToast = toast;
  document.body.addEventListener("toast", (e) => toast(e.detail.value || e.detail.message, e.detail.tone));

  // ---------------------------------------------------------------- Modal
  const modal = () => document.getElementById("modal");
  document.body.addEventListener("htmx:afterSwap", (e) => {
    if (e.detail.target.id === "modal-content") {
      const d = modal();
      if (!d.open) d.showModal();
      const first = d.querySelector("[autofocus], input:not([type=hidden]), textarea, select");
      if (first) first.focus();
    }
  });
  document.body.addEventListener("closeModal", () => {
    const d = modal();
    if (d && d.open) d.close();
  });
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-close-modal]")) modal().close();
    // Clicking the backdrop closes the dialog.
    if (e.target === modal()) modal().close();
  });
  document.addEventListener("close", (e) => {
    if (e.target === modal()) document.getElementById("modal-content").innerHTML = "";
  }, true);

  // ---------------------------------------------------------------- Menus (<details data-menu>)
  document.addEventListener("click", (e) => {
    document.querySelectorAll("details[data-menu][open]").forEach((d) => {
      if (!d.contains(e.target) || e.target.closest("[data-menu-close]")) d.removeAttribute("open");
    });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") document.querySelectorAll("details[data-menu][open]").forEach((d) => d.removeAttribute("open"));
  });

  // ---------------------------------------------------------------- Errors from htmx
  document.body.addEventListener("htmx:responseError", (e) => {
    if (e.detail.xhr.getResponseHeader("HX-Trigger")) return; // the server sent its own message
    const status = e.detail.xhr.status;
    const msg =
      status === 403 ? "You don't have permission to do that."
      : status === 404 ? "That item no longer exists."
      : "Something went wrong on the server. Try again.";
    toast(msg, "error");
  });
  document.body.addEventListener("htmx:sendError", () => toast("Can't reach the server. Check your connection.", "error"));

  // ---------------------------------------------------------------- Keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    const t = e.target;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (t.closest("input, textarea, select, [contenteditable]") || (modal() && modal().open)) return;
    if (e.key === "c") {
      const trigger = document.querySelector("[data-shortcut='c']");
      if (trigger) { e.preventDefault(); trigger.click(); }
    }
    if (e.key === "/") {
      const search = document.querySelector("[data-shortcut='/']");
      if (search) { e.preventDefault(); search.focus(); }
    }
  });

  // ---------------------------------------------------------------- Sidebar (mobile)
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-sidebar-toggle]")) {
      document.getElementById("sidebar").classList.toggle("-translate-x-full");
      document.getElementById("sidebar-scrim").classList.toggle("hidden");
    }
  });

  // ---------------------------------------------------------------- Kanban board
  function initBoard(root) {
    root.querySelectorAll("[data-board-column]").forEach((col) => {
      if (col._sortable || !window.Sortable) return;
      col._sortable = Sortable.create(col, {
        group: "board",
        animation: 140,
        easing: "cubic-bezier(.2,.8,.2,1)",
        ghostClass: "sortable-ghost",
        chosenClass: "sortable-chosen",
        dragClass: "sortable-drag",
        filter: "[data-no-drag]",
        delay: 120,
        delayOnTouchOnly: true,
        onEnd(evt) {
          const card = evt.item;
          const target = evt.to;
          if (evt.from === target && evt.oldIndex === evt.newIndex) return;
          const order = Array.from(target.querySelectorAll("[data-task-id]")).map((el) => el.dataset.taskId);
          const values = { status: target.dataset.boardColumn, order: order.join(",") };
          updateCounts(root);
          htmx.ajax("POST", card.dataset.moveUrl, { values, swap: "none", source: card }).then(() => {}, () => {});
        },
      });
    });
  }
  function updateCounts(root) {
    root.querySelectorAll("[data-board-column]").forEach((col) => {
      const count = document.querySelector(`[data-count-for="${col.dataset.boardColumn}"]`);
      if (count) count.textContent = col.querySelectorAll("[data-task-id]").length;
      const empty = col.querySelector("[data-empty]");
      if (empty) empty.hidden = col.querySelectorAll("[data-task-id]").length > 0;
    });
  }
  // If a move is refused, reload the board so it shows the true state.
  document.body.addEventListener("htmx:responseError", (e) => {
    const board = document.querySelector("[data-board]");
    if (board && e.detail.elt && e.detail.elt.closest("[data-board]")) {
      htmx.ajax("GET", board.dataset.refreshUrl, { target: "[data-board]", select: "[data-board]", swap: "outerHTML" });
    }
  });

  // ---------------------------------------------------------------- @mention autocomplete
  function initMentions(root) {
    root.querySelectorAll("textarea[data-mentions]").forEach((ta) => {
      if (ta._mentions) return;
      ta._mentions = true;
      let people = null;
      const list = document.createElement("div");
      list.className = "menu hidden max-h-56 overflow-auto";
      list.setAttribute("role", "listbox");
      ta.parentElement.classList.add("relative");
      ta.parentElement.appendChild(list);
      let active = 0;
      let matches = [];

      async function load() {
        if (people) return people;
        const res = await fetch(ta.dataset.mentions, { headers: { Accept: "application/json" } });
        people = res.ok ? await res.json() : [];
        return people;
      }
      function token() {
        const before = ta.value.slice(0, ta.selectionStart);
        const m = before.match(/(^|\s)@([\w.-]*)$/);
        return m ? m[2] : null;
      }
      function close() { list.classList.add("hidden"); matches = []; }
      function render() {
        list.innerHTML = "";
        matches.forEach((p, i) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "menu-item";
          if (i === active) b.classList.add("bg-sunken");
          b.innerHTML = `<span class="font-medium"></span><span class="text-ink-faint text-xs"></span>`;
          b.children[0].textContent = p.name;
          b.children[1].textContent = "@" + p.handle;
          b.addEventListener("mousedown", (ev) => { ev.preventDefault(); pick(p); });
          list.appendChild(b);
        });
        list.style.left = "0";
        list.style.top = "100%";
        list.classList.toggle("hidden", matches.length === 0);
      }
      function pick(p) {
        const pos = ta.selectionStart;
        const before = ta.value.slice(0, pos).replace(/@([\w.-]*)$/, "@" + p.handle + " ");
        ta.value = before + ta.value.slice(pos);
        ta.selectionStart = ta.selectionEnd = before.length;
        close();
        ta.focus();
      }
      ta.addEventListener("input", async () => {
        const q = token();
        if (q === null) return close();
        const all = await load();
        const needle = q.toLowerCase();
        matches = all.filter((p) => p.handle.toLowerCase().startsWith(needle) || p.name.toLowerCase().includes(needle)).slice(0, 6);
        active = 0;
        render();
      });
      ta.addEventListener("keydown", (e) => {
        if (!matches.length) return;
        if (e.key === "ArrowDown") { e.preventDefault(); active = (active + 1) % matches.length; render(); }
        else if (e.key === "ArrowUp") { e.preventDefault(); active = (active - 1 + matches.length) % matches.length; render(); }
        else if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pick(matches[active]); }
        else if (e.key === "Escape") { close(); }
      });
      ta.addEventListener("blur", () => setTimeout(close, 100));
    });
  }

  // Cmd/Ctrl+Enter submits the form a textarea belongs to.
  document.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && e.target.matches("textarea")) {
      const form = e.target.closest("form");
      if (form) { e.preventDefault(); form.requestSubmit(); }
    }
  });

  // ---------------------------------------------------------------- Chart tooltips
  // An element with [data-tip] shows its <template data-tip-body> on hover and keyboard focus.
  // The template is rendered (and escaped) by the server, so it is cloned, never parsed from strings.
  const tip = document.createElement("div");
  tip.className = "chart-tip";
  tip.setAttribute("role", "tooltip");
  tip.hidden = true;
  function showTip(el) {
    const body = el.querySelector(":scope > template[data-tip-body]");
    if (!body) return hideTip();
    tip.replaceChildren(body.content.cloneNode(true));
    if (!tip.isConnected) document.body.appendChild(tip);
    tip.hidden = false;
    const r = el.getBoundingClientRect();
    const t = tip.getBoundingClientRect();
    const left = Math.max(8, Math.min(r.left + r.width / 2 - t.width / 2, window.innerWidth - t.width - 8));
    const top = r.top - t.height - 8 < 8 ? r.bottom + 8 : r.top - t.height - 8;
    tip.style.left = left + "px";
    tip.style.top = top + "px";
  }
  function hideTip() { tip.hidden = true; }
  function onTipEvent(e) {
    const el = e.target.closest && e.target.closest("[data-tip]");
    el ? showTip(el) : hideTip();
  }
  document.addEventListener("pointerover", onTipEvent);
  document.addEventListener("focusin", onTipEvent);
  document.addEventListener("focusout", hideTip);
  document.addEventListener("htmx:beforeSwap", hideTip);
  window.addEventListener("scroll", hideTip, true);

  // ---------------------------------------------------------------- Boot
  function init(root) {
    initBoard(root);
    initMentions(root);
    root.querySelectorAll("[data-autohide]").forEach(hideLater);
  }
  document.addEventListener("DOMContentLoaded", () => {
    applyTheme(currentTheme());
    init(document);
  });
  document.addEventListener("htmx:load", (e) => init(e.detail.elt));
})();
