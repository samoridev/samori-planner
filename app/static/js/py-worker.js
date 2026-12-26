// Runs Python inside the browser with Pyodide, off the main thread.
// Messages in:  { id, setup, code, checks: [expr, ...] }
// Messages out: { type: "ready", ms } | { type: "load-error", error }
//               { type: "result", id, ok, stdout, error, checks: [true|false], ms }
//
// Same rules as scripts/check_content.py on the server: setup runs first, then my code,
// in a fresh namespace; what it prints is available to the checks as _out.

const PYODIDE_VERSION = "314.0.8"; // Python 3.14, same as on the PC
const INDEX_URL = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;

const RUNNER = `
import contextlib, io, json, traceback

def _samori_run(setup, code, checks):
    ns = {"__name__": "__main__"}
    out = io.StringIO()
    error = None
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            if setup:
                exec(compile(setup, "<setup>", "exec"), ns)
            exec(compile(code, "<my code>", "exec"), ns)
        except BaseException as exc:
            lines = traceback.format_exception(exc)
            keep = [l for l in lines if "<my code>" in l or not l.startswith("  File")]
            error = "".join(keep[-4:]).strip()
    ns["_out"] = out.getvalue()
    results = []
    for expr in checks:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                results.append(bool(eval(expr, ns)))
        except BaseException:
            results.append(False)
    return json.dumps({"ok": error is None, "stdout": out.getvalue(), "error": error, "checks": results})
`;

const started = performance.now();
const pyodideReady = import(INDEX_URL + "pyodide.mjs")
  .then(({ loadPyodide }) => loadPyodide({ indexURL: INDEX_URL }))
  .then((pyodide) => {
    pyodide.runPython(RUNNER);
    self.postMessage({ type: "ready", ms: performance.now() - started });
    return pyodide;
  })
  .catch((err) => {
    self.postMessage({ type: "load-error", error: String(err && err.message ? err.message : err) });
    throw err;
  });

self.onmessage = async (event) => {
  const pyodide = await pyodideReady;
  const { id, setup = "", code = "", checks = [] } = event.data;
  const run = pyodide.globals.get("_samori_run");
  const t0 = performance.now();
  try {
    const result = JSON.parse(run(setup, code, pyodide.toPy(checks)));
    self.postMessage({ type: "result", id, ...result, ms: performance.now() - t0 });
  } catch (err) {
    self.postMessage({ type: "result", id, ok: false, stdout: "", error: String(err), checks: [], ms: 0 });
  } finally {
    run.destroy();
  }
};
