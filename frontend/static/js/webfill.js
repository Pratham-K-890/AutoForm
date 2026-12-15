/* ── AutoForm: fill a Google Form from a pasted link ──────────────────────────
   No account, no login. Flow:
   paste link -> Analyze -> fill the "your answers" fields -> tick the AI answers
   you trust -> Generate link -> open the pre-filled form and submit it yourself. */
(function () {
  const root = document.getElementById('webFill');
  if (!root) return;

  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const isEmpty = a => a === '' || a === null || a === undefined || (Array.isArray(a) && !a.length);

  let state = null; // { form_url, result, questions }

  // Saved details live in profile.js (shared with the "My details" page) and stay in this browser.
  const P = window.AFProfile;

  // Fill the "your answers" fields from the saved details. The user can still edit them.
  function applyProfile(personal) {
    const profile = P.load();
    personal.forEach(q => {
      const key = P.profileKey(q);
      const saved = key && profile[key];
      const el = $(`wf_p_${q.id}`);
      if (!saved || !el) return;
      if (el.tagName === 'SELECT') {
        const match = [...el.options].find(o => o.value.toLowerCase() === saved.toLowerCase());
        if (!match) return; // this form words its options differently: leave it blank
        el.value = match.value;
      } else {
        el.value = saved;
      }
      const tag = el.closest('.field')?.querySelector('.tag');
      if (tag) tag.textContent = 'saved';
    });
  }

  // ── small helpers ───────────────────────────────────────────────────────────
  function toast(msg) {
    const t = $('toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.remove('show'), 1800);
  }

  function show(id, on) { $(id).style.display = on ? '' : 'none'; }

  function setError(msg) {
    $('wfError').textContent = msg || '';
    show('wfError', !!msg);
  }

  function setBusy(btn, busy, label) {
    btn.disabled = busy;
    btn.classList.toggle('busy', busy);
    if (label) btn.firstChild.textContent = busy ? label : btn.dataset.label;
  }

  async function post(path, body) {
    let res;
    try {
      res = await fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    } catch (_) {
      return { ok: false, error: 'Could not reach the server. Check your connection and try again.' };
    }
    let data = {};
    try { data = await res.json(); } catch (_) { /* not JSON */ }
    if (res.status === 429) {
      return { ok: false, error: 'Too many requests right now. Please wait a while and try again.' };
    }
    if (!res.ok) {
      return { ok: false, error: typeof data.detail === 'string' ? data.detail : 'Something went wrong. Please check the link and try again.' };
    }
    return { ok: true, data };
  }

  // ── rendering ───────────────────────────────────────────────────────────────
  // The control the user answers a "your answer" question with
  function personalInput(q) {
    const id = `wf_p_${q.id}`;
    if (q.type === 'date') return `<input class="input" type="date" id="${id}" />`;
    if (q.type === 'time') return `<input class="input" type="time" id="${id}" />`;
    if (q.options && q.options.length && q.type !== 'short_text' && q.type !== 'paragraph') {
      if (q.type === 'checkbox') {
        return q.options.map(o =>
          `<label class="opt"><input type="checkbox" class="wf-multi" data-qid="${esc(q.id)}" value="${esc(o)}" /> <span>${esc(o)}</span></label>`
        ).join('');
      }
      return `<select class="input" id="${id}"><option value="">Choose…</option>` +
        q.options.map(o => `<option value="${esc(o)}">${esc(o)}</option>`).join('') + '</select>';
    }
    if (q.type === 'paragraph') return `<textarea class="input" id="${id}" rows="3"></textarea>`;
    return `<input class="input" type="text" id="${id}" placeholder="Your answer…" autocomplete="off" />`;
  }

  function render(result) {
    const notes = [
      ...(result.warnings || []).map(w => `⚠ ${w}`),
      ...(result.unsupported || []).map(t => `⚠ Not supported yet, fill this one by hand: “${t}”`),
    ];
    $('wfNotes').innerHTML = notes.map(n => `<div>${esc(n)}</div>`).join('');
    show('wfNotes', notes.length > 0);

    // Questions the user answers themselves
    const personal = result.personal_questions || [];
    $('wfPersonal').innerHTML = personal.map(q => `
      <div class="field">
        <label for="wf_p_${esc(q.id)}">${esc(q.text)}${q.required ? ' *' : ''}
          <span class="tag">${esc(q.personal_category || 'your answer')}</span></label>
        ${personalInput(q)}
      </div>`).join('');
    show('wfPersonalBox', personal.length > 0);
    applyProfile(personal);

    // AI answers: unsure ones start unticked
    const details = result.council_details || {};
    const qById = Object.fromEntries((state.questions || []).map(q => [q.id, q]));
    const entries = Object.entries(result.ai_answers || {});
    const reviewCount = entries.filter(([id, a]) => isEmpty(a) || details[id]?.needs_review).length;
    $('wfAiHint').textContent = reviewCount
      ? `${reviewCount} answer(s) are unticked because the models were unsure or had no answer. Tick the ones you want filled.`
      : 'Untick any answer you do not want filled.';
    $('wfAi').innerHTML = entries.map(([id, a]) => {
      const empty = isEmpty(a);
      const review = empty || details[id]?.needs_review;
      const reason = empty ? 'no model gave an answer' : (details[id]?.review_reason || 'low confidence');
      return `<label class="ai-item${review ? ' review' : ''}">
        <input type="checkbox" class="wf-ai" data-qid="${esc(id)}" ${review ? '' : 'checked'} ${empty ? 'disabled' : ''} />
        <span class="ai-body">
          <div class="ai-q">${esc(qById[id]?.text || id)}</div>
          <div class="ai-a">${empty ? '(no answer)' : esc(Array.isArray(a) ? a.join(', ') : a)}</div>
          ${review ? `<div class="ai-why">⚠ Review: ${esc(reason)}</div>` : ''}
        </span></label>`;
    }).join('');
    show('wfAiBox', entries.length > 0);

    $('wfTitle').textContent = result.form_title || 'Form';
    show('wfLinkBox', false);
    show('wfResult', true);
    $('wfResult').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function collectAnswers() {
    const answers = {};
    const ticked = new Set([...document.querySelectorAll('.wf-ai:checked')].map(el => el.dataset.qid));
    Object.entries(state.result.ai_answers || {}).forEach(([id, a]) => { if (ticked.has(id)) answers[id] = a; });
    (state.result.personal_questions || []).forEach(q => {
      if (q.type === 'checkbox') {
        const vals = [...document.querySelectorAll('.wf-multi')].filter(el => el.dataset.qid === q.id && el.checked).map(el => el.value);
        if (vals.length) answers[q.id] = vals;
        return;
      }
      const el = $(`wf_p_${q.id}`);
      if (el && el.value.trim()) answers[q.id] = el.value.trim();
    });
    return answers;
  }

  // ── actions ─────────────────────────────────────────────────────────────────
  const analyzeBtn = $('wfAnalyze');
  const generateBtn = $('wfGenerate');
  analyzeBtn.dataset.label = analyzeBtn.textContent;
  generateBtn.dataset.label = generateBtn.textContent;

  async function analyze() {
    const url = $('wfUrl').value.trim();
    setError('');
    show('wfResult', false);
    if (!url) { setError('Paste a Google Form link first.'); return; }
    setBusy(analyzeBtn, true, 'Reading…');
    $('wfStatus').textContent = 'Reading the form and asking the AI. This can take 10–30 seconds.';
    show('wfStatus', true);
    const r = await post('/api/web/analyze', { form_url: url });
    show('wfStatus', false);
    setBusy(analyzeBtn, false, true);
    if (!r.ok) { setError(r.error); return; }
    state = { form_url: r.data.form_url, result: r.data, questions: r.data.questions || [] };
    render(r.data);
  }

  function rememberDetails(answers) {
    if (!$('wfRemember').checked) return;
    const values = {};
    (state.result.personal_questions || []).forEach(q => {
      const key = P.profileKey(q);
      const v = answers[q.id];
      if (key && P.AUTO_KEYS.includes(key) && typeof v === 'string' && v.trim()) values[key] = v.trim();
    });
    if (Object.keys(values).length) P.merge(values);
  }

  async function generate() {
    if (!state) return;
    setError('');
    const answers = collectAnswers();
    rememberDetails(answers);
    setBusy(generateBtn, true, 'Building…');
    const r = await post('/api/web/prefill', { form_url: state.form_url, answers });
    setBusy(generateBtn, false, true);
    if (!r.ok) { setError(r.error); return; }
    $('wfOpen').href = r.data.url;
    $('wfCopy').dataset.url = r.data.url;
    $('wfSkipped').textContent = (r.data.skipped || []).length
      ? `${r.data.skipped.length} answer(s) could not be used and were left blank (not a valid option or date). Check them in the form.`
      : '';
    show('wfLinkBox', true);
    $('wfLinkBox').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }

  // ✕ / Start over: back to the plain page. Also drops everything typed into the results.
  function startOver() {
    state = null;
    $('wfUrl').value = '';
    setError('');
    show('wfStatus', false);
    show('wfResult', false);
    show('wfLinkBox', false);
    ['wfPersonal', 'wfAi', 'wfNotes', 'wfAiHint', 'wfSkipped', 'wfTitle'].forEach(id => { $(id).innerHTML = ''; });
    $('wfOpen').href = '#';
    $('wfCopy').dataset.url = '';
    $('webFill').scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  analyzeBtn.addEventListener('click', analyze);
  $('wfClose').addEventListener('click', startOver);
  $('wfStartOver').addEventListener('click', startOver);
  $('wfUrl').addEventListener('keydown', e => { if (e.key === 'Enter') analyze(); });
  generateBtn.addEventListener('click', generate);

  $('wfClearSaved').addEventListener('click', () => {
    P.clear();
    toast('Saved details cleared');
  });

  $('wfCopy').addEventListener('click', async (ev) => {
    try {
      await navigator.clipboard.writeText(ev.currentTarget.dataset.url || '');
      toast('Link copied');
    } catch (_) {
      toast('Could not copy. Use the Open button instead.');
    }
  });
})();