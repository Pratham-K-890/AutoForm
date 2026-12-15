// popup.js

// Local testing without editing this file: open the popup's DevTools console and run
//   localStorage.setItem('autoform_api', 'http://localhost:8001')
// (run localStorage.removeItem('autoform_api') to go back to the deployed server)
let storedApi = null;
try { storedApi = localStorage.getItem('autoform_api'); } catch (_) { /* storage unavailable */ }
const API = storedApi || 'https://autoform-7lmx.onrender.com';

const escHtml = v => String(v ?? '')
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

// ── State ──────────────────────────────────────────────────────────────────────

let scrapedData = null;   // { questions, form_title, form_type }
let analyzeResult = null; // { personal_questions, ai_answers }

// ── DOM refs ───────────────────────────────────────────────────────────────────

const screens = {
  notForm:  document.getElementById('screen-not-form'),
  ready:    document.getElementById('screen-ready'),
  loading:  document.getElementById('screen-loading'),
  results:  document.getElementById('screen-results'),
  done:     document.getElementById('screen-done'),
  debug:    document.getElementById('screen-debug'),
};

const $fillError  = document.getElementById('fill-error');
const $loadingTxt = document.getElementById('loading-text');

// ── Screen helper ──────────────────────────────────────────────────────────────

function show(name) {
  Object.entries(screens).forEach(([k, el]) => {
    el.style.display = k === name ? '' : 'none';
  });
}

// ── API helper ─────────────────────────────────────────────────────────────────

async function apiPost(path, body) {
  const res = await fetch(`${API}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (res.status === 429) {
    throw new Error('Too many requests right now. Please wait a while and try again.');
  }
  let data = {};
  try { data = await res.json(); } catch (_) { /* not JSON */ }
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `HTTP ${res.status}`);
  return data;
}

// ── Tab helpers ────────────────────────────────────────────────────────────────

async function getActiveTab() {
  return new Promise(resolve => {
    chrome.tabs.query({ active: true, currentWindow: true }, tabs => resolve(tabs[0]));
  });
}

function isGoogleForm(url) {
  return url && url.startsWith('https://docs.google.com/forms/');
}

async function sendToContent(tabId, message) {
  return new Promise((resolve, reject) => {
    chrome.tabs.sendMessage(tabId, message, response => {
      if (chrome.runtime.lastError) {
        const msg = chrome.runtime.lastError.message || '';
        if (msg.includes('Receiving end does not exist') || msg.includes('Could not establish')) {
          reject(new Error('Please refresh the Google Form page first, then try again.'));
        } else {
          reject(new Error(msg));
        }
      } else {
        resolve(response);
      }
    });
  });
}

// ── Init ───────────────────────────────────────────────────────────────────────

async function init() {
  const tab = await getActiveTab();
  if (!isGoogleForm(tab?.url)) {
    show('notForm');
    return;
  }

  // Ping content script
  try {
    await sendToContent(tab.id, { action: 'ping' });
    show('ready');
  } catch {
    // Content script not ready yet (page still loading)
    show('ready');
  }
}

// ── Analyze ────────────────────────────────────────────────────────────────────

document.getElementById('btn-analyze').addEventListener('click', async () => {
  const tab = await getActiveTab();
  show('loading');
  $loadingTxt.textContent = 'Reading form questions…';

  try {
    // 1. Scrape questions via content script
    const scraped = await sendToContent(tab.id, { action: 'scrapeQuestions' });
    if (!scraped.success) throw new Error(scraped.error || 'Failed to read form');
    if (!scraped.questions?.length) throw new Error('No questions found on this page');

    scrapedData = scraped;
    $loadingTxt.textContent = `Sending ${scraped.questions.length} question(s) to AI…`;

    // 2. Send to backend
    const result = await apiPost('/api/extension/analyze', {
      questions: scraped.questions,
      form_url: tab.url,
      form_title: scraped.form_title || '',
      form_type: scraped.form_type || 'general',
    });

    analyzeResult = result;
    renderResults(scraped, result);
    show('results');
  } catch (e) {
    show('ready');
    // Show error briefly in ready screen
    const hint = document.querySelector('#screen-ready .hint');
    hint.style.color = '#f87171';
    hint.textContent = e.message;
    setTimeout(() => {
      hint.style.color = '';
      hint.innerHTML = '<span class="dot"></span> Google Form detected';
    }, 4000);
  }
});

// ── Render results ─────────────────────────────────────────────────────────────

// Input control for a question the user answers themselves: a date picker for
// dates, a dropdown for scales / choices, plain text otherwise.
function personalInputHtml(q) {
  const id = `pi_${q.id}`;
  const esc = v => String(v).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
  if (q.type === 'date') return `<input type="date" id="${id}" />`;
  if (q.type === 'time') return `<input type="time" id="${id}" />`;
  if (q.options?.length && q.personal_category === 'your choice') {
    const opts = q.options.map(o => `<option value="${esc(o)}">${esc(o)}</option>`).join('');
    return `<select id="${id}"><option value="">Choose…</option>${opts}</select>`;
  }
  return `<input type="text" id="${id}" placeholder="Your answer…" />`;
}

// ── Saved details (kept only in this browser, via chrome.storage.local) ─────────
// Only plain identity details are remembered. Dates, rating scales, gender, birth date
// and addresses are never saved: those are re-entered each time.
const PROFILE_KEYS = ['name', 'first_name', 'last_name', 'email', 'phone', 'usn', 'roll', 'id', 'institution', 'department', 'year'];

function profileKey(q) {
  const t = (q.text || '').toLowerCase();
  switch (q.personal_category) {
    case 'name':
      return /first name|given name/.test(t) ? 'first_name' : /last name|surname|family name/.test(t) ? 'last_name' : 'name';
    case 'id':
      return /\busn\b/.test(t) ? 'usn' : /roll/.test(t) ? 'roll' : 'id';
    case 'email': case 'phone': case 'institution': case 'department': case 'year':
      return q.personal_category;
    default:
      return null;
  }
}

function loadProfile() {
  return new Promise(resolve => {
    try {
      chrome.storage.local.get(['af_profile'], data => {
        const raw = (data && data.af_profile && typeof data.af_profile === 'object') ? data.af_profile : {};
        const clean = {};
        PROFILE_KEYS.forEach(k => { if (typeof raw[k] === 'string' && raw[k]) clean[k] = raw[k]; });
        resolve(clean);
      });
    } catch (_) { resolve({}); }
  });
}

async function saveProfile(values) {
  const merged = { ...(await loadProfile()), ...values };
  return new Promise(resolve => {
    try { chrome.storage.local.set({ af_profile: merged }, resolve); } catch (_) { resolve(); }
  });
}

async function applyProfile(personal) {
  const profile = await loadProfile();
  personal.forEach(q => {
    const key = profileKey(q);
    const saved = key && profile[key];
    const el = document.getElementById(`pi_${q.id}`);
    if (!saved || !el) return;
    if (el.tagName === 'SELECT') {
      const match = [...el.options].find(o => o.value.toLowerCase() === saved.toLowerCase());
      if (!match) return; // this form words its options differently: leave it blank
      el.value = match.value;
    } else {
      el.value = saved;
    }
    const badge = el.closest('.field-group')?.querySelector('.field-badge');
    if (badge) badge.textContent = 'saved';
  });
}

document.getElementById('btn-clear-saved').addEventListener('click', () => {
  try { chrome.storage.local.remove(['af_profile']); } catch (_) { /* nothing to clear */ }
  const b = document.getElementById('btn-clear-saved');
  b.textContent = 'Cleared ✓';
  setTimeout(() => { b.textContent = 'Clear saved details'; }, 1500);
});

function renderResults(scraped, result) {
  const { personal_questions = [], ai_answers = {}, council_details = {}, warnings = [] } = result;

  // Problems with the whole AI run (a model down, no answers at all, ...)
  const $warn = document.getElementById('warnings');
  $warn.innerHTML = warnings.map(w => `<div>⚠ ${escHtml(w)}</div>`).join('');
  $warn.style.display = warnings.length ? '' : 'none';

  // Personal info fields
  const $personalSection = document.getElementById('personal-section');
  const $personalFields = document.getElementById('personal-fields');
  $personalFields.innerHTML = '';

  if (personal_questions.length) {
    personal_questions.forEach(q => {
      const div = document.createElement('div');
      div.className = 'field-group';
      div.innerHTML = `
        <label class="field-label">
          ${q.text}
          <span class="field-badge">${q.personal_category || 'personal'}</span>
        </label>
        ${personalInputHtml(q)}
      `;
      $personalFields.appendChild(div);
    });
    $personalSection.style.display = '';
    applyProfile(personal_questions);
  } else {
    $personalSection.style.display = 'none';
  }

  // AI answers preview
  const $aiList = document.getElementById('ai-list');
  const $aiCount = document.getElementById('ai-count');
  $aiList.innerHTML = '';
  const aiEntries = Object.entries(ai_answers);
  $aiCount.textContent = aiEntries.length;

  // Answers the models were unsure about start UNCHECKED, so they are not filled
  // unless the user ticks them.
  const isEmpty = a => a === '' || a === null || a === undefined || (Array.isArray(a) && !a.length);
  const reviewCount = aiEntries.filter(([id, a]) => isEmpty(a) || council_details[id]?.needs_review).length;
  if (reviewCount) {
    const hint = document.createElement('div');
    hint.className = 'review-hint';
    hint.textContent = `${reviewCount} answer(s) are unchecked because the models were unsure or had no answer. ` +
                       'Tick the ones you want filled.';
    $aiList.appendChild(hint);
  }

  aiEntries.forEach(([qId, answer]) => {
    const question = scraped.questions.find(q => q.id === qId);
    const empty = isEmpty(answer);
    const review = empty || council_details[qId]?.needs_review;
    const reason = empty ? 'no model gave an answer' : (council_details[qId]?.review_reason || 'low confidence');
    const text = Array.isArray(answer) ? answer.join(', ') : answer;
    const div = document.createElement('div');
    div.className = 'ai-item' + (review ? ' needs-review' : '');
    div.innerHTML = `
      <label class="ai-row">
        <input type="checkbox" class="ai-include" data-qid="${escHtml(qId)}" ${review ? '' : 'checked'} ${empty ? 'disabled' : ''} />
        <span class="ai-body">
          <div class="q-text">${escHtml(question?.text || qId)}</div>
          <div class="a-text">${empty ? '(no answer)' : escHtml(text)}</div>
          ${review ? `<div class="review-note">⚠ Review: ${escHtml(reason)}</div>` : ''}
        </span>
      </label>
    `;
    $aiList.appendChild(div);
  });

  $fillError.textContent = '';
}

// ── Fill ───────────────────────────────────────────────────────────────────────

document.getElementById('btn-fill').addEventListener('click', async () => {
  const tab = await getActiveTab();
  $fillError.textContent = '';

  // Collect personal info answers
  // Only AI answers whose checkbox is ticked get filled.
  const included = new Set(
    Array.from(document.querySelectorAll('.ai-include:checked')).map(el => el.dataset.qid)
  );
  const answers = {};
  Object.entries(analyzeResult.ai_answers).forEach(([id, a]) => {
    if (included.has(id)) answers[id] = a;
  });

  const toRemember = {};
  (analyzeResult.personal_questions || []).forEach(q => {
    const input = document.getElementById(`pi_${q.id}`);
    if (input?.value.trim()) {
      answers[q.id] = input.value.trim();
      const key = profileKey(q);
      if (key) toRemember[key] = input.value.trim();
    }
  });
  if (document.getElementById('remember').checked && Object.keys(toRemember).length) {
    await saveProfile(toRemember);
  }

  // Build option indices: for MCQ/checkbox/dropdown, find which index in the
  // scraped options list matches the AI answer — content script clicks by index,
  // no fragile text matching needed.
  const answerIndices = {};
  (scrapedData.questions || []).forEach(q => {
    if (!q.options?.length) return;
    if (!['mcq', 'linear_scale', 'dropdown', 'checkbox'].includes(q.type)) return;
    const answer = answers[q.id];
    if (answer === undefined) return;

    if (q.type === 'checkbox') {
      const arr = Array.isArray(answer) ? answer : [String(answer)];
      answerIndices[q.id] = arr.map(a =>
        q.options.findIndex(o => o.toLowerCase().trim() === String(a).toLowerCase().trim())
      ).filter(i => i >= 0);
    } else {
      const idx = q.options.findIndex(
        o => o.toLowerCase().trim() === String(answer).toLowerCase().trim()
      );
      if (idx >= 0) answerIndices[q.id] = idx;
    }
  });

  try {
    const resp = await sendToContent(tab.id, { action: 'fillAnswers', answers, answerIndices });
    if (!resp.success) throw new Error(resp.error || 'Fill failed');
    if (resp.failed?.length) {
      $fillError.textContent = `Could not fill: ${resp.failed.join(', ')}. Please fill these by hand.`;
    } else {
      show('done');
    }
  } catch (e) {
    $fillError.textContent = e.message;
  }
});

// ── Debug ──────────────────────────────────────────────────────────────────────

document.getElementById('btn-debug').addEventListener('click', async () => {
  const tab = await getActiveTab();
  show('debug');
  const $out = document.getElementById('debug-output');
  $out.innerHTML = '<div style="color:#64748b">Running diagnostics…</div>';

  try {
    const resp = await sendToContent(tab.id, { action: 'debug' });
    if (!resp.success) throw new Error(resp.error || 'Failed');
    $out.innerHTML = renderDebugReport(resp.report);
    document.getElementById('btn-copy-debug')?.addEventListener('click', async (ev) => {
      await navigator.clipboard.writeText(JSON.stringify(resp.report, null, 2));
      ev.target.textContent = 'Copied ✓';
    });
  } catch (e) {
    $out.innerHTML = `<div class="debug-error">Error: ${e.message}</div>`;
  }
});

document.getElementById('btn-debug-back').addEventListener('click', () => show('ready'));

function renderDebugReport(r) {
  const ok  = v => `<span class="dbg-ok">${v}</span>`;
  const bad = v => `<span class="dbg-bad">${v}</span>`;
  const dim = v => `<span class="dbg-dim">${v}</span>`;

  let html = '';

  html += `<div class="dbg-row"><b>Content script</b> ${r.content_version ? ok(r.content_version) : bad('OLD VERSION — refresh the form tab (F5)')}</div>`;

  // Form title
  html += `<div class="dbg-row"><b>Form title</b> ${r.form_title || dim('(none)')}</div>`;
  html += `<div class="dbg-row"><b>Total blocks found</b> ${r.total_blocks > 0 ? ok(r.total_blocks) : bad(0)}</div>`;
  html += `<div class="dbg-row"><b>Winning selector</b> ${r.winning_container ? ok(r.winning_container) : bad('none matched')}</div>`;

  // Container selector results
  html += '<div class="dbg-section">Container selectors</div>';
  r.container_selectors.forEach(s => {
    html += `<div class="dbg-row dbg-indent">
      ${s.count > 0 ? ok('✓') : bad('✗')} <code>${s.selector}</code> → ${s.count} match(es)
    </div>`;
  });

  // Title selector results
  if (r.title_selectors.length) {
    html += '<div class="dbg-section">Title selectors (on block 0)</div>';
    r.title_selectors.forEach(s => {
      html += `<div class="dbg-row dbg-indent">
        ${s.found ? ok('✓') : bad('✗')} <code>${s.selector}</code>
        ${s.text ? ` → ${dim('"' + s.text + '"')}` : ''}
      </div>`;
    });
  }

  // Sample questions
  if (r.sample_questions.length) {
    html += '<div class="dbg-section">First questions detected</div>';
    r.sample_questions.forEach(q => {
      html += `<div class="dbg-question">
        <div class="dbg-q-text">#${q.index} <b>${q.text || dim('(no text)')} </b>${dim(q.type)}</div>
        ${q.options.length
          ? `<div class="dbg-q-opts">${ok('Options:')} ${q.options.map(o => `<code>${o}</code>`).join(' ')}</div>`
          : (q.has_radio || q.has_checkbox ? `<div class="dbg-q-opts">${bad('Options: empty — selector fix needed')}</div>` : '')}
        <div class="dbg-q-dom">
          ${q.has_text_input ? ok('text-input') + ' ' : ''}
          ${q.has_textarea   ? ok('textarea')   + ' ' : ''}
          ${q.has_radio      ? ok('radio')       + ' ' : ''}
          ${q.has_checkbox   ? ok('checkbox')    + ' ' : ''}
        </div>
      </div>`;
    });
  }

  // Radio HTML inspection
  if (r.radio_debug) {
    html += '<div class="dbg-section">First radio button — attributes</div>';
    const a = r.radio_debug.outer_attrs || {};
    html += `<div class="dbg-row dbg-indent">aria-label: ${a.aria_label ? ok('"' + a.aria_label + '"') : bad('(none)')}</div>`;
    html += `<div class="dbg-row dbg-indent">data-value: ${a.data_value ? ok('"' + a.data_value + '"') : bad('(none)')}</div>`;
    html += `<div class="dbg-row dbg-indent">aria-checked: ${dim(a.aria_checked || '?')}</div>`;
    if (r.radio_debug.inner_html) {
      html += '<div class="dbg-section">First radio button — inner HTML</div>';
      html += `<div class="dbg-row" style="word-break:break-all;font-size:10px;color:#94a3b8">${
        r.radio_debug.inner_html.replace(/</g, '&lt;').replace(/>/g, '&gt;')
      }</div>`;
    }
  }

  // Raw HTML of the first dropdown / checkbox question
  const esc = t => String(t).replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const fd = r.fill_debug || {};
  [['Dropdown question HTML', fd.dropdown_html], ['Checkbox question HTML', fd.checkbox_html]].forEach(([label, h]) => {
    html += `<div class="dbg-section">${label}</div>`;
    html += h
      ? `<div class="dbg-row" style="word-break:break-all;font-size:10px;color:#94a3b8">${esc(h)}</div>`
      : `<div class="dbg-row dbg-indent">${bad('none detected on this form')}</div>`;
  });

  html += '<button id="btn-copy-debug" style="margin-top:10px;padding:6px 10px;cursor:pointer">Copy full report</button>';
  return html;
}

// ── Back / reset ───────────────────────────────────────────────────────────────

document.getElementById('btn-back').addEventListener('click', () => show('ready'));

document.getElementById('btn-fill-another').addEventListener('click', () => {
  analyzeResult = null;
  scrapedData = null;
  show('ready');
});

// ── Boot ───────────────────────────────────────────────────────────────────────

init();