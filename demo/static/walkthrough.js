// Both versions of the demo render the same page hooks and use the same copy.
(() => {
  const assets = new URL(".", document.currentScript.src);
  const key = "mrf-walkthrough-v1:" + assets.pathname;
  const copy = new Map();
  const $ = selector => document.querySelector(selector);
  const hook = name => $(`[data-guide="${name}"]`);
  const preferences = { walkthrough: true, hints: true };
  function loadPreferences() {
    for (const name of Object.keys(preferences)) {
      try { preferences[name] = localStorage.getItem(key + ":" + name) !== "off"; } catch {}
    }
  }
  let state;
  let overlay, target;
  function restore() {
    loadPreferences();
    state = { mode: "new", seen: [], quantities: false };
    try { Object.assign(state, JSON.parse(localStorage.getItem(key))); } catch {}
    // The Engineer-first tour used seeded request 1. A Supervisor tour starts
    // with a null ID and receives a new ID only after the form is submitted.
    if (state.mode === "guided" && (state.requestId === undefined || state.requestId === 1)) {
      state.mode = "new";
      state.requestId = null;
      state.quantities = false;
      save();
    }
  }
  restore();
  const dashboardPath = "/dashboard?role=Supervisor";
  const sampleFormPath = "/new?role=Supervisor&walkthrough=start";
  function save() {
    try { localStorage.setItem(key, JSON.stringify(state)); } catch {}
  }
  function remember(id) {
    if (!state.seen.includes(id)) state.seen.push(id);
    save();
  }
  function remove() {
    target?.classList.remove("tour-highlight");
    target = null;
    overlay?.remove();
    overlay = null;
  }
  function dismiss() {
    const previousTarget = target;
    remove();
    const focusTarget = previousTarget?.matches("a, button, input, summary") ? previousTarget :
      previousTarget?.querySelector("a, button, input, summary");
    focusTarget?.focus({ preventScroll: true });
  }
  function leave() {
    state.mode = "explore";
    save();
    dismiss();
  }
  function openPath(path) {
    if ($('.brand[href^="#/"]')) location.hash = path;
    else location.assign(path);
  }
  function start() {
    if (!preferences.walkthrough) return;
    state.mode = "guided";
    state.requestId = null;
    state.quantities = false;
    state.seen = [];
    save();
    remove();
    const main = $("#main");
    if (main.dataset.page === "/dashboard" && main.dataset.role === "Supervisor") render();
    else openPath(dashboardPath);
  }
  function button(text, action, primary = false) {
    const control = document.createElement("button");
    control.type = "button";
    control.className = primary ? "" : "secondary";
    control.textContent = text;
    control.addEventListener("click", action);
    return control;
  }
  function prompt(id, anchor, controls, options = {}) {
    remove();
    const entry = copy.get(id);
    if (!entry) return;
    const [title, body] = options.words || entry;
    const welcome = id === "First visit";
    overlay = document.createElement(welcome ? "dialog" : "aside");
    overlay.className = welcome ? "tour-welcome" : "tour-coach";
    if (!welcome) overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-labelledby", "tour-heading");
    overlay.setAttribute("aria-describedby", "tour-message");
    const heading = document.createElement("h2");
    heading.id = "tour-heading";
    heading.textContent = title;
    const message = document.createElement("p");
    message.id = "tour-message";
    // Only the authored **bold** syntax is interpreted; text stays text.
    for (const [index, part] of body.split("**").entries()) {
      const node = index % 2 ? document.createElement("strong") : document.createTextNode("");
      node.textContent = part;
      message.append(node);
    }
    const footer = document.createElement("div");
    footer.className = "tour-controls";
    footer.append(...controls);
    overlay.append(heading, message, footer);
    document.body.append(overlay);
    if (welcome) {
      overlay.addEventListener("cancel", event => { event.preventDefault(); leave(); });
      overlay.showModal();
      return;
    }
    target = anchor || $("main h1");
    target.classList.add("tour-highlight");
    const rect = target.getBoundingClientRect();
    const header = $(".top");
    const visibleTop = header && getComputedStyle(header).position === "sticky"
      ? Math.max(0, header.getBoundingClientRect().bottom) : 0;
    const viewport = $(".app-viewport");
    if (rect.bottom <= visibleTop || rect.top >= viewport.getBoundingClientRect().bottom) {
      target.scrollIntoView({ block: "nearest" });
      const top = target.getBoundingClientRect().top;
      if (top < visibleTop) viewport.scrollBy(0, top - visibleTop - 8);
    }
    if (state.mode === "guided") {
      const control = target.matches("a, button, input") ? target : target.querySelector("a, input:not([type=hidden]), button");
      (control || footer.lastElementChild)?.focus({ preventScroll: true });
    }
  }
  function step(id, anchor, next, label, words) {
    const actions = [button("Skip tour", leave)];
    if (next) actions.push(button(label || "Next", next, true));
    prompt(id, anchor, actions, { words });
  }
  function pageHint(id, anchor, after = dismiss) {
    if (!preferences.hints || !anchor || anchor.disabled || state.seen.includes(id)) return false;
    remember(id);
    prompt(id, anchor, [button("Got it", after, true)]);
    return true;
  }
  function context(page, role) {
    if (page === "/dashboard") {
      if (pageHint("Dashboard", hook("tasks"), () => { remove(); context(page, role); })) return;
      if (role === "Supervisor") pageHint("Supervisor dashboard", hook("mine"));
      return;
    }
    if (page === "/new" || page.endsWith("/edit")) {
      const edit = page.endsWith("/edit");
      pageHint(edit ? "Edit Material Request" : "New Material Request",
               $(edit ? ".form-footer button" : '[name="complaint"]'));
      return;
    }
    const ids = { "/approvals": "Approvals", "/inventory": "Inventory", "/purchasing": "Purchasing",
      "/release": "Stock Release", "/deliveries": "Deliveries", "/notifications": "Notifications",
      "/audit": "Audit Logs", "/settings": "Settings / User Management", "/users": "Settings / User Management",
      "/support": "Support" };
    if (ids[page]) pageHint(ids[page], page === "/support" ? hook("restart") : $("main table thead, main .empty"));
  }
  function guided(page, role) {
    if (!state.requestId) {
      const path = new URL(location.hash.startsWith("#/") ? location.hash.slice(1) : location.href, location.origin);
      const submitted = page.match(/^\/mrf\/(\d+)$/);
      if (submitted && path.searchParams.get("walkthrough") === "submitted") {
        state.requestId = Number(submitted[1]);
        save();
      } else if (page === "/dashboard" && role === "Supervisor") {
        step("Supervisor · Dashboard", hook("tasks"), () => openPath(sampleFormPath), "New Request");
        return;
      } else if (page === "/new" && role === "Supervisor" && $('[name="walkthrough"]')) {
        step("Supervisor · Create request", $(".form-footer button"));
        return;
      } else {
        step("Return to dashboard", $("main h1"), () => openPath(dashboardPath), "Open dashboard");
        return;
      }
    }
    const id = state.requestId;
    const requestPath = `/mrf/${id}`;
    const stockLink = $('.mrf-tabs a:last-child');
    const note = $(`[data-note-mrf="${id}"]`);
    const stage = $(".detail-grid")?.dataset;
    const resume = () => openPath(`${requestPath}?role=${encodeURIComponent(role)}`);
    if (note && note.dataset.pending === "1") {
      const action = $(".delivery form, .delivery .button");
      step(note.dataset.final === "1" ? "Final delivery note" : "Delivery note", action);
    } else if (page === `/pr/${id}` && hook("order")) {
      step("Purchase requisition", hook("order"));
    } else if (page === `/po/${id}` && hook("receive")) {
      step("Purchase order", hook("receive"));
    } else if (page === requestPath || page === requestPath + "/stock") {
      const stock = page.endsWith("/stock");
      const review = $(".detail-aside .panel-action form, .detail-aside .panel-action a");
      if (!stage) return;
      if (stage.stage === "Closed") {
        step("MRF · Closed", $(".detail-title .closed"), leave, "Finish walkthrough",
             [copy.get("MRF · Closed")[0], copy.get("MRF · Closed")[1].replace(" **Finish walkthrough**", "")]);
      } else if (stage.stage === "Engineer review" && role !== "Engineer") {
        step("Supervisor · Submitted", review);
      } else if (stage.stage === "Engineer review" && !state.quantities && !stock) {
        step("MRF · Request details", hook("materials").querySelector("h2"), () => {
          state.quantities = true; save(); render();
        }, "Next", stage.sampleQuantities === "1" ? null :
          ["Check the quantities.", "Review the requested items and quantities before approving."]);
      } else if (stage.stage === "Engineer review") {
        step("MRF · Engineer review", review);
      } else if (stage.stage === "Manager review") {
        step("MRF · Manager review", review);
      } else if (!stock) {
        step("MRF · In fulfilment", stockLink, null, null, stage.sampleSplit === "1" ? null :
          ["See how the request was split.", "Open Stock & delivery to see the reserved quantities and any outstanding purchases."]);
      } else {
        const pending = $('.delivery[data-pending="1"] a');
        const release = hook("stock")?.querySelector(".panel-action");
        const pr = $(`.documents a[href*="/pr/${id}?"]`);
        const po = $(`.documents a[href*="/po/${id}?"]`);
        if (pending) {
          const final = pending.closest(".delivery").dataset.final === "1";
          step(final ? "Final delivery note" : "Delivery note", pending, () => pending.click(), "Open delivery note");
        } else if (release) step("Stock & delivery · First release", release);
        else if (hook("order")) step("Purchase requisition", pr, () => pr.click(), "Open requisition");
        else if (hook("release")) step("Stock & delivery · Purchased materials", hook("release"));
        else if (hook("receive")) step("Purchase order", po, () => po.click(), "Open purchase order");
      }
    } else {
      step("Return to dashboard", $("main h1"), resume, "Resume walkthrough",
           [`Return to MRF-${String(id).padStart(4, "0")}.`, "Continue the walkthrough from the request’s current stage."]);
    }
  }
  function render() {
    remove();
    const main = $("#main");
    for (const input of document.querySelectorAll("[data-preference]")) {
      input.checked = preferences[input.dataset.preference];
    }
    const restart = hook("restart");
    if (restart) {
      restart.disabled = !preferences.walkthrough;
      restart.title = restart.disabled ? "Enable Guided walkthrough in Settings to restart." : "";
    }
    if (!main || !copy.size) return;
    if (preferences.walkthrough && state.mode === "new") {
      prompt("First visit", null, [button("Explore on my own", () => { leave(); render(); }),
                                  button("Start as Supervisor", start, true)]);
    } else if (preferences.walkthrough && state.mode === "guided") guided(main.dataset.page, main.dataset.role);
    else context(main.dataset.page, main.dataset.role);
  }
  function applyPreferences() {
    if (!preferences.walkthrough && state.mode !== "explore") {
      state.mode = "explore";
      save();
    }
    render();
  }
  document.addEventListener("change", event => {
    const name = event.target.dataset.preference;
    if (!Object.hasOwn(preferences, name)) return;
    preferences[name] = event.target.checked;
    try { localStorage.setItem(key + ":" + name, preferences[name] ? "on" : "off"); } catch {}
    applyPreferences();
  });
  window.addEventListener("storage", event => {
    if (!Object.keys(preferences).some(name => event.key === key + ":" + name)) return;
    loadPreferences();
    applyPreferences();
  });
  document.addEventListener("click", event => {
    if (event.target.closest('[data-guide="restart"]')) start();
    if (preferences.walkthrough && event.target.closest(".new-request") && state.mode === "guided" && !state.requestId &&
        $("#main").dataset.page === "/dashboard") {
      event.preventDefault();
      openPath(sampleFormPath);
    }
  });
  document.addEventListener("toggle", event => {
    if (!event.target.matches?.(".profile") || state.mode !== "explore") return;
    const menu = event.target.querySelector("div");
    if (event.target.open) pageHint("Account menu", menu);
    else if (target === menu) remove();
  }, true);
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && overlay && state.mode !== "new") {
      if (state.mode === "guided") leave(); else remove();
    }
  });
  window.addEventListener("mrf:render", render);
  window.addEventListener("pageshow", event => { if (event.persisted) {
    restore();
    render();
  } });
  render();
  fetch(new URL("walkthrough-copy.md", assets)).then(response => {
    if (!response.ok) throw new Error("Walkthrough copy unavailable");
    return response.text();
  }).then(markdown => {
    for (const line of markdown.split(/\r?\n/)) {
      const cells = line.split("|").map(cell => cell.trim());
      const match = cells[3]?.match(/^\*\*(.+?)\*\*\s*(.*)$/);
      if (match) copy.set(cells[1], [match[1], match[2]]);
    }
    render();
  }).catch(error => console.warn(error));
})();
