// IFS Client - site: comportamento compartilhado entre todas as paginas.
// Sem frameworks, JS puro. Respeita prefers-reduced-motion (sem checagem extra aqui:
// as animacoes de CSS ja se desligam sozinhas via media query no style.css).

// menu mobile
function initNav() {
  const burger = document.querySelector('.burger');
  const panel = document.querySelector('.mobile-panel');
  if (!burger || !panel) return;
  burger.addEventListener('click', () => {
    panel.classList.toggle('open');
    burger.setAttribute('aria-expanded', panel.classList.contains('open') ? 'true' : 'false');
  });
  panel.querySelectorAll('a').forEach(a => a.addEventListener('click', () => panel.classList.remove('open')));
}

// revela elementos .reveal conforme aparecem na tela
function initReveal() {
  const els = document.querySelectorAll('.reveal');
  if (!els.length) return;
  if (!('IntersectionObserver' in window)) { els.forEach(e => e.classList.add('in')); return; }
  const io = new IntersectionObserver((entries) => {
    entries.forEach(en => { if (en.isIntersecting) { en.target.classList.add('in'); io.unobserve(en.target); } });
  }, { threshold: 0.12 });
  // o que ja esta visivel no primeiro frame fica visivel na hora (sem esperar o IO
  // disparar), pra nunca piscar conteudo invisivel acima da dobra.
  els.forEach(e => {
    const r = e.getBoundingClientRect();
    if (r.top < window.innerHeight && r.bottom > 0) e.classList.add('in');
    else io.observe(e);
  });
}

// toast simples de feedback (download iniciado, copiado, etc.)
function toast(msg, kind) {
  let t = document.querySelector('.toast');
  if (!t) { t = document.createElement('div'); t.className = 'toast'; document.body.appendChild(t); }
  const dot = kind === 'bad' ? 'dot-bad' : kind === 'warn' ? 'dot-warn' : 'dot-ok';
  t.innerHTML = '<span class="' + dot + '"></span><span>' + msg + '</span>';
  t.classList.add('show');
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove('show'), 3200);
}
window.ifsToast = toast;

// copiar blocos de comando
function initCopyButtons() {
  document.querySelectorAll('pre.codebox').forEach(pre => {
    if (pre.querySelector('.copybtn')) return;
    const b = document.createElement('button');
    b.className = 'copybtn'; b.textContent = 'Copiar';
    b.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(pre.innerText.replace(/Copiar\s*$/, '').trim());
        b.textContent = 'Copiado!'; toast('Comando copiado.');
        setTimeout(() => b.textContent = 'Copiar', 1500);
      } catch (e) { toast('Nao consegui copiar - selecione o texto na mao.', 'warn'); }
    });
    pre.appendChild(b);
  });
}

// le config.json (URL do worker/servidor central, link do Discord, etc.)
async function ifsConfig() {
  try {
    const r = await fetch('data/config.json', { cache: 'no-store' });
    if (!r.ok) throw 0;
    return await r.json();
  } catch (e) { return {}; }
}
window.ifsConfig = ifsConfig;

// busca /status no servidor central (worker). Devolve null se nao configurado/offline -
// quem chama decide o que mostrar nesse caso (nunca inventa numero).
async function ifsStatus(cfg) {
  if (!cfg || !cfg.worker) return null;
  try {
    const r = await fetch(cfg.worker.replace(/\/$/, '') + '/status', { cache: 'no-store' });
    if (!r.ok) throw 0;
    return await r.json();
  } catch (e) { return null; }
}
window.ifsStatus = ifsStatus;

async function ifsUpdateMeta(cfg) {
  if (!cfg || !cfg.worker) return null;
  try {
    const r = await fetch(cfg.worker.replace(/\/$/, '') + '/update', { cache: 'no-store' });
    if (!r.ok) throw 0;
    const j = await r.json();
    return j && j.version ? j : null;
  } catch (e) { return null; }
}
window.ifsUpdateMeta = ifsUpdateMeta;

function fmtBytes(n) {
  if (!n && n !== 0) return '-';
  const u = ['B', 'KB', 'MB', 'GB']; let i = 0; let v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return v.toFixed(i ? 1 : 0) + ' ' + u[i];
}
window.fmtBytes = fmtBytes;

// liga os botoes "baixar versao mais recente" de verdade: usa o servidor central se
// estiver configurado e tiver uma versao publicada; senao cai pro GitHub Releases se
// houver repositorio configurado; senao desliga o botao e explica (nunca inventa link).
async function wireDownloadButtons() {
  const cfg = await ifsConfig();
  const meta = await ifsUpdateMeta(cfg);
  document.querySelectorAll('[data-dl="latest"]').forEach(btn => {
    if (meta && cfg.worker) {
      btn.href = cfg.worker.replace(/\/$/, '') + '/update/jar';
      btn.removeAttribute('aria-disabled');
      btn.addEventListener('click', () => toast('Download iniciado - versao ' + meta.version + '.'));
    } else if (cfg.repo) {
      btn.href = 'https://github.com/' + cfg.repo + '/releases/latest';
      btn.removeAttribute('aria-disabled');
    } else {
      btn.href = '#';
      btn.setAttribute('aria-disabled', 'true');
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        toast('Ainda sem versao publicada. Configure data/config.json ou publique uma pelo atualizador.', 'warn');
      });
    }
  });
  document.querySelectorAll('[data-dl-version]').forEach(e => e.textContent = meta ? ('v' + meta.version) : '—');
  document.querySelectorAll('[data-dl-size]').forEach(e => e.textContent = meta ? fmtBytes(meta.size) : '—');
  document.querySelectorAll('[data-dl-sha]').forEach(e => e.textContent = meta ? meta.sha256 : '—');
  return meta;
}
window.wireDownloadButtons = wireDownloadButtons;

document.addEventListener('DOMContentLoaded', () => {
  initNav(); initReveal(); initCopyButtons();
});
