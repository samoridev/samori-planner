// Service worker for /app/ — receives push messages and opens the app on tap.
//
// The server sends Declarative Web Push JSON ({"web_push": 8030, "notification": {...}}).
// iOS 18.4+ can show it without this file. When this file does run, it shows the
// notification itself, and the browser then drops its own copy, so there is never a duplicate.

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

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
    icon: "/app/static/icons/icon-192.png",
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
