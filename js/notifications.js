// Lightweight notification helper for authentication pages.
// The dashboard provides the richer version from app.js; auth pages only need
// a safe success/error notification before redirecting.
window.sdgNotify = window.sdgNotify || async function (message, options = {}) {
  const text = String(message ?? "");
  const root = document.createElement("div");
  root.setAttribute("role", "alertdialog");
  root.setAttribute("aria-modal", "true");
  root.style.cssText = "position:fixed;top:20px;left:50%;transform:translateX(-50%);z-index:2000;width:min(92%,680px);";
  root.innerHTML = `
    <div style="display:flex;align-items:center;gap:.75rem;background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:.8rem 1rem;box-shadow:0 12px 35px rgba(15,23,42,.18);">
      <div style="flex:1;min-width:0;"><strong style="display:block;margin-bottom:.15rem;">${options.title || "Information"}</strong><span style="white-space:pre-line;color:#64748b;font-size:.9rem;">${text.replace(/[&<>]/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;"}[ch]))}</span></div>
      <button type="button" class="btn btn-success btn-sm">${options.actionText || "OK"}</button>
    </div>`;
  document.body.appendChild(root);
  return new Promise(resolve => {
    const close = () => { root.remove(); resolve(); };
    root.querySelector("button").addEventListener("click", close, { once: true });
    window.setTimeout(close, options.duration || 4000);
  });
};
