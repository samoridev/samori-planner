// Service worker for /app/ — receives push messages and opens the app on tap.
//
// The server sends Declarative Web Push JSON ({"web_push": 8030, "notification": {...}}).
// iOS 18.4+ can show it without this file. When this file does run, it shows the
// notification itself, and the browser then drops its own copy, so there is never a duplicate.

// It also keeps my pages on the phone, so a tap does not wait for the internet: one trip to the
// server and back can take half a second, a new connection two. How it works:
// - A page I open comes from the phone at once. app.js then asks for a renewal, and what
//   changed on the server is put into the page (js/fast.js).
// - The pages behind the tabs are fetched ahead ("warm"), before I tap them.
// - Every change I make (any POST) throws all kept pages away: an old tick must never come back.
// - A copy lives until midnight on the app's clock at most (X-Good-Until, app/main.py), an
//   exercise one minute, and logging out removes them all.
// The version is filled in by the server (app/routes/system.py).

const SHELL = "samori-__VERSION__"; // the no-internet page and its files
const PAGES = "pages-__VERSION__";
const OFFLINE = "/app/offline";
const SHELL_FILES = [
  OFFLINE,
  "/app/static/css/app.css?v=__VERSION__",
  "/app/static/css/dark.css?v=__VERSION__",
  "/app/static/js/app.js?v=__VERSION__",
  "/app/static/js/fast.js?v=__VERSION__",
  "/app/static/brand/mark-white.png?v=__VERSION__",
  "/app/static/fonts/estedad-arabic.woff2",
];

const PAGE = /^\/app\/(?:plans|journal|assistant|practice|practice\/topic\/[^/]+|progress|review|settings|day\/[\d-]+)?$/;
const EXERCISE = /^\/app\/practice\/x\/[^/]+$/;
const JUST_NOW = 15_000;
const FRESH = 60_000;
const MOST = 60; // pages kept at most

let era = 0; // goes up with every change I make: an answer asked for before it is not kept
const running = new Map(); // address -> { started, job }: one request for a page at a time

const plain = (address) => address.split("#")[0];
const path = (address) => new URL(address).pathname;
const keepable = (address) =>
  address.startsWith(self.location.origin) && (PAGE.test(path(address)) || EXERCISE.test(path(address)));

self.addEventListener("install", (event) => {
  self.skipWaiting();
  // If this fails (a weak connection), notifications must still work.
  event.waitUntil(caches.open(SHELL).then((cache) => cache.addAll(SHELL_FILES)).catch(() => {}));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      for (const name of await caches.keys()) if (name !== SHELL && name !== PAGES) await caches.delete(name);
      await self.clients.claim();
    })(),
  );
});

function forget() {
  era += 1;
  return caches.delete(PAGES);
}

// The kept copy of a page, or nothing if it is too old.
async function take(address) {
  const kept = await (await caches.open(PAGES)).match(address);
  if (!kept) return null;
  const age = Date.now() - Number(kept.headers.get("X-Kept-At"));
  const over = Date.now() > Number(kept.headers.get("X-Good-Until"));
  if (over || age < 0 || (EXERCISE.test(path(address)) && age > FRESH)) return null;
  return { response: kept, age };
}

async function keep(address, response, started) {
  if (!response.ok || response.redirected || !response.headers.get("X-Good-Until")) return "";
  const headers = new Headers(response.headers); // with the page's own security rules
  headers.set("X-Kept-At", String(Date.now()));
  const html = await response.text();
  if (started !== era) return "";
  const cache = await caches.open(PAGES);
  if ((await cache.keys()).length >= MOST) await forgetOldest(cache);
  await cache.put(address, new Response(html, { headers }));
  if (started !== era) await caches.delete(PAGES); // changed while it was being written
  return started === era ? html : "";
}

async function forgetOldest(cache) {
  const all = await Promise.all((await cache.keys()).map(async (key) => [key, (await cache.match(key))?.headers.get("X-Kept-At")]));
  all.sort((a, b) => Number(a[1]) - Number(b[1]));
  for (const [key] of all.slice(0, MOST / 2)) await cache.delete(key);
}

// Ask the server for a page and keep it. Gives { html } or { login: true }.
function load(address) {
  const now = running.get(address);
  if (now && now.started === era) return now.job;
  const started = era;
  const job = (async () => {
    const response = await fetch(address, { credentials: "same-origin", cache: "no-store" });
    if (response.redirected && path(response.url) === "/app/login") return { login: true };
    return { html: await keep(address, response, started) };
  })().finally(() => {
    if (running.get(address)?.job === job) running.delete(address);
  });
  running.set(address, { started, job });
  return job;
}

async function open(event) {
  const { request } = event;
  const address = plain(request.url);
  const canKeep = keepable(address);
  let kept = canKeep ? await take(address) : null;
  if (!kept && running.get(address)?.started === era) {
    await running.get(address).job.catch(() => {}); // it is on its way already
    kept = await take(address);
  }
  const wantsNew = request.cache === "reload" || request.cache === "no-cache";
  if (kept && (!wantsNew || kept.age < JUST_NOW)) return kept.response;
  const started = era;
  try {
    const response = await fetch(request);
    if (canKeep && response.ok) event.waitUntil(keep(address, response.clone(), started));
    return response;
  } catch {
    return kept?.response || (await caches.match(OFFLINE)) || Response.error();
  }
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") {
    // Sending a form is never touched here (see app.js for no internet); it only ends the copies.
    const to = path(request.url);
    if (to.startsWith("/app/") && !to.startsWith("/app/push/") && to !== "/app/voice") event.waitUntil(forget());
    return;
  }
  if (request.mode === "navigate") event.respondWith(open(event));
  else if (SHELL_FILES.some((file) => request.url.endsWith(file))) {
    // The version is in the address, so the kept file is always the right one.
    event.respondWith(caches.match(request).then((kept) => kept || fetch(request)));
  }
});

// What the page on screen asks for (js/fast.js)
async function renew(client, address, now) {
  const old = await take(address);
  if (!now && old && old.age < JUST_NOW) return;
  const before = old ? await old.response.text() : "";
  const asked = Date.now();
  try {
    const { html, login } = await load(address);
    if (login) {
      await forget();
      client.postMessage({ type: "login" });
    } else if (html) {
      client.postMessage({ type: "fresh", address, html, asked, changed: html !== before });
    }
  } catch {
    client.postMessage({ type: "offline" });
  }
}

async function warm(addresses) {
  const todo = [];
  for (const address of [...new Set(addresses.map(plain))].filter(keepable)) {
    const kept = await take(address);
    if (!kept || kept.age > FRESH) todo.push(address);
  }
  const next = async () => {
    while (todo.length) {
      const result = await load(todo.shift()).catch(() => ({ login: true })); // no internet, or logged out: stop
      if (result.login) todo.length = 0;
    }
  };
  await Promise.all([next(), next(), next()]);
}

self.addEventListener("message", (event) => {
  const { type, address, addresses, now } = event.data || {};
  if (type === "renew" && PAGE.test(path(address))) event.waitUntil(renew(event.source, plain(address), now));
  if (type === "warm") event.waitUntil(warm(addresses));
  if (type === "changed") event.waitUntil(forget());
});

self.addEventListener("push", (event) => {
  let message = {};
  try {
    message = event.data ? event.data.json() : {};
  } catch {
    message = { notification: { title: "یادآوری", body: event.data ? event.data.text() : "" } };
  }
  const n = message.notification || { title: "یادآوری" };

  const shown = self.registration.showNotification(n.title, {
    body: n.body || "",
    lang: "fa",
    dir: "rtl",
    icon: "/app/static/icons/app-192.png",
    tag: n.tag,
    data: { url: n.navigate || "/app/" },
  });

  // The badge counts notifications since the app was last opened (see app/push.py).
  // If the app is on screen right now, this one is seen already: the page clears the count.
  const badge = (async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const open = windows.filter((c) => c.url.startsWith(self.registration.scope) && c.visibilityState === "visible");
    if (open.length) {
      open.forEach((c) => c.postMessage({ type: "pushed" }));
      if ("clearAppBadge" in self.navigator) await self.navigator.clearAppBadge().catch(() => {});
    } else if ("app_badge" in n && "setAppBadge" in self.navigator) {
      await self.navigator.setAppBadge(Number(n.app_badge)).catch(() => {});
    }
  })();

  event.waitUntil(Promise.all([shown, badge]));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/app/";
  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const client of windows) {
        if (client.url.startsWith(self.registration.scope) && "focus" in client) {
          await client.focus();
          if ("navigate" in client) await client.navigate(url);
          return;
        }
      }
      await self.clients.openWindow(url);
    })(),
  );
});
