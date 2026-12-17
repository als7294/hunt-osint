// A bare test of the live panel API : frames in, mouse and keys out.
const $ = (id) => document.getElementById(id);
const img = $("screen");
let tab = null, src = null, size = { width: 1280, height: 860 };

const post = (path, body) => fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body || {}) })
  .then((r) => r.json());
let queue = Promise.resolve();  // inputs go one at a time, in order: Enter must never overtake the letters before it
const send = (ev) => { if (tab) queue = queue.then(() => post(`/api/browser/${tab}/input`, ev)).catch(() => {}); };

// The image is drawn at its own scale: map a pointer to page CSS pixels
const at = (e) => { const r = img.getBoundingClientRect(); return { x: (e.clientX - r.left) * size.width / r.width, y: (e.clientY - r.top) * size.height / r.height }; };

$("open").onclick = async () => {
  const platform = $("platform").value;
  const r = await post("/api/browser/tabs", platform ? { platform } : { url: $("url").value });
  if (r.error) { $("state").textContent = r.error; return; }
  tab = r.tab; $("state").textContent = `tab ${tab} · ${r.url}`;
  src?.close();
  src = new EventSource(`/api/browser/${tab}/stream`);
  src.onmessage = (m) => { const f = JSON.parse(m.data); size = f; img.src = `data:image/jpeg;base64,${f.jpeg}`; $("state").textContent = `tab ${tab} · ${f.url}`; };
  src.addEventListener("closed", () => { $("state").textContent = "closed"; src.close(); });
  img.focus();
};
$("back").onclick = () => send({ type: "back" });
$("close").onclick = () => tab && post(`/api/browser/${tab}/close`).then(() => { src?.close(); tab = null; });

img.addEventListener("click", (e) => { img.focus(); send({ type: "click", ...at(e), button: "left" }); });
img.addEventListener("wheel", (e) => { e.preventDefault(); send({ type: "wheel", ...at(e), deltaY: e.deltaY, deltaX: e.deltaX }); }, { passive: false });
img.addEventListener("contextmenu", (e) => e.preventDefault());
const NAMED = new Set(["Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown"]);
img.addEventListener("keydown", (e) => {
  const mod = (e.ctrlKey ? "Control+" : "") + (e.metaKey ? "Meta+" : "") + (e.altKey ? "Alt+" : "");
  if (NAMED.has(e.key) || (mod && e.key.length === 1)) { e.preventDefault(); if (!(mod.includes("Meta") && e.key === "v")) send({ type: "key", key: mod + e.key }); }
  else if (e.key.length === 1) { e.preventDefault(); send({ type: "text", text: e.key }); }
});
img.addEventListener("paste", (e) => { e.preventDefault(); send({ type: "text", text: e.clipboardData.getData("text") }); });
