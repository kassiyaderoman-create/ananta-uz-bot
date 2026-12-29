const byId = (id) => document.getElementById(id);
const view = { games: {}, posts: [], active: null };
const labels = {
  pending: 'Tasdiq kutmoqda', queued: 'Navbatda', ready: 'Nashrga tayyor', sending: 'Yuborilmoqda',
  uncertain: 'Tekshirish kerak', skipped: 'O‘tkazilgan', posted: 'Telegram’da',
};
const dateFormat = new Intl.DateTimeFormat('en-GB', {
  day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'Asia/Tashkent',
});

function item(tag, text, className = '') {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function feedback(id, message = '', error = false) {
  const node = byId(id);
  node.textContent = message;
  node.classList.toggle('is-error', error);
}

async function request(path, data) {
  const response = await fetch('/api/studio/' + path, data === undefined ? {} : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Studio-Request': '1' },
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (response.status === 401 && path !== 'login') showLogin(true);
  if (!response.ok) throw new Error(result.error || 'So‘rov bajarilmadi.');
  return result;
}

function showLogin(configured) {
  byId('startup').hidden = true;
  byId('workspace').hidden = true;
  byId('login-shell').hidden = false;
  for (const dialog of document.querySelectorAll('dialog[open]')) dialog.close();
  byId('password').disabled = !configured;
  byId('login-form').querySelector('button').disabled = !configured;
  feedback('login-feedback', configured ? '' : '.env faylida STUDIO_PASSWORD qiymatini kiriting va panelni qayta oching.');
}

function gameName(code) {
  return view.games[code]?.name || code;
}

function setGameOptions() {
  const dropdown = byId('games');
  const current = dropdown.value;
  dropdown.replaceChildren(new Option('Barcha o‘yinlar', ''));
  const compose = byId('new-game');
  compose.replaceChildren();
  for (const [key, game] of Object.entries(view.games)) {
    dropdown.add(new Option(game.name, key));
    compose.add(new Option(game.name, key));
  }
  dropdown.value = Object.hasOwn(view.games, current) ? current : '';
}

function hasStatus(post, status) {
  return !status || (status === 'site' ? Boolean(post.site_published_at) : post.state === status);
}

function postLabels(post) {
  const badges = item('div', '', 'row-status');
  badges.append(item('span', labels[post.state] || post.state, 'label ' + post.state));
  if (post.site_published_at) badges.append(item('span', 'Saytda', 'label'));
  return badges;
}

function render() {
  const gameFilter = byId('games').value;
  const status = byId('status').value;
  const query = byId('search').value.toLowerCase().trim();
  const games = view.posts.filter((post) => !gameFilter || post.game === gameFilter);
  for (const key of ['pending', 'site', 'posted']) {
    byId('metric-' + key).textContent = games.filter((post) => hasStatus(post, key)).length;
  }
  for (const button of document.querySelectorAll('[data-status]')) {
    button.classList.toggle('active', button.dataset.status === status);
    button.setAttribute('aria-pressed', String(button.dataset.status === status));
  }
  const visible = games.filter((post) => hasStatus(post, status) &&
    (!query || (post.title + ' ' + post.draft).toLowerCase().includes(query)));
  byId('results').textContent = visible.length + ' ta yozuv';
  const list = byId('rows');
  list.replaceChildren();
  if (!visible.length) {
    list.append(item('p', view.posts.length ? 'Bu filtrga mos yangilik topilmadi.' :
      'Qoralama yo‘q. Birinchi xabarni yozing yoki bot yangi e’lon topishini kuting.', 'empty'));
    return;
  }
  for (const post of visible) {
    const row = item('article', '', 'row');
    const summary = item('div');
    const title = post.draft.split('\n')[0] || post.title;
    summary.append(
      item('p', title, 'row-title'),
      item('p', gameName(post.game) + ' · ' + dateFormat.format(post.posted_at * 1000).replaceAll('/', '.'), 'row-meta'),
    );
    const button = item('button', 'Ochish', 'button subtle');
    button.type = 'button';
    button.setAttribute('aria-label', title + ' qoralamasini ochish');
    button.addEventListener('click', () => openPost(post.id));
    row.append(summary, postLabels(post), button);
    list.append(row);
  }
}

async function reload() {
  const data = await request('posts');
  view.games = data.games;
  view.posts = data.posts;
  setGameOptions();
  render();
}

async function showWorkspace() {
  await reload();
  byId('startup').hidden = true;
  byId('login-shell').hidden = true;
  byId('workspace').hidden = false;
}

function openPost(id) {
  const post = view.posts.find((data) => data.id === id);
  if (!post) return;
  view.active = post;
  byId('post-title').textContent = gameName(post.game) + ' · #' + id;
  byId('post-status').replaceChildren(...postLabels(post).children);
  const draft = byId('draft');
  draft.value = post.draft;
  draft.readOnly = post.state !== 'pending';
  byId('source-links').replaceChildren();
  for (const source of post.sources) {
    let url;
    try {
      url = new URL(source.url);
    } catch { continue; }
    if (url.protocol !== 'https:') continue;
    const link = item('a', source.label + ' ↗');
    link.href = url.href;
    link.rel = 'noopener noreferrer';
    link.target = '_blank';
    byId('source-links').append(link);
  }
  byId('save').hidden = post.state !== 'pending';
  byId('skip').hidden = post.state !== 'pending';
  byId('telegram').hidden = post.state !== 'pending';
  byId('telegram').disabled = !view.games[post.game]?.telegram;
  byId('telegram').title = byId('telegram').disabled ? 'Telegram kanalini settings.json faylida kiriting.' : '';
  byId('site').hidden = post.game !== 'ananta' || !['pending', 'posted', 'uncertain'].includes(post.state);
  byId('site').textContent = post.site_published_at ? 'Saytdagi matnni yangilash' : 'Saytga chiqarish';
  byId('hide').hidden = !post.site_published_at;
  byId('formats').hidden = !post.draft;
  feedback('post-feedback', post.state === 'uncertain' ? 'Telegram kanalidagi postni tekshiring, so‘ng /resolve orqali holatini belgilang.' : '');
  if (!byId('post-dialog').open) byId('post-dialog').showModal();
}

async function withBusy(control, task, feedbackId) {
  const previouslyDisabled = control.disabled;
  control.disabled = true;
  try {
    await task();
  } catch (error) {
    feedback(feedbackId, error.message, true);
  } finally {
    control.disabled = previouslyDisabled;
  }
}

function showOutput(title, text) {
  byId('output-title').textContent = title;
  byId('output').value = text;
  feedback('copy-feedback');
  byId('output-dialog').showModal();
}

async function postAction(action) {
  if (!view.active) return;
  const post = view.active;
  const draft = byId('draft').value;
  if (action !== 'edit' && action !== 'hide' && action !== 'skip' && draft !== post.draft) {
    feedback('post-feedback', 'Avval o‘zgarishlarni saqlang.', true);
    return;
  }
  const result = await request('posts/' + post.id + '/' + action, { draft, previous: post.draft });
  if (action === 'formats') {
    showOutput('Media matnlari', result.text);
    return;
  }
  await reload();
  openPost(post.id);
  feedback('post-feedback', result.message);
}

for (const [id, action] of [
  ['save', 'edit'], ['site', 'site'], ['hide', 'hide'], ['telegram', 'telegram'],
  ['formats', 'formats'], ['skip', 'skip'],
]) {
  byId(id).addEventListener('click', () => withBusy(byId(id), () => postAction(action), 'post-feedback'));
}
for (const input of ['search', 'games', 'status']) byId(input).addEventListener('input', render);
for (const button of document.querySelectorAll('[data-status]')) {
  button.addEventListener('click', () => {
    byId('status').value = byId('status').value === button.dataset.status ? '' : button.dataset.status;
    render();
  });
}
for (const button of document.querySelectorAll('[data-close]')) {
  button.addEventListener('click', () => byId(button.dataset.close).close());
}
byId('queue-nav').addEventListener('click', () => {
  byId('games').value = '';
  byId('status').value = '';
  byId('search').value = '';
  render();
});
byId('refresh').addEventListener('click', () => withBusy(byId('refresh'), async () => {
  await reload();
  feedback('desk-feedback', 'Ro‘yxat yangilandi.');
}, 'desk-feedback'));
byId('digest').addEventListener('click', () => withBusy(byId('digest'), async () => {
  const { text } = await request('digest', { game: byId('games').value });
  showOutput('Hafta yakuni', text);
}, 'desk-feedback'));
byId('copy').addEventListener('click', () => withBusy(byId('copy'), async () => {
  byId('output').select();
  await navigator.clipboard.writeText(byId('output').value);
  feedback('copy-feedback', 'Matn nusxalandi.');
}, 'copy-feedback'));
byId('new-post').addEventListener('click', () => {
  byId('create-form').reset();
  if (byId('games').value) byId('new-game').value = byId('games').value;
  feedback('create-feedback');
  byId('create-dialog').showModal();
});
byId('create-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  withBusy(form.querySelector('[type=submit]'), async () => {
    const data = Object.fromEntries(new FormData(form));
    const result = await request('new', data);
    await reload();
    byId('create-dialog').close();
    openPost(result.id);
  }, 'create-feedback');
});
byId('login-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  withBusy(form.querySelector('[type=submit]'), async () => {
    await request('login', { password: byId('password').value });
    form.reset();
    await showWorkspace();
  }, 'login-feedback');
});
byId('logout').addEventListener('click', () => withBusy(byId('logout'), async () => {
  await request('logout', {});
  showLogin(true);
}, 'desk-feedback'));

async function init() {
  try {
    const status = await request('session');
    if (status.authenticated) await showWorkspace();
    else showLogin(status.configured);
  } catch (error) {
    showLogin(false);
    feedback('login-feedback', error.message, true);
  }
}
init();
