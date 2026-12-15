/* ── AutoForm: "My details" page ─────────────────────────────────────────────
   Set the details forms ask for again and again. Stored only in this browser. */
(function () {
  const P = window.AFProfile;
  const box = document.getElementById('pdFields');
  if (!P || !box) return;

  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  function toast(msg) {
    const t = $('toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.remove('show'), 1800);
  }

  function render() {
    const profile = P.load();
    box.innerHTML = P.FIELDS.map(([key, label, type]) =>
      `<div><label for="pd_${key}">${esc(label)}</label>
        <input class="input" id="pd_${key}" type="${type}" autocomplete="off" value="${esc(profile[key] || '')}" /></div>`
    ).join('');
  }

  $('pdSave').addEventListener('click', () => {
    const values = {};
    P.FIELDS.forEach(([key]) => {
      const v = ($(`pd_${key}`)?.value || '').trim();
      if (v) values[key] = v;
    });
    toast(P.replace(values) ? 'Details saved on this device' : 'Could not save: your browser blocked storage');
  });

  $('pdClear').addEventListener('click', () => {
    P.clear();
    render();
    toast('Saved details cleared');
  });

  render();
})();