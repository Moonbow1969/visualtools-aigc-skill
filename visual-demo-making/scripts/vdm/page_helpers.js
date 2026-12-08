// visual-demo-making page helpers. Injected (idempotently) into every page by both browser drivers.
// window.__vdm: locate(target) · privacy(css[]) · audio tap (WebAudio hook + media captureStream → MediaRecorder).
(() => {
  if (window.__vdm && window.__vdm.v === 3) return;
  const V = (window.__vdm = window.__vdm || {});
  V.v = 3;

  // ---------- locate ----------
  const norm = (s) => (s || '').replace(/[‘’]/g, "'").replace(/[“”]/g, '"').replace(/\s+/g, ' ').trim().toLowerCase();
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const cs = getComputedStyle(el);
    return cs.visibility !== 'hidden' && cs.display !== 'none' && +cs.opacity > 0.05;
  };
  const INTERACTIVE = 'a,button,input,textarea,select,summary,label,[role=button],[role=link],[role=tab],[role=menuitem],[role=option],[role=checkbox],[role=switch],[contenteditable=true],[tabindex]';
  // lift a text node's element to its clickable wrapper, but only a few levels up (never to page containers)
  const CLICKABLE = 'a,button,input,textarea,select,summary,label,[role=button],[role=link],[role=tab],[role=menuitem],[role=option],[role=checkbox],[role=switch],[contenteditable=true]';
  const lift = (el) => { let e = el; for (let i = 0; i < 4 && e; i++, e = e.parentElement) if (e.matches && e.matches(CLICKABLE)) return e; return el; };
  function candidates(kind, q) {
    const nq = norm(q);
    if (kind === 'css') return [...document.querySelectorAll(q)];
    if (kind === 'label') {
      return [...document.querySelectorAll('[aria-label],[placeholder],[title],[alt],[data-tooltip]')].filter((el) =>
        ['aria-label', 'placeholder', 'title', 'alt', 'data-tooltip'].some((a) => norm(el.getAttribute(a)) === nq || norm(el.getAttribute(a)).includes(nq)));
    }
    // text: smallest elements whose own visible text matches; exact beats contains
    const out = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT);
    for (let el = walker.currentNode; el; el = walker.nextNode()) {
      if (el.children.length > 12) continue;
      const t = norm(el.innerText || el.value || '');
      if (!t || t.length > nq.length * 4 + 40) continue;
      if (t === nq || t.includes(nq)) out.push({ el, exact: t === nq, len: t.length });
    }
    out.sort((a, b) => (b.exact - a.exact) || (a.len - b.len));
    const seen = new Set(), res = [];
    for (const { el } of out) { const L = lift(el); if (!seen.has(L)) { seen.add(L); res.push(L); } }
    return res;
  }
  V.parse = (target) => {
    let kind = 'css', q = target, nth = 0, up = 0;
    const m = /^(css|text|label):([\s\S]*)$/.exec(target);
    if (m) { kind = m[1]; q = m[2]; }
    const u = /^([\s\S]*?)\^(\d+)$/.exec(q);          // "text:About^2" = the About element's 2nd ancestor
    if (u) { q = u[1]; up = +u[2]; }
    const n = /^([\s\S]*)@(\d+)$/.exec(q);             // "text:Edit@2" = 2nd visible match
    if (n && kind !== 'css') { q = n[1]; nth = +n[2] - 1; }
    return { kind, q, nth, up };
  };
  // ---------- app adapters: targets drawn on canvas (ComfyUI graph, sheets, maps...) ----------
  // target "comfy:KSampler" -> V.adapters.comfy("KSampler") -> {bbox, text} in client px, or null
  V.adapters = V.adapters || {};
  V.adapters.comfy = (q) => {
    const app = window.app || (window.comfyAPI && window.comfyAPI.app && window.comfyAPI.app.app);
    if (!app || !app.graph || !app.canvas) return null;
    const [name, part] = q.split('/');                 // "KSampler" or "CLIP Text Encode (Prompt)@2/text" (widget)
    const m = /^(.*?)(?:@(\d+))?$/.exec(name); const want = m[1].trim().toLowerCase(), nth = (+m[2] || 1) - 1;
    // "#6" = node id; otherwise title or type, ordered top-to-bottom then left-to-right
    const nodes = (app.graph._nodes || app.graph.nodes || []).filter((n) => want.startsWith('#') ? String(n.id) === want.slice(1) :
      (n.title || '').toLowerCase() === want || (n.type || '').toLowerCase() === want).sort((a, b) => a.pos[1] - b.pos[1] || a.pos[0] - b.pos[0]);
    const n = nodes[nth]; if (!n) return null;
    const ds = app.canvas.ds, el = app.canvas.canvas, r = el.getBoundingClientRect(), dpr = 1;
    const th = (window.LiteGraph && LiteGraph.NODE_TITLE_HEIGHT) || 30;
    let x = n.pos[0], y = n.pos[1] - th, w = n.size[0], h = n.size[1] + th;
    if (part) {                                         // a widget row inside the node
      const wd = (n.widgets || []).find((w_) => (w_.name || '').toLowerCase() === part.toLowerCase());
      if (wd && wd.last_y != null) { y = n.pos[1] + wd.last_y; h = wd.computedHeight || wd.computeSize?.(w)[1] || 22; }
    }
    const sx = (x + ds.offset[0]) * ds.scale + r.left, sy = (y + ds.offset[1]) * ds.scale + r.top;
    return { bbox: { x: sx, y: sy, width: w * ds.scale, height: h * ds.scale }, text: n.title || n.type, count: nodes.length };
  };

  V.locate = (target) => {
    const am = /^([a-z]+):([\s\S]*)$/.exec(target);
    if (am && V.adapters[am[1]]) {
      let res; try { res = V.adapters[am[1]](am[2]); } catch (e) { return { found: false, error: String(e) }; }
      if (!res) return { found: false, count: 0 };
      const b = res.bbox, inView = b.x >= -4 && b.y >= -4 && b.x + b.width <= innerWidth + 4 && b.y + b.height <= innerHeight + 4;
      V._last = null;
      return { found: true, count: res.count || 1, inView, covered: false, bbox: b, tag: 'canvas', type: '', text: res.text || '', aria: '', href: '', isSubmit: false, adapter: am[1] };
    }
    const { kind, q, nth, up } = V.parse(target);
    let els;
    try { els = candidates(kind, q).filter(visible); } catch (e) { return { found: false, error: String(e) }; }
    let el = els[nth];
    if (!el) return { found: false, count: els.length };
    for (let i = 0; i < up && el.parentElement && el.parentElement !== document.body; i++) el = el.parentElement;
    V._last = el;
    const r = el.getBoundingClientRect();
    const inView = r.top >= -4 && r.left >= -4 && r.bottom <= innerHeight + 4 && r.right <= innerWidth + 4;
    const cx = Math.min(Math.max(r.left + r.width / 2, 1), innerWidth - 1), cy = Math.min(Math.max(r.top + r.height / 2, 1), innerHeight - 1);
    const top = document.elementFromPoint(cx, cy);
    const covered = inView && top && !(el === top || el.contains(top) || top.contains(el));
    return {
      found: true, count: els.length, inView, covered,
      bbox: { x: r.left, y: r.top, width: r.width, height: r.height },
      tag: el.tagName.toLowerCase(), type: el.type || '',
      text: (el.innerText || el.value || '').trim().slice(0, 120),
      aria: (el.getAttribute('aria-label') || el.getAttribute('title') || '').slice(0, 120),
      href: el.href || '', isSubmit: !!el.form && (el.type === 'submit' || el.type === 'image') && ((el.form.method || 'get').toLowerCase() === 'post' || !!el.form.getAttribute('action')),
    };
  };
  V.scrollIntoView = (target) => { V.locate(target); if (V._last) V._last.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'smooth' }); return true; };
  // a resting spot for the cursor that triggers no hover UI (hovercards, tooltips, menus)
  V.parkPoint = (prefX, prefY) => {
    const HOT = 'a,button,input,textarea,select,summary,label,img,svg,[role],[tabindex],[data-hovercard-url],[data-hovercard-type],[title],[aria-label]';
    const cands = [];
    for (const fx of [0.985, 0.015, 0.97, 0.5, 0.03]) for (const fy of [0.55, 0.75, 0.35, 0.9, 0.2]) cands.push([innerWidth * fx, innerHeight * fy]);
    cands.sort((a, b) => Math.hypot(a[0] - prefX, a[1] - prefY) - Math.hypot(b[0] - prefX, b[1] - prefY));
    for (const [x, y] of cands) { const el = document.elementFromPoint(x, y); if (!el || !el.closest(HOT)) return { x, y, ok: true }; }
    return { x: innerWidth - 12, y: innerHeight * 0.6, ok: false };
  };
  V.activeBox = () => { const el = document.activeElement; if (!el || el === document.body) return null;
    const r = el.getBoundingClientRect(); return r.width > 2 ? { x: r.left, y: r.top, width: r.width, height: r.height } : null; };
  V.state = () => ({ url: location.href, title: document.title, ready: document.readyState, sx: scrollX, sy: scrollY,
    w: innerWidth, h: innerHeight, dpr: devicePixelRatio, sh: document.documentElement.scrollHeight });

  // ---------- privacy ----------
  V.privacy = (sels) => {
    if (!sels || !sels.length) return 0;
    let st = document.getElementById('__vdm_privacy');
    if (!st) { st = document.createElement('style'); st.id = '__vdm_privacy'; (document.head || document.documentElement).appendChild(st); }
    st.textContent = sels.map((s) => `${s}{filter:blur(12px) saturate(.4)!important}`).join('\n');
    return document.querySelectorAll(sels.join(',')).length;
  };

  // ---------- audio tap ----------
  // Hook installed as early as possible (Playwright: document start; OpenCLI: after load → misses graphs connected before).
  const A = (V.audio = V.audio || { segs: [], chunks: [], report: { media: [], webaudio: 0, errors: [] } });
  if (!AudioNode.prototype.__vdmHooked) {
    const orig = AudioNode.prototype.connect;
    AudioNode.prototype.connect = function (dst, ...rest) {
      const out = orig.call(this, dst, ...rest);
      try {
        if (dst instanceof AudioDestinationNode && this.context !== A.ctx) {
          const c = this.context;
          if (!c.__vdmDest) { c.__vdmDest = c.createMediaStreamDestination(); A.report.webaudio++; A._ctxs = (A._ctxs || []).concat([c]); A.attachCtx && A.attachCtx(c); }
          orig.call(this, c.__vdmDest);
        }
      } catch (e) { A.report.errors.push('connect:' + e); }
      return out;
    };
    AudioNode.prototype.__vdmHooked = true;
  }
  A.attachMedia = (el) => {
    if (!A.ctx || el.__vdmTapped) return;
    try {
      const s = el.captureStream ? el.captureStream() : el.mozCaptureStream();
      const hook = () => {
        if (el.__vdmTapped || !s.getAudioTracks().length) return;
        A.ctx.createMediaStreamSource(s).connect(A.dest); el.__vdmTapped = true;
      };
      hook(); s.addEventListener('addtrack', hook);
      let origin = ''; try { origin = new URL(el.currentSrc || el.src, location.href).origin; } catch (e) {}
      A.report.media.push({ tag: el.tagName.toLowerCase(), src: (el.currentSrc || '').slice(0, 100), crossOrigin: !!origin && origin !== location.origin && !(el.currentSrc || '').startsWith('blob:'), cors: el.crossOrigin || '' });
    } catch (e) { el.__vdmTapped = 'failed'; A.report.errors.push('media:' + e + ' src=' + (el.currentSrc || '').slice(0, 80)); }
  };
  A.attachCtx = (c) => { if (A.ctx && c.__vdmDest) try { A.ctx.createMediaStreamSource(c.__vdmDest.stream).connect(A.dest); } catch (e) { A.report.errors.push('ctx:' + e); } };
  A.start = () => {
    if (A.rec) return { already: true, state: A.ctx.state };
    A.ctx = new AudioContext(); A.dest = A.ctx.createMediaStreamDestination();
    (A._ctxs || []).forEach(A.attachCtx);
    document.querySelectorAll('video,audio').forEach(A.attachMedia);
    document.addEventListener('play', (e) => A.attachMedia(e.target), true);
    A._scan = setInterval(() => document.querySelectorAll('video,audio').forEach(A.attachMedia), 700);
    const begin = () => {
      if (A.rec || A.ctx.state !== 'running') return;
      A.rec = new MediaRecorder(A.dest.stream, { mimeType: 'audio/webm;codecs=opus', audioBitsPerSecond: 160000 });
      A.rec.ondataavailable = (e) => { if (e.data.size) A.chunks.push(e.data); };
      A.rec.onstart = () => { A.t0 = (performance.timeOrigin + performance.now()) / 1000; };
      A.rec.start(500);
    };
    A.ctx.onstatechange = begin;
    const resume = () => A.ctx.state !== 'running' && A.ctx.resume();
    addEventListener('pointerdown', resume, true); addEventListener('keydown', resume, true);
    resume(); begin();
    return { state: A.ctx.state };
  };
  const b64 = (blob) => new Promise((ok) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(',')[1] || ''); r.readAsDataURL(blob); });
  // pull(): everything recorded so far in this page's session (whole webm, header included). Small enough at 160 kbps.
  A.pull = async (final) => {
    if (final && A.rec && A.rec.state !== 'inactive') { await new Promise((ok) => { A.rec.onstop = ok; A.rec.requestData(); A.rec.stop(); }); }
    else if (A.rec && A.rec.state === 'recording') { A.rec.requestData(); await new Promise((ok) => setTimeout(ok, 60)); }
    if (!A.chunks.length) return { t0: A.t0 || null, b64: '', state: A.ctx ? A.ctx.state : 'none', report: A.report };
    return { t0: A.t0, b64: await b64(new Blob(A.chunks, { type: 'audio/webm' })), n: A.chunks.length, state: A.ctx.state, report: A.report };
  };
})();
