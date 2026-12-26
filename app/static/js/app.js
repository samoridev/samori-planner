// Home page: install hint, push notifications, and the in-browser Python check.

const $ = (id) => document.getElementById(id);
const faDigits = (value) => String(value).replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[d]);

const isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent);
const isStandalone =
  window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

if (isIOS && !isStandalone) $("install-card").hidden = false;

// ---------- Service worker + push ----------

const vapidKey = document.querySelector('meta[name="vapid-key"]')?.content || "";
const pushState = $("push-state");
const pushNote = $("push-note");
const pushEnable = $("push-enable");
const pushTest = $("push-test");

function setPill(el, text, kind = "") {
  el.textContent = text;
  el.className = "pill" + (kind ? " " + kind : "");
}

function setNote(text, kind = "") {
  pushNote.textContent = text;
  pushNote.className = "note" + (kind ? " " + kind : "");
}

function base64UrlToBytes(base64Url) {
  const padded = (base64Url + "===".slice((base64Url.length + 3) % 4))
    .replace(/-/g, "+")
    .replace(/_/g, "/");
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

async function setupPush() {
  if (!("serviceWorker" in navigator)) {
    setPill(pushState, "پشتیبانی نمی‌شود", "bad");
    pushEnable.disabled = true;
    return;
  }
  const reg = await navigator.serviceWorker.register("/app/sw.js", { scope: "/app/" });

  if (!("PushManager" in window) || !vapidKey) {
    const reason = isIOS && !isStandalone ? "اول اپ را نصب کن" : "پشتیبانی نمی‌شود";
    setPill(pushState, reason, "bad");
    pushEnable.disabled = true;
    return;
  }

  const sub = await reg.pushManager.getSubscription();
  if (sub && Notification.permission === "granted") {
    setPill(pushState, "روشن", "on");
    pushEnable.textContent = "ثبت دوباره";
    pushTest.disabled = false;
    // Keep the server's copy fresh; it is cheap and fixes a lost subscription.
    postJson("/app/push/subscribe", sub.toJSON()).catch(() => {});
  } else if (Notification.permission === "denied") {
    setPill(pushState, "رد شده", "bad");
    setNote("اجازه‌ی اعلان رد شده است. اپ را از صفحه‌ی اصلی حذف و دوباره اضافه کن.", "bad");
    pushEnable.disabled = true;
  } else {
    setPill(pushState, "خاموش");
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
      (await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: base64UrlToBytes(vapidKey),
      }));
    await postJson("/app/push/subscribe", sub.toJSON());
    setPill(pushState, "روشن", "on");
    pushEnable.textContent = "ثبت دوباره";
    pushTest.disabled = false;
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
    if (result.scheduled) {
      setNote("تا ۱۰ ثانیه‌ی دیگر می‌رسد. حالا گوشی را قفل کن.", "ok");
    } else {
      setNote("اول اعلان را فعال کن.", "bad");
    }
  } catch (err) {
    console.error(err);
    setNote("فرستادن نشد.", "bad");
  } finally {
    setTimeout(() => (pushTest.disabled = false), 10000);
  }
});

setupPush().catch((err) => {
  console.error(err);
  setPill(pushState, "خطا", "bad");
});

// ---------- In-browser Python (Pyodide in a Web Worker) ----------

const pyState = $("py-state");
const pyRun = $("py-run");
const pyCode = $("py-code");
const pyOutput = $("py-output");
const RUN_LIMIT_MS = 5000;

let worker = null;
let workerReady = null;

function startWorker() {
  worker = new Worker("/app/static/js/py-worker.js", { type: "module" });
  workerReady = new Promise((resolve, reject) => {
    const onMessage = (event) => {
      if (event.data.type === "ready") {
        worker.removeEventListener("message", onMessage);
        resolve(event.data.ms);
      } else if (event.data.type === "load-error") {
        worker.removeEventListener("message", onMessage);
        reject(new Error(event.data.error));
      }
    };
    worker.addEventListener("message", onMessage);
  });
}

function runInWorker(code) {
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      // Stops infinite loops: throw the worker away, start fresh next time.
      worker.terminate();
      worker = null;
      resolve({ type: "result", ok: false, timeout: true });
    }, RUN_LIMIT_MS);
    const onMessage = (event) => {
      if (event.data.type !== "result") return;
      clearTimeout(timer);
      worker.removeEventListener("message", onMessage);
      resolve(event.data);
    };
    worker.addEventListener("message", onMessage);
    worker.postMessage({ code });
  });
}

function showOutput(text, isError) {
  pyOutput.hidden = false;
  pyOutput.textContent = text || " ";
  pyOutput.className = "output" + (isError ? " bad" : "");
}

pyRun.addEventListener("click", async () => {
  pyRun.disabled = true;
  try {
    if (!worker) {
      setPill(pyState, "در حال بارگذاری");
      startWorker();
      const loadMs = await workerReady;
      setPill(pyState, `بارگذاری در ${faDigits((loadMs / 1000).toFixed(1))} ثانیه`, "on");
    }
    const result = await runInWorker(pyCode.value);
    if (result.timeout) {
      setPill(pyState, "بیش از ۵ ثانیه، متوقف شد", "bad");
      showOutput("Stopped after 5 seconds.", true);
    } else if (result.ok) {
      setPill(pyState, `اجرا در ${faDigits(Math.round(result.ms))} میلی‌ثانیه`, "on");
      showOutput(result.stdout, false);
    } else {
      setPill(pyState, "خطا در کد", "bad");
      showOutput([result.stdout, result.error].filter(Boolean).join("\n"), true);
    }
  } catch (err) {
    console.error(err);
    worker = null;
    setPill(pyState, "بارگذاری نشد", "bad");
    showOutput(String(err.message || err), true);
  } finally {
    pyRun.disabled = false;
  }
});
