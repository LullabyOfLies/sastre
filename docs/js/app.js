import { SUPABASE_URL, SUPABASE_KEY, BACKEND_URL, MAX_CV_BYTES, CV_TYPES } from './config.js?v=10';

const sb = window.supabase.createClient(SUPABASE_URL, SUPABASE_KEY, {
  auth: { flowType: 'pkce', detectSessionInUrl: true, persistSession: true, autoRefreshToken: true },
});

const $ = (id) => document.getElementById(id);
const views = { boot: $('boot'), signin: $('view-signin'), wait: $('view-wait'), app: $('view-app') };
let user = null;
let currentCv = null;
let shownFor = null;

function show(name) {
  for (const [key, el] of Object.entries(views)) el.hidden = key !== name;
}

function say(text, tone) {
  const el = $('cv-msg');
  el.textContent = text || '';
  el.classList.toggle('is-bad', tone === 'bad');
  el.classList.toggle('is-good', tone === 'good');
}

const fmtSize = (n) => (n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB');
const fmtDate = (iso) => new Date(iso).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
const metaLine = (cv) => `${cv.file_type === 'pdf' ? 'PDF' : 'Word'}, ${fmtSize(cv.file_size)}, added ${fmtDate(cv.created_at)}`;

/* ---------- sign-in ---------- */

async function googleIsOn() {
  try {
    const res = await fetch(`${SUPABASE_URL}/auth/v1/settings`, { headers: { apikey: SUPABASE_KEY } });
    if (!res.ok) return null;
    const settings = await res.json();
    return Boolean(settings.external && settings.external.google);
  } catch {
    return null;
  }
}

async function prepareSignin() {
  const btn = $('btn-google');
  const note = $('signin-note');
  const params = new URLSearchParams(location.search);
  const problem = params.get('error_description') || params.get('error');
  if (problem) {
    note.textContent = `Sign-in did not finish: ${problem.replace(/\+/g, ' ')}`;
    history.replaceState(null, '', location.pathname);
  }
  const on = await googleIsOn();
  if (on === false) {
    btn.disabled = true;
    note.textContent = 'Google sign-in is not switched on for Sastre yet. It opens as soon as it is.';
  }
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    const { error } = await sb.auth.signInWithOAuth({
      provider: 'google',
      options: { redirectTo: location.origin + location.pathname },
    });
    if (error) {
      note.textContent = `Sign-in could not start: ${error.message}`;
      btn.disabled = false;
    }
  });
}

async function route(session) {
  user = session ? session.user : null;
  if (!user) {
    shownFor = null;
    show('signin');
    return;
  }
  if (shownFor === user.id) return;
  const { data: allowed, error } = await sb.rpc('am_i_allowed');
  if (error) {
    views.boot.textContent = 'Sastre could not check your account. Reload the page to try again.';
    show('boot');
    return;
  }
  shownFor = user.id;
  if (!allowed) {
    $('wait-email').textContent = user.email || 'this account';
    show('wait');
    return;
  }
  $('who').textContent = user.email || '';
  show('app');
  wake();
  await loadCvs();
  await loadJobs();
  await loadKnown();
}

/* ---------- base CV ---------- */

async function loadCvs() {
  const { data, error } = await sb
    .from('cvs')
    .select('id,file_path,file_name,file_type,file_size,is_current_base,created_at')
    .eq('kind', 'base')
    .order('created_at', { ascending: false });
  if (error) {
    say(`Could not load your CV: ${error.message}`, 'bad');
    return;
  }
  currentCv = data.find((cv) => cv.is_current_base) || null;
  const older = data.filter((cv) => !cv.is_current_base);

  $('cv-drop').hidden = Boolean(currentCv);
  $('cv-current').hidden = !currentCv;
  if (currentCv) {
    $('cv-name').textContent = currentCv.file_name;
    $('cv-meta').textContent = metaLine(currentCv);
  }

  const list = $('cv-older');
  list.replaceChildren();
  for (const cv of older) {
    const li = document.createElement('li');
    const name = document.createElement('span');
    name.className = 'older__name';
    name.textContent = cv.file_name;
    const meta = document.createElement('span');
    meta.className = 'older__meta';
    meta.textContent = metaLine(cv);
    const open = document.createElement('button');
    open.type = 'button';
    open.className = 'btn btn--line';
    open.textContent = 'Open';
    open.addEventListener('click', () => openCv(cv));
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'btn btn--pin';
    remove.textContent = 'Remove';
    twoStep(remove, () => removeCv(cv));
    li.append(name, meta, open, remove);
    list.append(li);
  }
  $('cv-older-wrap').hidden = older.length === 0;
}

async function looksLike(file, ext) {
  const head = new Uint8Array(await file.slice(0, 5).arrayBuffer());
  const text = String.fromCharCode(...head);
  return ext === 'pdf' ? text === '%PDF-' : text.startsWith('PK\u0003\u0004');
}

async function upload(file) {
  if (!file || !user) return;
  const ext = (file.name.split('.').pop() || '').toLowerCase();
  if (!CV_TYPES[ext]) return say('That file is not a PDF or a Word .docx file.', 'bad');
  if (file.size === 0) return say('That file is empty.', 'bad');
  if (file.size > MAX_CV_BYTES) return say(`That file is ${fmtSize(file.size)}. The limit is 5 MB.`, 'bad');
  if (!(await looksLike(file, ext))) return say('That file does not look like a real PDF or Word file.', 'bad');

  const drop = $('cv-drop');
  drop.classList.add('is-busy');
  say('Uploading your CV');
  const path = `${user.id}/${crypto.randomUUID()}.${ext}`;
  const up = await sb.storage.from('cvs').upload(path, file, { contentType: CV_TYPES[ext], upsert: false });
  if (up.error) {
    drop.classList.remove('is-busy');
    return say(`Upload failed: ${up.error.message}`, 'bad');
  }
  const { error } = await sb.rpc('save_base_cv', {
    p_file_path: path,
    p_file_name: file.name.slice(0, 255),
    p_file_type: ext,
    p_file_size: file.size,
  });
  drop.classList.remove('is-busy');
  if (error) {
    await sb.storage.from('cvs').remove([path]);
    return say(`The file uploaded but could not be saved: ${error.message}`, 'bad');
  }
  await loadCvs();
  say('Saved. This is now your base CV.', 'good');
}

async function openCv(cv) {
  const tab = window.open('about:blank', '_blank');
  const { data, error } = await sb.storage.from('cvs').createSignedUrl(cv.file_path, 60);
  if (error || !data) {
    if (tab) tab.close();
    return say(`Could not open the file: ${error ? error.message : 'no link returned'}`, 'bad');
  }
  if (tab) {
    tab.opener = null;
    tab.location.href = data.signedUrl;
    return;
  }
  const link = document.createElement('a');
  link.href = data.signedUrl;
  link.target = '_blank';
  link.rel = 'noopener';
  link.textContent = 'Your browser blocked the new tab. Open the CV from this link (good for one minute).';
  const el = $('cv-msg');
  el.className = 'msg';
  el.replaceChildren(link);
}

async function removeCv(cv) {
  say('Removing');
  const gone = await sb.storage.from('cvs').remove([cv.file_path]);
  if (gone.error) return say(`Could not remove the file: ${gone.error.message}`, 'bad');
  const { error } = await sb.from('cvs').delete().eq('id', cv.id);
  if (error) return say(`The file is gone but its record could not be removed: ${error.message}`, 'bad');
  await loadCvs();
  say('Removed.', 'good');
}

/* A button that asks once more before doing something that cannot be undone. */
function twoStep(btn, action) {
  const label = btn.textContent;
  let armed = null;
  btn.addEventListener('click', async () => {
    if (!armed) {
      btn.textContent = 'Click again to remove for good';
      armed = setTimeout(() => {
        armed = null;
        btn.textContent = label;
      }, 5000);
      return;
    }
    clearTimeout(armed);
    armed = null;
    btn.textContent = label;
    btn.disabled = true;
    await action();
    btn.disabled = false;
  });
}

/* ---------- back end ---------- */

const WAKE = 'Waking the back end. It sleeps after 15 quiet minutes, so this can take up to a minute. Your request runs as soon as it is up.';
const STALE = 9 * 60 * 1000; // the back end is taken to be awake for this long after its last answer
let lastAwake = 0;
let busyTimer = null;

/* The loader. It sits in the job form, or floats at the foot of the screen for buttons further down the page. */
function busy(step, floating) {
  const box = $('busy');
  const home = floating ? document.body : $('job-busy-slot');
  if (box.parentElement !== home) home.append(box);
  box.classList.toggle('busy--float', Boolean(floating));
  $('busy-step').textContent = step;
  if (!box.hidden) return;
  box.hidden = false;
  const started = Date.now();
  $('busy-time').textContent = '0 s';
  busyTimer = setInterval(() => {
    $('busy-time').textContent = `${Math.round((Date.now() - started) / 1000)} s`;
  }, 1000);
}

function idle() {
  clearInterval(busyTimer);
  busyTimer = null;
  $('busy').hidden = true;
}

/* A head start only: asks the back end to get up before the user needs it. Nothing waits on this call,
   because a browser's content blocker may stop it. The real requests wake the back end by themselves. */
async function ping() {
  try {
    const res = await fetch(BACKEND_URL + '/wake', { cache: 'no-store' });
    if (res.ok) lastAwake = Date.now();
  } catch {
    /* blocked or offline: the next real request does the waking */
  }
}

function wake() {
  if (Date.now() - lastAwake > STALE) ping();
}

async function api(path, options = {}) {
  const { data } = await sb.auth.getSession();
  const headers = { Authorization: `Bearer ${data.session ? data.session.access_token : ''}` };
  if (options.body) headers['Content-Type'] = 'application/json';
  // A sleeping back end holds the request until it is up. When the answer is slow, the loader says why.
  const slow = setTimeout(() => {
    if (!$('busy').hidden) $('busy-step').textContent = WAKE;
  }, 4000);
  const stop = new AbortController();
  const giveUp = setTimeout(() => stop.abort(), 150000);
  try {
    const res = await fetch(BACKEND_URL + path, {
      method: options.method || 'GET',
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
      signal: stop.signal,
    });
    lastAwake = Date.now();
    if (options.blob && res.ok) {
      // The back end names the file: base CV name, a dash, the job title. The full name travels in filename*.
      const header = res.headers.get('content-disposition') || '';
      const full = /filename\*=UTF-8''([^;]+)/i.exec(header);
      const plain = /filename="([^"]+)"/.exec(header);
      let name = plain ? plain[1] : '';
      if (full) {
        try {
          name = decodeURIComponent(full[1]);
        } catch {
          /* keep the plain name */
        }
      }
      return { ok: true, blob: await res.blob(), name };
    }
    let payload = null;
    try {
      payload = await res.json();
    } catch {
      payload = null;
    }
    return { ok: res.ok, status: res.status, data: payload };
  } catch {
    return { ok: false, status: 0, data: { error: 'The back end did not answer. Wait a minute and try again.' } };
  } finally {
    clearTimeout(slow);
    clearTimeout(giveUp);
  }
}

/* ---------- jobs ---------- */

const STATUSES = [['saved', 'Saved'], ['tailored', 'CV cut'], ['applied', 'Applied'], ['interview', 'Interview'], ['offer', 'Offer'], ['rejected', 'Rejected'], ['closed', 'Closed']];
// Sites whose own rules ban reading by a program. The back end keeps the same list and has the last word.
const NO_READ = [['linkedin.com', 'LinkedIn'], ['indeed.com', 'Indeed']];
const PASTE = 'Copy the job description from the posting and paste it below, then check the job title.';
let linkRead = { url: '', promise: null, company: '' };
let autoTitle = '';
let autoText = '';
let textTitle = '';
let doneFor = null;
let jobs = [];

function jobSay(text, tone) {
  const node = $('job-msg');
  node.textContent = text || '';
  node.classList.toggle('is-bad', tone === 'bad');
  node.classList.toggle('is-good', tone === 'good');
}

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}

function button(cls, text) {
  const node = el('button', cls, text);
  node.type = 'button';
  return node;
}

function cell(label) {
  const td = document.createElement('td');
  td.dataset.label = label;
  return td;
}

function chip(tag) {
  const li = el('li', tag.in_cv ? 'tag' : 'tag tag--gap', tag.k);
  li.append(el('span', 'sr', tag.in_cv ? ' (in your CV)' : ' (not in your CV)'));
  return li;
}

function safeUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : '#';
  } catch {
    return '#';
  }
}

async function loadJobs() {
  const { data, error } = await sb
    .from('jobs')
    .select('id,title,company,website,url,status,tags,match_score,cv_version_id,confirmed_gaps,keyword_check,created_at')
    .order('created_at', { ascending: false });
  if (error) return jobSay(`Could not load your jobs: ${error.message}`, 'bad');
  jobs = data;
  renderJobs();
  renderReport();
  fillChecks();
}

/* Jobs measured before the keyword check existed get theirs filled in quietly, a few at a time. */
let fillingChecks = false;
async function fillChecks() {
  if (fillingChecks) return;
  fillingChecks = true;
  try {
    for (const job of jobs.filter((j) => !j.keyword_check).slice(0, 5)) {
      const res = await api(`/jobs/${job.id}/check`, { method: 'POST' });
      if (!res.ok) break;
      job.keyword_check = res.data;
      renderJobs();
    }
  } finally {
    fillingChecks = false;
  }
}

const pct = (n, total) => (total ? Math.round((100 * n) / total) : 0);

/* The keyword check in words: how many of the posting's keywords a CV carries in the posting's own wording. */
function checkOf(job) {
  const kc = job.keyword_check;
  if (!kc || !kc.total) return null;
  const cut = typeof kc.version === 'number';
  const now = cut ? kc.version : kc.base;
  return { total: kc.total, base: kc.base, now, cut, gain: cut ? kc.version - kc.base : 0, reworded: Array.isArray(kc.reworded) ? kc.reworded : [] };
}

function renderJobs() {
  const body = $('jobs-body');
  body.replaceChildren();
  if (!jobs.length) {
    const tr = el('tr', 'jt__empty');
    const td = el('td', null, 'No jobs yet. Paste a job link above. Sastre measures it against your base CV and cuts a tailored version.');
    td.colSpan = 7;
    tr.append(td);
    body.append(tr);
    return;
  }
  for (const job of jobs) body.append(...jobRows(job));
}

function jobRows(job) {
  const tags = Array.isArray(job.tags) ? job.tags : [];
  const kc = checkOf(job);
  const row = el('tr');
  const more = el('tr', 'jt__more');
  more.hidden = true;
  more.id = `more-${job.id}`;

  const c1 = cell('Job title');
  c1.append(el('span', 'jt__title', job.title || 'Untitled job'));
  if (job.company) c1.append(el('span', 'jt__co', job.company));
  const toggle = button('btn btn--line', 'Measurements');
  toggle.setAttribute('aria-expanded', 'false');
  toggle.setAttribute('aria-controls', more.id);
  toggle.addEventListener('click', () => {
    more.hidden = !more.hidden;
    toggle.setAttribute('aria-expanded', String(!more.hidden));
  });
  c1.append(toggle);

  const c2 = cell('Website');
  c2.textContent = job.website || '';

  const c3 = cell('Link');
  const link = el('a', null, 'Open posting');
  link.href = safeUrl(job.url);
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  c3.append(link);

  const c4 = cell('Status');
  const select = document.createElement('select');
  select.setAttribute('aria-label', `Status of ${job.title || 'this job'}`);
  for (const [value, label] of STATUSES) {
    const option = el('option', null, label);
    option.value = value;
    option.selected = value === job.status;
    select.append(option);
  }
  select.addEventListener('change', async () => {
    const { error } = await sb.from('jobs').update({ status: select.value }).eq('id', job.id);
    if (error) return jobSay(`Could not save the status: ${error.message}`, 'bad');
    job.status = select.value;
    jobSay('Status saved.', 'good');
  });
  c4.append(select);

  const ck = cell('Keyword match');
  if (kc) {
    ck.append(el('span', 'kc__big', `${pct(kc.now, kc.total)}%`));
    ck.append(el('span', 'jt__co', `${kc.now} of ${kc.total} keywords`));
    if (!kc.cut) ck.append(el('span', 'jt__co', 'Base CV. No version yet.'));
    else if (kc.gain > 0) ck.append(el('span', 'kc__up', `Base CV: ${pct(kc.base, kc.total)}% (${kc.base} of ${kc.total})`));
    else ck.append(el('span', 'jt__co', 'Same as base CV'));
    const left = unticked(job);
    if (left) ck.append(el('span', 'jt__co', `${left} not in your CV`));
  } else {
    ck.append(el('span', 'jt__co', 'Checking'));
  }

  const c5 = cell('CV version');
  if (job.cv_version_id) {
    c5.append(el('span', 'jt__title', 'Tailored for this job'));
    const pdf = button('btn btn--ink', 'Download PDF');
    pdf.addEventListener('click', () => download(job.cv_version_id, pdf, 'pdf'));
    const word = button('btn btn--line', 'Download Word');
    word.addEventListener('click', () => download(job.cv_version_id, word, 'docx'));
    const pair = el('div', 'dl');
    pair.append(pdf, word);
    c5.append(pair);
  } else {
    c5.append(el('span', 'jt__co', 'Not cut yet.'));
    const make = button('btn btn--ink', 'Make tailored CV');
    make.addEventListener('click', () => cut(job, [], make));
    c5.append(make);
  }

  const c6 = cell('Tags');
  const list = el('ul', 'tags');
  tags.forEach((tag, i) => {
    const li = chip(tag);
    if (i >= 3) {
      li.hidden = true;
      li.classList.add('tag--extra');
    }
    list.append(li);
  });
  c6.append(list);
  if (tags.length > 3) {
    const rest = tags.length - 3;
    const moreTags = button('btn btn--line tags__more', `Show ${rest} more`);
    moreTags.setAttribute('aria-expanded', 'false');
    moreTags.addEventListener('click', () => {
      const open = moreTags.getAttribute('aria-expanded') !== 'true';
      list.querySelectorAll('.tag--extra').forEach((li) => {
        li.hidden = !open;
      });
      moreTags.setAttribute('aria-expanded', String(open));
      moreTags.textContent = open ? 'Show top 3 only' : `Show ${rest} more`;
    });
    c6.append(moreTags);
  }
  row.append(c1, c2, c3, c4, ck, c5, c6);

  const td = document.createElement('td');
  td.colSpan = 7;
  const meter = el('div', 'fit');
  if (kc) {
    const nowPct = pct(kc.now, kc.total);
    const basePct = pct(kc.base, kc.total);
    meter.append(el('p', 'fit__text', kc.cut
      ? `Keyword match: this version ${kc.now} of ${kc.total} (${nowPct}%). Base CV ${kc.base} of ${kc.total} (${basePct}%).`
      : `Keyword match: base CV ${kc.base} of ${kc.total} (${basePct}%). No version cut yet.`));
    const tape = el('div', 'fit__tape');
    if (kc.cut) {
      const mark = el('span', 'fit__base');
      mark.style.left = `${basePct}%`;
      tape.append(mark);
    }
    const pin = el('span', 'fit__pin');
    pin.style.left = `${nowPct}%`;
    tape.append(pin);
    meter.append(tape);
    if (kc.cut) meter.append(el('p', 'fit__key', 'Red pin: this version. Dark mark: your base CV.'));
    meter.append(el('p', 'more__note', 'A keyword counts when the CV has it in the posting\'s own wording, the way a plain keyword scanner reads. This is a count of matches. It is not a forecast of how a hiring system will rank you, because each one scores in its own way.'));
  }
  td.append(meter);
  if (kc && kc.reworded.length) {
    td.append(el('p', 'more__h', 'In your base CV in other words'));
    td.append(el('p', 'more__note', kc.cut ? 'The tailored version adds the posting\'s wording for these.' : 'A tailored version adds the posting\'s wording for these.'));
    const list = el('ul', 'tags');
    kc.reworded.forEach((word) => list.append(el('li', 'tag', word)));
    td.append(list);
  }

  const have = tags.filter((tag) => tag.in_cv);
  const gaps = tags.filter((tag) => !tag.in_cv);
  td.append(el('p', 'more__h', 'Already in your CV'));
  if (have.length) {
    const haveList = el('ul', 'tags');
    have.forEach((tag) => haveList.append(chip(tag)));
    td.append(haveList);
  } else {
    td.append(el('p', 'more__note', "None of this posting's keywords were found in your CV."));
  }
  td.append(el('p', 'more__h', 'Not in your CV'));
  if (gaps.length) {
    td.append(gapPicker(job));
  } else {
    td.append(el('p', 'more__note', 'Your CV already covers every keyword found in this posting.'));
  }
  const acts = el('div', 'more__acts');
  const cutBtn = button('btn btn--ink', job.cv_version_id ? 'Cut a new version' : 'Cut a version for this job');
  cutBtn.addEventListener('click', () => cut(job, tickedIn(td), cutBtn));
  const again = button('btn btn--line', 'Measure again');
  again.addEventListener('click', () => remeasure(job, again));
  const remove = button('btn btn--pin', 'Remove this job');
  twoStep(remove, () => removeJob(job));
  acts.append(cutBtn, again, remove);
  td.append(acts);
  more.append(td);
  return [row, more];
}

/* The tick boxes for keywords a posting asks for and the CV lacks. Only the owner can say which are true. */
function gapPicker(job) {
  const gaps = (Array.isArray(job.tags) ? job.tags : []).filter((tag) => !tag.in_cv);
  const picked = new Set(Array.isArray(job.confirmed_gaps) ? job.confirmed_gaps : []);
  const wrap = el('div');
  wrap.append(el('p', 'more__note', 'Tick only what is true for you. Ticked keywords go into this job\'s version, and Sastre remembers them for your next jobs. Nothing else is added.'));
  const box = el('div', 'gaps');
  gaps.forEach((tag) => {
    const label = document.createElement('label');
    const tick = document.createElement('input');
    tick.type = 'checkbox';
    tick.value = tag.k;
    tick.checked = picked.has(tag.k);
    label.append(tick, document.createTextNode(`I have this: ${tag.k}`));
    box.append(label);
  });
  wrap.append(box);
  return wrap;
}

const tickedIn = (node) => [...node.querySelectorAll('.gaps input:checked')].map((input) => input.value);

/* How many of a job's missing keywords are still unticked. */
function unticked(job) {
  const picked = new Set(Array.isArray(job.confirmed_gaps) ? job.confirmed_gaps : []);
  return (Array.isArray(job.tags) ? job.tags : []).filter((tag) => !tag.in_cv && !picked.has(tag.k)).length;
}

/* Right after a job is measured: what stands between this version and a full match, with the boxes to tick. */
function showGaps(job) {
  const box = $('job-gaps');
  box.replaceChildren();
  const left = job ? unticked(job) : 0;
  box.hidden = !left;
  if (!left) return;
  box.append(el('p', 'more__h', `To reach 100%: ${left} ${left === 1 ? 'keyword is' : 'keywords are'} not in your CV`));
  box.append(gapPicker(job));
  const add = button('btn btn--ink', 'Add ticked keywords and cut again');
  add.addEventListener('click', async () => {
    const chosen = tickedIn(box);
    if (!chosen.length) return jobSay('Tick at least one keyword that is true for you, or leave the version as it is.', 'bad');
    await cut(job, chosen, add);
    return showGaps(jobs.find((j) => j.id === job.id));
  });
  box.append(add);
}

function knownSay(text, tone) {
  const node = $('known-msg');
  node.textContent = text || '';
  node.classList.toggle('is-bad', tone === 'bad');
  node.classList.toggle('is-good', tone === 'good');
}

/* The keywords this user has confirmed. They go into every new version that asks for them. */
let known = [];
async function loadKnown() {
  const { data, error } = await sb.from('confirmed_keywords').select('key,label').order('label');
  known = error || !data ? [] : data;
  const list = $('known-list');
  list.replaceChildren();
  $('known').hidden = !known.length;
  known.forEach((item) => {
    const li = el('li', 'tag known__item');
    li.append(el('span', null, item.label));
    const off = button('known__off', 'Take off');
    off.setAttribute('aria-label', `Take off ${item.label}`);
    off.addEventListener('click', async () => {
      off.disabled = true;
      const res = await sb.from('confirmed_keywords').delete().eq('key', item.key);
      if (res.error) {
        off.disabled = false;
        return knownSay('That did not work. Try again.', 'bad');
      }
      await loadKnown();
      return knownSay(`${item.label} taken off. Versions already cut keep it until you cut them again.`, 'good');
    });
    li.append(off);
    list.append(li);
  });
}

const linkOk = (url) => /^https?:\/\/\S+$/i.test(url);

function pasteOnlySite(url) {
  let host = '';
  try {
    host = new URL(url).hostname.toLowerCase();
  } catch {
    return '';
  }
  const hit = NO_READ.find(([domain]) => host === domain || host.endsWith(`.${domain}`));
  return hit ? hit[1] : '';
}

/* Fills a box only when it is empty or still holds what Sastre put there, so nothing the user typed is lost. */
function setAuto(title, text) {
  const titleBox = $('job-title');
  const textBox = $('job-text');
  if (title != null && (!titleBox.value.trim() || titleBox.value === autoTitle)) {
    titleBox.value = title;
    autoTitle = title;
  }
  if (text != null && (!textBox.value.trim() || textBox.value === autoText)) {
    textBox.value = text;
    autoText = text;
  }
}

/* A pasted description gives the title its first line when that line reads like a title, unless a title is already there from the link or the user. */
function titleFromText() {
  const box = $('job-title');
  if (box.value.trim() && box.value !== textTitle) return;
  const first = $('job-text').value.split(/\r?\n/).map((line) => line.trim()).find(Boolean) || '';
  textTitle = first.length <= 80 && !/[.!?:]$/.test(first) ? first : ''; // a long line or a sentence is not a title
  box.value = textTitle;
  autoTitle = textTitle;
}

/* A reading that was overtaken by a newer link: leave the boxes alone, and stop the loader unless the newer link is using it. */
function stale() {
  if (!linkRead.promise) idle();
  return null;
}

/* Reads the posting behind the link as soon as a link is in the box, and fills the title and description. */
function readLink() {
  const url = $('job-url').value.trim();
  if (!linkOk(url)) return null;
  if (url === linkRead.url) return linkRead.promise;
  linkRead = { url, promise: null, company: '' };
  $('job-done').hidden = true;
  $('job-gaps').hidden = true;
  setAuto('', '');
  textTitle = '';
  $('job-more').hidden = false;
  const site = pasteOnlySite(url);
  if (site) {
    jobSay(`${site} does not let programs read its job pages, so this one cannot be filled in from the link. ${PASTE}`);
    return null;
  }
  linkRead.promise = (async () => {
    jobSay('');
    busy('Reading the posting behind the link.');
    const res = await api('/jobs/preview', { method: 'POST', body: { url } });
    if (linkRead.url !== url) return stale(); // another link was pasted in the meantime
    idle();
    if (res.ok) {
      linkRead.company = res.data.company || '';
      setAuto(res.data.title || '', res.data.description || '');
      return jobSay('Filled in from the link. Check it, change anything that is off, then press Measure this job.', 'good');
    }
    const problem = res.data || {};
    if (problem.code === 'needs_text') return jobSay(`${problem.error} ${PASTE}`);
    return jobSay(`${problem.error || 'The link could not be read.'} You can paste the description below.`, 'bad');
  })();
  return linkRead.promise;
}

async function addJob(event) {
  event.preventDefault();
  const url = $('job-url').value.trim();
  if (!linkOk(url)) return jobSay('Paste the full link to the job, starting with https://', 'bad');
  if (!currentCv) return jobSay('Upload your base CV first, in the Base CV panel. Then measure the job.', 'bad');
  const btn = $('job-add');
  btn.disabled = true;
  try {
    await readLink(); // reads the link first when that has not happened yet
    const text = $('job-text').value.trim();
    if (text.length < 200) {
      $('job-text').focus();
      const site = pasteOnlySite(url);
      if (text) return jobSay('That job description is too short to measure. Paste the whole description.', 'bad');
      return jobSay(`${site ? `${site} cannot be read from the link. ` : ''}Paste the job description below, then press the button again.`, 'bad');
    }
    if (!$('job-title').value.trim()) {
      $('job-title').focus();
      return jobSay('Type the job title, then press the button again.', 'bad');
    }
    busy('Measuring the posting against your CV and cutting your tailored version.');
    const res = await api('/jobs', {
      method: 'POST',
      body: { url, text, title: $('job-title').value.trim(), company: linkRead.url === url ? linkRead.company : '' },
    });
    idle();
    if (!res.ok) return jobSay((res.data && res.data.error) || 'That did not work. Try again.', 'bad');
    const job = res.data || {};
    $('job-form').reset();
    $('job-more').hidden = true;
    linkRead = { url: '', promise: null, company: '' };
    autoTitle = '';
    autoText = '';
    textTitle = '';
    await loadJobs();
    const kc = checkOf(job);
    const match = !kc ? '' : kc.gain > 0
      ? ` Keyword match: ${pct(kc.now, kc.total)}% (${kc.now} of ${kc.total}), up from ${pct(kc.base, kc.total)}% in your base CV.`
      : ` Keyword match: ${pct(kc.now, kc.total)}% (${kc.now} of ${kc.total})${kc.cut ? ', the same as your base CV' : ''}.`;
    if (job.cv_version_id) {
      doneFor = job.cv_version_id;
      $('job-done').hidden = false;
      showGaps(jobs.find((j) => j.id === job.id) || job);
      return jobSay(`Measured.${match} Your tailored CV is ready. Download it here or from the CV version column.`, 'good');
    }
    return jobSay(`Measured.${match} The tailored version could not be cut this time. Press Make tailored CV in the job's row.`, 'bad');
  } finally {
    btn.disabled = false;
  }
}

function matchLine(job) {
  const kc = job ? checkOf(job) : null;
  return kc ? ` Keyword match: ${pct(kc.now, kc.total)}% (${kc.now} of ${kc.total}).` : '';
}

async function cut(job, confirmed, btn) {
  btn.disabled = true;
  $('job-done').hidden = true;
  try {
    busy('Cutting your tailored CV for this job.', true);
    const res = await api(`/jobs/${job.id}/tailor`, { method: 'POST', body: { confirmed } });
    idle();
    if (!res.ok) return jobSay((res.data && res.data.error) || 'The version could not be cut.', 'bad');
    await loadJobs();
    await loadKnown();
    return jobSay(`Tailored CV cut.${matchLine(jobs.find((j) => j.id === job.id))} Download it from the CV version column.`, 'good');
  } finally {
    btn.disabled = false;
  }
}

async function remeasure(job, btn) {
  btn.disabled = true;
  $('job-done').hidden = true;
  $('job-gaps').hidden = true;
  try {
    busy('Reading this posting\'s keywords again and cutting a fresh version.', true);
    const res = await api(`/jobs/${job.id}/remeasure`, { method: 'POST' });
    idle();
    if (!res.ok) return jobSay((res.data && res.data.error) || 'The job could not be measured again.', 'bad');
    await loadJobs();
    return jobSay(`Measured again.${matchLine(jobs.find((j) => j.id === job.id))}`, 'good');
  } finally {
    btn.disabled = false;
  }
}

async function download(cvId, btn, ext) {
  const kind = ext === 'pdf' ? 'PDF' : 'Word file';
  btn.disabled = true;
  try {
    busy(`Making the ${kind}.`, true);
    const res = await api(`/cvs/${cvId}/${ext}`, { blob: true });
    idle();
    if (!res.ok || !res.blob) return jobSay((res.data && res.data.error) || 'The file could not be made.', 'bad');
    const link = document.createElement('a');
    link.href = URL.createObjectURL(res.blob);
    link.download = res.name || `CV.${ext}`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
    return jobSay(`${kind} downloaded: ${link.download}`, 'good');
  } finally {
    btn.disabled = false;
  }
}

async function removeJob(job) {
  await sb.from('cvs').delete().eq('job_id', job.id);
  const { error } = await sb.from('jobs').delete().eq('id', job.id);
  if (error) return jobSay(`Could not remove the job: ${error.message}`, 'bad');
  await loadJobs();
  jobSay('Job removed.', 'good');
}

function renderReport() {
  const counts = new Map();
  for (const job of jobs) {
    for (const tag of Array.isArray(job.tags) ? job.tags : []) {
      const entry = counts.get(tag.k) || { n: 0, inCv: false };
      entry.n += 1;
      entry.inCv = entry.inCv || Boolean(tag.in_cv);
      counts.set(tag.k, entry);
    }
  }
  $('report').hidden = jobs.length === 0;
  $('report-sub').textContent = `Counted across ${jobs.length} ${jobs.length === 1 ? 'job' : 'jobs'}. Keywords near the top that are not in your base CV are the first things to look at when you update it.`;
  const body = $('report-body');
  body.replaceChildren();
  const rows = [...counts.entries()].sort((a, b) => b[1].n - a[1].n || a[0].localeCompare(b[0])).slice(0, 30);
  for (const [keyword, entry] of rows) {
    const tr = el('tr');
    const a = cell('Keyword');
    a.textContent = keyword;
    const b = cell('Jobs asking for it');
    b.textContent = String(entry.n);
    const c = cell('In base CV');
    c.textContent = entry.inCv ? 'Yes' : 'No';
    tr.append(a, b, c);
    body.append(tr);
  }
}

function wireApp() {
  const drop = $('cv-drop');
  const input = $('cv-file');
  input.addEventListener('change', () => {
    upload(input.files[0]);
    input.value = '';
  });
  drop.addEventListener('dragover', (e) => {
    e.preventDefault();
    drop.classList.add('is-over');
  });
  drop.addEventListener('dragleave', () => drop.classList.remove('is-over'));
  drop.addEventListener('drop', (e) => {
    e.preventDefault();
    drop.classList.remove('is-over');
    upload(e.dataTransfer.files[0]);
  });
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => e.preventDefault());

  $('cv-view').addEventListener('click', () => currentCv && openCv(currentCv));
  $('cv-replace').addEventListener('click', () => input.click());
  twoStep($('cv-remove'), () => (currentCv ? removeCv(currentCv) : null));
  $('job-form').addEventListener('submit', addJob);
  const link = $('job-url');
  link.addEventListener('focus', wake);
  link.addEventListener('change', readLink);
  link.addEventListener('paste', (e) => {
    const raw = (e.clipboardData ? e.clipboardData.getData('text') : '') || '';
    const found = raw.match(/https?:\/\/\S+/i);
    let hint = '';
    if (found && raw.trim() !== found[0]) {
      // A shared posting often arrives as a line of words plus the link. Keep the link, offer the words as the title.
      e.preventDefault();
      link.value = found[0];
      hint = (raw.replace(found[0], '').split(/\r?\n/).map((line) => line.trim()).find(Boolean) || '').slice(0, 200);
    }
    setTimeout(() => {
      readLink();
      if (hint) setAuto(hint, null);
    }, 0);
  });
  $('job-text').addEventListener('input', titleFromText);
  $('job-done-pdf').addEventListener('click', (e) => doneFor && download(doneFor, e.currentTarget, 'pdf'));
  $('job-done-docx').addEventListener('click', (e) => doneFor && download(doneFor, e.currentTarget, 'docx'));
  // Keep the back end from dozing off while the app is open and in view.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && !views.app.hidden) wake();
  });
  setInterval(() => {
    if (document.visibilityState === 'visible' && !views.app.hidden) ping();
  }, STALE);
  for (const btn of document.querySelectorAll('.js-signout')) {
    btn.addEventListener('click', () => sb.auth.signOut());
  }
}

wireApp();
prepareSignin();
sb.auth.onAuthStateChange((_event, session) => {
  // Deferred so no Supabase call runs inside the auth callback itself.
  setTimeout(() => route(session), 0);
});
