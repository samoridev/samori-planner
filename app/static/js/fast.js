// Nothing in the app should wait for the internet when it does not have to.
// 1. Pages come from the phone and are renewed in place (the keeping itself is in sw.js).
// 2. A tick, a new task or a finished block shows at the tap; the server's answer follows.

const worker = () => navigator.serviceWorker && navigator.serviceWorker.controller;
const tell = (message) => worker() && worker().postMessage(message);
const here = () => location.href.split("#")[0];

let lastChange = 0; // when I last changed something: an older page from the server is out of date
let sending = 0; // changes on their way to the server

// ---------- Is something half done on the page? ----------

// Something typed (or ticked) in a form that is not saved yet.
function hasUnsaved() {
  if (document.getElementById("editor")) return true; // my code in an exercise
  return [...document.querySelectorAll("input, textarea, select")].some((el) => {
    if (el.type === "hidden") return false;
    if (el.type === "checkbox" || el.type === "radio") return el.checked !== el.defaultChecked;
    if (el.tagName === "SELECT") {
      const set = [...el.options].findIndex((o) => o.defaultSelected);
      return el.selectedIndex !== Math.max(set, 0);
    }
    return el.value !== el.defaultValue;
  });
}

const openFromTheStart = new WeakSet(document.querySelectorAll("details[open]"));

function busy() {
  return (
    sending > 0 ||
    hasUnsaved() ||
    Boolean(document.activeElement && document.activeElement.matches("input, textarea, select")) ||
    Boolean(document.querySelector(".voice.on, .voice.busy, .htmx-request, .block-body.form-grid")) ||
    [...document.querySelectorAll("details[open]")].some((el) => !openFromTheStart.has(el))
  );
}

// ---------- Renewing the page on screen ----------

let waiting = null; // a newer version of this page, kept until nothing is half done
let onRenewed = () => {};
export const afterRenewal = (run) => (onRenewed = run);

// Ask for the newest version. Without a service worker the page simply loads again.
export function renew({ now = false } = {}) {
  if (worker()) tell({ type: "renew", address: here(), now });
  else if (now && !busy()) location.reload();
}

const ownText = (el) => [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data.trim()).join("|");

// Replace only the parts that differ, so the page neither jumps nor blinks.
function sync(old, fresh) {
  if (old.isEqualNode(fresh)) return;
  const a = [...old.children];
  const b = [...fresh.children];
  const same = a.length && a.length === b.length && old.cloneNode(false).isEqualNode(fresh.cloneNode(false));
  if (same && ownText(old) === ownText(fresh)) {
    a.forEach((child, i) => sync(child, b[i]));
    return;
  }
  const part = document.adoptNode(fresh);
  old.replaceWith(part);
  part.querySelectorAll("details[open]").forEach((el) => openFromTheStart.add(el));
  if (window.htmx) window.htmx.process(part);
}

const sheets = (doc) => [...doc.querySelectorAll("link[rel=stylesheet]")].map((l) => l.getAttribute("href") + l.media).join();
const ownScripts = () => document.querySelectorAll("script[type=module]").length > 1;

function apply() {
  if (!waiting) return;
  if (waiting.address !== here() || waiting.asked < lastChange) {
    waiting = null;
    return;
  }
  if (busy()) {
    setTimeout(apply, 1000);
    return;
  }
  const fresh = new DOMParser().parseFromString(waiting.html, "text/html");
  waiting = null;
  const [now, next] = [document.documentElement.dataset, fresh.documentElement.dataset];
  // Another look, or a page whose own script holds on to its parts: load it again. That is
  // instant, because the phone has the new copy by now.
  if (sheets(document) !== sheets(fresh) || now.sky !== next.sky || ownScripts()) {
    location.reload();
    return;
  }
  for (const part of [".topbar", "main"]) {
    const [old, newer] = [document.querySelector(part), fresh.querySelector(part)];
    if (old && newer) sync(old, newer);
  }
  if (next.skyEnd) now.skyEnd = next.skyEnd;
  document.title = fresh.title;
  onRenewed();
}

const toast = (text) => document.dispatchEvent(new CustomEvent("toast", { detail: text }));

if (navigator.serviceWorker) {
  navigator.serviceWorker.addEventListener("message", ({ data }) => {
    if (!data) return;
    if (data.type === "login") location.reload(); // logged out: the server shows the login page
    if (data.type === "offline") toast("اینترنت وصل نیست. این صفحه از حافظه‌ی گوشی است.");
    if (data.type === "fresh" && data.changed) {
      waiting = data;
      apply();
    }
  });
}

// ---------- Fetching ahead ----------

const AHEAD = ".tabbar a, .week a, .segmented a, .card.cta, .ex-nav a, a.btn[href^='/app/practice/x/']";

function warm() {
  const links = [...document.querySelectorAll(AHEAD)].slice(0, 20);
  tell({ type: "warm", addresses: [here(), ...links.map((a) => a.href)] });
}

let soon = 0;
function warmSoon(ms) {
  clearTimeout(soon);
  soon = setTimeout(() => (sending ? warmSoon(500) : warm()), ms);
}

// The finger is on a link: start now, the tap itself comes a tenth of a second later.
document.addEventListener(
  "pointerdown",
  (event) => {
    const link = event.target.closest && event.target.closest("a[href^='/app/']");
    if (link && !link.hasAttribute("download")) tell({ type: "warm", addresses: [link.href] });
  },
  { passive: true },
);

document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  renew();
  warmSoon(300);
});

if (document.querySelector(".tabbar")) {
  renew();
  warmSoon(400);
}

// ---------- Showing a change at the tap ----------

const DIGITS = "۰۱۲۳۴۵۶۷۸۹";
const toNumber = (text) => Number(text.replace(/[۰-۹]/g, (d) => DIGITS.indexOf(d)));
const toFa = (n) => String(n).replace(/\d/g, (d) => DIGITS[d]);
const STATUS = { start: "s-active", done: "s-done", finish: "s-done", skip: "s-skipped", reset: "s-planned" };

// What the page will look like after this form is saved: a function that shows it, or nothing.
function guess(form, to, values) {
  if (/\/(toggle|check|done)$/.test(to)) {
    const done = !form.closest("li")?.classList.contains("done");
    return (f) => f.closest("li")?.classList.toggle("done", done);
  }
  if (/\/tasks\/\d+\/(delete|tomorrow)$/.test(to)) {
    return (f) => f.closest("li")?.classList.add("leaving");
  }
  if (/\/blocks\/\d+\/act$/.test(to) && STATUS[values.action]) {
    return (f) => {
      const block = document.getElementById("block-" + to.split("/").at(-2));
      if (!block || (f.closest(".block") || block) !== block) return;
      block.classList.remove(...Object.values(STATUS));
      block.classList.add(STATUS[values.action], "saving");
    };
  }
  if (/\/counters\//.test(to)) {
    const label = form.closest("li")?.querySelector(".target-value");
    const now = label && label.textContent.match(/[۰-۹]+/);
    if (!now) return null;
    const text = label.textContent.replace(now[0], toFa(Math.max(0, toNumber(now[0]) + Number(values.delta))));
    return (f) => (f.closest("li").querySelector(".target-value").textContent = text);
  }
  if (/\/day\/[\d-]+\/tasks$/.test(to) && values.title) {
    return (f) => {
      const box = f.closest(".tasks");
      let list = box.querySelector(".task-list");
      if (!list) {
        list = document.createElement("ul");
        list.className = "task-list";
        box.prepend(list);
      }
      const [row, tick, title] = ["li", "span", "span"].map((tag) => document.createElement(tag));
      [row.className, tick.className, title.className] = ["task saving", "tick", "task-title"];
      title.textContent = values.title;
      row.append(tick, title);
      list.append(row);
    };
  }
  return null;
}

const shown = new Map(); // address of a form -> how to show its change while the answer is on its way
const formOf = (to) => document.querySelector(`form[hx-post="${to}"]`);

document.addEventListener("htmx:beforeRequest", ({ detail }) => {
  if (detail.requestConfig.verb !== "post") return;
  lastChange = Date.now();
  sending += 1;
  waiting = null;
  const form = detail.elt.closest("form");
  const to = detail.requestConfig.path;
  const box = detail.target;
  if (!form || !box || !box.id) return;
  const before = box.cloneNode(true);
  const typed = () => document.getElementById(box.id)?.querySelector(".task-add input[name=title]");
  const show = guess(form, to, Object.fromEntries(detail.requestConfig.formData));
  form.closest("details.task-menu")?.removeAttribute("open");
  if (show) {
    show(form);
    shown.set(to, show);
    if (to.endsWith("/tasks")) typed().value = "";
  }

  // Two quick taps in one list: the first answer replaces the list, so the second one has to
  // look for its place again, and what is still on its way has to stay visible.
  let words = "";
  let typing = false;
  box.addEventListener("htmx:beforeSwap", (event) => {
    if (event.detail.xhr !== detail.xhr) return; // the answer to another tap in the same list
    shown.delete(to);
    if (!event.detail.target.isConnected) event.detail.target = document.getElementById(box.id) || event.detail.target;
    words = typed()?.value || "";
    typing = Boolean(typed()) && document.activeElement === typed();
  });
  detail.xhr.addEventListener("loadend", () => {
    sending -= 1;
    lastChange = Date.now();
    shown.delete(to);
    const ok = detail.xhr.status >= 200 && detail.xhr.status < 300;
    if (!ok && show) {
      const place = document.getElementById(box.id);
      if (place) {
        place.replaceWith(before); // it was not saved: back to how it was (app.js says so)
        if (window.htmx) window.htmx.process(before);
      }
    }
    for (const [other, again] of shown) {
      const f = formOf(other);
      if (f && box.id && document.getElementById(box.id)?.contains(f)) again(f);
    }
    if (words && typed() && !typed().value) typed().value = words;
    if (typing && typed()) typed().focus();
    tell({ type: "changed" });
    warmSoon(800);
  });
});

// Scripts that save something themselves (an exercise) say so.
document.addEventListener("changed", () => {
  lastChange = Date.now();
  tell({ type: "changed" });
  warmSoon(800);
});

// Forms that load a page: show at once that the tap has arrived.
document.addEventListener("submit", (event) => {
  const form = event.target;
  if (event.defaultPrevented || form.hasAttribute("hx-post")) return;
  lastChange = Date.now();
  waiting = null;
  form.classList.add("sent");
  if (/\/toggle$/.test(form.action)) form.closest("li")?.classList.add("done");
});
window.addEventListener("pageshow", () => document.querySelectorAll("form.sent").forEach((f) => f.classList.remove("sent")));
