// content.js — injected into Google Forms pages

chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
  if (request.action === 'ping') {
    sendResponse({ ready: true });
    return true;
  }
  if (request.action === 'debug') {
    try {
      sendResponse({ success: true, report: runDiagnostics() });
    } catch (e) {
      sendResponse({ success: false, error: e.message });
    }
    return true;
  }
  if (request.action === 'scrapeQuestions') {
    try {
      sendResponse({ success: true, ...scrapeQuestions() });
    } catch (e) {
      sendResponse({ success: false, error: e.message });
    }
    return true;
  }
  if (request.action === 'fillAnswers') {
    fillAnswers(request.answers, request.answerIndices || {})
      .then(failed => sendResponse({ success: true, failed }))
      .catch(e => sendResponse({ success: false, error: e.message }));
    return true;
  }
});

// ── DOM helpers ────────────────────────────────────────────────────────────────

function getQuestionBlocks() {
  // Qr7Oae is the current Google Forms question container class
  let blocks = document.querySelectorAll('div.Qr7Oae');
  if (!blocks.length) blocks = document.querySelectorAll('div.freebirdFormviewerViewItemsItemItem');
  if (!blocks.length) blocks = document.querySelectorAll('div[data-item-id]');
  return Array.from(blocks).filter(b => getQuestionText(b));
}

function getQuestionText(block) {
  const selectors = [
    'span.M7eMe',
    '[role="heading"] span',
    '.freebirdFormviewerViewItemsItemItemTitle span',
    'div.freebirdFormviewerViewItemsItemItemTitle',
  ];
  for (const sel of selectors) {
    const el = block.querySelector(sel);
    if (!el) continue;
    // Use only direct text nodes to avoid pulling in child element text (e.g. "Options:")
    const directText = Array.from(el.childNodes)
      .filter(n => n.nodeType === Node.TEXT_NODE)
      .map(n => n.textContent.trim())
      .join(' ')
      .replace(/\*/g, '')
      .trim();
    if (directText) return directText;
    // Fall back to full textContent if no direct text nodes found
    const full = el.textContent.replace(/\*/g, '').trim();
    if (full) return full;
  }
  return '';
}

function detectType(block) {
  const radiogroup = block.querySelector('[role="radiogroup"]');
  if (radiogroup) {
    // Linear scale = radio group whose options are consecutive whole numbers (1-5, 0-10)
    const labels = Array.from(radiogroup.querySelectorAll('[role="radio"]')).map(getOptionText);
    if (labels.length >= 3 && labels.every(t => /^\d+$/.test(t))) {
      const nums = labels.map(Number).sort((a, b) => a - b);
      if (nums.every((n, i) => i === 0 || n - nums[i - 1] === 1)) return 'linear_scale';
    }
    return 'mcq';
  }
  if (block.querySelector('[role="checkbox"]')) return 'checkbox';
  if (block.querySelector('[role="listbox"]') || block.querySelector('.quantumWizMenuPaperselectContent')) return 'dropdown';
  if (block.querySelector('textarea')) return 'paragraph';
  if (block.querySelector('input[type="date"]')) return 'date';
  if (block.querySelector('input[type="time"]')) return 'time';
  return 'short_text';
}

// Try multiple strategies to find the label text for a radio/checkbox item
function getOptionText(el) {
  // 1. aria-label on the element itself (Google Forms sets this for accessibility)
  const ariaLabel = el.getAttribute('aria-label');
  if (ariaLabel?.trim()) return ariaLabel.trim();

  // 2. data-value attribute
  const dataValue = el.getAttribute('data-value');
  if (dataValue?.trim()) return dataValue.trim();

  // 3. Known child class selectors
  const candidates = ['.nWQGrd', '.vd3tt', 'span[dir="auto"]', 'span[dir]'];
  for (const sel of candidates) {
    const found = el.querySelector(sel);
    if (found) {
      const t = found.textContent.trim();
      if (t) return t;
    }
  }

  // 4. aria-label on a sibling element (label next to the radio circle)
  const sibling = el.nextElementSibling;
  if (sibling) {
    const t = sibling.textContent.trim();
    if (t) return t;
  }

  // 5. Direct text nodes
  return Array.from(el.childNodes)
    .filter(n => n.nodeType === Node.TEXT_NODE)
    .map(n => n.textContent.trim())
    .join(' ')
    .trim();
}

function getOptions(block, type) {
  if (type === 'mcq' || type === 'linear_scale') {
    return Array.from(block.querySelectorAll('[role="radio"]'))
      .map(getOptionText)
      .filter(Boolean);
  }
  if (type === 'checkbox') {
    return Array.from(block.querySelectorAll('[role="checkbox"]'))
      .map(getOptionText)
      .filter(Boolean);
  }
  if (type === 'dropdown') {
    return Array.from(block.querySelectorAll('[role="option"]'))
      .map(o => o.textContent.trim())
      .filter(t => t && t !== 'Choose');
  }
  return [];
}

// ── Scrape ─────────────────────────────────────────────────────────────────────

function getQuestionImage(block) {
  // Look for images that are part of the question (not UI icons)
  const img = block.querySelector('img[src]:not([role="presentation"]):not([aria-hidden="true"])');
  if (!img) return null;
  const src = img.src || img.getAttribute('src');
  // Skip tiny icons (width/height <= 24px) and data URIs that are just UI elements
  if (!src || src.startsWith('data:') ) return null;
  if (img.width > 0 && img.width <= 24) return null;
  return src;
}

function scrapeQuestions() {
  const blocks = getQuestionBlocks();
  const formTitle =
    document.querySelector('div.freebirdFormviewerViewHeaderTitle')?.textContent?.trim() ||
    document.title.replace(' - Google Forms', '').trim();

  const questions = blocks.map((block, i) => {
    const text = getQuestionText(block);
    const type = detectType(block);
    return {
      id: `q_${i}`,
      text,
      type,
      options: getOptions(block, type),
      required: !!(block.querySelector('span.vnumgf') || block.querySelector('[aria-required="true"]')),
      entry_id: null,
      image_url: getQuestionImage(block),
    };
  });

  return { questions, form_title: formTitle, form_type: 'general' };
}

// ── Fill ───────────────────────────────────────────────────────────────────────

function norm(s) {
  return String(s).toLowerCase().replace(/\s+/g, ' ').trim();
}


// Invoke React's own onClick/onMouseDown handler directly via the fiber.
// This is necessary because Google Forms ignores synthetic DOM events —
// it processes clicks through React's internal event system.
function triggerReact(el) {
  const fiberKey = Object.keys(el).find(k =>
    k.startsWith('__reactFiber') || k.startsWith('__reactInternalInstance')
  );
  if (!fiberKey) return false;

  const fakeEvt = {
    type: 'click', target: el, currentTarget: el,
    bubbles: true, cancelable: true,
    preventDefault: () => {}, stopPropagation: () => {},
    nativeEvent: { stopImmediatePropagation: () => {} },
  };

  let fiber = el[fiberKey];
  while (fiber) {
    const props = fiber.memoizedProps;
    if (props) {
      if (props.onClick)     { props.onClick(fakeEvt);     return true; }
      if (props.onMouseDown) { props.onMouseDown(fakeEvt); return true; }
    }
    fiber = fiber.return;
  }
  return false;
}

// Fall back to full DOM event sequence if React fiber is unavailable
function simulateClick(el) {
  if (triggerReact(el)) return;
  const opts = { bubbles: true, cancelable: true, view: window };
  ['pointerdown', 'pointerup'].forEach(t =>
    el.dispatchEvent(new PointerEvent(t, opts))
  );
  ['mousedown', 'mouseup', 'click'].forEach(t =>
    el.dispatchEvent(new MouseEvent(t, opts))
  );
}

function setNativeValue(element, value) {
  const proto = element.tagName === 'TEXTAREA'
    ? window.HTMLTextAreaElement.prototype
    : window.HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
  if (setter) setter.call(element, value);
  else element.value = value;
  element.dispatchEvent(new Event('input', { bubbles: true }));
  element.dispatchEvent(new Event('change', { bubbles: true }));
}

const CONTENT_VERSION = 'fill-v2';  // shown in Debug: proves the tab runs the new code
const sleep = ms => new Promise(r => setTimeout(r, ms));

// Poll until cond() is truthy or the timeout passes. Returns the final result.
async function waitFor(cond, timeout = 600, step = 50) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    if (cond()) return true;
    await sleep(step);
  }
  return !!cond();
}

// Click an option and confirm it took effect via aria-checked / aria-selected.
// React updates that attribute a moment AFTER the click, so we wait before
// deciding the click failed. Clicking again too early would UN-check a checkbox.
async function clickAndConfirm(el, attr) {
  const isOn = () => el.getAttribute(attr) === 'true';
  if (isOn()) return true;
  el.scrollIntoView({ block: 'center' });
  simulateClick(el);
  if (await waitFor(isOn, 500)) return true;
  const inner = el.querySelector('.nWQGrd, .vd3tt, span[dir="auto"]');
  if (inner) {
    simulateClick(inner);
    if (await waitFor(isOn, 500)) return true;
  }
  return false;
}

// Mouse events with real coordinates, like a human click. Google's dropdown
// ignores the bare synthetic clicks that work for radio buttons.
function realisticClick(el) {
  const r = el.getBoundingClientRect();
  const base = {
    bubbles: true, cancelable: true, composed: true, view: window, button: 0,
    clientX: r.left + r.width / 2, clientY: r.top + r.height / 2,
  };
  const Ptr = window.PointerEvent || window.MouseEvent;
  [
    ['pointerover', Ptr, 0], ['mouseover', MouseEvent, 0],
    ['pointerdown', Ptr, 1], ['mousedown', MouseEvent, 1],
    ['pointerup',   Ptr, 0], ['mouseup',   MouseEvent, 0],
    ['click',       MouseEvent, 0],
  ].forEach(([type, Ctor, buttons]) => el.dispatchEvent(new Ctor(type, { ...base, buttons })));
}

async function fillDropdown(block, answer) {
  const a = norm(String(answer));
  const listbox = block.querySelector('[role="listbox"]');
  if (!listbox) return false;

  const labelOf = o => norm(o.getAttribute('data-value') || o.textContent);
  // Google rebuilds these elements every time the list opens or closes, so they are
  // looked up again at every step. A reference kept from before opening goes stale.
  const popupOption = () =>
    Array.from(block.querySelectorAll('.OA0qNb [role="option"]')).find(o => labelOf(o) === a);
  const anyOption = () =>
    Array.from(block.querySelectorAll('[role="option"]')).find(o => labelOf(o) === a);
  const currentOption = () => popupOption() || anyOption();
  const isOpen = () => listbox.getAttribute('aria-expanded') === 'true';
  const isShown = el => !!el && el.getClientRects().length > 0;
  // The chosen item is marked aria-selected="true"
  const isSelected = () => Array.from(block.querySelectorAll('[data-value][aria-selected="true"]'))
    .some(el => norm(el.getAttribute('data-value')) === a);

  if (isSelected()) return true;
  if (!anyOption()) return false;  // answer is not one of this dropdown's options

  listbox.scrollIntoView({ block: 'center' });

  // 1) Open the list. Never click again once it is open: that would close it.
  const openers = [
    () => realisticClick(listbox),
    () => realisticClick(listbox.querySelector('.MocG8c') || listbox),
    () => listbox.click(),
  ];
  for (const open of openers) {
    if (isOpen()) break;
    open();
    if (await waitFor(() => isOpen() && isShown(popupOption() || anyOption()), 900)) break;
  }

  // 2) Click the option from the OPEN list (found fresh each time).
  for (const click of [realisticClick, el => el.click()]) {
    const opt = currentOption();
    if (!opt) break;
    click(opt);
    if (await waitFor(isSelected, 700)) return true;
  }

  // 3) Keyboard fallback
  const opts = Array.from(block.querySelectorAll('[role="option"]'));
  const index = opts.indexOf(currentOption());
  if (index >= 0) {
    listbox.focus();
    const key = k => listbox.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }));
    for (let i = 0; i < index; i++) key('ArrowDown');
    key('Enter');
    if (await waitFor(isSelected, 700)) return true;
  }

  // Failed: don't leave the list open over the form.
  if (isOpen()) listbox.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  return false;
}

async function fillBlock(block, answer, type, idx) {
  if (type === 'short_text') {
    const input = block.querySelector('input.whsOnd, input[type="text"]');
    if (!input) return false;
    setNativeValue(input, String(answer));
    return true;
  }
  if (type === 'paragraph') {
    const ta = block.querySelector('textarea');
    if (!ta) return false;
    setNativeValue(ta, String(answer));
    return true;
  }
  if (type === 'date') {
    const input = block.querySelector('input[type="date"]');
    if (!input) return false;
    setNativeValue(input, String(answer));
    return true;
  }
  if (type === 'time') {
    const input = block.querySelector('input[type="time"]');
    if (!input) return false;
    setNativeValue(input, String(answer));
    return true;
  }
  if (type === 'mcq' || type === 'linear_scale') {
    const radios = Array.from(block.querySelectorAll('[role="radio"]'));
    const target = (idx !== undefined && radios[idx]) ? radios[idx] : (() => {
      const a = norm(String(answer));
      return radios.find(r => norm(getOptionText(r)) === a) ||
             radios.find(r => norm(getOptionText(r)).includes(a)) ||
             radios.find(r => a.includes(norm(getOptionText(r))));
    })();
    if (!target) return false;
    return clickAndConfirm(target, 'aria-checked');
  }
  if (type === 'checkbox') {
    const cbs = Array.from(block.querySelectorAll('[role="checkbox"]'));
    const indices = Array.isArray(idx) && idx.length ? idx : null;
    const wanted = (Array.isArray(answer) ? answer : [String(answer)]).map(norm);
    let attempted = 0;
    let allOk = true;
    for (let i = 0; i < cbs.length; i++) {
      const o = norm(getOptionText(cbs[i]));
      const shouldCheck = indices
        ? indices.includes(i)
        : (o !== '' && wanted.some(a => a === o || o.includes(a) || a.includes(o)));
      if (!shouldCheck) continue;
      attempted++;
      allOk = (await clickAndConfirm(cbs[i], 'aria-checked')) && allOk;
    }
    return attempted > 0 && allOk;
  }
  if (type === 'dropdown') {
    return fillDropdown(block, answer);
  }
  return false;
}

// Returns the list of questions that could NOT be filled, so the popup can say so.
async function fillAnswers(answers, answerIndices) {
  const blocks = getQuestionBlocks();
  const failed = [];
  for (let i = 0; i < blocks.length; i++) {
    const qId = `q_${i}`;
    const answer = answers[qId];
    if (answer === undefined || answer === null || answer === '') continue;
    const type = detectType(blocks[i]);
    const idx = answerIndices?.[qId];  // option index from popup, undefined for text questions
    let ok = false;
    try {
      ok = await fillBlock(blocks[i], answer, type, idx);
    } catch (e) {
      console.warn('AutoForm: fill failed for', qId, e);
    }
    if (!ok) failed.push(`"${getQuestionText(blocks[i]).slice(0, 40)}"`);
    if (['mcq', 'linear_scale', 'checkbox', 'dropdown'].includes(type)) await sleep(120);
  }
  return failed;
}

// ── Diagnostics ────────────────────────────────────────────────────────────────

function runDiagnostics() {
  const CONTAINER_SELECTORS = [
    'div.Qr7Oae',
    'div.freebirdFormviewerViewItemsItemItem',
    'div[data-item-id]',
  ];
  const TITLE_SELECTORS = [
    'span.M7eMe',
    '.freebirdFormviewerViewItemsItemItemTitle span',
    '[role="heading"] span',
    'div.freebirdFormviewerViewItemsItemItemTitle',
  ];

  // Test each container selector
  const containerResults = CONTAINER_SELECTORS.map(sel => ({
    selector: sel,
    count: document.querySelectorAll(sel).length,
  }));

  // Pick the winning container selector
  const winner = containerResults.find(r => r.count > 0);
  const blocks = winner
    ? Array.from(document.querySelectorAll(winner.selector))
    : [];

  // Test title selectors on first block
  const titleResults = blocks.length
    ? TITLE_SELECTORS.map(sel => ({
        selector: sel,
        found: !!blocks[0].querySelector(sel),
        text: blocks[0].querySelector(sel)?.textContent?.trim()?.slice(0, 60) || '',
      }))
    : [];

  // Find first MCQ block for radio HTML inspection
  const firstMcqBlock = blocks.find(b => b.querySelector('[role="radio"]'));
  const firstRadio = firstMcqBlock?.querySelector('[role="radio"]');
  const radioInnerHTML = firstRadio
    ? firstRadio.innerHTML.replace(/\s+/g, ' ').slice(0, 400)
    : null;
  const radioOuterAttrs = firstRadio
    ? { aria_label: firstRadio.getAttribute('aria-label'), data_value: firstRadio.getAttribute('data-value'), aria_checked: firstRadio.getAttribute('aria-checked') }
    : null;
  const radioClasses = firstRadio
    ? Array.from(firstRadio.querySelectorAll('*')).map(el => el.className).filter(Boolean)
    : [];

  // Sample first 5 questions
  const sample = blocks.slice(0, 25).map((block, i) => {
    const text = getQuestionText(block);
    const type = detectType(block);
    const options = getOptions(block, type);
    return {
      index: i,
      text: text.slice(0, 80),
      type,
      options: options.slice(0, 4),
      has_text_input: !!block.querySelector('input.whsOnd, input[type="text"]'),
      has_textarea: !!block.querySelector('textarea'),
      has_radio: !!block.querySelector('[role="radio"]'),
      has_checkbox: !!block.querySelector('[role="checkbox"]'),
    };
  });

  // Raw HTML of the first dropdown and first checkbox question (shortened),
  // so a failing fill can be diagnosed from the real page structure.
  const shorten = el => el
    ? el.outerHTML
        .replace(/<svg[\s\S]*?<\/svg>/g, '<svg/>')
        .replace(/\s(style|jsaction|jscontroller|jsmodel|jsname|data-params)="[^"]*"/g, '')
        .replace(/\s+/g, ' ')
        .slice(0, 2500)
    : null;
  const blockOfType = t => blocks.find(b => detectType(b) === t);

  return {
    content_version: CONTENT_VERSION,
    fill_debug: {
      dropdown_html: shorten(blockOfType('dropdown')),
      checkbox_html: shorten(blockOfType('checkbox')),
    },
    url: location.href,
    form_title: document.querySelector('div.freebirdFormviewerViewHeaderTitle')?.textContent?.trim() || document.title,
    container_selectors: containerResults,
    winning_container: winner?.selector || null,
    total_blocks: blocks.length,
    title_selectors: titleResults,
    sample_questions: sample,
    radio_debug: {
      inner_html: radioInnerHTML,
      outer_attrs: radioOuterAttrs,
      all_child_classes: [...new Set(radioClasses)].slice(0, 20),
    },
  };
}