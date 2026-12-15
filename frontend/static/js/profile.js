/* ── AutoForm: saved details, shared by the form page and the "My details" page ──
   Everything is stored only in this browser (localStorage). Nothing is sent to the server.

   AUTO_KEYS are remembered automatically after you generate a link. Gender, date of birth,
   age and address are only saved if you type them into the "My details" page yourself. */
(function () {
  const STORE = 'af_profile';
  const AUTO_KEYS = ['name', 'first_name', 'last_name', 'email', 'phone', 'usn', 'roll', 'id', 'institution', 'department', 'year'];
  const PROFILE_KEYS = [...AUTO_KEYS, 'gender', 'dob', 'age', 'address'];

  // [key, label, input type] for the "My details" page
  const FIELDS = [
    ['name', 'Full name', 'text'], ['first_name', 'First name', 'text'], ['last_name', 'Last name', 'text'],
    ['email', 'Email', 'email'], ['phone', 'Phone number', 'text'], ['usn', 'USN', 'text'],
    ['roll', 'Roll number', 'text'], ['id', 'Other ID / registration number', 'text'], ['institution', 'College / institution', 'text'],
    ['department', 'Department / branch', 'text'], ['year', 'Year / semester', 'text'], ['gender', 'Gender', 'text'],
    ['dob', 'Date of birth', 'date'], ['age', 'Age', 'text'], ['address', 'Address', 'text'],
  ];

  // Which saved detail a question maps to (null = not something we remember)
  function profileKey(q) {
    const t = (q.text || '').toLowerCase();
    if (/date of birth|\bdob\b|birth ?date|birthday/.test(t)) return 'dob';
    switch (q.personal_category) {
      case 'name':
        return /first name|given name/.test(t) ? 'first_name' : /last name|surname|family name/.test(t) ? 'last_name' : 'name';
      case 'id':
        return /\busn\b/.test(t) ? 'usn' : /roll/.test(t) ? 'roll' : 'id';
      case 'email': case 'phone': case 'institution': case 'department': case 'year':
      case 'gender': case 'age': case 'address':
        return q.personal_category;
      default:
        return null;
    }
  }

  function load() {
    try {
      const raw = JSON.parse(localStorage.getItem(STORE) || '{}');
      const clean = {};
      PROFILE_KEYS.forEach(k => { if (typeof raw[k] === 'string' && raw[k]) clean[k] = raw[k]; });
      return clean;
    } catch (_) { return {}; }
  }

  // Add or update some details, keeping the rest
  function merge(values) {
    try { localStorage.setItem(STORE, JSON.stringify({ ...load(), ...values })); return true; } catch (_) { return false; }
  }

  // Replace everything with exactly these details (an empty set removes the saved profile)
  function replace(values) {
    try {
      if (Object.keys(values).length) localStorage.setItem(STORE, JSON.stringify(values));
      else localStorage.removeItem(STORE);
      return true;
    } catch (_) { return false; }
  }

  function clear() {
    try { localStorage.removeItem(STORE); } catch (_) { /* nothing to clear */ }
  }

  window.AFProfile = { AUTO_KEYS, PROFILE_KEYS, FIELDS, profileKey, load, merge, replace, clear };
})();