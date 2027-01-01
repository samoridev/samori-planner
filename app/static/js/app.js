// Every page: service worker, install hint, app icon badge, live timers, messages when
// something did not go through, a second tap before deleting, HTMX niceties.

const faDigits = (value) => String(value).replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[d]);

export function durationFa(minutes) {
  const m = Math.max(0, Math.round(minutes));
  const h = Math.floor(m / 60);
  const r = m % 60;
  if (h && r) return faDigits(`${h} ساعت و ${r} دقیقه`);
  if (h) return faDigits(`${h} ساعت`);
  return faDigits(`${r} دقیقه`);
}

const isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent);
const isStandalone =
  window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

// The service worker receives push messages. Registering it on every page keeps it fresh.
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/app/sw.js", { scope: "/app/" }).catch(console.error);
}

const install = document.getElementById("install-card");
if (install && isIOS && !isStandalone) install.hidden = false;

// The number on the app icon counts the notifications that came since the app was last
// opened (see app/push.py). Opening the app clears it, on the server too, so the next
// notification starts again from one. The notifications on the lock screen go as well.
async function markSeen({ closeNotifications = true } = {}) {
  if ("clearAppBadge" in navigator) navigator.clearAppBadge().catch(() => {});
  if (!("serviceWorker" in navigator)) return;
  try {
    const reg = await navigator.serviceWorker.ready;
    if (closeNotifications && reg.getNotifications) {
      (await reg.getNotifications()).forEach((n) => n.close());
    }
    const sub = reg.pushManager && (await reg.pushManager.getSubscription());
    if (!sub) return;
    await fetch("/app/push/seen", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ endpoint: sub.endpoint }),
      credentials: "same-origin",
    });
  } catch {
    // Offline or not logged in: the badge is cleared on this phone anyway.
  }
}

// A notification arrived while the app is open: it is seen already, so no badge.
// Its banner stays, so it is not closed here.
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.addEventListener("message", (event) => {
    if (event.data && event.data.type === "pushed") markSeen({ closeNotifications: false });
  });
}

// Minutes since midnight on the app's clock (New York or Tehran, from Settings),
// not the phone's: the phone may be in another time zone.
let wallClock = null;
try {
  wallClock = new Intl.DateTimeFormat("en-GB", {
    timeZone: document.body.dataset.tz || undefined,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
} catch {
  wallClock = null;
}

function minutesNow(now) {
  if (!wallClock) return now.getHours() * 60 + now.getMinutes();
  const parts = Object.fromEntries(wallClock.formatToParts(now).map((p) => [p.type, p.value]));
  return (Number(parts.hour) % 24) * 60 + Number(parts.minute);
}

// ---------- Reloading without losing anything ----------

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

// A block started or ended while the page was open: load the page again so "now" is right.
// At most once in two minutes, in case the phone's clock and the server's do not agree.
function refreshNow() {
  if (document.hidden || hasUnsaved() || document.querySelector("details.task-menu[open], .voice.on")) return;
  try {
    if (Date.now() - Number(sessionStorage.getItem("refreshed") || 0) < 120000) return;
    sessionStorage.setItem("refreshed", String(Date.now()));
  } catch {
    return;
  }
  location.reload();
}

// "45 minutes left" and "1 hour since start" texts, refreshed every 30 seconds.
function tick() {
  const now = new Date();
  const nowMin = minutesNow(now);
  let over = false;
  document.querySelectorAll("[data-end-min]").forEach((el) => {
    el.textContent = durationFa(Number(el.dataset.endMin) - nowMin) + " مانده";
    over ||= Number(el.dataset.endMin) <= nowMin;
  });
  document.querySelectorAll("[data-start-min]").forEach((el) => {
    el.textContent = durationFa(Number(el.dataset.startMin) - nowMin) + " دیگر";
    over ||= Number(el.dataset.startMin) <= nowMin;
  });
  document.querySelectorAll("[data-since]").forEach((el) => {
    el.textContent = durationFa((now - new Date(el.dataset.since)) / 60000);
  });
  // the sky behind the page moves on: morning, day, evening, night
  const skyEnd = document.documentElement.dataset.skyEnd;
  if (over || (skyEnd && now >= new Date(skyEnd))) refreshNow();
}

markSeen();
tick();
setInterval(tick, 30000);

// Coming back to the app: the badge is cleared, and after a while the page reloads
// so "now" is right.
let hiddenAt = 0;
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    hiddenAt = Date.now();
    return;
  }
  markSeen();
  if (hiddenAt && Date.now() - hiddenAt > 10 * 60 * 1000 && !hasUnsaved()) location.reload();
  else tick();
});

// ---------- Messages ----------

let toastTimer = 0;
function toast(text) {
  document.querySelector(".toast")?.remove();
  const el = document.createElement("p");
  el.className = "toast";
  el.setAttribute("role", "alert");
  el.textContent = text;
  document.body.append(el);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.remove(), 6000);
}
// Other scripts ask for one with: document.dispatchEvent(new CustomEvent("toast", { detail: "..." }))
document.addEventListener("toast", (event) => toast(event.detail));
document.addEventListener("htmx:sendError", () => toast("اینترنت وصل نیست. این تغییر ذخیره نشد."));
document.addEventListener("htmx:responseError", (event) => {
  const gone = event.detail.xhr && event.detail.xhr.status === 404;
  toast(gone ? "این مورد دیگر نیست. صفحه را تازه کن." : "ذخیره نشد. کمی بعد دوباره امتحان کن.");
});

// Sending a form with no internet would leave the page and lose what is in it: stay here instead.
document.addEventListener(
  "submit",
  (event) => {
    if (navigator.onLine !== false) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    toast("اینترنت وصل نیست. همین‌جا می‌ماند؛ بعد از وصل شدن دوباره بزن.");
  },
  true,
);

// The no-internet page goes back to the app by itself when the connection returns.
if ("offline" in document.body.dataset) window.addEventListener("online", () => location.assign("/app/"));

// ---------- A second tap before deleting ----------

// The first tap on a [data-confirm] button only changes its words; a second one within four
// seconds does it. In the capture phase, so neither the form nor HTMX sees the first tap.
document.addEventListener(
  "click",
  (event) => {
    const button = event.target.closest("[data-confirm]");
    if (!button || button.dataset.armed) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const label = button.querySelector("span") || button;
    const before = label.textContent;
    button.dataset.armed = "1";
    label.textContent = button.dataset.confirm;
    setTimeout(() => {
      delete button.dataset.armed;
      label.textContent = before;
    }, 4000);
  },
  true,
);

document.addEventListener("htmx:afterSwap", (event) => {
  tick();
  // Adding tasks one after another: keep the cursor in the new task field.
  const target = event.detail.target;
  if (target && target.classList && target.classList.contains("tasks")) {
    const fresh = document.getElementById(target.id);
    const field = fresh && fresh.querySelector(".task-add input[name=title]");
    if (field && event.detail.requestConfig && event.detail.requestConfig.path.endsWith("/tasks")) field.focus();
  }
});

// Close an open task menu when tapping elsewhere.
document.addEventListener("click", (event) => {
  document.querySelectorAll("details.task-menu[open]").forEach((menu) => {
    if (!menu.contains(event.target)) menu.open = false;
  });
});
