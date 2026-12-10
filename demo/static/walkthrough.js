// Both versions of the demo render the same page hooks and use the same copy.
(() => {
  const assets = new URL(".", document.currentScript.src);
  const key = "mrf-walkthrough-v1:" + assets.pathname;
  const copy = new Map();
  const $ = selector => document.querySelector(selector);
  const hook = name => $(`[data-guide="${name}"]`);
  let state = { mode: "new", seen: [], quantities: false };
  let overlay, target, frame;
  try { Object.assign(state, JSON.parse(localStorage.getItem(key) || "{}")); } catch {}
  function save() {
    try { localStorage.setItem(key, JSON.stringify(state)); } catch {}
  }
  function remember(id) {
    if (!state.seen.includes(id)) state.seen.push(id);
    save();
  }
  function remove() {
    cancelAnimationFrame(frame);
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
    state.mode = "guided";
    state.quantities = false;
    state.seen = [];
    save();
    remove();
    const path = "/requests?role=Engineer";
    if ($("#main").dataset.page === "/requests" && $("#main").dataset.role === "Engineer" && sampleCard()) render();
    else openPath(path);
  }
  function button(text, action, primary = false) {
    const control = document.createElement("button");
    control.type = "button";
    control.className = primary ? "" : "secondary";
    control.textContent = text;
    control.addEventListener("click", action);
    return control;
  }
  function position() {
    if (!target || !overlay?.isConnected) return;
    const t = target.getBoundingClientRect();
    const box = overlay.getBoundingClientRect();
    const gap = 10;
    const clamp = (n, min, max) => Math.max(min, Math.min(n, max));
    let left = t.left, top = t.bottom + gap;
    if (left + t.width + box.width + 2 * gap <= innerWidth) {
      left = t.right + gap;
      top = t.top;
    } else if (t.left >= box.width + 2 * gap) {
      left = t.left - box.width - gap;
      top = t.top;
    } else if (top + box.height > innerHeight && t.top > box.height + gap) {
      top = t.top - box.height - gap;
    }
    overlay.style.left = clamp(left, gap, innerWidth - box.width - gap) + "px";
    overlay.style.top = clamp(top, gap, innerHeight - box.height - gap) + "px";
  }
  function reposition() {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(position);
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
    if (rect.bottom <= visibleTop || rect.top >= innerHeight) {
      target.scrollIntoView({ block: "nearest" });
      const top = target.getBoundingClientRect().top;
      if (top < visibleTop) window.scrollBy(0, top - visibleTop - 8);
    }
    position();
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
  const sampleCard = () => $('.request-card[href*="/mrf/1?"]');
  function pageHint(id, anchor, after = dismiss) {
    if (!anchor || state.seen.includes(id)) return false;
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
    const card = sampleCard();
    const stockLink = $('.mrf-tabs a:last-child');
    const note = $('[data-note-mrf="1"]');
    const stage = $(".detail-grid")?.dataset;
    const resume = () => openPath("/mrf/1?role=Engineer");
    if (page === "/requests" && card) {
      step("Material Requests", card);
    } else if (note && note.dataset.pending === "1") {
      const action = $(".delivery form, .delivery .button");
      step(note.dataset.final === "1" ? "Final delivery note" : "Delivery note", action);
    } else if (page === "/pr/1" && hook("order")) {
      step("Purchase requisition", hook("order"));
    } else if (page === "/po/1" && hook("receive")) {
      step("Purchase order", hook("receive"));
    } else if (page === "/mrf/1" || page === "/mrf/1/stock") {
      const stock = page.endsWith("/stock");
      const review = $(".detail-aside .panel-action form, .detail-aside .panel-action a");
      if (!stage) return;
      if (stage.stage === "Closed") {
        step("MRF · Closed", $(".detail-title .closed"), leave, "Finish walkthrough",
             [copy.get("MRF · Closed")[0], copy.get("MRF · Closed")[1].replace(" **Finish walkthrough**", "")]);
      } else if (stage.stage === "Engineer review" && !state.quantities && !stock) {
        step("MRF · Request details", hook("materials").querySelector("h2"), () => {
          state.quantities = true; save(); render();
        }, "Next", stage.sampleQuantities === "1" ? null :
          ["Check the quantities.", "Review the requested items and quantities before approving."]);
      } else if (stage.stage === "Engineer review") {
        step("MRF · Engineer review", review, null, null, role === "Engineer" ? null :
          ["Give the first approval.", "Switch to Engineer to review and approve the request."]);
      } else if (stage.stage === "Manager review") {
        step("MRF · Manager review", review);
      } else if (!stock) {
        step("MRF · In fulfilment", stockLink, null, null, stage.sampleSplit === "1" ? null :
          ["See how the request was split.", "Open Stock & delivery to see the reserved quantities and any outstanding purchases."]);
      } else {
        const pending = $('.delivery[data-pending="1"] a');
        const release = hook("stock")?.querySelector(".panel-action");
        const pr = $('.documents a[href*="/pr/1?"]');
        const po = $('.documents a[href*="/po/1?"]');
        if (pending) {
          const final = pending.closest(".delivery").dataset.final === "1";
          step(final ? "Final delivery note" : "Delivery note", pending, () => pending.click(), "Open delivery note");
        } else if (release) step("Stock & delivery · First release", release);
        else if (hook("order")) step("Purchase requisition", pr, () => pr.click(), "Open requisition");
        else if (hook("release")) step("Stock & delivery · Purchased materials", hook("release"));
        else if (hook("receive")) step("Purchase order", po, () => po.click(), "Open purchase order");
      }
    } else {
      step("Material Requests", $("main h1"), resume, "Resume walkthrough",
           ["Return to MRF-0001.", "Continue the walkthrough from the request’s current stage."]);
    }
  }
  function render() {
    remove();
    const main = $("#main");
    if (!main || !copy.size) return;
    if (state.mode === "new") {
      prompt("First visit", null, [button("Explore on my own", () => { leave(); render(); }),
                                  button("Start walkthrough", start, true)]);
    } else if (state.mode === "guided") guided(main.dataset.page, main.dataset.role);
    else context(main.dataset.page, main.dataset.role);
  }
  document.addEventListener("click", event => {
    if (event.target.closest('[data-guide="restart"]')) start();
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
  window.addEventListener("scroll", reposition, { passive: true });
  window.addEventListener("resize", reposition);
  window.addEventListener("mrf:render", render);
  window.addEventListener("pageshow", event => { if (event.persisted) {
    try { Object.assign(state, JSON.parse(localStorage.getItem(key))); } catch {}
    render();
  } });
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
