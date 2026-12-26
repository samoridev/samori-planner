// Settings page: turning on push notifications and sending a test.

const $ = (id) => document.getElementById(id);
const isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent);
const isStandalone =
  window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

const vapidKey = document.querySelector('meta[name="vapid-key"]')?.content || "";
const pushState = $("push-state");
const pushNote = $("push-note");
const pushEnable = $("push-enable");
const pushTest = $("push-test");

function setPill(text, kind = "") {
  pushState.textContent = text;
  pushState.className = "pill" + (kind ? " " + kind : "");
}

function setNote(text, kind = "") {
  pushNote.textContent = text;
  pushNote.className = "note" + (kind ? " " + kind : "");
}

function base64UrlToBytes(base64Url) {
  const padded = (base64Url + "===".slice((base64Url.length + 3) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(padded), (c) => c.charCodeAt(0));
}

async function postJson(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    credentials: "same-origin",
  });
  if (!res.ok) throw new Error("HTTP " + res.status);
  return res.json();
}

function markOn() {
  setPill("روشن", "on");
  pushEnable.querySelector("span").textContent = "ثبت دوباره";
  pushTest.disabled = false;
}

async function setupPush() {
  if (!("serviceWorker" in navigator)) {
    setPill("پشتیبانی نمی‌شود", "bad");
    pushEnable.disabled = true;
    return;
  }
  const reg = await navigator.serviceWorker.register("/app/sw.js", { scope: "/app/" });
  if (!("PushManager" in window) || !vapidKey) {
    setPill(isIOS && !isStandalone ? "اول اپ را نصب کن" : "پشتیبانی نمی‌شود", "bad");
    pushEnable.disabled = true;
    return;
  }
  const sub = await reg.pushManager.getSubscription();
  if (sub && Notification.permission === "granted") {
    markOn();
    // Keep the server's copy fresh; it is cheap and fixes a lost subscription.
    postJson("/app/push/subscribe", sub.toJSON()).catch(() => {});
  } else if (Notification.permission === "denied") {
    setPill("رد شده", "bad");
    setNote("اجازه‌ی اعلان رد شده است. اپ را از صفحه‌ی اصلی حذف و دوباره اضافه کن.", "bad");
    pushEnable.disabled = true;
  } else {
    setPill("خاموش");
  }
}

pushEnable.addEventListener("click", async () => {
  // iOS only shows the permission prompt if it is asked right inside the tap.
  const permission = await Notification.requestPermission();
  if (permission !== "granted") {
    setNote("اجازه داده نشد.", "bad");
    return;
  }
  try {
    const reg = await navigator.serviceWorker.ready;
    const sub =
      (await reg.pushManager.getSubscription()) ||
      (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: base64UrlToBytes(vapidKey) }));
    await postJson("/app/push/subscribe", sub.toJSON());
    markOn();
    setNote("اعلان‌ها روشن شد.", "ok");
  } catch (err) {
    console.error(err);
    setNote("فعال‌سازی نشد. دوباره امتحان کن.", "bad");
  }
});

pushTest.addEventListener("click", async () => {
  pushTest.disabled = true;
  try {
    const result = await postJson("/app/push/test", { delay_seconds: 10 });
    setNote(result.scheduled ? "تا ۱۰ ثانیه‌ی دیگر می‌رسد. حالا گوشی را قفل کن." : "اول اعلان را فعال کن.", result.scheduled ? "ok" : "bad");
  } catch (err) {
    console.error(err);
    setNote("فرستادن نشد.", "bad");
  } finally {
    setTimeout(() => (pushTest.disabled = false), 10000);
  }
});

setupPush().catch((err) => {
  console.error(err);
  setPill("خطا", "bad");
});
