// Runs Python inside the browser with Pyodide, off the main thread.
// Messages in:  { code }
// Messages out: { type: "ready", ms } | { type: "load-error", error }
//               { type: "result", ok, stdout, error, ms }

const PYODIDE_VERSION = "314.0.8"; // Python 3.14, same as on the PC
const INDEX_URL = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;

const started = performance.now();
const pyodideReady = import(INDEX_URL + "pyodide.mjs")
  .then(({ loadPyodide }) => loadPyodide({ indexURL: INDEX_URL }))
  .then((pyodide) => {
    self.postMessage({ type: "ready", ms: performance.now() - started });
    return pyodide;
  })
  .catch((err) => {
    self.postMessage({ type: "load-error", error: String(err && err.message ? err.message : err) });
    throw err;
  });

// Keep only the useful end of a Python traceback (drop Pyodide's internal frames).
function shortError(message) {
  const lines = String(message).trim().split("\n");
  const start = lines.findIndex((line) => line.includes('File "<exec>"'));
  return (start >= 0 ? lines.slice(start) : lines.slice(-3)).join("\n");
}

self.onmessage = async (event) => {
  const pyodide = await pyodideReady;
  const out = [];
  pyodide.setStdout({ batched: (text) => out.push(text) });
  pyodide.setStderr({ batched: (text) => out.push(text) });

  // A fresh namespace per run, so one run cannot affect the next.
  const namespace = pyodide.globals.get("dict")();
  const t0 = performance.now();
  try {
    await pyodide.runPythonAsync(event.data.code, { globals: namespace });
    self.postMessage({ type: "result", ok: true, stdout: out.join("\n"), ms: performance.now() - t0 });
  } catch (err) {
    self.postMessage({
      type: "result",
      ok: false,
      stdout: out.join("\n"),
      error: shortError(err.message || err),
      ms: performance.now() - t0,
    });
  } finally {
    namespace.destroy();
  }
};
