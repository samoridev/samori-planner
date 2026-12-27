// Every page: service worker, install hint, app icon badge, live timers, HTMX niceties.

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

// "45 minutes left" and "1 hour since start" texts, refreshed every 30 seconds.
function tick() {
  const now = new Date();
  const nowMin = minutesNow(now);
  document.querySelectorAll("[data-end-min]").forEach((el) => {
    el.textContent = durationFa(Number(el.dataset.endMin) - nowMin) + " مانده";
  });
  document.querySelectorAll("[data-start-min]").forEach((el) => {
    el.textContent = durationFa(Number(el.dataset.startMin) - nowMin) + " دیگر";
  });
  document.querySelectorAll("[data-since]").forEach((el) => {
    el.textContent = durationFa((now - new Date(el.dataset.since)) / 60000);
  });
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
  if (hiddenAt && Date.now() - hiddenAt > 10 * 60 * 1000 && !document.querySelector("textarea:focus")) {
    if (!document.getElementById("editor")) location.reload();
  }
});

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
