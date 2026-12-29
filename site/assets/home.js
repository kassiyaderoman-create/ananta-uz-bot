const feed = document.querySelector('#news-list');
const more = document.querySelector('#more-news');
const dateFormat = new Intl.DateTimeFormat('en-GB', {
  day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'Asia/Tashkent',
});
let posts = [];
let visible = 0;

function make(tag, text, className = '') {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function sourceLink(source) {
  let url;
  try {
    url = new URL(source.url);
  } catch {
    return null;
  }
  if (url.protocol !== 'https:') return null;
  const anchor = make('a', source.label + ' ↗');
  anchor.href = url.href;
  anchor.rel = 'noopener noreferrer';
  anchor.target = '_blank';
  return anchor;
}

function story(post) {
  const article = make('article', '', 'story');
  article.id = 'post-' + post.id;
  const heading = make('div');
  const date = new Date(post.date * 1000);
  const time = make('time', dateFormat.format(date).replaceAll('/', '.'));
  time.dateTime = date.toISOString();
  heading.append(time, make('h3', post.title));
  const links = make('div', '', 'story-links');
  for (const source of post.sources) {
    const link = sourceLink(source);
    if (link) links.append(link);
  }
  article.append(heading, make('p', post.body), links);
  return article;
}

function appendPage() {
  const next = posts.slice(visible, visible + 6);
  feed.append(...next.map(story));
  visible += next.length;
  more.hidden = visible >= posts.length;
}

more.addEventListener('click', appendPage);
async function loadNews() {
  try {
    const response = await fetch('assets/news.json', { cache: 'no-cache' });
    if (!response.ok) return;
    const data = await response.json();
    if (!Array.isArray(data.posts) || !data.posts.length) return;
    posts = data.posts;
    feed.replaceChildren();
    appendPage();
  } catch {
    // The opening article is already in the HTML for offline previews.
  }
}
loadNews();
