import { loadPyodide } from "./runtime/pyodide.mjs";

const home = "/dashboard?role=Supervisor";
const runtimeURL = new URL("./runtime/", import.meta.url).href;
const dbFile = "/demo.sqlite3";
let python;
let storage;
let dispatch;
let firstRequest = true;

async function readFile(name) {
  const response = await fetch(new URL(name, import.meta.url));
  if (!response.ok) throw new Error(`Could not load ${name}.`);
  return response.text();
}

async function openStorage() {
  const scope = new URL(".", import.meta.url).pathname;
  // Returning visitors may already have requests saved under the original database name.
  const legacyName = `superfine-mrf:${scope}`;
  const databases = await indexedDB.databases?.();
  const name = !databases || databases.some(db => db.name === legacyName) ? legacyName : `beam-mrf:${scope}`;
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(name, 1);
    request.onupgradeneeded = () => request.result.createObjectStore("demo");
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

// Each request reads the latest snapshot. The transaction serializes tabs and
// commits a completed workflow change before the new screen is displayed.
function runRequest(path, form) {
  return new Promise((resolve, reject) => {
    let result;
    let error;
    const transaction = storage.transaction("demo", "readwrite");
    const store = transaction.objectStore("demo");
    const read = store.get("sqlite");
    read.onsuccess = () => {
      try {
        if (read.result) python.FS.writeFile(dbFile, read.result);
        else if (python.FS.analyzePath(dbFile).exists) python.FS.unlink(dbFile);
        const initialize = firstRequest || !read.result;
        result = JSON.parse(dispatch(path, form, initialize));
        if (initialize || form !== null) store.put(python.FS.readFile(dbFile), "sqlite");
      } catch (cause) {
        error = cause;
        transaction.abort();
      }
    };
    transaction.oncomplete = () => {
      firstRequest = false;
      resolve(result);
    };
    transaction.onabort = () => reject(error || transaction.error);
  });
}

function show(result) {
  const page = new DOMParser().parseFromString(result.html, "text/html");
  document.title = page.title || "Beam MRF Portal";
  const picker = page.querySelector('script[src="/materials.js"]');
  picker?.remove();
  for (const element of page.querySelectorAll('a[href^="/"]')) {
    element.setAttribute("href", "#" + element.getAttribute("href"));
  }
  for (const element of page.querySelectorAll('use[href^="/"]')) {
    element.setAttribute("href", "." + element.getAttribute("href"));
  }
  for (const element of page.querySelectorAll('img[src^="/"]')) {
    element.setAttribute("src", "." + element.getAttribute("src"));
  }
  document.body.className = page.body.className;
  document.body.replaceChildren(...page.body.childNodes);
  if (picker) initMaterialPicker();
  window.scrollTo(0, 0);
  window.dispatchEvent(new Event("mrf:render"));
}

function reportError(error) {
  console.error(error);
  const main = document.createElement("main");
  const heading = document.createElement("h1");
  heading.textContent = "The demo could not open";
  const message = document.createElement("p");
  message.textContent = "Check your connection and allow browser storage, then reload to try again.";
  const retry = document.createElement("button");
  retry.textContent = "Reload";
  retry.onclick = () => location.reload();
  main.append(heading, message, retry);
  document.body.replaceChildren(main);
}

function route() {
  return location.hash.startsWith("#/") && location.hash !== "#/" ? location.hash.slice(1) : home;
}

async function navigate(path, form = null) {
  const result = await runRequest(path, form);
  if (form !== null && result.path !== route()) history.pushState(null, "", "#" + result.path);
  show(result);
}

async function start() {
  const [runtime, db, app, bridge] = await Promise.all([
    loadPyodide({ indexURL: runtimeURL }), openStorage(), readFile("app.py"), readFile("bridge.py")
  ]);
  python = runtime;
  storage = db;
  await python.loadPackage("sqlite3");
  python.FS.writeFile("app.py", app);
  python.runPython(bridge);
  dispatch = python.globals.get("dispatch");

  window.addEventListener("hashchange", () => navigate(route()).catch(reportError));
  document.addEventListener("click", event => {
    if (event.target.closest('a[href="#main"]')) {
      event.preventDefault();
      const main = document.getElementById("main");
      main.tabIndex = -1;
      main.focus();
    }
  });
  document.addEventListener("submit", event => {
    event.preventDefault();
    const form = event.target;
    const path = form.getAttribute("action");
    const values = new URLSearchParams(new FormData(form)).toString();
    if (form.method === "post") navigate(path, values).catch(reportError);
    else {
      const next = path.split("?")[0] + "?" + values;
      if (next === route()) navigate(next).catch(reportError);
      else location.hash = next;
    }
  });
  await navigate(route());
}

start().catch(reportError);
