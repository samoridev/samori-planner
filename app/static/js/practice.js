// Exercise page: predict the output, order the lines, or write code.
// Code runs in the phone's browser (Pyodide in a Web Worker). The server only
// stores whether the attempt passed, for progress and review.

const $ = (id) => document.getElementById(id);
const faDigits = (value) => String(value).replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[d]);
const ex = JSON.parse($("ex-data").textContent);
const RUN_LIMIT_MS = 5000;

const resultCard = $("result");
const resultTitle = $("result-title");
const checksList = $("checks");
const output = $("output");
const explain = $("explain");
const engine = $("engine");

let fails = 0;
let solvedNow = false;

// ---------- Talking to the server ----------

async function record(passed, code = "") {
  try {
    const res = await fetch(`/app/practice/x/${ex.id}/attempt`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({ passed, code }),
    });
    if (res.status === 401) location.href = "/app/login";
    else if (!res.ok) throw new Error("HTTP " + res.status);
    document.dispatchEvent(new Event("changed")); // the pages kept on the phone are out of date (fast.js)
  } catch (err) {
    console.error(err);
    document.dispatchEvent(new CustomEvent("toast", { detail: "نتیجه ذخیره نشد. اینترنت را بررسی کن و دوباره «بررسی» را بزن." }));
  }
}

function showResult(passed, title, checks = [], out = "", error = "") {
  resultCard.hidden = false;
  resultCard.className = "card result " + (passed ? "ok" : "bad");
  resultTitle.textContent = title;
  checksList.replaceChildren(
    ...checks.map(({ label, pass }) => {
      const li = document.createElement("li");
      li.className = pass ? "pass" : "fail";
      li.textContent = label;
      return li;
    }),
  );
  const text = [out, error].filter(Boolean).join("\n").trim();
  output.hidden = !text;
  output.textContent = text;
  output.className = "output" + (error ? " bad" : "");
  if (passed) {
    explain.hidden = false;
    explain.classList.add("celebrate");
    document.querySelector(".hints-card")?.setAttribute("hidden", "");
    setTimeout(() => explain.scrollIntoView({ behavior: "smooth", block: "nearest" }), 150);
  }
  if (!passed) {
    fails += 1;
    const solutionBtn = $("solution-btn");
    if (solutionBtn && fails >= 2) solutionBtn.hidden = false;
  }
}

async function finish(passed, code = "") {
  if (passed && !solvedNow) solvedNow = true;
  await record(passed, code);
}

// ---------- Python engine (shared by parsons and code) ----------

let worker = null;
let ready = null;
let nextId = 0;

function startEngine() {
  if (worker) return ready;
  engine.textContent = "موتور پایتون در حال آماده شدن است…";
  // The same ?v= as this file, so an update never leaves an old engine in the cache.
  worker = new Worker(new URL("py-worker.js" + new URL(import.meta.url).search, import.meta.url), { type: "module" });
  ready = new Promise((resolve, reject) => {
    const onMessage = (event) => {
      if (event.data.type === "ready") {
        worker.removeEventListener("message", onMessage);
        engine.textContent = "";
        resolve();
      } else if (event.data.type === "load-error") {
        worker.removeEventListener("message", onMessage);
        engine.textContent = "موتور پایتون بارگذاری نشد. اینترنت را بررسی کن.";
        worker = null;
        reject(new Error(event.data.error));
      }
    };
    worker.addEventListener("message", onMessage);
  });
  return ready;
}

async function runPython(code, checks = []) {
  await startEngine();
  const id = ++nextId;
  const engineNow = worker; // another run may throw the shared one away while this one waits
  if (!engineNow) return runPython(code, checks);
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      // An endless loop: throw the worker away and start a fresh one next time.
      engineNow.terminate();
      if (worker === engineNow) worker = null;
      resolve({ ok: false, timeout: true, stdout: "", error: "Stopped after 5 seconds.", checks: [] });
    }, RUN_LIMIT_MS);
    const onMessage = (event) => {
      if (event.data.type !== "result" || event.data.id !== id) return;
      clearTimeout(timer);
      engineNow.removeEventListener("message", onMessage);
      resolve(event.data);
    };
    engineNow.addEventListener("message", onMessage);
    engineNow.postMessage({ id, setup: ex.setup, code, checks: checks.map((c) => c.expr) });
  });
}

async function checkCode(code) {
  const result = await runPython(code, ex.checks);
  const rows = ex.checks.map((c, i) => ({ label: c.label, pass: Boolean(result.checks[i]) }));
  const passed = result.ok && rows.length > 0 && rows.every((r) => r.pass);
  let title = passed ? "درست است! همه‌ی بررسی‌ها قبول شد." : "هنوز نه. بررسی‌های قرمز را ببین.";
  if (result.timeout) title = "بیش از پنج ثانیه طول کشید و متوقف شد. حلقه‌ی بی‌پایان داری؟";
  else if (!result.ok) title = "کد خطا داد. پیام خطا را پایین ببین.";
  showResult(passed, title, rows, result.stdout, result.error || "");
  offerFeedback({
    code,
    checks: rows.map((r) => ({ label: r.label, passed: r.pass })),
    output: result.stdout || "",
    error: result.error || "",
  });
  await finish(passed, code);
  return passed;
}

// ---------- AI feedback (code exercises, when a key is set in Settings) ----------

const aiBtn = $("ai-btn");
const aiBox = $("ai-feedback");
let lastCheck = null;

function offerFeedback(check) {
  if (!aiBtn) return;
  lastCheck = check;
  aiBtn.hidden = false;
  aiBtn.disabled = false;
  aiBox.replaceChildren();
}

function hideFeedback() {
  lastCheck = null;
  if (aiBtn) aiBtn.hidden = true;
  aiBox?.replaceChildren();
}

if (aiBtn) {
  const label = aiBtn.querySelector("span");
  const idle = label.textContent;
  aiBtn.addEventListener("click", async () => {
    if (!lastCheck) return;
    aiBtn.disabled = true;
    label.textContent = "در حال بررسی…";
    try {
      const res = await fetch(`/app/practice/x/${ex.id}/feedback`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify(lastCheck),
      });
      if (res.status === 401) {
        location.href = "/app/login";
        return;
      }
      // The server sends a small HTML card it rendered and escaped itself.
      aiBox.innerHTML = await res.text();
      aiBtn.hidden = true;
      aiBox.firstElementChild?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) {
      console.error(err);
      const p = document.createElement("p");
      p.className = "note bad";
      p.textContent = "اینترنت وصل نیست. دوباره امتحان کن.";
      aiBox.replaceChildren(p);
      aiBtn.disabled = false;
    } finally {
      label.textContent = idle;
    }
  });
}

// ---------- Predict the output ----------

if (ex.kind === "predict") {
  const buttons = [...document.querySelectorAll(".option")];
  let answered = false;
  buttons.forEach((btn) =>
    btn.addEventListener("click", async () => {
      if (btn.disabled) return;
      const pick = Number(btn.dataset.index);
      const passed = pick === ex.answer;
      btn.classList.add(passed ? "right" : "wrong");
      if (passed) {
        buttons.forEach((b) => (b.disabled = true));
        showResult(true, answered ? "درست شد." : "آفرین، درست است!");
      } else {
        btn.disabled = true;
        showResult(false, "این نیست. یک بار دیگر کد را خط به خط بخوان.");
      }
      if (!answered || passed) await finish(passed);
      answered = true;
    }),
  );
}

// ---------- Order the lines (Parsons) ----------

if (ex.kind === "parsons") {
  const pool = $("pool");
  const answer = $("answer");
  const all = [...ex.lines, ...ex.distractors];

  const shuffle = (items) => {
    const a = [...items];
    for (let i = a.length - 1; i > 0; i -= 1) {
      const j = Math.floor(Math.random() * (i + 1));
      [a[i], a[j]] = [a[j], a[i]];
    }
    // Never start already solved.
    return a.slice(0, ex.lines.length).join("\n") === ex.lines.join("\n") && a.length > 1 ? shuffle(items) : a;
  };

  const makeLine = (text) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "line";
    b.textContent = text;
    b.addEventListener("click", () => {
      (b.parentElement === pool ? answer : pool).appendChild(b);
    });
    return b;
  };

  const reset = () => {
    answer.replaceChildren();
    pool.replaceChildren(...shuffle(all).map(makeLine));
  };
  reset();
  startEngine().catch(() => {});

  $("reset-btn").addEventListener("click", reset);
  $("check-btn").addEventListener("click", async () => {
    const code = [...answer.children].map((b) => b.textContent).join("\n");
    if (!code.trim()) {
      showResult(false, "اول چند خط را به برنامه اضافه کن.");
      fails -= 1;
      return;
    }
    const btn = $("check-btn");
    btn.disabled = true;
    try {
      await checkCode(code);
    } finally {
      btn.disabled = false;
    }
  });
}

// ---------- Write code ----------

if (ex.kind === "code") {
  const editor = $("editor");

  const insert = (text) => {
    const { selectionStart: s, selectionEnd: e, value } = editor;
    editor.value = value.slice(0, s) + text + value.slice(e);
    editor.selectionStart = editor.selectionEnd = s + text.length;
    editor.focus();
  };

  // Helper keys for symbols that are slow to type on an iPhone keyboard.
  document.querySelectorAll(".key").forEach((key) => {
    key.addEventListener("pointerdown", (event) => event.preventDefault()); // keep the keyboard open
    key.addEventListener("click", () => insert(key.dataset.key === "tab" ? "    " : key.dataset.key));
  });

  editor.addEventListener("keydown", (event) => {
    if (event.key === "Tab") {
      event.preventDefault();
      insert("    ");
    } else if (event.key === "Enter") {
      // Keep the indentation of the line above, and indent after a colon.
      event.preventDefault();
      const before = editor.value.slice(0, editor.selectionStart);
      const line = before.split("\n").pop();
      const indent = line.match(/^\s*/)[0] + (line.trimEnd().endsWith(":") ? "    " : "");
      insert("\n" + indent);
    }
  });

  startEngine().catch(() => {});

  $("reset-btn").addEventListener("click", () => {
    editor.value = ex.starter;
    resultCard.hidden = true;
    hideFeedback();
  });

  $("run-btn").addEventListener("click", async () => {
    const btn = $("run-btn");
    btn.disabled = true;
    hideFeedback();
    try {
      const result = await runPython(editor.value, []);
      resultCard.hidden = false;
      resultCard.className = "card result";
      resultTitle.textContent = result.ok ? `اجرا شد، در ${faDigits(Math.max(1, Math.round(result.ms || 0)))} میلی‌ثانیه.` : "کد خطا داد.";
      checksList.replaceChildren();
      const text = [result.stdout, result.error].filter(Boolean).join("\n").trim();
      output.hidden = false;
      output.textContent = text || "(no output)";
      output.className = "output" + (result.ok ? "" : " bad");
    } finally {
      btn.disabled = false;
    }
  });

  $("check-btn").addEventListener("click", async () => {
    const btn = $("check-btn");
    btn.disabled = true;
    try {
      await checkCode(editor.value);
    } finally {
      btn.disabled = false;
    }
  });
}

// ---------- Hints and the solution ----------

const hintBtn = $("hint-btn");
if (hintBtn) {
  let shown = 0;
  hintBtn.addEventListener("click", () => {
    if (shown >= ex.hints.length) return;
    const li = document.createElement("li");
    li.textContent = ex.hints[shown];
    $("hints").appendChild(li);
    shown += 1;
    if (shown >= ex.hints.length) {
      hintBtn.disabled = true;
      $("solution-btn").hidden = false;
    }
  });
}

const solutionBtn = $("solution-btn");
if (solutionBtn) {
  solutionBtn.addEventListener("click", () => {
    const pre = $("solution");
    pre.textContent = ex.solution;
    pre.hidden = false;
    solutionBtn.hidden = true;
  });
}
