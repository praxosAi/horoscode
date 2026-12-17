// Injected into a generated page by tools/click_test.py. Uses every control and records what happened.
window.__errs = []; window.addEventListener('error', e => window.__errs.push(String(e.message)));
window.addEventListener('unhandledrejection', e => window.__errs.push('rejection: ' + String(e.reason)));
setTimeout(async () => {
  const R = {}, q = s => document.querySelector(s), all = s => [...document.querySelectorAll(s)], wait = ms => new Promise(r => setTimeout(r, ms));
  const key = k => document.body.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true })), now = () => (q('#m > section.cur') || {}).id;
  try {
    for (let i = 0; i < 50 && !document.documentElement.dataset.ready; i++) await wait(100);
    R.ready = document.documentElement.dataset.ready === '1';
    const scenes = all('#m > section').map(s => s.id), seen = [now()];
    R.scenes = scenes; R.dots = all('#dots button').length === scenes.length;
    for (let i = 0; i < 40; i++) { key('ArrowDown'); if (now() !== seen[seen.length - 1]) seen.push(now()); }
    R.everySceneReached = seen.join() === scenes.join();
    key('ArrowUp'); R.back = now() === scenes[scenes.length - 2]; key('Home'); R.home = now() === scenes[0];
    R.oneVisible = all('#m > section').filter(s => s.classList.contains('cur')).length === 1;
    const g = q('[data-guess]'); if (g) { g.click(); R.guess = q('#gq').textContent; }
    const more = q('#allb'); if (more) { more.click(); R.signalsOpen = q('#s-why').classList.contains('all'); }
    const blank = c => { const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; return d.every((v, i) => i % 4 === 3 || v === d[i % 4]); };
    R.types = all('#map button').map(b => { b.click(); return q('#w1 h2').textContent; }).length;
    { const other = all('#map button').find(b => !/You/.test(b.textContent)); other.click(); q('[data-duo]').click(); await wait(400); q('#duo-b').value = 'Sam'; q('#duo-b').dispatchEvent(new Event('input')); await wait(400);
      R.duoOpen = q('#duo').open; R.duo = !blank(q('#duo-cv')) && /Sam/.test(q('#duo-cv').getAttribute('aria-label') || ''); q('#duo-shut').click(); R.duoClosed = !q('#duo').open; }
    q('[data-back]').click(); R.typeBack = q('#w1').classList.contains('off');
    { const real = window.fetch, posts = []; window.fetch = async (u, o) => { if (o && o.method === 'POST') { posts.push(JSON.parse(o.body)); return { status: 204, ok: true }; }
        if (/\/stats$/.test(u)) return { status: 200, ok: true, json: async () => ({ n: 25, letters: { HV: [0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8,0.9], BS: [0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8,0.9], AC: [0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8,0.9], FD: [0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8,0.9] }, signs: { [document.querySelector('#s-type .eyebrow b').textContent]: 5 } }) };
        return { status: 200, ok: true, json: async () => ({ sign: 'VBCD', letters: { HV: 0.3, BS: 0.6, AC: 0.4, FD: 0.2 }, prompts: 900, active_days: 30, facets: { 'HV.live': 1.2, 'HV.parallel': 4, 'BS.multi_ask': 20, 'AC.leash': 9, 'AC.cuts': 1.1, 'FD.gap': 300, 'FD.skim': 5 }, day: '2026-12-14' }) }; };
      q('#friend-open').click(); R.lockedFirst = q('#friend-form').hidden && !!q('#friend [data-unlock]');
      if (q('#friend [data-unlock]')) { q('#friend [data-unlock]').click(); await wait(300); }
      R.unlocked = !q('#friend-form').hidden && posts.length === 1 && 'numbers' in posts[0] && document.querySelectorAll('#s-why .rank').length > 0 && !document.querySelector('[data-unlock]') && /Shared\./.test((document.querySelector('.shared-box') || {}).textContent || ''); q('#friend-code').value = 'zz'; q('#friend-form').requestSubmit(); await wait(50); R.friendBad = /8 letters/.test(q('#friend-out').textContent);
      q('#friend-code').value = '7k2m-qx4p'; q('#friend-form').requestSubmit(); await wait(200); await wait(400); R.friend = q('#vs').open && /biggest difference/i.test(q('#vs-body').textContent) && !blank(q('#vs-cv'));
      q('#vs-b').value = 'Sam'; q('#vs-b').dispatchEvent(new Event('input')); await wait(400); R.friendNamed = /Sam/.test(q('#vs-cv').getAttribute('aria-label') || '');
      q('#vs-shut').click(); window.fetch = real; }
    R.readMore = all('[data-more]').every(b => { b.click(); const o = b.closest('.pn').classList.contains('more'); b.click(); return o; });
    R.cards = all('#pick button').map(b => { b.click(); return b.getAttribute('aria-label') + (blank(q('#big')) ? ' BLANK' : ''); });
    q('[data-fmt=feed]').click(); R.feed = q('#big').height === 1350 && !blank(q('#big')); q('[data-fmt=story]').click(); R.story = q('#big').height === 1920;
    const copied = []; Object.defineProperty(navigator, 'clipboard', { value: { writeText: t => { copied.push(t); return Promise.resolve(); } }, configurable: true });
    q('#info').click(); R.detailsOpen = q('#details').open;
    all('[data-copy]').forEach(b => b.click()); await wait(50); R.copied = copied.map(t => String(t).slice(0, 60)); q('#shut').click(); R.detailsClosed = !q('#details').open;
    const opened = []; window.open = u => { opened.push(u); return null; }; q('#px').click(); R.post = decodeURIComponent(opened[0] || '').slice(0, 120); q('#li').click(); R.linkedin = /^https:\/\/www\.linkedin\.com\//.test(opened[1] || '');
    const dl = []; HTMLAnchorElement.prototype.click = function () { if (this.download) dl.push(this.download); }; q('#sv').click(); await wait(3000); R.downloads = dl;
    R.badWords = (document.body.innerText.match(/undefined|\bnull\b|NaN/g) || []).length;
    R.requests = performance.getEntriesByType('resource').filter(e => /^http/.test(e.name)).length;
  } catch (e) { R.exception = String(e && e.stack || e); }
  R.errors = window.__errs;
  R.ok = !R.exception && !R.errors.length && R.ready && R.dots && R.everySceneReached && R.back && R.home && R.oneVisible && R.types === 16 && R.typeBack && R.readMore && !R.cards.join().includes('BLANK') && R.detailsOpen && R.detailsClosed && R.copied.every(Boolean) && R.downloads.length === 1 && R.linkedin && R.cards.length === 3 && R.duo && R.duoClosed && R.friend && R.friendNamed && R.friendBad && R.lockedFirst && R.unlocked && R.feed && R.story && !R.badWords && !R.requests && (R.sendAsks === undefined || (R.sendAsks && R.sendCancelled));
  const pre = document.createElement('pre'); pre.id = '__test'; pre.textContent = '@@@' + JSON.stringify(R) + '@@@'; document.body.appendChild(pre);
}, 500);
