// Writing pages (journal, assistant): voice to text, saved drafts, example prompts, the chat.

const MAX_SECONDS = 180;
// Safari on iPhone records MP4 (AAC); Chrome and Firefox record WebM or Ogg (Opus).
const TYPES = ["audio/mp4", "audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus"];
const faDigits = (value) => String(value).replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[d]);
const clock = (s) => faDigits(`${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`);

function pickType() {
  if (!window.MediaRecorder || !MediaRecorder.isTypeSupported) return "";
  return TYPES.find((t) => MediaRecorder.isTypeSupported(t)) || "";
}

function insertText(field, text) {
  const before = field.value;
  const gap = before && !/\s$/.test(before) ? (field.tagName === "TEXTAREA" ? "\n" : " ") : "";
  field.value = before + gap + text;
  field.dispatchEvent(new Event("input", { bubbles: true }));
  field.focus();
  field.setSelectionRange(field.value.length, field.value.length);
}

function setupVoice(box) {
  const button = box.querySelector(".voice-btn");
  const label = box.querySelector(".voice-label");
  const status = box.querySelector(".voice-status");
  const field = document.getElementById(box.dataset.voiceTarget);
  if (box.hasAttribute("data-off") || !field) return;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
    button.disabled = true;
    status.textContent = "این مرورگر ضبط صدا ندارد.";
    return;
  }

  let recorder = null;
  let stream = null;
  let chunks = [];
  let timer = 0;
  let started = 0;

  const reset = () => {
    clearInterval(timer);
    if (stream) stream.getTracks().forEach((t) => t.stop());
    stream = null;
    box.classList.remove("on");
    label.textContent = "ضبط صدا";
  };

  async function upload(type) {
    const blob = new Blob(chunks, { type });
    chunks = [];
    if (!blob.size) {
      status.textContent = "صدایی ضبط نشد. دوباره امتحان کن.";
      return;
    }
    button.disabled = true;
    box.classList.add("busy");
    status.textContent = "دارم به متن تبدیلش می‌کنم...";
    try {
      const res = await fetch("/app/voice", {
        method: "POST",
        body: blob,
        headers: { "Content-Type": type.split(";")[0] },
        credentials: "same-origin",
      });
      if (res.status === 401) {
        location.href = "/app/login";
        return;
      }
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.text) {
        status.textContent = data.error || "تبدیل نشد. دوباره امتحان کن.";
        return;
      }
      insertText(field, data.text);
      status.textContent = "";
    } catch {
      status.textContent = "اتصال برقرار نشد. دوباره امتحان کن.";
    } finally {
      button.disabled = false;
      box.classList.remove("busy");
    }
  }

  button.addEventListener("click", async () => {
    if (recorder && recorder.state === "recording") {
      recorder.stop();
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      status.textContent = "به میکروفون دسترسی نیست. در تنظیمات آیفون، اجازه‌ی میکروفون را برای این اپ بده.";
      return;
    }
    const type = pickType();
    try {
      recorder = type ? new MediaRecorder(stream, { mimeType: type }) : new MediaRecorder(stream);
    } catch {
      reset();
      status.textContent = "ضبط شروع نشد. دوباره امتحان کن.";
      return;
    }
    chunks = [];
    recorder.ondataavailable = (event) => {
      if (event.data && event.data.size) chunks.push(event.data);
    };
    recorder.onstop = () => {
      const used = recorder.mimeType || type || (chunks[0] && chunks[0].type) || "audio/mp4";
      reset();
      upload(used);
    };
    recorder.start(); // no time slices: Safari's MP4 pieces are not playable on their own
    started = Date.now();
    box.classList.add("on");
    label.textContent = "پایان ضبط";
    status.textContent = `در حال ضبط، ${clock(0)}`;
    timer = setInterval(() => {
      const seconds = Math.floor((Date.now() - started) / 1000);
      status.textContent = `در حال ضبط، ${clock(seconds)}`;
      if (seconds >= MAX_SECONDS && recorder.state === "recording") recorder.stop();
    }, 500);
  });
}

document.querySelectorAll(".voice").forEach(setupVoice);

// Drafts: a long note survives closing the app before saving.
document.querySelectorAll("form[data-draft]").forEach((form) => {
  const key = `draft:${form.dataset.draft}`;
  const field = form.querySelector("textarea");
  if (!field) return;
  if (form.hasAttribute("data-draft-saved")) localStorage.removeItem(key);
  else if (!field.value && localStorage.getItem(key)) field.value = localStorage.getItem(key);
  field.addEventListener("input", () => localStorage.setItem(key, field.value));
});

// Example prompts fill the message box.
document.querySelectorAll("[data-fill]").forEach((button) => {
  button.addEventListener("click", () => {
    const field = document.getElementById(button.dataset.fill);
    if (!field) return;
    field.value = button.textContent.trim();
    field.focus();
  });
});

// The assistant chat: after a message went through, empty the box and show the answer.
const chat = document.getElementById("chat");
const composer = document.getElementById("composer");
const scrollDown = () => {
  if (composer) composer.scrollIntoView({ block: "end", behavior: "smooth" });
};
if (chat && composer) {
  const field = composer.querySelector("textarea");
  if (chat.children.length) scrollDown();
  document.body.addEventListener("assistant-sent", () => {
    field.value = "";
    document.querySelectorAll(".examples").forEach((el) => el.remove());
  });
  document.body.addEventListener("htmx:afterSwap", (event) => {
    if (event.detail.target === chat) scrollDown();
  });
  // Send with Enter on a computer keyboard; Shift+Enter is a new line.
  field.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && window.matchMedia("(pointer: fine)").matches) {
      event.preventDefault();
      composer.requestSubmit();
    }
  });
}
