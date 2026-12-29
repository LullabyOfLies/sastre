import { SUPABASE_URL, SUPABASE_KEY, MAX_CV_BYTES, CV_TYPES } from './config.js';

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
  await loadCvs();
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
