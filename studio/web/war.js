/* =====================================================================
   Chiến Sử Studio — trang "Làm phim" (voice MP3 → phim) + "Kho tham chiếu".
   Dùng chung api / toast / openModal / ic / esc / store… của app.js.
   ===================================================================== */
'use strict';

const W = {
  opts: null, list: [], lib: [], queue: null, cur: null, data: null, view: 'new', tab: 'shots', draft: null,
  voice: null, voiceFile: null, srt: '', srtName: '', libSel: new Set(), libKind: 'all', libSearch: '', newKind: 'all',
  shotFilter: 'all', sel: new Set(), reloadTimer: null, peaks: new Map(), pps: 12, tlShot: null, clipMode: true,
  asrJobs: {}, logoUrl: '', musicUrl: '', pendingPane: false, built: null,
};
Object.assign(ICONS, {
  star: '<path d="m12 2.5 2.9 6.1 6.6.8-4.9 4.6 1.3 6.6L12 17.3l-5.9 3.3 1.3-6.6-4.9-4.6 6.6-.8z"/>',
  map: '<path d="m3 6 6-2 6 2 6-2v14l-6 2-6-2-6 2z"/><path d="M9 4v14M15 6v14"/>',
  wave: '<path d="M3 12h2M7 8v8M11 5v14M15 9v6M19 7v10M21 12h0"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  flag: '<path d="M5 21V4M5 4h11l-2 4 2 4H5"/>',
});
const WAR_BUSY = ['transcribing', 'planning', 'music', 'refs', 'images', 'clips', 'rendering'];
const WAR_STEPS = [
  { k: 'asr', label: 'Nghe voice', st: ['transcribing'] },
  { k: 'plan', label: 'Kịch bản cảnh', st: ['planning'] },
  { k: 'music', label: 'Nhạc nền', st: ['music'] },
  { k: 'refs', label: 'Tham chiếu', st: ['refs'] },
  { k: 'images', label: 'Ảnh cảnh', st: ['images'] },
  { k: 'clips', label: 'Clip động', st: ['clips'] },
  { k: 'render', label: 'Dựng phim', st: ['rendering'] },
];
const WAR_KIND_ICON = { person: 'user', group: 'users', location: 'map', prop: 'target', style: 'sparkles' };
const WAR_NO_SAVE = ['voice', 'voice_name', 'script', 'title_text', 'title_sub', 'music', 'music_name', 'music_src'];
const warDur = (sec) => { sec = Math.max(0, Math.round(sec || 0)); const h = Math.floor(sec / 3600), m = Math.floor(sec / 60) % 60, s = sec % 60; return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`; };
const warT = (sec) => { const s = Math.max(0, +sec || 0); return `${Math.floor(s / 60)}:${pad(Math.floor(s % 60))}.${Math.floor((s % 1) * 10)}`; };
const warBusy = (d) => !!d && (d.busy || WAR_BUSY.includes(d.status));
const warStatusLabel = (st) => (W.opts?.options?.status || W.opts?.status || {})[st] || st || '';

/* ------------------------------------------------------------------ tải file (có thanh tiến độ) */
function warUpload(url, file, onProgress) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open('POST', url);
    x.setRequestHeader('X-Muse-Request', '1');
    x.setRequestHeader('Content-Type', 'application/octet-stream');
    x.withCredentials = true;
    x.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total); };
    x.onload = () => {
      let j; try { j = JSON.parse(x.responseText); } catch { j = { ok: false, error: 'HTTP ' + x.status }; }
      if (j.ok) resolve(j.data);
      else {
        if (j.license && typeof setLicense === 'function') setLicense(j.license);
        if (x.status === 403 && j.license && !j.license.valid && typeof openLicense === 'function') setTimeout(openLicense, 0);
        reject(new Error(j.error || 'Không tải được file'));
      }
    };
    x.onerror = () => reject(new Error('Mất kết nối khi tải file'));
    x.send(file);
  });
}
function warPick(accept, multiple = false) {
  return new Promise((resolve) => {
    const i = document.createElement('input');
    i.type = 'file'; i.accept = accept; i.multiple = multiple;
    i.onchange = () => resolve([...i.files]);
    i.click();
  });
}
async function warUploadImage(file) {
  return api('POST', `/api/refs?name=${encodeURIComponent(file.name || 'ref.png')}`, undefined, file);
}

/* ------------------------------------------------------------------ sóng âm voice */
async function warPeaks(key, src) {
  if (W.peaks.has(key)) return W.peaks.get(key);
  const job = (async () => {
    const buf = src instanceof Blob ? await src.arrayBuffer()
      : await (await fetch(src, { credentials: 'same-origin', cache: 'force-cache' })).arrayBuffer();
    const Ctx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    const audio = await new Ctx(1, 1, 22050).decodeAudioData(buf);
    const data = audio.getChannelData(0);
    const n = Math.min(6000, Math.max(400, Math.round(audio.duration * 10)));
    const step = Math.max(1, Math.floor(data.length / n));
    const peaks = new Float32Array(n);
    let top = 0.0001;
    for (let k = 0; k < n; k++) {
      let m = 0;
      for (let j = k * step, e = Math.min(data.length, j + step); j < e; j += 4) { const v = Math.abs(data[j]); if (v > m) m = v; }
      peaks[k] = m; if (m > top) top = m;
    }
    for (let k = 0; k < n; k++) peaks[k] = Math.pow(peaks[k] / top, 0.75);
    return { peaks, duration: audio.duration };
  })();
  W.peaks.set(key, job);
  try { return await job; } catch (e) { W.peaks.delete(key); throw e; }
}
function warDrawWave(canvas, wave, width, height, color) {
  if (!canvas || !wave) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  canvas.width = Math.min(32000, Math.round(width * dpr)); canvas.height = Math.round(height * dpr);
  canvas.style.width = width + 'px'; canvas.style.height = height + 'px';
  const g = canvas.getContext('2d');
  g.scale(canvas.width / width, dpr);
  g.fillStyle = color;
  const n = wave.peaks.length, mid = height / 2;
  const bar = Math.max(1, width / n);
  for (let x = 0; x < width; x += Math.max(1, bar)) {
    const v = wave.peaks[Math.min(n - 1, Math.floor(x / width * n))];
    const h = Math.max(1, v * (height - 2));
    g.fillRect(x, mid - h / 2, Math.max(1, bar * 0.8), h);
  }
}

/* ------------------------------------------------------------------ dữ liệu */
async function warLoad(keepView = false) {
  try {
    const r = await api('GET', '/api/war');
    W.opts = r.options; W.list = r.projects || []; W.lib = r.library || []; W.queue = r.queue;
    if (!W.draft) warInitDraft();
    warRenderList(); warRenderQueue();
    if (W.view === 'new' && !keepView) warRenderNew();
    if (W.view === 'film' && W.cur && !keepView) warOpen(W.cur, true);
  } catch (e) { toast(e.message, 'error'); }
}
function warInitDraft() {
  const saved = store.get('war.draft', {}) || {};
  W.draft = { ...(W.opts?.defaults || {}), ...saved, voice: '', voice_name: '', script: '', title_text: '', title_sub: '', music: '', music_name: '' };
  if (W.draft.music_mode === 'upload') W.draft.music_mode = 'auto';
  W.libSel = new Set((store.get('war.libsel', []) || []).filter((id) => W.lib.some((x) => x.id === id)));
  W.logoUrl = saved.logo_url || '';
}
function warSaveDraft() {
  const keep = {};
  for (const [k, v] of Object.entries(W.draft || {})) if (!WAR_NO_SAVE.includes(k)) keep[k] = v;
  keep.logo_url = W.logoUrl;
  store.set('war.draft', keep);
  store.set('war.libsel', [...W.libSel]);
}
function warShowPage(page) {
  if (page === 'war') { if (!W.opts) warLoad(); else { warRenderList(); if (W.view === 'new') warRenderNew(); else if (W.cur) warOpen(W.cur, true); } }
  if (page === 'warlib') { if (!W.opts) warLoad(true).then(warRenderLib); else warRenderLib(); }
}
function warOnProject(p) {
  if (!p) return;
  const i = W.list.findIndex((x) => x.id === p.id);
  if (i >= 0) W.list[i] = { ...W.list[i], ...p }; else W.list.unshift(p);
  warRenderList();
  if (W.view === 'film' && W.cur === p.id) warReloadSoon(700);
}
function warOnTask(t) { if (t && W.view === 'film' && W.data && t.project_id === W.data.project_id) warReloadSoon(1600); }
function warOnLibrary() { api('GET', '/api/war/library').then((lib) => { W.lib = lib; if (S.page === 'warlib') warRenderLib(); else if (W.view === 'new' && S.page === 'war') warRenderRefs(); }).catch(() => {}); }
function warOnAsr(e) { W.asrJobs[e.model] = e; if (e.ok && W.opts?.asr?.models?.[e.model]) W.opts.asr.models[e.model].ready = true; const box = $('#wAsrLine'); if (box) box.innerHTML = warAsrLine(); }
async function warLoadQueue() { try { W.queue = await api('GET', '/api/queue/war'); warRenderQueue(); } catch { /* ignore */ } }
function warReloadSoon(ms) { clearTimeout(W.reloadTimer); W.reloadTimer = setTimeout(() => { if (W.view === 'film' && W.cur) warOpen(W.cur, true); }, ms); }

/* ------------------------------------------------------------------ cột trái */
function warRenderList() {
  const box = $('#warList'); if (!box) return;
  if (!W.list.length) { box.innerHTML = `<div class="war-side-empty">Chưa có phim nào. Bấm <b>Phim mới</b>, thả file voice MP3 vào là bắt đầu.</div>`; return; }
  box.innerHTML = W.list.map((p) => {
    const pct = p.status === 'done' ? 100 : Math.round(p.progress || 0);
    const thumb = p.thumb_url ? `style="background-image:url('${esc(p.thumb_url)}')"` : '';
    const line = warBusy(p) ? `${warStatusLabel(p.status)} · ${pct}%` : p.status === 'done' ? `Xong · ${warDur(p.duration)}` : warStatusLabel(p.status);
    return `<div class="war-film ${W.view === 'film' && W.cur === p.id ? 'on' : ''}" data-wfilm="${p.id}" data-st="${esc(p.status)}">
      <div class="thumb" ${thumb}>${p.thumb_url ? '' : ic('film')}</div>
      <div><b title="${esc(p.name)}">${esc(p.name)}</b><small>${esc(line)}</small><div class="bar"><i style="width:${warBusy(p) || p.status === 'done' ? pct : 0}%"></i></div></div></div>`;
  }).join('');
}
function warRenderQueue() {
  const box = $('#warQueue'); if (!box) return;
  const q = W.queue; const items = (q?.items || []).filter((x) => x.state !== 'done');
  if (!q || !q.items?.length) { box.hidden = true; return; }
  box.hidden = false;
  box.innerHTML = `<div class="w-row"><b>Hàng chờ</b><span class="w-grow"></span><button class="btn ghost xs" data-wq="${q.paused ? 'resume' : 'pause'}">${ic(q.paused ? 'play' : 'square')}${q.paused ? 'Chạy tiếp' : 'Tạm dừng'}</button><button class="btn ghost xs" data-wq="clear" title="Xoá mục đã xong">${ic('trash')}</button></div>
    ${(q.items || []).slice(0, 8).map((x) => `<div class="q-row"><span title="${esc(x.name)}">${esc(x.name)}</span><small class="w-mut">${esc(x.phase || x.state || '')}</small></div>`).join('')}
    ${items.length > 8 ? `<small class="w-mut">… và ${items.length - 8} phim nữa</small>` : ''}`;
}

/* ------------------------------------------------------------------ PHIM MỚI */
function warModelUsed() {
  const d = W.draft; if (d.asr_model && d.asr_model !== 'auto') return d.asr_model;
  return d.voice_lang === 'vi' ? 'vi' : 'whisper-small';
}
function warAsrLine() {
  const a = W.opts?.asr; if (!a) return '';
  if (!a.engine) return `<span class="w-pill err">${ic('alert')}Máy chưa có bộ nghe voice</span> <span class="w-mut">Chạy lại file "Chien Su Studio.bat" để tự cài, hoặc dán kịch bản gốc bên dưới.</span>`;
  const key = warModelUsed(); const m = a.models[key] || {}; const job = W.asrJobs[key];
  if (job?.running) return `<span class="w-pill run"><i class="w-dot"></i>${esc(job.message || 'Đang tải…')}</span>`;
  if (m.ready) return `<span class="w-pill ok">${ic('check')}Đã có mô hình nghe voice</span> <span class="w-mut">${esc(m.label || key)} — chạy offline trên máy.</span>`;
  return `<span class="w-pill warn">${ic('download')}Lần đầu cần tải ~${m.mb || '?'} MB</span> <span class="w-mut">${esc(m.label || key)}</span> <button class="btn xs" data-wasr="${esc(key)}">${ic('download')}Tải ngay</button>${job && job.ok === false ? ` <span class="w-pill err">${esc(job.message)}</span>` : ''}`;
}
function warOpt(k, v, label, sub = '', extraCls = '') {
  const on = String(W.draft[k]) === String(v);
  return `<button type="button" class="w-opt ${extraCls} ${on ? 'on' : ''}" data-wk="${k}" data-wv="${esc(v)}"><b>${esc(label)}</b>${sub ? `<small>${esc(sub)}</small>` : ''}</button>`;
}
function warRenderNew() {
  W.view = 'new'; W.cur = null; W.data = null; W.built = null;
  warRenderList();
  const o = W.opts; const d = W.draft; if (!o || !d) return;
  const main = $('#warMain');
  const langs = Object.entries(o.asr?.langs || {});
  const models = Object.entries(o.asr?.models || {});
  main.innerHTML = `<div class="w-new">
    <div class="w-new-head"><div><h1 class="w-title">Phim mới từ file voice</h1>
      <p class="w-lead">Thả file thuyết minh MP3 vào, chọn ảnh tham chiếu của bạn — tool nghe từng câu, viết kịch bản hình, vẽ cảnh, quay clip bằng Muse và dựng phim khớp đúng giọng đọc.</p></div></div>
    <div class="w-steps">
      <section class="w-sec" id="wSecVoice">
        <div class="w-sec-h"><div class="w-num">1</div><div><h3>Voice thuyết minh</h3><p>File MP3 / WAV / M4A. Mốc thời gian của từng câu quyết định lúc đổi cảnh.</p></div></div>
        <div id="wVoiceBox"></div>
        <div class="w-grid3" style="margin-top:14px">
          <label class="w-field"><span>Tên phim <em>(để trống = tên file)</em></span><input class="input" data-wk="name_" id="wName" value="${esc(W.nameDraft || '')}" placeholder="Trận Đồi Quang 1967"></label>
          <label class="w-field"><span>Ngôn ngữ voice</span><select class="input select" data-wk="voice_lang">${langs.map(([k, v]) => `<option value="${k}" ${d.voice_lang === k ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></label>
          <label class="w-field"><span>Bộ nghe voice</span><select class="input select" data-wk="asr_model"><option value="auto" ${d.asr_model === 'auto' ? 'selected' : ''}>Tự chọn theo ngôn ngữ</option>${models.map(([k, m]) => `<option value="${k}" ${d.asr_model === k ? 'selected' : ''}>${esc(m.label)}${m.ready ? ' ✓' : ''}</option>`).join('')}</select></label>
        </div>
        <div class="w-hint" id="wAsrLine" style="margin-top:10px">${warAsrLine()}</div>
        <details class="w-more" ${W.draft.script ? 'open' : ''}><summary>${ic('chevron-right')}Kịch bản gốc (không bắt buộc) — để chữ đúng chính tả, đúng tên riêng</summary><div>
          <textarea class="input" id="wScript" rows="5" maxlength="300000" placeholder="Dán nguyên văn lời thuyết minh đã đọc. Tool tự căn từng câu theo voice, không cần ngắt dòng.">${esc(d.script || '')}</textarea>
          <p class="w-hint">Đã có phụ đề .srt khớp voice? <button class="btn ghost xs" id="wSrtBtn">${ic('captions')}${W.srtName ? esc(W.srtName) : 'Nhập file .srt'}</button>${W.srtName ? ` <button class="btn ghost xs" id="wSrtClear">${ic('x')}Bỏ</button>` : ''} — dùng mốc của file SRT, bỏ qua bước nghe voice.</p>
        </div></details>
      </section>

      <section class="w-sec" id="wSecRefs">
        <div class="w-sec-h"><div class="w-num">2</div><div><h3>Ảnh tham chiếu của bạn <span class="w-optional">Không bắt buộc</span></h3><p><b>Có thể bỏ qua bước này</b> — không chọn ảnh nào thì AI tự vẽ toàn bộ nhân vật, quân phục, bối cảnh, khí tài theo lời thuyết minh. Nếu bạn đã thiết kế sẵn, chọn mục dùng cho phim này — mọi cảnh có mục đó sẽ đính kèm ảnh để giữ đúng mặt, đúng quân phục.</p></div>
          <button class="btn sm" id="wAddRef">${ic('upload')}Tải ảnh mới</button></div>
        <div id="wRefs"></div>
      </section>

      <section class="w-sec" id="wSecQuality">
        <div class="w-sec-h"><div class="w-num">3</div><div><h3>Làm nhanh hay làm kỹ</h3><p>Làm kỹ vẽ nhiều bản rồi để Muse xem và chọn bản đúng lời thuyết minh nhất — ít lỗi AI hơn, tốn lượt và thời gian hơn.</p></div></div>
        <div id="wQuality">${warQualityForm(d)}</div>
      </section>

      <section class="w-sec" id="wSecLook">
        <div class="w-sec-h"><div class="w-num">4</div><div><h3>Bối cảnh lịch sử và hình ảnh</h3><p>Thời kỳ, chiến dịch, quân phục từng phe: AI tự nhận từ lời thuyết minh. Chỉ cần ghi thêm khi muốn chắc chắn.</p></div></div>
        <div class="w-grid2">
          <label class="w-field"><span>Ghi chú bối cảnh <em>(không bắt buộc)</em></span><input class="input" data-wk="era_text" value="${esc(d.era_text || '')}" placeholder="vd: tháng 12/1972, Hà Nội — B-52 đánh phá, ta phòng không (không phải trận Điện Biên Phủ 1954)"></label>
          <label class="w-field"><span>Ghi chú cho AI <em>(không bắt buộc)</em></span><input class="input" data-wk="notes" value="${esc(d.notes || '')}" placeholder="vd: lính Hàn đội mũ rằn ri, phù hiệu rồng xanh; ta đội mũ tai bèo"></label>
        </div>
        <div class="w-field" style="margin-top:14px"><span>Phong cách hình</span><div class="w-opts">${(o.styles || []).map((s) => `<button type="button" class="w-opt w-style ${d.style === s.id ? 'on' : ''}" data-wk="style" data-wv="${s.id}"><div class="sw sw-${s.id}"></div><span>${esc(s.label)}</span></button>`).join('')}
          <button type="button" class="w-opt w-style ${d.style === 'custom' ? 'on' : ''}" data-wk="style" data-wv="custom"><div class="sw sw-custom"></div><span>Tự mô tả</span></button></div></div>
        <label class="w-field" style="margin-top:10px" ${d.style === 'custom' ? '' : 'hidden'} id="wStyleText"><span>Mô tả phong cách (tiếng Anh)</span><textarea class="input" data-wk="style_text" rows="2">${esc(d.style_text || '')}</textarea></label>
        <div class="w-grid2" style="margin-top:14px">
          <div class="w-field"><span>Khung hình</span><div class="w-opts">${[['16:9', 'Ngang 16:9', 'YouTube, Facebook', 22, 13], ['9:16', 'Dọc 9:16', 'Reels, TikTok, Shorts', 11, 19], ['1:1', 'Vuông 1:1', 'Bài đăng', 16, 16]].map(([v, l, s, w, h]) => `<button type="button" class="w-opt ${d.ratio === v ? 'on' : ''}" data-wk="ratio" data-wv="${v}"><span class="w-ratio"><i style="width:${w}px;height:${h}px"></i><span><b>${l}</b><small>${s}</small></span></span></button>`).join('')}</div></div>
          <div class="w-field"><span>Mức độ cảnh chiến đấu</span><div class="w-opts">${(o.combat || []).map((c) => warOpt('combat', c.id, c.label.split(' (')[0], (c.label.match(/\((.*)\)/) || [])[1] || '')).join('')}</div></div>
        </div>
        <div class="w-field" style="margin-top:14px"><span>Nhịp đổi cảnh</span><div class="w-opts">${(o.paces || []).map((p) => warOpt('pace', p.id, p.label.split(' (')[0], (p.label.match(/\((.*)\)/) || [])[1] || '')).join('')}</div></div>
      </section>

      <section class="w-sec" id="wSecPost">
        <div class="w-sec-h"><div class="w-num">5</div><div><h3>Âm thanh và hậu kỳ</h3><p>Voice của bạn luôn rõ: tiếng chiến trường của clip và nhạc nền tự nhỏ xuống khi có lời.</p></div></div>
        <div id="wPost">${warPostForm(d, 'new')}</div>
      </section>
    </div>
    <aside class="w-aside">
      <div id="wFrame"></div>
      <div class="w-est" id="wEst"></div>
      <div class="w-go">
        <button class="war-cta" id="wStart">${ic('play')}Làm phim tự động</button>
        <button class="btn" id="wQueue">${ic('list-plus')}Thêm vào hàng chờ</button>
        <button class="btn ghost" id="wCreate">${ic('check')}Chỉ tạo, chạy từng bước sau</button>
      </div>
    </aside></div>`;
  hydrateIcons(main);
  warRenderVoice(); warRenderRefs(); warRenderFrame(); warRenderEst();
}
function warRenderVoice() {
  const box = $('#wVoiceBox'); if (!box) return;
  const v = W.voice;
  if (!v) {
    box.innerHTML = `<div class="w-drop" id="wDrop" tabindex="0" role="button">${ic('upload-cloud')}<b>Thả file voice vào đây hoặc bấm để chọn</b><small>MP3, WAV, M4A, AAC, OGG, FLAC — tối đa 300 MB</small><div class="w-upbar" hidden><i></i></div></div>`;
    hydrateIcons(box);
    return;
  }
  box.innerHTML = `<div class="w-voice"><div class="w-voice-top">${ic('mic')}<b title="${esc(v.name)}">${esc(v.name)}</b><span class="w-pill">${warDur(v.duration)}</span><span class="w-grow"></span><button class="btn ghost xs" id="wVoiceChange">${ic('rotate')}Đổi file</button></div>
    <canvas class="w-wave" id="wWave"></canvas><audio class="w-audio" controls preload="none" src="${esc(v.url)}"></audio></div>`;
  hydrateIcons(box);
  const cv = $('#wWave');
  warPeaks(v.file, W.voiceFile || v.url).then((wave) => warDrawWave(cv, wave, cv.clientWidth || 600, 64, getComputedStyle(document.documentElement).getPropertyValue('--brass').trim() || '#c9a24a')).catch(() => {});
}
async function warTakeVoice(file) {
  if (!file) return;
  if (!/\.(mp3|wav|m4a|aac|ogg|flac|opus)$/i.test(file.name)) return toast('Chỉ nhận file âm thanh (mp3, wav, m4a…)', 'warn');
  const bar = $('#wDrop .w-upbar'); if (bar) bar.hidden = false;
  try {
    const r = await warUpload(`/api/war/audio?kind=voice&name=${encodeURIComponent(file.name)}`, file, (f) => { const i = $('#wDrop .w-upbar i'); if (i) i.style.width = Math.round(f * 100) + '%'; });
    W.voice = r; W.voiceFile = file;
    if (!$('#wName')?.value) W.nameDraft = '';
    warRenderVoice(); warRenderEst();
    toast(`Đã tải voice ${warDur(r.duration)}`, 'success');
  } catch (e) { toast(e.message, 'error', 6000); warRenderVoice(); }
}
function warRenderRefs() {
  const box = $('#wRefs'); if (!box) return;
  const kinds = W.opts?.lib_kinds || {};
  const items = W.lib.filter((x) => W.newKind === 'all' || x.kind === W.newKind);
  const count = (k) => W.lib.filter((x) => k === 'all' || x.kind === k).length;
  box.innerHTML = `<div class="w-libbar"><div class="w-kinds">${[['all', 'Tất cả'], ...Object.entries(kinds)].map(([k, l]) => `<button type="button" data-wnk="${k}" class="${W.newKind === k ? 'on' : ''}">${esc(l)}<b>${count(k)}</b></button>`).join('')}</div>
    <span class="w-grow"></span><span class="w-mut">Đã chọn <b>${W.libSel.size}</b></span>${W.libSel.size ? `<button class="btn ghost xs" data-wrefclear>${ic('x')}Bỏ chọn</button>` : ''}</div>
    <div class="w-refs">${items.map((x) => warRefCard(x, true)).join('')}<button type="button" class="w-ref add" data-wrefadd>${ic('plus')}Thêm ${W.newKind === 'all' ? 'tham chiếu' : esc((kinds[W.newKind] || '').toLowerCase())}</button></div>
    ${W.lib.length ? '' : `<p class="w-hint">Kho đang trống — không sao, bỏ qua được, AI tự vẽ. Muốn giữ đúng mặt / quân phục bạn đã thiết kế thì tải ảnh lên (ảnh rõ mặt, nền trơn càng tốt) — tool dùng lại cho mọi phim sau.</p>`}`;
  hydrateIcons(box);
}
function warRefCard(x, selectable) {
  const kinds = W.opts?.lib_kinds || {};
  const on = selectable && W.libSel.has(x.id);
  const wide = x.kind === 'location' || x.kind === 'group' || x.kind === 'style';
  return `<div class="w-ref ${on ? 'on' : ''}" ${selectable ? `data-wrefsel="${x.id}"` : `data-wlibedit="${x.id}"`} tabindex="0">
    <div class="im ${wide ? 'wide' : ''}" ${x.ref_url ? `style="background-image:url('${esc(x.ref_url)}')"` : ''}>${x.ref_url ? '' : ic(WAR_KIND_ICON[x.kind] || 'image')}
      <span class="tag w-pill">${esc(kinds[x.kind] || x.kind)}</span>${selectable ? `<span class="tick">${ic('check')}</span>` : ''}</div>
    <div class="cap"><b title="${esc(x.name)}">${esc(x.name)}</b><small title="${esc(x.look || '')}">${esc(x.role || x.faction || x.look || (x.ref_url ? 'Có ảnh' : 'Chưa có ảnh'))}</small></div>
    ${selectable ? '' : `<div class="acts"><button class="btn xs" data-wlibedit="${x.id}">${ic('pencil')}Sửa</button><button class="btn xs danger" data-wlibdel="${x.id}">${ic('trash')}</button></div>`}</div>`;
}

/* xem trước khung hình + ước lượng */
function warRenderFrame(st = W.draft, box = $('#wFrame'), bgUrl = '') {
  if (!box || !st) return;
  const r = st.ratio === '9:16' ? 'r916' : st.ratio === '1:1' ? 'r11' : '';
  const sel = [...W.libSel].map((id) => W.lib.find((x) => x.id === id)).find((x) => x && x.ref_url && (x.kind === 'location' || x.kind === 'group'));
  const bg = bgUrl || sel?.ref_url || '';
  const filters = { chien_tranh: 'contrast(1.08) saturate(.82) sepia(.08) hue-rotate(-6deg)', u_toi: 'contrast(1.13) saturate(.6) brightness(.95)', phim_cu: 'sepia(.55) contrast(1.05)', den_trang: 'grayscale(1) contrast(1.16)', am_hung_trang: 'sepia(.2) saturate(.95) contrast(1.05)', none: 'none' };
  const pos = { center: 'left:50%;top:50%;transform:translate(-50%,-50%)', bottom_right: 'right:4%;bottom:6%', bottom_left: 'left:4%;bottom:6%', top_right: 'right:4%;top:6%', top_left: 'left:4%;top:6%', bottom_center: 'left:50%;bottom:6%;transform:translateX(-50%)' };
  const title = st.title_text || $('#wName')?.value || W.data?.title || W.data?.name || (W.voice?.name || '').replace(/\.[^.]+$/, '') || 'Tên phim của bạn';
  const grain = { off: 0, light: .12, medium: .2, strong: .3 }[st.grain] || 0;
  box.innerHTML = `<div class="w-frame ${r} ${st.letterbox && st.ratio === '16:9' ? 'letterbox' : ''} ${st.vignette ? 'vignette' : ''}">
    <div class="bg ${bg ? '' : 'sw-' + (st.style || 'dien_anh')}" style="${bg ? `background-image:url('${esc(bg)}');` : ''}filter:${filters[st.grade] || 'none'}"></div>
    ${grain ? `<div class="gr" style="opacity:${grain};background-image:url('data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 width=%22120%22 height=%22120%22%3E%3Cfilter id=%22n%22%3E%3CfeTurbulence baseFrequency=%22.9%22/%3E%3C/filter%3E%3Crect width=%22120%22 height=%22120%22 filter=%22url(%23n)%22/%3E%3C/svg%3E')"></div>` : ''}
    <div class="vg"></div>
    ${st.title_card ? `<div class="tt">${st.title_kicker ? `<small>${esc(st.title_kicker)}</small>` : ''}<b>${esc(title)}</b><i></i>${st.title_sub ? `<span>${esc(st.title_sub)}</span>` : ''}</div>` : ''}
    ${st.watermark ? `<div class="wm" style="${pos[st.wm_pos] || pos.center};opacity:${st.wm_opacity};color:${esc(st.wm_color || '#fff')};font-size:${Math.round(12 * (st.wm_scale || 1))}px">${esc(st.watermark)}</div>` : ''}
    ${st.logo && (W.logoUrl || W.data?.logo_url) ? `<div class="lg" style="${pos[st.logo_pos] || pos.top_right};width:${Math.round((st.logo_size || .1) * 100)}%;opacity:${st.logo_opacity};background-image:url('${esc(W.data?.logo_url || W.logoUrl)}')"></div>` : ''}
    <div class="lb t"></div><div class="lb b"></div>
    ${st.subtitles ? `<div class="sub ${st.subtitle_style === 'box' ? 'box' : ''}"><span>Mỹ mở cuộc tập kích đường không chiến lược mang tên Linebacker II</span></div>` : ''}
    <span class="note">Xem trước bố cục chữ / logo / màu</span></div>`;
  const fr = box.querySelector('.w-frame'); const sub = fr?.querySelector('.sub');
  if (sub) {   // cùng công thức với lúc dựng phim (slideshow.subtitle_image): min(cao × 4,2%, rộng × 5%) × cỡ chữ
    const fs = Math.max(7, Math.min(fr.clientHeight * 0.042, fr.clientWidth * 0.05) * Math.min(2, Math.max(0.5, +st.sub_scale || 1)));
    sub.style.fontSize = fs.toFixed(1) + 'px';
  }
}
function warRenderEst() {
  const box = $('#wEst'); if (!box) return;
  const d = W.draft; const dur = W.voice?.duration || 0;
  const sec = (W.opts?.paces || []).find((p) => p.id === d.pace)?.sec || d.shot_sec || 6;
  const shots = dur ? Math.max(1, Math.round(dur / sec * 1.04)) : 0;
  const refs = W.libSel.size;
  box.innerHTML = `<h4>Ước lượng</h4><dl>
    <dt>Thời lượng voice</dt><dd>${dur ? warDur(dur) : '—'}</dd>
    <dt>Số cảnh (~${String(sec).replace('.', ',')} giây/cảnh)</dt><dd>${shots ? '≈ ' + shots : '—'}</dd>
    <dt>Chế độ</dt><dd>${d.quality === 'ky' ? `Làm kỹ · ${d.img_candidates || 5} bản/cảnh · ${d.auto_pick === false ? 'tự chọn tay' : 'Muse tự chọn'}` : 'Làm nhanh'}</dd>
    <dt>Ảnh cảnh Muse vẽ</dt><dd>${shots ? (d.quality === 'ky' ? `≈ ${shots * (d.img_candidates || 5)}${d.qc_retry ? '+' : ''}` : shots) : '—'}</dd>
    <dt>Clip Muse quay</dt><dd>${shots ? (d.quality === 'ky' && (d.clip_tries || 1) > 1 ? `${shots} + bản quay lại` : shots) : '—'}</dd>
    <dt>Tham chiếu của bạn</dt><dd>${refs} mục</dd>
    <dt>Nhạc nền</dt><dd>${{ auto: 'Muse tạo', upload: 'File của bạn', none: 'Không' }[d.music_mode] || ''}</dd></dl>
    <p class="w-hint">Mỗi tài khoản Muse tạo được khoảng 200 clip / 24 giờ. Phim ${shots ? `${shots} cảnh` : 'dài'} nên dùng ${shots > 180 ? '2 tài khoản trở lên' : '1–2 tài khoản'}.</p>`;
}

/* 1.1: chế độ Làm nhanh / Làm kỹ (dùng cho Phim mới và tab Nội dung & hình) */
/* 1.1.1: Tự duyệt và tự chọn bản tốt nhất (Làm kỹ) — bật mặc định */
function warAutoPick(st) {
  const on = st.auto_pick !== false;
  return `<div class="w-auto ${on ? 'on' : ''}">
    <label class="w-switch"><span><b>Tự duyệt và tự chọn bản tốt nhất</b><small>${on ? 'Đang bật — Muse chấm từng bản, tool tự dùng bản đúng lời nhất' : 'Đang tắt — tool vẽ đủ các bản, bạn tự chọn ở tab Cảnh'}</small></span><input type="checkbox" class="switch" data-wk="auto_pick" ${on ? 'checked' : ''}></label>
    <ul class="w-note">
      <li><b>Bật (khuyên dùng):</b> vẽ xong, Muse xem tất cả các bản của mỗi cảnh và chấm điểm theo lời thuyết minh — đúng hành động, đúng phe / quân phục / thời kỳ, đúng ngày–đêm, đúng cảm xúc, không xếp hàng nhìn ống kính, không lỗi tay / mặt / súng. Tool tự dùng bản điểm cao nhất; cả loạt đều dở thì tự vẽ thêm; clip sai lời / có giọng người / biến dạng thì tự quay lại, hỏng hết thì dùng ảnh tĩnh. Làm phim tự động chạy một mạch tới khi dựng xong — bạn chỉ cần xem lại các cảnh có nhãn <b>Cần duyệt</b> (điểm thấp) và bấm bản khác nếu chưa ưng.</li>
      <li><b>Tắt:</b> tool vẫn vẽ đủ số bản mỗi cảnh nhưng không nhờ Muse chấm (đỡ lượt chat Muse). Tạm dùng bản 1, mọi cảnh có nhiều bản được đánh dấu <b>Cần duyệt</b>; làm phim tự động sẽ <b>dừng sau bước ảnh</b> để bạn bấm chọn bản ưng ý ở tab Cảnh, xong bấm <b>Chạy tiếp</b> mới quay clip và dựng phim. Không tự vẽ thêm; clip chỉ tự quay lại khi máy nghe thấy giọng người hoặc clip đứng im.</li>
      <li>Cả hai cách đều chọn lại tay được bất kỳ lúc nào. Đổi tuỳ chọn này áp dụng cho lần vẽ / quay sau, không vẽ lại cảnh đã có.</li>
    </ul></div>`;
}
function warQualityForm(st) {
  const qs = W.opts?.qualities || [];
  const auto = st.auto_pick !== false;
  const sel = (k, list, off = false) => `<select class="input select" data-wk="${k}" ${off ? 'disabled' : ''}>${list.map(([v, l]) => `<option value="${v}" ${String(st[k]) === String(v) ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
  const sw = (k, label, sub = '', off = false) => `<label class="w-switch"><span>${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ''}</span><input type="checkbox" class="switch" data-wk="${k}" ${st[k] ? 'checked' : ''} ${off ? 'disabled' : ''}></label>`;
  return `<div class="w-opts w-quality">${qs.map((q) => `<button type="button" class="w-opt ${st.quality === q.id ? 'on' : ''}" data-wk="quality" data-wv="${q.id}"><b>${ic(q.id === 'ky' ? 'shield' : 'zap')}${esc(q.label)}</b><small>${esc(q.note)}</small></button>`).join('')}</div>
    ${st.quality === 'ky' ? `${warAutoPick(st)}<div class="w-grid3" style="margin-top:12px">
      <label class="w-field"><span>Số bản ảnh mỗi cảnh</span>${sel('img_candidates', [[2, '2 bản'], [3, '3 bản'], [4, '4 bản'], [5, '5 bản (khuyên dùng)']])}</label>
      <label class="w-field"><span>Clip sai: quay lại tối đa</span>${sel('clip_tries', [[1, 'Không quay lại'], [2, '2 bản'], [3, '3 bản'], [4, '4 bản'], [5, '5 bản (khuyên dùng)']])}</label>
      <label class="w-field ${auto ? '' : 'off'}"><span>Số chat Muse chấm cùng lúc</span>${sel('qc_threads', [[1, '1'], [2, '2'], [3, '3 (khuyên dùng)'], [4, '4']], !auto)}</label></div>
      <div style="margin-top:6px" class="${auto ? '' : 'w-off'}">${sw('qc_retry', 'Vẽ thêm 1 loạt khi cả loạt đều chưa đạt', auto ? 'ghi rõ lỗi Muse chỉ ra (sai phe, thiếu hành động, xếp hàng…) để loạt mới tránh' : 'chỉ dùng khi bật Tự duyệt (cần Muse chấm mới biết loạt nào chưa đạt)', !auto)}</div>
      <p class="w-hint" style="margin:6px 0 0">Mỗi bản ảnh được ưu tiên giao cho 1 tài khoản Muse khác nhau. Ở tab Cảnh, dưới mỗi cảnh có dải các bản đã vẽ — bấm bản khác để đổi (clip đã quay của bản cũ được giữ lại, bấm về là có lại).</p>`
    : `<p class="w-hint" style="margin:10px 0 0">Làm nhanh vẫn tự chọn đoạn clip có hành động, tự tắt tiếng clip có giọng người lẫn vào và dùng prompt chống lỗi mới — chỉ không vẽ nhiều bản để chọn.</p>`}`;
}

/* 1.1.2: phụ đề — có / không, cỡ chữ, kiểu chữ (xem trước ngay trên khung mẫu) */
const WAR_SUB_SIZES = [[0.8, 'Chữ nhỏ', 'gọn, ít che hình'], [1, 'Chữ vừa', 'mặc định'], [1.3, 'Chữ to', 'dễ đọc trên điện thoại'], [1.6, 'Chữ rất to', 'kiểu video ngắn']];
function warSubForm(st) {
  const on = !!st.subtitles; const sc = +st.sub_scale || 1;
  const card = (k, v, label, sub, active) => `<button type="button" class="w-opt ${active ? 'on' : ''}" data-wk="${k}" data-wv="${v}"><b>${esc(label)}</b>${sub ? `<small>${esc(sub)}</small>` : ''}</button>`;
  return `<div class="w-sub w-subs"><h4>Phụ đề</h4>
    <div class="w-opts" style="grid-template-columns:repeat(2,1fr)">${card('subtitles', 0, 'Không phụ đề', 'như video mẫu — chỉ có lời đọc', !on)}${card('subtitles', 1, 'Có phụ đề', 'chữ chạy đúng từng câu thuyết minh', on)}</div>
    ${on ? `<div class="w-field" style="margin-top:10px"><span>Cỡ chữ</span><div class="w-opts w-subsize">${WAR_SUB_SIZES.map(([v, l, sub]) => card('sub_scale', v, l, sub, Math.abs(sc - v) < 0.01)).join('')}</div></div>
      <div class="w-field" style="margin-top:10px"><span>Kiểu chữ</span><div class="w-opts" style="grid-template-columns:repeat(2,1fr)">${card('subtitle_style', 'yellow_outline', 'Vàng viền đen', 'nổi trên mọi cảnh, không che hình', st.subtitle_style !== 'box')}${card('subtitle_style', 'box', 'Đen trên nền trắng', 'hộp chữ sáng, dễ đọc nhất', st.subtitle_style === 'box')}</div></div>
      <p class="w-hint" style="margin:6px 0 0">Xem trước cỡ chữ trên khung mẫu. Đổi sau khi đã dựng → bấm Dựng lại phim (không tốn lượt Muse).</p>` : ''}</div>`;
}

/* form âm thanh + hậu kỳ (dùng cho Phim mới và tab Hậu kỳ của phim) */
function warPostForm(st, scope) {
  const o = W.opts || {};
  const sel = (k, list) => `<select class="input select" data-wk="${k}">${list.map(([v, l]) => `<option value="${v}" ${String(st[k]) === String(v) ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
  const range = (k, lo, hi, step, fmt) => `<div class="w-range"><input type="range" min="${lo}" max="${hi}" step="${step}" value="${st[k]}" data-wk="${k}" data-wt="num"><b data-wout="${k}">${fmt(st[k])}</b></div>`;
  const pct = (v) => Math.round(v * 100) + '%';
  const sw = (k, label, sub = '') => `<label class="w-switch"><span>${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ''}</span><input type="checkbox" class="switch" data-wk="${k}" ${st[k] ? 'checked' : ''}></label>`;
  const positions = [['center', 'Giữa khung'], ['bottom_right', 'Góc dưới phải'], ['bottom_left', 'Góc dưới trái'], ['top_right', 'Góc trên phải'], ['top_left', 'Góc trên trái'], ['bottom_center', 'Giữa cạnh dưới']];
  const musicName = st.music_name ? `<span class="w-pill">${ic('music')}${esc(st.music_name)}</span>` : '';
  return `<div class="w-grid2">
    <div class="w-field"><span>Nhạc nền</span><div class="w-opts" style="grid-template-columns:repeat(3,1fr)">${[['auto', 'Muse tạo'], ['upload', 'File của tôi'], ['none', 'Không nhạc']].map(([v, l]) => `<button type="button" class="w-opt ${st.music_mode === v ? 'on' : ''}" data-wk="music_mode" data-wv="${v}"><b>${l}</b></button>`).join('')}</div>
      <div class="w-row" style="margin-top:6px">${st.music_mode === 'upload' || st.music ? musicName : ''}${st.music_mode === 'upload' ? `<button class="btn xs" data-wmusic="${scope}">${ic('upload')}${st.music ? 'Đổi file nhạc' : 'Chọn file nhạc'}</button>` : ''}${scope === 'film' && st.music_mode === 'auto' ? `<button class="btn xs" data-wrun="music_redo">${ic('rotate')}${st.music ? 'Muse tạo lại nhạc' : 'Muse tạo nhạc ngay'}</button>` : ''}</div></div>
    <div class="w-field"><span>Âm lượng</span>
      <small class="w-mut">Giọng đọc</small>${range('voice_volume', 0, 2, 0.05, pct)}
      <small class="w-mut">Tiếng chiến trường của clip</small>${range('clip_volume', 0, 1.5, 0.05, pct)}
      <small class="w-mut">Nhạc nền</small>${range('music_volume', 0, 1, 0.01, pct)}</div>
  </div>
  <div class="w-grid2" style="margin-top:6px">
    <div>${sw('clip_audio', 'Giữ tiếng động của clip', 'tiếng súng, nổ, mưa… Muse tạo kèm clip')}${sw('clip_gaps', 'Tiếng clip chỉ ở khoảng lặng', 'tắt hẳn tiếng động clip khi đang có lời thuyết minh')}${sw('duck', 'Nhạc + tiếng động nhỏ xuống khi có lời')}${sw('voice_norm', 'Chuẩn âm lượng giọng đọc', '-16 LUFS, nghe đều trên điện thoại')}</div>
    <div>${sw('vignette', 'Tối 4 góc (vignette)')}${sw('letterbox', 'Viền đen điện ảnh 2.39:1', 'chỉ khung ngang')}</div>
  </div>
  ${warSubForm(st)}
  <div class="w-sub"><h4>Màu phim</h4><div class="w-grid2">
    <label class="w-field"><span>Chỉnh màu</span>${sel('grade', (o.grades || []).map((g) => [g.id, g.label]))}</label>
    <label class="w-field"><span>Hạt film</span>${sel('grain', [['off', 'Tắt'], ['light', 'Nhẹ'], ['medium', 'Vừa'], ['strong', 'Đậm']])}</label></div></div>
  <div class="w-sub"><h4>Chữ tiêu đề mở đầu</h4>${sw('title_card', 'Hiện tên phim ở đầu video', 'chữ hiện trên cảnh đầu, không làm lệch voice')}
    ${st.title_card ? `<div class="w-grid3" style="margin-top:8px"><label class="w-field"><span>Dòng nhỏ phía trên</span><input class="input" data-wk="title_kicker" value="${esc(st.title_kicker || '')}" placeholder="Chiến sử Việt Nam"></label>
      <label class="w-field"><span>Tên phim <em>(trống = AI đặt)</em></span><input class="input" data-wk="title_text" value="${esc(st.title_text || '')}" placeholder="Trận Đồi Quang"></label>
      <label class="w-field"><span>Dòng phụ</span><input class="input" data-wk="title_sub" value="${esc(st.title_sub || '')}" placeholder="Quảng Ngãi · đêm 14/2/1967"></label></div>
      <div class="w-field" style="margin-top:8px;max-width:340px"><span>Hiện trong</span>${range('title_sec', 2, 10, 0.5, (v) => v + ' giây')}</div>` : ''}</div>
  <div class="w-sub"><h4>Thẻ kết</h4>${sw('end_card', 'Thêm thẻ kết sau khi voice đọc xong', 'nhạc nền vẫn chạy, video dài thêm')}
    ${st.end_card ? `<div class="w-grid3" style="margin-top:8px"><label class="w-field"><span>Chữ lớn</span><input class="input" data-wk="end_text" value="${esc(st.end_text || '')}" placeholder="Hết"></label>
      <label class="w-field"><span>Dòng phụ</span><input class="input" data-wk="end_sub" value="${esc(st.end_sub || '')}" placeholder="Đăng ký kênh để xem tập sau"></label>
      <div class="w-field"><span>Dài</span>${range('end_sec', 1, 15, 0.5, (v) => v + ' giây')}</div></div>` : ''}</div>
  <div class="w-sub"><h4>Bản quyền kênh</h4><div class="w-grid2">
    <div class="w-field"><span>Chữ watermark <em>(trống = không có)</em></span><input class="input" data-wk="watermark" value="${esc(st.watermark || '')}" placeholder="BẢN QUYỀN THUỘC VỀ KÊNH …">
      ${st.watermark ? `<div class="w-grid2" style="margin-top:6px">${sel('wm_pos', positions)}<div class="w-row"><input type="color" data-wk="wm_color" value="${esc(st.wm_color || '#ffffff')}" style="width:40px;height:30px;border:0;background:none">${range('wm_opacity', 0.05, 1, 0.05, pct)}</div></div>${range('wm_scale', 0.4, 3, 0.1, (v) => 'cỡ ' + v + '×')}` : ''}</div>
    <div class="w-field"><span>Logo kênh <em>(PNG nền trong)</em></span><div class="w-row"><button class="btn sm" data-wlogo="${scope}">${ic('image')}${st.logo ? 'Đổi logo' : 'Chọn logo'}</button>${st.logo ? `<button class="btn ghost sm" data-wlogodel="${scope}">${ic('x')}Bỏ logo</button>` : ''}</div>
      ${st.logo ? `<div class="w-grid2" style="margin-top:6px">${sel('logo_pos', positions)}${range('logo_size', 0.04, 0.3, 0.01, pct)}</div>${range('logo_opacity', 0.1, 1, 0.05, (v) => 'đậm ' + pct(v))}` : ''}</div></div></div>
  <details class="w-more"><summary>${ic('chevron-right')}Nâng cao</summary><div class="w-grid2">
    <div>${sw('char_refs', 'Ảnh tham chiếu nhân vật / quân phục', 'vẽ trước rồi đính kèm vào cảnh')}${sw('loc_refs', 'Ảnh tham chiếu bối cảnh', 'giữ đúng địa hình, công sự')}${sw('prop_refs', 'Ảnh tham chiếu khí tài', 'xe tăng, trực thăng, vũ khí')}${sw('auto_fix', 'Tự sửa prompt bị Muse từ chối')}</div>
    <div><label class="w-field"><span>Số ảnh đính kèm tối đa / cảnh</span>${sel('max_refs', [[0, 'Không đính kèm'], [1, '1'], [2, '2'], [3, '3 (khuyên dùng)'], [4, '4'], [5, '5']])}</label>
      <label class="w-field" style="margin-top:8px"><span>Số chat Muse phân tích song song</span>${sel('plan_threads', [[1, '1'], [2, '2'], [3, '3'], [4, '4']])}</label>
      <div class="w-field" style="margin-top:8px"><span>Tăng tốc clip tối đa <em>(để kịp hành động trong cảnh ngắn)</em></span>${range('clip_speed_max', 1, 1.6, 0.05, (v) => (+v).toFixed(2).replace('.', ',') + '×')}</div>
      <label class="w-field" style="margin-top:8px"><span>Khung hình / giây</span>${sel('fps', [[24, '24 (điện ảnh)'], [25, '25'], [30, '30 (như video mẫu)']])}</label>
      <label class="w-field" style="margin-top:8px"><span>Chất lượng nén</span>${sel('crf', [[16, 'Rất cao (file lớn)'], [18, 'Cao (khuyên dùng)'], [21, 'Vừa'], [24, 'Nhẹ (file nhỏ)']])}</label>
      ${sw('best_quality', 'Nén chậm, đẹp hơn', 'dựng lâu hơn 2–3 lần')}</div></div></details>`;
}

/* đọc giá trị ô nhập */
function warVal(el) {
  if (el.type === 'checkbox') return el.checked;
  if (el.dataset.wt === 'num' || el.type === 'range') return +el.value;
  if (el.tagName === 'SELECT' && /^-?\d+(\.\d+)?$/.test(el.value) && !['era', 'style', 'grade', 'grain', 'voice_lang', 'asr_model'].includes(el.dataset.wk)) return +el.value;
  return el.value;
}
async function warCreate(mode) {
  if (!W.voice) { toast('Tải file voice thuyết minh trước', 'warn'); $('#wDrop')?.focus(); return; }
  const name = $('#wName')?.value.trim() || '';
  const settings = { ...W.draft, voice: W.voice.file, voice_name: W.voice.name, script: $('#wScript')?.value || '' };
  const btn = $(mode === 'start' ? '#wStart' : mode === 'queue' ? '#wQueue' : '#wCreate'); if (btn) btn.disabled = true;
  try {
    const p = await api('POST', '/api/war', { name, settings, lib_ids: [...W.libSel], srt: W.srt || '', start: mode === 'start', queue: mode === 'queue' });
    warSaveDraft();
    W.voice = null; W.voiceFile = null; W.srt = ''; W.srtName = ''; W.nameDraft = ''; W.draft.script = ''; W.draft.title_text = ''; W.draft.title_sub = '';
    toast(mode === 'start' ? 'Đã bắt đầu làm phim — theo dõi từng bước ở đây' : mode === 'queue' ? 'Đã thêm vào hàng chờ' : 'Đã tạo phim', 'success', 4000);
    if (!W.list.some((x) => x.id === p.id)) W.list.unshift(p);
    W.tab = 'overview';
    warOpen(p.id);
    if (mode === 'queue') warLoadQueue();
  } catch (e) { toast(e.message, 'error', 6000); }
  finally { if (btn) btn.disabled = false; }
}

/* ------------------------------------------------------------------ KHO THAM CHIẾU (trang riêng + hộp sửa) */
function warRenderLib() {
  const main = $('#warLibMain'); if (!main) return;
  const kinds = W.opts?.lib_kinds || {};
  const q = W.libSearch.toLowerCase();
  const items = W.lib.filter((x) => (W.libKind === 'all' || x.kind === W.libKind) && (!q || `${x.name} ${x.look} ${x.role} ${x.faction} ${(x.aliases || []).join(' ')}`.toLowerCase().includes(q)));
  const count = (k) => W.lib.filter((x) => k === 'all' || x.kind === k).length;
  main.innerHTML = `<div style="max-width:1320px"><div class="w-row" style="align-items:flex-end;margin-bottom:16px"><div><h1 class="w-title">Kho tham chiếu</h1>
    <p class="w-lead">Ảnh nhân vật, quân phục, bối cảnh, khí tài của riêng bạn. Lúc tạo phim chọn mục nào thì mọi cảnh có mục đó được đính kèm ảnh — giữ đúng khuôn mặt, quân phục, nơi chốn từ đầu tới cuối phim và qua nhiều tập.</p></div>
    <span class="w-grow"></span><button class="war-cta sm" data-wrefadd>${ic('upload')}Thêm tham chiếu</button></div>
    <div class="w-libbar"><div class="w-kinds">${[['all', 'Tất cả'], ...Object.entries(kinds)].map(([k, l]) => `<button type="button" data-wlk="${k}" class="${W.libKind === k ? 'on' : ''}">${esc(l)}<b>${count(k)}</b></button>`).join('')}</div>
    <span class="w-grow"></span><div class="search"><i data-icon="search"></i><input id="wLibSearch" placeholder="Tìm theo tên, mô tả…" value="${esc(W.libSearch)}"></div></div>
    ${items.length ? `<div class="w-refs">${items.map((x) => warRefCard(x, false)).join('')}</div>` : `<div class="w-empty">${ic('images')}<h3>${W.lib.length ? 'Không có mục khớp' : 'Kho đang trống'}</h3><p>Bấm <b>Thêm tham chiếu</b> để tải ảnh nhân vật / quân phục / bối cảnh bạn đã thiết kế.</p></div>`}</div>`;
  hydrateIcons(main);
  const s = $('#wLibSearch'); if (s) s.oninput = debounce(() => { W.libSearch = s.value; const pos = s.selectionStart; warRenderLib(); const n = $('#wLibSearch'); n.focus(); n.setSelectionRange(pos, pos); }, 250);
}
function warLibModal(item = null, defaults = {}) {
  const kinds = W.opts?.lib_kinds || {};
  const x = { kind: W.libKind !== 'all' ? W.libKind : (W.newKind !== 'all' ? W.newKind : 'person'), name: '', aliases: [], role: '', faction: '', look: '', ref: '', notes: '', ref_url: '', ...defaults, ...(item || {}) };
  return new Promise((resolve) => {
    let saved = null;
    const body = `<div class="w-libmodal"><div><div class="w-libimg ${x.ref_url ? 'has' : ''}" id="wlImg" style="${x.ref_url ? `background-image:url('${esc(x.ref_url)}')` : ''}" tabindex="0" role="button">${x.ref_url ? '' : `<div>${ic('upload')}<br>Bấm để chọn ảnh<br><small>ảnh rõ, nền trơn càng tốt</small></div>`}</div>
        <button class="btn xs full" id="wlDescribe" style="margin-top:8px" ${x.ref ? '' : 'disabled'}>${ic('wand')}AI mô tả từ ảnh</button>
        <p class="w-hint">Muse xem ảnh và viết mô tả cố định (tiếng Anh) để mọi cảnh vẽ đúng như ảnh. Mất khoảng 1 phút.</p></div>
      <div>
        <div class="w-field"><span>Loại</span><div class="w-opts" style="grid-template-columns:repeat(5,1fr)">${Object.entries(kinds).map(([k, l]) => `<button type="button" class="w-opt ${x.kind === k ? 'on' : ''}" data-wlkind="${k}"><b>${esc(l)}</b></button>`).join('')}</div></div>
        <div class="w-grid2" style="margin-top:10px"><label class="w-field"><span>Tên <em>(như cách gọi trong lời thuyết minh)</em></span><input class="input" id="wlName" value="${esc(x.name)}" placeholder="Nguyễn Trơn / Lính Rồng Xanh / Đồi Quang"></label>
          <label class="w-field"><span>Tên gọi khác <em>(cách nhau dấu phẩy)</em></span><input class="input" id="wlAliases" value="${esc((x.aliases || []).join(', '))}" placeholder="Trung đoàn trưởng, ông Trơn"></label></div>
        <div class="w-grid2 wl-person" style="margin-top:10px"><label class="w-field"><span>Vai trò</span><input class="input" id="wlRole" value="${esc(x.role || '')}" placeholder="chỉ huy trung đoàn / bộc phá viên"></label>
          <label class="w-field"><span>Phe</span><input class="input" id="wlFaction" value="${esc(x.faction || '')}" placeholder="Quân Giải phóng / Thủy quân lục chiến Hàn Quốc"></label></div>
        <label class="w-field" style="margin-top:10px"><span>Mô tả hình dáng <em>(tiếng Anh hoặc Việt — AI dùng khi vẽ)</em></span><textarea class="input" id="wlLook" rows="4" placeholder="vd: Vietnamese commander in his 40s, thin face, khaki uniform, soft boonie hat, AK-47">${esc(x.look || '')}</textarea></label>
        <label class="w-field" style="margin-top:10px"><span>Ghi chú</span><input class="input" id="wlNotes" value="${esc(x.notes || '')}"></label>
      </div></div>`;
    const m = openModal({
      title: item ? 'Sửa tham chiếu' : 'Thêm tham chiếu vào kho', icon: 'images', wide: true, body,
      foot: [...(item ? [{ label: 'Xoá khỏi kho', cls: 'danger', icon: 'trash', onClick: async () => { if (!await confirmDialog(`Xoá <b>${esc(x.name)}</b> khỏi kho? Phim đã tạo vẫn giữ ảnh riêng.`, { danger: true, ok: 'Xoá' })) return false; await api('DELETE', `/api/war/library/${item.id}`); W.lib = W.lib.filter((y) => y.id !== item.id); W.libSel.delete(item.id); warAfterLib(); } }] : []),
        { label: 'Huỷ', cls: 'ghost' },
        { label: item ? 'Lưu' : 'Thêm vào kho', cls: 'primary', icon: 'check', onClick: async (bg) => {
          const data = { kind: x.kind, name: $('#wlName', bg).value, aliases: $('#wlAliases', bg).value, role: $('#wlRole', bg).value, faction: $('#wlFaction', bg).value, look: $('#wlLook', bg).value, notes: $('#wlNotes', bg).value, ref: x.ref || '' };
          if (!data.name.trim()) { toast('Nhập tên', 'warn'); return false; }
          saved = await api('POST', item ? `/api/war/library/${item.id}` : '/api/war/library', data);
          const i = W.lib.findIndex((y) => y.id === saved.id); if (i >= 0) W.lib[i] = saved; else W.lib.push(saved);
          if (!item) W.libSel.add(saved.id);
          warAfterLib(); toast(item ? 'Đã lưu' : 'Đã thêm vào kho' + (S.page === 'war' ? ' và chọn cho phim này' : ''), 'success');
        } }],
      onOpen: (bg) => {
        const sync = () => { $$('.wl-person', bg).forEach((el) => { el.hidden = !['person', 'group'].includes(x.kind); }); };
        sync();
        $$('[data-wlkind]', bg).forEach((b) => { b.onclick = () => { x.kind = b.dataset.wlkind; $$('[data-wlkind]', bg).forEach((y) => y.classList.toggle('on', y === b)); sync(); }; });
        const pickImg = async () => {
          const [f] = await warPick('image/*'); if (!f) return;
          try {
            const r = await warUploadImage(f);
            x.ref = r.file; x.ref_url = r.url;
            const box = $('#wlImg', bg); box.classList.add('has'); box.style.backgroundImage = `url('${r.url}')`; box.innerHTML = '';
            $('#wlDescribe', bg).disabled = false;
            if (!$('#wlName', bg).value) $('#wlName', bg).value = f.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ');
          } catch (e) { toast(e.message, 'error'); }
        };
        $('#wlImg', bg).onclick = pickImg;
        $('#wlImg', bg).onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pickImg(); } };
        $('#wlDescribe', bg).onclick = async () => {
          const b = $('#wlDescribe', bg); b.disabled = true; const old = b.innerHTML; b.innerHTML = `${ic('refresh')}Muse đang xem ảnh…`;
          try { const r = await api('POST', '/api/war/describe', { kind: x.kind, name: $('#wlName', bg).value, ref: x.ref }); $('#wlLook', bg).value = r.look; toast('Đã có mô tả từ ảnh', 'success'); }
          catch (e) { toast(e.message, 'error', 6000); }
          finally { b.disabled = false; b.innerHTML = old; }
        };
      },
    });
    const obs = new MutationObserver(() => { if (!document.body.contains(m.el)) { obs.disconnect(); resolve(saved); } });
    obs.observe($('#modalRoot'), { childList: true });
  });
}
function warAfterLib() { warSaveDraft(); if (S.page === 'warlib') warRenderLib(); if (W.view === 'new') { warRenderRefs(); warRenderFrame(); warRenderEst(); } }

/* ------------------------------------------------------------------ CHI TIẾT PHIM */
async function warOpen(id, quiet = false) {
  const sameFilm = W.cur === id && W.view === 'film';
  W.cur = id; W.view = 'film';
  if (!sameFilm) { W.sel.clear(); W.tlShot = null; W.built = null; const m = $('#warMain'); if (m) m.scrollTop = 0; }
  warRenderList();
  try {
    const d = await api('GET', `/api/war/${id}`);
    if (W.cur !== id) return;
    W.data = d;
    warRenderFilm();
  } catch (e) { if (!quiet) toast(e.message, 'error'); }
}
function warStepState(d) {
  const shots = d.shot_list || []; const n = shots.length || 0;
  const st = d.settings || {};
  const imgs = shots.filter((s) => s.image_url).length, clips = shots.filter((s) => s.clip_url).length, planned = shots.filter((s) => s.scene).length;
  const after = (k) => { const order = ['new', 'transcribing', 'transcribed', 'planning', 'planned', 'music', 'refs', 'images', 'clips', 'ready', 'rendering', 'done']; return order.indexOf(d.status) > order.indexOf(k); };
  return {
    asr: { done: (d.cue_list || []).length > 0, small: (d.cue_list || []).length ? `${d.cue_list.length} câu · ${n} cảnh` : 'chưa nghe' },
    plan: { done: n > 0 && planned === n, p: n ? planned / n : 0, small: n ? `${planned}/${n} cảnh` : '—' },
    music: { done: !!st.music || st.music_mode !== 'auto', small: st.music_mode === 'none' ? 'không dùng' : st.music ? (st.music_src === 'muse' ? 'Muse đã tạo' : 'file của bạn') : 'chưa có' },
    refs: { done: d.refs_done > 0 && (after('refs') || d.refs_done >= d.refs_total), small: `${d.refs_done || 0}/${d.refs_total || 0} có ảnh` },
    images: { done: n > 0 && imgs === n, p: n ? imgs / n : 0, small: `${imgs}/${n}` },
    clips: { done: n > 0 && clips === n, p: n ? clips / n : 0, small: `${clips}/${n}` },
    render: { done: !!d.video_url, small: d.video_url ? warDur(d.duration) : 'chưa dựng' },
  };
}
function warRenderFilm() {
  const d = W.data; if (!d) return;
  const main = $('#warMain');
  if (W.built !== d.id || !$('#wFilm')) {
    W.built = d.id;
    main.innerHTML = `<div id="wFilm" style="max-width:1400px"><div id="wHead"></div><div id="wStatus"></div><div class="w-rail" id="wRail"></div>
      <div class="w-timeline" id="wTl"></div><div class="w-tabs" id="wTabs"></div><div class="w-pane" id="wPane"></div></div>`;
    warBuildTimeline();
  }
  warRenderHead(); warRenderStatus(); warRenderRail(); warUpdateTimeline(); warRenderTabs();
  const pane = $('#wPane');
  const editing = pane && pane.contains(document.activeElement) && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  if (editing) { W.pendingPane = true; return; }
  warRenderPane();
}
function warRenderHead() {
  const d = W.data; const busy = warBusy(d);
  const styles = Object.fromEntries((W.opts?.styles || []).map((e) => [e.id, e.label]));
  const period = d.period ? (d.period.length > 70 ? d.period.slice(0, 68) + '…' : d.period) : 'Thời kỳ: AI tự nhận';
  const ql = (W.opts?.qualities || []).find((q) => q.id === d.settings?.quality)?.label || '';
  $('#wHead').innerHTML = `<div class="w-head"><div style="min-width:0;flex:1"><h1 class="w-title">${esc(d.name)}</h1>
    <div class="w-head-meta"><span class="w-pill ${d.status === 'done' ? 'ok' : d.status === 'error' ? 'err' : busy ? 'run' : ''}">${busy ? '<i class="w-dot"></i>' : ''}${esc(warStatusLabel(d.status))}</span>
      <span>${ic('mic')} ${esc(d.voice_name || 'voice')} — ${warDur(d.duration)}</span><span title="${esc(d.period || '')}">${esc(period)}</span><span>${esc(styles[d.settings?.style] || 'Phong cách riêng')}</span>${ql ? `<span>${ic(d.settings?.quality === 'ky' ? 'shield' : 'zap')}${esc(ql)}</span>` : ''}<span>${esc(d.settings?.ratio || '')}</span></div></div>
    <div class="w-row">${warClockHtml(d)}${busy ? `<button class="btn danger" data-wact="stop">${ic('square')}Dừng</button>`
      : d.status === 'done' ? `<button class="btn" data-wrun="render">${ic('film')}Dựng lại phim</button><button class="war-cta sm" data-wrun="continue">${ic('play')}Chạy tiếp phần thiếu</button>`
        : `<button class="war-cta sm" data-wrun="continue">${ic('play')}${d.status === 'new' ? 'Làm phim tự động' : 'Chạy tiếp'}</button>`}
      <button class="btn ghost" data-wact="folder" ${d.out_exists ? '' : 'disabled'} title="Mở thư mục phim">${ic('folder-open')}</button>
      <button class="btn ghost" data-wact="delete" title="Xoá phim" ${busy ? 'disabled' : ''}>${ic('trash')}</button></div></div>`;
  hydrateIcons($('#wHead'));
  warClockStart(d);
}

/* 1.1.3: đồng hồ làm phim — đang chạy: đếm giờ lần chạy này (+ tổng nếu đã chạy nhiều lần); xong: tổng thời gian ra phim */
function warClockFmt(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
}
function warClockText(d) {
  const c = d.clock || {}; const busy = warBusy(d);
  if (c.skew === undefined) c.skew = c.now ? Date.now() / 1000 - c.now : 0;   // lệch giờ máy chủ / trình duyệt (đo 1 lần lúc nhận dữ liệu)
  const now = Date.now() / 1000 - c.skew;
  if (busy && c.running && c.t0) {
    const run = now - c.t0;
    const total = (c.total_sec || 0) + run;
    // số to = tổng thời gian làm phim này (các lần chạy trước + lần đang chạy) → xong là biết "ra 1 video hết bao lâu"
    return {
      label: `Đang chạy${c.step ? ` · ${c.step}` : ''}`, value: warClockFmt(total),
      title: `Tổng thời gian làm phim này: ${warClockFmt(total)}`
        + (c.runs ? ` (các lần chạy trước ${warClockFmt(c.total_sec)} + lần này ${warClockFmt(run)})` : '')
        + ` · lần này bắt đầu lúc ${new Date(c.t0 * 1000).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' })}`
        + (c.step && c.step_t0 ? ` · bước ${c.step}: ${warClockFmt(now - c.step_t0)}` : ''),
    };
  }
  if (!c.total_sec) return null;
  const many = (c.runs || 0) > 1;
  return {
    label: d.status === 'done' ? 'Ra phim sau' : 'Đã chạy', value: warClockFmt(c.total_sec),
    title: `Tổng thời gian máy chạy làm phim này: ${warClockFmt(c.total_sec)}` + (many ? ` (${c.runs} lần chạy, lần gần nhất ${warClockFmt(c.last_sec)})` : '')
      + ' — không tính lúc dừng / chờ bạn bấm',
  };
}
function warClockHtml(d) {
  const t = warClockText(d);
  if (!t) return '';
  return `<span class="w-clock ${warBusy(d) ? 'run' : ''}" id="wClock" title="${esc(t.title)}">${ic('clock')}<span><small>${esc(t.label)}</small><b>${t.value}</b></span></span>`;
}
function warClockStart(d) {
  clearInterval(W.clockTimer); W.clockTimer = null;
  if (!warBusy(d) || !d.clock?.running) return;
  W.clockTimer = setInterval(() => {
    const el = document.getElementById('wClock');
    if (!el || W.view !== 'film' || !W.data || W.data.id !== d.id) { clearInterval(W.clockTimer); W.clockTimer = null; return; }
    const t = warClockText(W.data); if (!t) return;
    el.title = t.title; el.querySelector('small').textContent = t.label; el.querySelector('b').textContent = t.value;
  }, 1000);
}
function warRenderStatus() {
  const d = W.data; const pct = d.status === 'done' ? 100 : Math.round(d.progress || 0);
  $('#wStatus').innerHTML = `<div class="w-status ${d.status === 'done' ? 'done' : d.status === 'error' ? 'error' : ''}"><div class="msg">${esc(d.message || '')}</div><b class="w-mut">${warBusy(d) || d.status === 'done' ? pct + '%' : ''}</b><div class="pbar"><i style="width:${warBusy(d) || d.status === 'done' ? pct : 0}%"></i></div></div>${d.stale && !warBusy(d) ? `<div class="w-stale">${ic('alert')}<span><b>File phim hoàn chỉnh là bản cũ.</b> Sau lần dựng trước đã có thay đổi (chọn bản ảnh / clip khác, quay lại, vẽ lại, ảnh tĩnh, tắt tiếng, hậu kỳ…) — file chưa có các thay đổi này.</span><button class="war-cta sm" data-wrun="render">${ic('film')}Dựng lại phim</button></div>` : ''}`;
  hydrateIcons($('#wStatus'));
}
function warRenderRail() {
  const d = W.data; const s = warStepState(d);
  $('#wRail').innerHTML = WAR_STEPS.map((x) => {
    const st = s[x.k]; const active = x.st.includes(d.status);
    const cls = active ? 'active' : st.done ? 'done' : st.p > 0 ? 'part' : '';
    return `<button type="button" class="${cls}" style="${st.p > 0 && !st.done ? `--p:${Math.round(st.p * 100)}%` : ''}" data-wstep="${x.k}" title="Chạy riêng bước ${esc(x.label)}"><b>${esc(x.label)}</b><small>${esc(active ? 'đang chạy…' : st.small)}</small></button>`;
  }).join('');
}
function warRenderTabs() {
  const d = W.data; const n = (d.shot_list || []).length;
  const cast = (d.characters || []).length + (d.locations || []).length + (d.props || []).length;
  const tabs = [['overview', 'Tổng quan', ''], ['shots', 'Cảnh', n], ['cast', 'Nhân vật & bối cảnh', cast], ['voice', 'Lời thuyết minh', (d.cue_list || []).length], ['post', 'Âm thanh & hậu kỳ', ''], ['settings', 'Nội dung & hình', '']];
  $('#wTabs').innerHTML = tabs.map(([k, l, c]) => `<button type="button" data-wtab="${k}" class="${W.tab === k ? 'on' : ''}">${esc(l)}${c !== '' ? `<b>${c}</b>` : ''}</button>`).join('');
}
function warRenderPane() {
  W.pendingPane = false;
  const pane = $('#wPane'); if (!pane) return;
  releaseMedia(pane);
  const fn = { overview: warPaneOverview, shots: warPaneShots, cast: warPaneCast, voice: warPaneVoice, post: warPanePost, settings: warPaneSettings }[W.tab] || warPaneShots;
  pane.innerHTML = fn(W.data);
  hydrateIcons(pane);
  lazyMedia(pane);
  if (W.tab === 'post' || W.tab === 'settings') warRenderFrame(W.data.settings, $('#wFrameFilm'), (W.data.shot_list || []).find((s) => s.image_url)?.image_url || '');
}

/* dải phim: cảnh ↔ sóng voice */
function warBuildTimeline() {
  const d = W.data;
  $('#wTl').innerHTML = `<div class="w-tl-head"><b>Dải phim khớp voice</b><span>Bấm vào cảnh hoặc bấm phát để xem hình nào chạy với câu nào.</span><span class="w-grow"></span>
    <label class="w-row" style="gap:6px" title="Phát đúng đoạn clip mà file phim dùng (cảnh ảnh tĩnh hiện ảnh)"><input type="checkbox" class="w-chk" id="wTlClip" ${W.clipMode ? 'checked' : ''}>Xem clip như trong phim</label>
    <button class="btn ghost xs" data-wzoom="-1" title="Thu nhỏ">−</button><button class="btn ghost xs" data-wzoom="1" title="Phóng to">+</button></div>
    <div class="w-tl-body"><div class="w-tl-preview" id="wTlPrev"><div class="cap" id="wTlCap"></div></div>
      <div class="w-strip-wrap" id="wStripWrap"><div class="w-strip" id="wStrip"><div class="rul" id="wRul"></div><div class="shots" id="wShotsTl"></div><canvas id="wTlWave"></canvas><div class="ph" id="wPh" style="left:0"></div></div></div></div>
    <div class="w-tl-foot"><audio id="wTlAudio" controls preload="metadata" src="${esc(d.voice_url || '')}"></audio><span id="wTlTime">0:00.0</span><span class="w-grow"></span><span>${ic('check')} vàng = ảnh / ảnh tĩnh · xanh = clip · đỏ = lỗi</span></div>`;
  hydrateIcons($('#wTl'));
  const audio = $('#wTlAudio');
  let raf = 0;
  const tick = () => { warPlayhead(audio.currentTime, true); if (!audio.paused) raf = requestAnimationFrame(tick); };
  audio.onplay = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(tick); const v = $('#wTlPrev video'); if (v) v.play().catch(() => {}); };
  audio.onpause = () => { cancelAnimationFrame(raf); const v = $('#wTlPrev video'); if (v) v.pause(); };
  audio.onseeked = () => warPlayhead(audio.currentTime, true);
  $('#wStrip').onclick = (e) => {
    const sh = e.target.closest('[data-wtl]');
    const rect = $('#wStrip').getBoundingClientRect();
    const t = sh ? +sh.dataset.start : (e.clientX - rect.left) / W.pps;
    audio.currentTime = Math.max(0, t + (sh ? 0.01 : 0));
    warPlayhead(audio.currentTime, false);
  };
  $('#wTlClip').onchange = (e) => { W.clipMode = e.target.checked; W.tlShot = null; warPlayhead(audio.currentTime, false); };
  if (d.voice_url) warPeaks(d.settings.voice, d.voice_url).then(() => warUpdateTimeline()).catch(() => {});
}
function warTotal(d) { const shots = d.shot_list || []; return Math.max(d.duration || 0, shots.length ? shots[shots.length - 1].end : 0, 1); }
function warUpdateTimeline() {
  const d = W.data; if (!d || !$('#wStrip')) return;
  const total = warTotal(d); const width = Math.max(600, Math.round(total * W.pps));
  const strip = $('#wStrip'); strip.style.width = width + 'px';
  const step = W.pps >= 20 ? 5 : W.pps >= 10 ? 10 : 30;
  let marks = ''; for (let t = 0; t <= total; t += step) marks += `<span style="left:${t * W.pps}px">${warDur(t)}</span>`;
  $('#wRul').innerHTML = marks;
  $('#wShotsTl').innerHTML = (d.shot_list || []).map((s) => {
    const w = Math.max(3, (s.end - s.start) * W.pps - 1);
    const cls = [s.clip_url && !s.still ? 'clip' : s.image_url ? 'img' : '', (s.error || s.clip_error) && !s.clip_url ? 'err' : '', s.kind === 'broll' ? 'broll' : '', W.tlShot === s.id ? 'on' : ''].join(' ');
    const bg = s.image_url && w > 22 ? `background-image:url('${esc(s.image_url)}');` : '';
    return `<div class="sh ${cls}" data-wtl="${s.id}" data-start="${s.start}" style="left:${s.start * W.pps}px;width:${w}px;${bg}" title="#${s.id} ${warT(s.start)}–${warT(s.end)}: ${esc(s.text || '(không lời)')}"><i>${s.id}</i><em></em></div>`;
  }).join('');
  const job = W.peaks.get(d.settings?.voice);
  if (job) job.then((wave) => warDrawWave($('#wTlWave'), wave, Math.min(width, Math.round(wave.duration * W.pps)), 40, '#8c8466')).catch(() => {});
  warPlayhead($('#wTlAudio')?.currentTime || 0, false);
}
function warPlayhead(t, follow) {
  const d = W.data; if (!d) return;
  const ph = $('#wPh'); if (ph) ph.style.left = (t * W.pps) + 'px';
  const tm = $('#wTlTime'); if (tm) tm.textContent = warT(t);
  if (follow) {
    const wrap = $('#wStripWrap'); const x = t * W.pps;
    if (wrap && (x < wrap.scrollLeft + 40 || x > wrap.scrollLeft + wrap.clientWidth - 60)) wrap.scrollLeft = Math.max(0, x - wrap.clientWidth * 0.3);
  }
  const shots = d.shot_list || [];
  const s = shots.find((x) => t >= x.start && t < x.end) || shots[shots.length - 1];
  if (!s || s.id === W.tlShot) return;
  W.tlShot = s.id;
  $$('#wShotsTl .sh').forEach((el) => el.classList.toggle('on', +el.dataset.wtl === s.id));
  const prev = $('#wTlPrev');
  if (prev) {
    prev.querySelector('video')?.remove();
    prev.style.backgroundImage = s.image_url ? `url('${s.image_url}')` : 'none';
    if (W.clipMode && s.clip_url && !s.still) {
      // 1.1.2: phát ĐÚNG đoạn clip mà file phim dùng (bỏ đoạn đầu clip_in, tốc độ clip_speed) — xem trước = phim thật
      const speed = Math.min(4, Math.max(0.25, +s.clip_speed || 1)); const from = +s.clip_in || 0;
      const v = document.createElement('video'); v.muted = true; v.playsInline = true; v.src = s.clip_url;
      v.onloadedmetadata = () => { try { v.playbackRate = speed; v.defaultPlaybackRate = speed; v.currentTime = Math.min(from + Math.max(0, t - s.start) * speed, (v.duration || 10) - 0.1); } catch { /* ignore */ } if (!$('#wTlAudio').paused) v.play().catch(() => {}); };
      prev.prepend(v);
    }
  }
  const cap = $('#wTlCap'); if (cap) cap.textContent = `#${s.id} · ${s.text || '(đoạn không lời)'}`;
  if (W.tab === 'voice') $$('.w-cue').forEach((el) => el.classList.toggle('now', +el.dataset.ws === s.id));
}

/* tab: tổng quan */
function warPaneOverview(d) {
  const shots = d.shot_list || []; const n = shots.length;
  const imgs = shots.filter((s) => s.image_url).length, clips = shots.filter((s) => s.clip_url).length;
  const cap = d.capacity || {};
  const a = d.asr || {};
  return `<div class="w-over"><div>
      ${d.video_url ? `<div class="w-player"><video controls preload="metadata" poster="${esc(d.thumb_url || '')}" src="${esc(d.video_url)}"></video></div>
        <div class="w-row" style="margin-top:10px"><button class="btn" data-wact="openvideo">${ic('external')}Mở file video</button><button class="btn" data-wact="folder">${ic('folder-open')}Mở thư mục phim</button>
          <a class="btn ghost" href="/api/war/${d.id}/file/srt" download>${ic('download')}Phụ đề .srt</a><a class="btn ghost" href="/api/war/${d.id}/file/script" download>${ic('download')}Kịch bản cảnh .txt</a><a class="btn ghost" href="/api/war/${d.id}/file/prompts" download>${ic('download')}Prompt .json</a></div>`
      : `<div class="w-player empty"><div>${ic('film')}<p>Phim chưa dựng. ${warBusy(d) ? 'Tool đang làm — có thể đóng cửa sổ này, tiến độ vẫn chạy.' : 'Bấm <b>Chạy tiếp</b> ở trên để làm tiếp phần còn thiếu.'}</p></div></div>`}
      ${d.summary_text ? `<div class="w-box" style="margin-top:14px"><h4>${esc(d.title || 'Tóm tắt')}</h4><p style="margin:0;line-height:1.6;color:var(--text-2)">${esc(d.summary_text)}</p></div>` : ''}
      <div class="w-box" style="margin-top:14px"><h4>Thời kỳ AI nhận ra từ voice</h4><p style="margin:0;line-height:1.6;color:var(--text-2)">${d.period ? esc(d.period) : 'Chưa phân tích — có sau bước Kịch bản cảnh.'}</p>
        ${(d.corrections || []).length ? `<p class="w-hint" style="margin:10px 0 4px">Đã sửa tên riêng nghe nhầm trong lời thuyết minh:</p><div class="w-fixes">${d.corrections.map((f) => `<span><s>${esc(f.from)}</s> → <b>${esc(f.to)}</b></span>`).join('')}</div>` : ''}
        <p class="w-hint" style="margin:10px 0 0">Sai thời kỳ? Ghi đúng vào <b>Ghi chú bối cảnh</b> (tab Nội dung &amp; hình) rồi chạy lại bước <b>Kịch bản cảnh</b>.</p></div>
    </div><div style="display:flex;flex-direction:column;gap:12px">
      <div class="w-stats"><div class="w-stat"><b>${n}</b><span>cảnh</span></div><div class="w-stat"><b>${imgs}/${n}</b><span>ảnh cảnh</span></div><div class="w-stat"><b>${clips}/${n}</b><span>clip động</span></div><div class="w-stat"><b>${d.refs_done || 0}/${d.refs_total || 0}</b><span>tham chiếu có ảnh</span></div></div>
      ${warQcBox(d)}
      <div class="w-box"><h4>Tài khoản Muse</h4><p class="w-hint" style="margin:0">${cap.accounts ? `${cap.accounts} tài khoản sẵn sàng · ${cap.slots} ảnh và ${cap.vid_slots} clip chạy cùng lúc` : 'Chưa có tài khoản nào sẵn sàng — vào tab <b>Tài khoản Muse</b> để thêm và đăng nhập.'}</p>
        ${(cap.vid_off || []).length ? `<p class="w-hint">${(cap.vid_off || []).slice(0, 4).map((x) => `${esc(x.name)}: ${esc(x.why)}`).join('<br>')}</p>` : ''}</div>
      <div class="w-box"><h4>Nghe voice</h4><p class="w-hint" style="margin:0">${a.engine ? `${a.engine === 'transducer' ? 'Mô hình tiếng Việt' : a.engine === 'whisper' ? 'Whisper đa ngữ' : a.engine === 'energy' ? 'Tách đoạn theo năng lượng' : 'Phụ đề SRT'} · ${(d.cue_list || []).length} câu${a.match != null ? ` · khớp kịch bản gốc ${Math.round(a.match * 100)}%` : ''}` : 'Chưa nghe voice.'}</p></div>
      <div class="w-box"><h4>Thư mục phim</h4><p class="w-hint" style="margin:0;word-break:break-all">${esc(d.out_dir || '—')}</p></div>
    </div></div>`;
}

/* 1.1: tổng kết kiểm tra chất lượng (tab Tổng quan) */
function warQcBox(d) {
  const shots = d.shot_list || [];
  const judged = shots.filter((s) => s.qc?.judged).length;
  const review = shots.filter((s) => s.review).length;
  const muted = shots.filter((s) => s.clip_mute).length;
  const still = shots.filter((s) => s.still).length;
  const ky = d.settings?.quality === 'ky';
  const parts = [judged ? `${judged} cảnh đã chấm chọn ảnh` : '', muted ? `${muted} clip có giọng người lẫn vào → đã tắt tiếng` : '', still ? `${still} cảnh dùng ảnh tĩnh (clip hỏng)` : ''].filter(Boolean);
  return `<div class="w-box"><h4>${ic(ky ? 'shield' : 'zap')} Kiểm tra chất lượng · ${ky ? 'Làm kỹ' : 'Làm nhanh'}</h4>
    <p class="w-hint" style="margin:0">${parts.length ? parts.join(' · ') : ky ? (d.settings?.auto_pick === false ? 'Mỗi cảnh vẽ nhiều bản, Tự duyệt đang tắt — bạn tự chọn bản ưng ý ở tab Cảnh.' : 'Mỗi cảnh vẽ nhiều bản, Muse xem và chọn bản đúng lời thuyết minh nhất — kết quả hiện ở đây sau bước Ảnh cảnh.') : 'Làm nhanh không chấm ảnh. Muốn tool tự chọn bản tốt nhất: đổi sang Làm kỹ ở tab Nội dung &amp; hình.'}</p>
    ${review ? `<button class="btn xs" style="margin-top:8px" data-wgoreview>${ic('alert')}Xem ${review} cảnh cần duyệt</button>` : judged ? '<p class="w-hint" style="margin:6px 0 0">Không có cảnh nào cần duyệt.</p>' : ''}</div>`;
}
const warScore = (v) => (v == null ? '' : (Math.round(v * 10) / 10).toString().replace('.', ','));

/* tab: cảnh */
function warShotVisible(s) {
  const f = W.shotFilter;
  if (f === 'review') return !!s.review;
  if (f === 'noimg') return !s.image_url;
  if (f === 'noclip') return !s.clip_url;
  if (f === 'err') return !!(s.error && !s.image_url) || !!(s.clip_error && !s.clip_url);
  if (f === 'sel') return W.sel.has(s.id);
  return true;
}
function warPaneShots(d) {
  const shots = d.shot_list || [];
  if (!shots.length) return `<div class="w-empty">${ic('mic')}<h3>Chưa có cảnh</h3><p>Bấm <b>Làm phim tự động</b> (hoặc bước <b>Nghe voice</b>) — tool nghe từng câu rồi chia cảnh theo voice.</p></div>`;
  const names = Object.fromEntries([...(d.characters || []), ...(d.locations || []), ...(d.props || [])].map((x) => [x.id, x.name]));
  const vis = shots.filter(warShotVisible);
  const cnt = { all: shots.length, review: shots.filter((s) => s.review).length, noimg: shots.filter((s) => !s.image_url).length, noclip: shots.filter((s) => !s.clip_url).length, err: shots.filter((s) => (s.error && !s.image_url) || (s.clip_error && !s.clip_url)).length, sel: W.sel.size };
  const busy = warBusy(d);
  const card = (s) => {
    const imgBusy = !s.image_url && ['queued', 'running'].includes(s.task_status);
    const clipBusy = s.image_url && !s.clip_url && ['queued', 'running'].includes(s.clip_status);
    return `<div class="w-shot ${W.sel.has(s.id) ? 'sel' : ''}" data-wshot="${s.id}">
      <div class="media" ${s.image_url ? `style="background-image:url('${esc(s.image_url)}')"` : ''}>
        ${s.clip_url ? `<video muted loop playsinline preload="none" data-src="${esc(s.clip_url)}" poster="${esc(s.image_url)}"></video>` : ''}
        <span class="num">#${s.id} · ${warT(s.start)}–${warT(s.end)}</span>
        <input type="checkbox" class="w-chk chk" data-wsel="${s.id}" ${W.sel.has(s.id) ? 'checked' : ''} aria-label="Chọn cảnh ${s.id}">
        ${imgBusy ? `<div class="busy">${s.task_status === 'running' ? 'Muse đang vẽ…' : 'Chờ vẽ…'}</div>` : clipBusy ? '' : ''}
        <div class="state">${s.review ? `<span class="w-pill err">${ic('alert')}cần duyệt</span>` : ''}${s.image_url ? (s.qc?.score != null ? `<span class="w-pill ${s.qc.score >= 6 ? 'ok' : 'warn'}" title="${esc(s.qc.issues || 'Đạt')}">ảnh ${warScore(s.qc.score)}</span>` : '<span class="w-pill ok">ảnh</span>') : s.error ? '<span class="w-pill err">ảnh lỗi</span>' : ''}${s.still ? '<span class="w-pill">ảnh tĩnh</span>' : s.clip_url ? (s.clip_qc?.score != null ? `<span class="w-pill ${s.clip_qc.score >= 6 ? 'ok' : 'warn'}" title="${esc(s.clip_qc.issues || 'Đạt')}">clip ${warScore(s.clip_qc.score)}</span>` : '<span class="w-pill ok">clip</span>') : clipBusy ? `<span class="w-pill run"><i class="w-dot"></i>${s.clip_status === 'running' ? 'đang quay' : 'chờ quay'}</span>` : s.clip_error ? '<span class="w-pill err">clip lỗi</span>' : s.image_url && s.picked ? '<span class="w-pill warn" title="Đã đổi ảnh — bấm Quay lại để có clip khớp ảnh mới">cần quay clip</span>' : ''}${s.clip_mute && s.clip_url && !s.still ? `<span class="w-pill warn" title="Giọng người Muse lẫn vào clip: ${esc(s.clip_speech || '')}">đã tắt tiếng clip</span>` : ''}${s.cands_busy ? `<span class="w-pill run"><i class="w-dot"></i>${s.cands_busy} bản đang chạy</span>` : ''}${s.modern ? '<span class="w-pill">ngày nay</span>' : ''}${s.fallback ? '<span class="w-pill warn">mô tả tạm</span>' : ''}</div></div>
      <div class="body"><div class="narr ${s.text ? '' : 'none'}">${esc(s.text || 'Đoạn không lời — cảnh chuyển')}</div>
        ${s.scene ? `<div class="scene" title="${esc(s.scene)}">${esc(s.scene)}</div>` : ''}
        ${(s.characters || []).length || s.location || (s.props || []).length ? `<div class="who">${[...(s.characters || []), s.location, ...(s.props || [])].filter(Boolean).map((x) => `<span>${esc(names[x] || x)}</span>`).join('')}</div>` : ''}
        ${!s.image_url && s.error ? `<div class="err">${esc(s.error)}</div>` : ''}${s.image_url && !s.clip_url && s.clip_error ? `<div class="err">${esc(s.clip_error)}</div>` : ''}
        ${s.review && (s.qc?.issues || s.clip_qc?.issues) ? `<div class="qc">${ic('alert')}${esc([s.qc?.issues, s.clip_qc?.issues].filter(Boolean).join(' · '))}</div>` : ''}
        ${warCands(s, 'cands', 'wpick', 'ảnh')}${warCands(s, 'clip_cands', 'wcpick', 'clip')}
        <div class="foot"><button class="btn xs" data-wshotedit="${s.id}">${ic('pencil')}Sửa</button>${s.scene ? `<button class="btn xs" data-wone="reimage|${s.id}" ${busy ? 'disabled' : ''} title="Vẽ lại ảnh cảnh này (Làm kỹ: vẽ nhiều bản rồi chấm chọn)">${ic('image')}Vẽ lại</button>` : ''}${s.image_url ? `<button class="btn xs" data-wone="reclip|${s.id}" ${busy ? 'disabled' : ''} title="Quay lại clip từ ảnh đang chọn">${ic('video')}Quay lại</button>` : ''}
          ${s.image_url ? `<button class="btn xs ghost" data-wtoggle="still|${s.id}" title="${s.still ? 'Dùng lại clip động' : 'Dùng ảnh tĩnh (máy quay trôi nhẹ) thay cho clip'}">${ic(s.still ? 'video' : 'image')}${s.still ? 'Dùng clip' : 'Ảnh tĩnh'}</button>` : ''}${s.clip_url && !s.still ? `<button class="btn xs ghost" data-wtoggle="clip_mute|${s.id}" title="${s.clip_mute ? 'Bật lại tiếng động của clip' : 'Tắt tiếng clip (giữ hình)'}">${ic(s.clip_mute ? 'music' : 'x')}${s.clip_mute ? 'Bật tiếng' : 'Tắt tiếng'}</button>` : ''}</div></div></div>`;
  };
  return `<div class="w-shotbar"><div class="w-kinds">${[['all', 'Tất cả'], ['review', 'Cần duyệt'], ['noimg', 'Thiếu ảnh'], ['noclip', 'Thiếu clip'], ['err', 'Lỗi'], ['sel', 'Đã chọn']].map(([k, l]) => `<button type="button" data-wsf="${k}" class="${W.shotFilter === k ? 'on' : ''}">${l}<b>${cnt[k]}</b></button>`).join('')}</div>
    <span class="w-grow"></span><button class="btn ghost xs" data-wselall>${ic('check')}Chọn cả trang</button>
    ${W.sel.size ? `<button class="btn ghost xs" data-wselnone>${ic('x')}Bỏ chọn</button><button class="btn xs" data-wselrun="redo" ${busy ? 'disabled' : ''}>${ic('rotate')}Vẽ lại ảnh + clip (${W.sel.size})</button><button class="btn xs" data-wselrun="reimage" ${busy ? 'disabled' : ''}>${ic('image')}Chỉ vẽ lại ảnh</button><button class="btn xs" data-wselrun="clips" ${busy ? 'disabled' : ''}>${ic('video')}Quay lại clip</button><button class="btn xs" data-wselrun="fixredo" ${busy ? 'disabled' : ''}>${ic('wand')}AI viết lại prompt</button>` : ''}</div>
    ${vis.length ? `<div class="w-shots">${vis.slice(0, 400).map(card).join('')}</div>` : '<p class="w-hint">Không có cảnh nào trong mục này.</p>'}`;
}
function warCands(s, key, attr, what) {
  const list = (s[key] || []).filter((c) => c.url);
  if (list.length < 2) return '';
  return `<div class="w-cands" aria-label="Các bản ${what}"><small>${list.length} bản ${what} — bấm để chọn${what === 'ảnh' && list.some((c) => c.clip) ? ` · ${ic('video')} = đã có clip` : ''}</small><div>${list.map((c, i) => `<button type="button" class="w-cand ${c.on ? 'on' : ''}" data-${attr}="${s.id}|${i}" ${what === 'ảnh' ? `style="background-image:url('${esc(c.url)}')"` : ''} title="Bản ${i + 1}${c.score != null ? ` · ${warScore(c.score)}/10` : ''}${c.clip === 'done' ? ' · đã có clip (đổi qua bản khác rồi quay lại vẫn giữ)' : c.clip === 'run' ? ' · đang quay clip' : ''}${c.note ? ` — ${esc(c.note)}` : ''}${c.speech ? ` · có giọng: ${esc(c.speech)}` : ''}">${what === 'clip' ? `<video muted loop playsinline preload="none" data-src="${esc(c.url)}" poster="${esc(s.image_url || '')}"></video>` : ''}<i>${i + 1}</i>${c.clip ? `<b class="${c.clip}" aria-label="${c.clip === 'run' ? 'đang quay clip' : 'đã có clip'}">${ic('video')}</b>` : ''}${c.score != null ? `<em class="${c.score >= 6 ? 'ok' : ''}">${warScore(c.score)}</em>` : ''}</button>`).join('')}</div></div>`;
}
function warShotModal(id) {
  const d = W.data; const s = (d.shot_list || []).find((x) => x.id === id); if (!s) return;
  const checks = (list, sel, key) => list.length ? `<div class="w-opts" style="grid-template-columns:repeat(auto-fill,minmax(140px,1fr))">${list.map((x) => `<label class="w-opt ${sel.includes(x.id) ? 'on' : ''}" style="display:flex;gap:8px;align-items:center"><input type="checkbox" class="w-chk" data-wsm="${key}" value="${esc(x.id)}" ${sel.includes(x.id) ? 'checked' : ''}><span>${esc(x.name)}</span></label>`).join('')}</div>` : '<small class="w-mut">Chưa có</small>';
  const body = `<p class="w-hint" style="margin:0 0 14px">#${s.id} · ${warT(s.start)}–${warT(s.end)} · <b>${esc(s.text || 'đoạn không lời')}</b></p>
    <label class="w-field"><span>Hình ảnh của cảnh <em>(tiếng Anh, AI vẽ theo mô tả này)</em></span><textarea class="input" id="wsmScene" rows="5">${esc(s.scene || '')}</textarea></label>
    <div class="w-grid2" style="margin-top:10px"><label class="w-field"><span>Chuyển động trong clip</span><textarea class="input" id="wsmMotion" rows="3">${esc(s.motion || '')}</textarea></label>
      <label class="w-field"><span>Tiếng động của clip</span><textarea class="input" id="wsmSfx" rows="3" placeholder="distant artillery, rain on leaves">${esc(s.sfx || '')}</textarea></label></div>
    <div class="w-field" style="margin-top:10px"><span>Nhân vật / đơn vị trong cảnh <em>(tối đa 3)</em></span>${checks(d.characters || [], s.characters || [], 'characters')}</div>
    <div class="w-grid2" style="margin-top:10px"><label class="w-field"><span>Bối cảnh</span><select class="input select" id="wsmLoc"><option value="">— không —</option>${(d.locations || []).map((x) => `<option value="${esc(x.id)}" ${s.location === x.id ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label>
      <div class="w-field"><span>Khí tài</span>${checks(d.props || [], s.props || [], 'props')}</div></div>`;
  const read = (bg) => ({ id, scene: $('#wsmScene', bg).value, motion: $('#wsmMotion', bg).value, sfx: $('#wsmSfx', bg).value, location: $('#wsmLoc', bg).value,
    characters: $$('[data-wsm="characters"]:checked', bg).map((x) => x.value), props: $$('[data-wsm="props"]:checked', bg).map((x) => x.value) });
  openModal({
    title: `Sửa cảnh #${id}`, icon: 'pencil', wide: true, body,
    foot: [{ label: 'Huỷ', cls: 'ghost' },
      { label: 'Lưu', icon: 'check', onClick: async (bg) => { W.data = await api('POST', `/api/war/${d.id}/shot`, read(bg)); warRenderFilm(); toast('Đã lưu cảnh', 'success'); } },
      { label: 'Lưu + vẽ lại ảnh và clip', cls: 'primary', icon: 'rotate', onClick: async (bg) => { await api('POST', `/api/war/${d.id}/shot`, read(bg)); await warRun('redo', [id]); } }],
    onOpen: (bg) => { $$('label.w-opt input', bg).forEach((c) => { c.onchange = () => c.closest('.w-opt').classList.toggle('on', c.checked); }); },
  });
}

/* tab: nhân vật & bối cảnh */
function warPaneCast(d) {
  const group = (key, title, hint, kindLabel) => {
    const items = d[key] || [];
    return `<div class="w-cast-group"><div class="w-row"><h3>${esc(title)}</h3><span class="w-mut">${esc(hint)}</span><span class="w-grow"></span><button class="btn xs" data-witemnew="${key}">${ic('plus')}Thêm ${esc(kindLabel)}</button></div>
      ${items.length ? `<div class="w-casts">${items.map((x) => `<div class="w-cast"><div class="im" data-witemimg="${key}|${esc(x.id)}" title="Bấm để tải ảnh của bạn" ${x.ref_url ? `style="background-image:url('${esc(x.ref_url)}')"` : ''}>${x.ref_url ? '' : (['queued', 'running'].includes(x.ref_status) ? `<span class="w-pill run" style="position:absolute;left:6px;bottom:6px"><i class="w-dot"></i>đang vẽ</span>` : ic(key === 'locations' ? 'map' : key === 'props' ? 'target' : x.kind === 'group' ? 'users' : 'user'))}</div>
        <div class="tx"><div class="w-row" style="gap:6px"><b>${esc(x.name)}</b>${x.locked ? '<span class="w-pill ok" title="Ảnh / mô tả của bạn — AI không vẽ lại">của bạn</span>' : ''}${x.kind === 'group' ? '<span class="w-pill">đơn vị</span>' : ''}</div>
          <small title="${esc(x.look || '')}">${esc(x.look || x.role || 'Chưa có mô tả')}</small><small>${x.uses || 0} cảnh${x.faction ? ' · ' + esc(x.faction) : ''}</small>
          <div class="w-row"><button class="btn xs" data-witemedit="${key}|${esc(x.id)}">${ic('pencil')}Sửa</button><button class="btn xs ghost" data-witemlib="${key}|${esc(x.id)}" title="Lưu vào Kho tham chiếu để dùng cho phim sau">${ic('download')}Lưu vào kho</button></div></div></div>`).join('')}</div>`
        : `<p class="w-hint">Chưa có — sau bước Kịch bản cảnh, AI tự liệt kê từ lời thuyết minh.</p>`}</div>`;
  };
  return `<p class="w-hint" style="margin-top:0">Ảnh ở đây được đính kèm vào mọi cảnh có mục đó. Bấm vào ảnh để thay bằng ảnh của bạn; mục chưa có ảnh sẽ được AI vẽ ở bước <b>Tham chiếu</b>. Đổi ảnh sau khi đã vẽ cảnh → chọn các cảnh liên quan ở tab Cảnh và bấm <b>Vẽ lại ảnh + clip</b>.</p>
    ${group('characters', 'Nhân vật và đơn vị', 'người có tên, quân phục từng phe', 'nhân vật')}${group('locations', 'Bối cảnh', 'trận địa, làng, công sự', 'bối cảnh')}${group('props', 'Khí tài', 'xe tăng, trực thăng, vũ khí', 'khí tài')}`;
}
function warItemModal(key, id, isNew = false) {
  const d = W.data; const x = isNew ? { id: '', name: '', look: '', aliases: [], role: '', faction: '', kind: 'person' } : (d[key] || []).find((y) => y.id === id);
  if (!x) return;
  const body = `${key === 'characters' ? `<div class="w-field"><span>Loại</span><div class="w-opts" style="grid-template-columns:1fr 1fr">${[['person', 'Một người có tên'], ['group', 'Đơn vị / nhóm (quân phục)']].map(([k, l]) => `<button type="button" class="w-opt ${x.kind === k ? 'on' : ''}" data-wikind="${k}"><b>${l}</b></button>`).join('')}</div></div>` : ''}
    <div class="w-grid2" style="margin-top:10px"><label class="w-field"><span>Tên</span><input class="input" id="wiName" value="${esc(x.name)}"></label><label class="w-field"><span>Tên gọi khác</span><input class="input" id="wiAliases" value="${esc((x.aliases || []).join(', '))}"></label></div>
    ${key === 'characters' ? `<div class="w-grid2" style="margin-top:10px"><label class="w-field"><span>Vai trò</span><input class="input" id="wiRole" value="${esc(x.role || '')}"></label><label class="w-field"><span>Phe</span><input class="input" id="wiFaction" value="${esc(x.faction || '')}"></label></div>` : ''}
    <label class="w-field" style="margin-top:10px"><span>Mô tả hình dáng cố định <em>(lặp lại trong mọi cảnh)</em></span><textarea class="input" id="wiLook" rows="5">${esc(x.look || '')}</textarea></label>`;
  let kind = x.kind || 'person';
  openModal({
    title: isNew ? 'Thêm mục' : `Sửa: ${x.name}`, icon: 'pencil', wide: true, body,
    foot: [...(!isNew ? [{ label: 'Xoá khỏi phim', cls: 'danger', icon: 'trash', onClick: async () => { if (!await confirmDialog(`Xoá <b>${esc(x.name)}</b> khỏi phim? Các cảnh đang dùng sẽ bỏ mục này.`, { danger: true, ok: 'Xoá' })) return false; W.data = await api('POST', `/api/war/${d.id}/item`, { kind: key, id: x.id, remove: true }); warRenderFilm(); } }] : []),
      ...(!isNew && x.ref_url ? [{ label: 'Bỏ ảnh', cls: 'ghost', icon: 'x', onClick: async () => { W.data = await api('POST', `/api/war/${d.id}/item`, { kind: key, id: x.id, ref: '' }); warRenderFilm(); } }] : []),
      { label: 'Huỷ', cls: 'ghost' },
      { label: 'Lưu', cls: 'primary', icon: 'check', onClick: async (bg) => {
        const data = { kind: key, id: x.id, new: isNew, name: $('#wiName', bg).value, aliases: $('#wiAliases', bg).value, look: $('#wiLook', bg).value };
        if (key === 'characters') Object.assign(data, { role: $('#wiRole', bg).value, faction: $('#wiFaction', bg).value, char_kind: kind });
        if (!data.name.trim()) { toast('Nhập tên', 'warn'); return false; }
        W.data = await api('POST', `/api/war/${d.id}/item`, data);
        warRenderFilm(); toast('Đã lưu', 'success');
      } }],
    onOpen: (bg) => { $$('[data-wikind]', bg).forEach((b) => { b.onclick = () => { kind = b.dataset.wikind; $$('[data-wikind]', bg).forEach((y) => y.classList.toggle('on', y === b)); }; }); },
  });
}

/* tab: lời thuyết minh */
function warPaneVoice(d) {
  const cues = d.cue_list || []; const shots = d.shot_list || [];
  const shotOf = (c) => shots.find((s) => s.cue_from && c.i >= s.cue_from && c.i <= s.cue_to)?.id || '';
  return `<div class="w-over"><div>${cues.length ? `<div class="w-cues">${cues.map((c) => `<div class="w-cue" data-wcue="${c.start}" data-ws="${shotOf(c)}"><time>${warT(c.start)}</time><span>${esc(c.text)}</span></div>`).join('')}</div>`
      : `<div class="w-empty">${ic('mic')}<h3>Chưa nghe voice</h3><p>Bấm bước <b>Nghe voice</b> ở trên.</p></div>`}</div>
    <div style="display:flex;flex-direction:column;gap:12px">
      <div class="w-box"><h4>File voice</h4><p class="w-hint" style="margin:0 0 8px">${esc(d.voice_name || '')} — ${warDur(d.duration)}</p>
        <div class="w-row"><button class="btn xs" data-wvoice="replace">${ic('upload')}Thay file voice</button><button class="btn xs" data-wstep="asr">${ic('rotate')}Nghe lại voice</button></div>
        <p class="w-hint">Nghe lại voice sẽ chia cảnh lại từ đầu (cảnh đã vẽ không dùng lại được nếu mốc thay đổi).</p></div>
      <div class="w-box"><h4>Kịch bản gốc</h4><p class="w-hint" style="margin:0 0 8px">${d.script_len ? `Đã có ${d.script_len.toLocaleString('vi-VN')} ký tự — chữ trong phụ đề lấy từ kịch bản, mốc lấy từ voice.` : 'Chưa có. Dán kịch bản để chữ đúng chính tả và tên riêng (không bắt buộc).'}</p>
        <button class="btn xs" data-wscript>${ic('pencil')}${d.script_len ? 'Sửa kịch bản gốc' : 'Dán kịch bản gốc'}</button></div>
      <div class="w-box"><h4>Tải về</h4><div class="w-row"><a class="btn xs ghost" href="/api/war/${d.id}/file/srt" download>${ic('download')}Phụ đề .srt</a><a class="btn xs ghost" href="/api/war/${d.id}/file/script" download>${ic('download')}Kịch bản cảnh</a></div></div>
    </div></div>`;
}

/* tab: hậu kỳ + cài đặt khác */
function warPanePost(d) {
  return `<div class="w-new" style="max-width:none"><div class="w-steps"><section class="w-sec" data-wscope="film">${warPostForm(d.settings, 'film')}
    <div class="w-row" style="margin-top:14px"><span class="w-mut">Đổi xong bấm dựng lại — không tốn lượt Muse.</span><span class="w-grow"></span><button class="war-cta sm" data-wrun="render" ${warBusy(d) || !(d.shot_list || []).some((s) => s.image_url) ? 'disabled' : ''}>${ic('film')}Dựng lại phim</button></div></section></div>
    <aside class="w-aside"><div id="wFrameFilm"></div></aside></div>`;
}
function warPaneSettings(d) {
  const o = W.opts || {}; const st = d.settings;
  const opt = (k, v, label, sub = '') => `<button type="button" class="w-opt ${String(st[k]) === String(v) ? 'on' : ''}" data-wk="${k}" data-wv="${esc(v)}"><b>${esc(label)}</b>${sub ? `<small>${esc(sub)}</small>` : ''}</button>`;
  return `<div class="w-new" style="max-width:none"><div class="w-steps"><section class="w-sec" data-wscope="film">
    <div class="w-field"><span>Làm nhanh hay làm kỹ <em>(áp dụng cho cảnh vẽ / quay từ giờ)</em></span>${warQualityForm(st)}</div>
    <p class="w-hint" style="margin:16px 0 0">Đổi bối cảnh / phong cách sau khi đã vẽ thì cần bấm bước <b>Kịch bản cảnh</b> (phân tích lại) và vẽ lại các cảnh.</p>
    <div class="w-grid2" style="margin-top:12px"><label class="w-field"><span>Ghi chú bối cảnh <em>(AI tự nhận thời kỳ — ghi thêm nếu muốn chắc)</em></span><input class="input" data-wk="era_text" value="${esc(st.era_text || '')}"></label>
      <label class="w-field"><span>Ghi chú cho AI</span><input class="input" data-wk="notes" value="${esc(st.notes || '')}"></label></div>
    <div class="w-field" style="margin-top:12px"><span>Phong cách hình</span><div class="w-opts">${(o.styles || []).map((s) => `<button type="button" class="w-opt w-style ${st.style === s.id ? 'on' : ''}" data-wk="style" data-wv="${s.id}"><div class="sw sw-${s.id}"></div><span>${esc(s.label)}</span></button>`).join('')}<button type="button" class="w-opt w-style ${st.style === 'custom' ? 'on' : ''}" data-wk="style" data-wv="custom"><div class="sw sw-custom"></div><span>Tự mô tả</span></button></div></div>
    <label class="w-field" style="margin-top:10px"><span>Bổ sung / tự mô tả phong cách</span><textarea class="input" data-wk="style_text" rows="2">${esc(st.style_text || '')}</textarea></label>
    <div class="w-grid2" style="margin-top:12px"><div class="w-field"><span>Mức độ cảnh chiến đấu</span><div class="w-opts">${(o.combat || []).map((c) => opt('combat', c.id, c.label.split(' (')[0])).join('')}</div></div>
      <div class="w-field"><span>Khung hình <em>(đổi sau khi vẽ thì phải vẽ lại)</em></span><div class="w-opts">${['16:9', '9:16', '1:1'].map((r) => opt('ratio', r, r)).join('')}</div></div></div>
    <div class="w-field" style="margin-top:12px"><span>Nhịp đổi cảnh <em>(chỉ đổi được trước khi phân tích)</em></span><div class="w-opts">${(o.paces || []).map((p) => opt('pace', p.id, p.label.split(' (')[0], (p.label.match(/\((.*)\)/) || [])[1] || '')).join('')}</div></div>
  </section></div><aside class="w-aside"><div id="wFrameFilm"></div></aside></div>`;
}

/* ------------------------------------------------------------------ chạy */
async function warRun(action, only = null) {
  const d = W.data; if (!d) return;
  try {
    await api('POST', `/api/war/${d.id}/run`, { action, only: only || [] });
    toast({ continue: 'Đã bắt đầu — tool làm tiếp phần còn thiếu', render: 'Đang dựng phim…', redo: `Đang làm lại ${only?.length || 0} cảnh`, reimage: `Đang vẽ lại ${only?.length || 0} cảnh`, reclip: `Đang quay lại ${only?.length || 0} clip`, clips: `Đang quay lại ${only?.length || 'các'} clip`, asr: 'Đang nghe voice…', plan: 'Muse đang phân tích kịch bản…', music_redo: 'Muse đang tạo nhạc nền…' }[action] || 'Đã bắt đầu', 'success');
    W.sel.clear();
    warOpen(d.id, true);
  } catch (e) { toast(e.message, 'error', 6000); }
}
async function warSaveSetting(patch) {
  const d = W.data; if (!d) return;
  try { W.data = await api('POST', `/api/war/${d.id}/settings`, patch); warRenderHead(); warRenderFrame(W.data.settings, $('#wFrameFilm'), (W.data.shot_list || []).find((s) => s.image_url)?.image_url || ''); }
  catch (e) { toast(e.message, 'error', 6000); warOpen(d.id, true); }
}
const warSaveSettingSoon = (() => { let t, acc = {}; return (patch) => { Object.assign(acc, patch); clearTimeout(t); t = setTimeout(() => { const p = acc; acc = {}; warSaveSetting(p); }, 500); }; })();

/* ------------------------------------------------------------------ hàng loạt */
function warBulkModal() {
  if (!W.opts) return;
  const files = [];
  const body = `<p class="w-hint" style="margin-top:0">Mỗi file voice thành 1 phim, dùng chung cài đặt + ảnh tham chiếu đang chọn ở trang Phim mới (${W.libSel.size} mục). Tool làm lần lượt trong hàng chờ.</p>
    <div class="w-drop" id="wbDrop" tabindex="0" role="button">${ic('upload-cloud')}<b>Chọn nhiều file voice</b><small>tối đa 100 file</small></div><div id="wbList" style="margin-top:10px"></div>`;
  openModal({
    title: 'Làm nhiều phim một lần', icon: 'layers', wide: true, body,
    foot: [{ label: 'Huỷ', cls: 'ghost' }, { label: 'Tạo và xếp hàng chờ', cls: 'primary', icon: 'list-plus', onClick: async () => {
      const ok = files.filter((f) => f.up);
      if (!ok.length) { toast('Chưa có file voice nào tải xong', 'warn'); return false; }
      const r = await api('POST', '/api/war/bulk', { voices: ok.map((f) => ({ file: f.up.file, name: f.up.name })), settings: W.draft, lib_ids: [...W.libSel] });
      toast(`Đã tạo ${r.created.length} phim và xếp hàng chờ`, 'success', 5000); warSaveDraft(); warLoad(true); warLoadQueue();
    } }],
    onOpen: (bg) => {
      const draw = () => { $('#wbList', bg).innerHTML = files.map((f) => `<div class="w-row" style="padding:5px 0;border-bottom:1px solid var(--line)">${ic('mic')}<span class="w-grow">${esc(f.file.name)}</span>${f.up ? `<span class="w-pill ok">${warDur(f.up.duration)}</span>` : f.err ? `<span class="w-pill err">${esc(f.err)}</span>` : `<span class="w-pill run">${Math.round((f.p || 0) * 100)}%</span>`}</div>`).join(''); hydrateIcons($('#wbList', bg)); };
      $('#wbDrop', bg).onclick = async () => {
        const picked = await warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac', true);
        for (const f of picked.slice(0, 100 - files.length)) files.push({ file: f });
        draw();
        for (const f of files.filter((x) => !x.up && !x.err && !x.busy)) {
          f.busy = true;
          try { f.up = await warUpload(`/api/war/audio?kind=voice&name=${encodeURIComponent(f.file.name)}`, f.file, (p) => { f.p = p; draw(); }); } catch (e) { f.err = e.message; }
          draw();
        }
      };
    },
  });
}

/* ------------------------------------------------------------------ sự kiện */
function bindWar() {
  $('#warNew').onclick = () => { if (!W.opts) return warLoad(); warRenderNew(); };
  $('#warBulk').onclick = () => (W.opts ? warBulkModal() : warLoad().then(warBulkModal));
  $('#warList').addEventListener('click', (e) => { const f = e.target.closest('[data-wfilm]'); if (f) { W.tab = W.tab || 'shots'; warOpen(+f.dataset.wfilm); } });
  $('#warQueue').addEventListener('click', async (e) => { const b = e.target.closest('[data-wq]'); if (!b) return; try { W.queue = await api('POST', '/api/queue/war', { action: b.dataset.wq }); warRenderQueue(); } catch (err) { toast(err.message, 'error'); } });

  const main = $('#warMain');
  main.addEventListener('click', async (e) => {
    const t = e.target;
    // ---- phim mới
    if (t.closest('#wDrop')) { const [f] = await warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac,.opus'); if (f) warTakeVoice(f); return; }
    if (t.closest('#wVoiceChange')) { W.voice = null; W.voiceFile = null; warRenderVoice(); warRenderEst(); warRenderFrame(); return; }
    if (t.closest('#wStart')) return warCreate('start');
    if (t.closest('#wQueue')) return warCreate('queue');
    if (t.closest('#wCreate')) return warCreate('create');
    if (t.closest('#wAddRef') || t.closest('[data-wrefadd]')) { await warLibModal(); return; }
    if (t.closest('#wSrtBtn')) { const [f] = await warPick('.srt,.vtt'); if (f) { W.srt = await f.text(); W.srtName = f.name; W.draft.script = $('#wScript')?.value || ''; warRenderNew(); toast('Đã nhập phụ đề — tool dùng mốc thời gian của file này', 'success'); } return; }
    if (t.closest('#wSrtClear')) { W.srt = ''; W.srtName = ''; W.draft.script = $('#wScript')?.value || ''; warRenderNew(); return; }
    const asrb = t.closest('[data-wasr]');
    if (asrb) { asrb.disabled = true; try { const r = await api('POST', '/api/war/asr', { model: asrb.dataset.wasr }); W.asrJobs = r.jobs || {}; $('#wAsrLine').innerHTML = warAsrLine(); } catch (err) { toast(err.message, 'error'); } return; }
    const nk = t.closest('[data-wnk]'); if (nk) { W.newKind = nk.dataset.wnk; warRenderRefs(); return; }
    if (t.closest('[data-wrefclear]')) { W.libSel.clear(); warSaveDraft(); warRenderRefs(); warRenderFrame(); warRenderEst(); return; }
    const rs = t.closest('[data-wrefsel]');
    if (rs) { const id = +rs.dataset.wrefsel; if (W.libSel.has(id)) W.libSel.delete(id); else W.libSel.add(id); warSaveDraft(); warRenderRefs(); warRenderFrame(); warRenderEst(); return; }
    // nút lựa chọn dạng thẻ (dùng cho cả phim mới và phim đang mở)
    const ob = t.closest('[data-wk][data-wv]');
    if (ob) {
      const k = ob.dataset.wk; let v = ob.dataset.wv;
      if (/^\d+(\.\d+)?$/.test(v) && !['ratio'].includes(k)) v = +v;
      if (W.view === 'new') { W.draft[k] = v; if (k === 'quality') { $('#wQuality').innerHTML = warQualityForm(W.draft); hydrateIcons($('#wQuality')); warRenderEst(); } else if (k === 'subtitles' || k === 'sub_scale' || k === 'subtitle_style') { $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); warRenderFrame(); } else if (k === 'music_mode' || k === 'style') warRenderNew(); else { ob.parentElement.querySelectorAll('[data-wk]').forEach((x) => x.classList.toggle('on', x === ob)); warRenderFrame(); warRenderEst(); } warSaveDraft(); }
      else { ob.parentElement.querySelectorAll('[data-wk]').forEach((x) => x.classList.toggle('on', x === ob)); await warSaveSetting({ [k]: k === 'subtitles' ? !!v : v }); if (['music_mode', 'quality', 'subtitles', 'sub_scale', 'subtitle_style'].includes(k)) warRenderPane(); }
      return;
    }
    const mu = t.closest('[data-wmusic]');
    if (mu) {
      const [f] = await warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac'); if (!f) return;
      try {
        if (mu.dataset.wmusic === 'new') { const r = await warUpload(`/api/war/audio?kind=music&name=${encodeURIComponent(f.name)}`, f); Object.assign(W.draft, { music: r.file, music_name: r.name, music_mode: 'upload' }); warRenderNew(); }
        else { W.data = await warUpload(`/api/war/${W.data.id}/audio?kind=music&name=${encodeURIComponent(f.name)}`, f); warRenderFilm(); }
        toast('Đã gắn nhạc nền', 'success');
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const lg = t.closest('[data-wlogo]');
    if (lg) {
      const [f] = await warPick('image/png,image/*'); if (!f) return;
      try {
        const r = await warUploadImage(f);
        if (lg.dataset.wlogo === 'new') { W.draft.logo = r.file; W.logoUrl = r.url; warSaveDraft(); $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); warRenderFrame(); }
        else await warSaveSetting({ logo: r.file }), warRenderPane();
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const lgd = t.closest('[data-wlogodel]');
    if (lgd) { if (lgd.dataset.wlogodel === 'new') { W.draft.logo = ''; W.logoUrl = ''; warSaveDraft(); $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); warRenderFrame(); } else { await warSaveSetting({ logo: '' }); warRenderPane(); } return; }
    // ---- phim đang mở
    const run = t.closest('[data-wrun]');
    if (run) { run.disabled = true; await warRun(run.dataset.wrun); run.disabled = false; return; }
    const step = t.closest('[data-wstep]');
    if (step) {
      const k = step.dataset.wstep; const d = W.data; if (!d) return;
      if (warBusy(d)) return toast('Phim đang chạy — bấm Dừng trước khi chạy riêng 1 bước', 'warn');
      const label = WAR_STEPS.find((x) => x.k === k)?.label || k;
      const warn = k === 'asr' && (d.shot_list || []).some((s) => s.scene) ? '<br><br><b>Lưu ý:</b> nghe lại voice sẽ chia cảnh lại từ đầu, kịch bản cảnh và ảnh đã vẽ không còn khớp.' : k === 'plan' && (d.shot_list || []).some((s) => s.image_url) ? '<br><br>Phân tích lại chỉ viết các cảnh chưa có mô tả; muốn viết lại cảnh nào hãy sửa ở tab Cảnh.' : '';
      if (await confirmDialog(`Chạy riêng bước <b>${esc(label)}</b>?${warn}`, { ok: 'Chạy' })) warRun(k);
      return;
    }
    const act = t.closest('[data-wact]');
    if (act) {
      const d = W.data; const a = act.dataset.wact;
      if (a === 'stop') { try { await api('POST', `/api/war/${d.id}/stop`); toast('Đã dừng', 'info'); warOpen(d.id, true); } catch (err) { toast(err.message, 'error'); } }
      // thư mục phim: mở theo mã dự án (server chỉ cho mở đường dẫn file ảnh/video, không nhận đường dẫn thư mục)
      if (a === 'folder') { try { await api('POST', '/api/open', { project: d.project_id }); } catch (err) { toast(err.message, 'error'); } }
      if (a === 'openvideo' && d.video_path) openPath(d.video_path, true);
      if (a === 'delete' && await confirmDialog(`Xoá phim <b>${esc(d.name)}</b> khỏi danh sách? (File video, ảnh, clip trong thư mục phim vẫn giữ.)`, { danger: true, ok: 'Xoá' })) {
        try { await api('DELETE', `/api/war/${d.id}`); W.list = W.list.filter((x) => x.id !== d.id); toast('Đã xoá phim', 'success'); warRenderNew(); } catch (err) { toast(err.message, 'error'); }
      }
      return;
    }
    const tab = t.closest('[data-wtab]'); if (tab) { W.tab = tab.dataset.wtab; warRenderTabs(); warRenderPane(); return; }
    const zoom = t.closest('[data-wzoom]'); if (zoom) { const z = [4, 6, 9, 12, 18, 26, 40]; const i = Math.max(0, Math.min(z.length - 1, z.indexOf(W.pps) + +zoom.dataset.wzoom)); W.pps = z[i] || 12; warUpdateTimeline(); return; }
    const sf = t.closest('[data-wsf]'); if (sf) { W.shotFilter = sf.dataset.wsf; warRenderPane(); return; }
    if (t.closest('[data-wselall]')) { (W.data.shot_list || []).filter(warShotVisible).forEach((s) => W.sel.add(s.id)); warRenderPane(); return; }
    if (t.closest('[data-wselnone]')) { W.sel.clear(); warRenderPane(); return; }
    const sr = t.closest('[data-wselrun]');
    if (sr) { const ids = [...W.sel]; const a = sr.dataset.wselrun; const label = { redo: 'vẽ lại ảnh và quay lại clip', reimage: 'vẽ lại ảnh (clip cũ sẽ bỏ)', clips: 'quay lại clip', fixredo: 'nhờ AI viết lại prompt rồi vẽ lại' }[a]; if (await confirmDialog(`${label[0].toUpperCase() + label.slice(1)} cho <b>${ids.length}</b> cảnh đã chọn?`, { ok: 'Làm lại' })) warRun(a, ids); return; }
    const chk = t.closest('[data-wsel]');
    if (chk) { const id = +chk.dataset.wsel; if (chk.checked) W.sel.add(id); else W.sel.delete(id); chk.closest('.w-shot')?.classList.toggle('sel', chk.checked); if (W.shotFilter !== 'sel') { const bar = $('.w-shotbar'); if (bar) { const tmp = document.createElement('div'); tmp.innerHTML = warPaneShots(W.data); bar.replaceWith(tmp.firstElementChild); hydrateIcons($('.w-shotbar')); } } return; }
    const se = t.closest('[data-wshotedit]'); if (se) return warShotModal(+se.dataset.wshotedit);
    if (t.closest('[data-wgoreview]')) { W.tab = 'shots'; W.shotFilter = 'review'; warRenderTabs(); warRenderPane(); return; }
    const pk = t.closest('[data-wpick],[data-wcpick]');
    if (pk) {
      const clip = 'wcpick' in pk.dataset; const [id, i] = (clip ? pk.dataset.wcpick : pk.dataset.wpick).split('|').map(Number);
      try { W.data = await api('POST', `/api/war/${W.data.id}/shot`, clip ? { id, clip_pick: i } : { id, pick: i }); warRenderFilm(); toast(clip ? `Đã chọn clip bản ${i + 1}` : `Đã chọn ảnh bản ${i + 1} — bấm Quay lại để có clip khớp ảnh mới`, 'success', 5000); } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const one = t.closest('[data-wone]');
    if (one) {
      const [a, id] = one.dataset.wone.split('|'); const ky = W.data.settings?.quality === 'ky';
      const label = a === 'reimage' ? `Vẽ lại ảnh cảnh <b>#${id}</b>${ky ? ` (Làm kỹ: ${W.data.settings.img_candidates || 5} bản, Muse chấm chọn)` : ''}? Clip cũ sẽ bỏ.` : `Quay lại clip cảnh <b>#${id}</b> từ ảnh đang chọn?`;
      if (await confirmDialog(label, { ok: 'Làm lại' })) warRun(a, [+id]);
      return;
    }
    const tg = t.closest('[data-wtoggle]');
    if (tg) {
      const [k, id] = tg.dataset.wtoggle.split('|'); const s = (W.data.shot_list || []).find((x) => x.id === +id); if (!s) return;
      try { W.data = await api('POST', `/api/war/${W.data.id}/shot`, { id: +id, [k]: !s[k] }); warRenderFilm(); toast(k === 'still' ? (s.still ? 'Cảnh này dùng lại clip động' : 'Cảnh này dùng ảnh tĩnh') : (s.clip_mute ? 'Đã bật lại tiếng clip' : 'Đã tắt tiếng clip'), 'success'); } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const rd = t.closest('[data-wredo]');
    if (rd) { const id = +rd.dataset.wredo; if (await confirmDialog(`Vẽ lại ảnh và quay lại clip cảnh <b>#${id}</b>?`, { ok: 'Làm lại' })) warRun('redo', [id]); return; }
    const sh = t.closest('.w-shot .media'); if (sh && !t.closest('input')) { const id = +sh.closest('[data-wshot]').dataset.wshot; const s = (W.data.shot_list || []).find((x) => x.id === id); if (s) { const au = $('#wTlAudio'); if (au) { au.currentTime = s.start + 0.01; warPlayhead(s.start + 0.01, true); } } return; }
    const ie = t.closest('[data-witemedit]'); if (ie) { const [k, id] = ie.dataset.witemedit.split('|'); return warItemModal(k, id); }
    const inew = t.closest('[data-witemnew]'); if (inew) return warItemModal(inew.dataset.witemnew, '', true);
    const ilib = t.closest('[data-witemlib]');
    if (ilib) { const [k, id] = ilib.dataset.witemlib.split('|'); try { const r = await api('POST', `/api/war/${W.data.id}/item`, { kind: k, id, save_to_library: true }); W.lib.push(r.library); toast('Đã lưu vào Kho tham chiếu', 'success'); } catch (err) { toast(err.message, 'error'); } return; }
    const iimg = t.closest('[data-witemimg]');
    if (iimg) {
      const [k, id] = iimg.dataset.witemimg.split('|');
      const [f] = await warPick('image/*'); if (!f) return;
      try { const r = await warUploadImage(f); W.data = await api('POST', `/api/war/${W.data.id}/item`, { kind: k, id, ref: r.file }); warRenderFilm(); toast('Đã thay ảnh tham chiếu — cảnh vẽ sau sẽ dùng ảnh này', 'success'); } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const cue = t.closest('[data-wcue]'); if (cue) { const au = $('#wTlAudio'); if (au) { au.currentTime = +cue.dataset.wcue + 0.01; au.play().catch(() => {}); } return; }
    if (t.closest('[data-wscript]')) {
      const d = W.data;
      openModal({ title: 'Kịch bản gốc', icon: 'pencil', wide: true,
        body: `<p class="w-hint" style="margin-top:0">Dán nguyên văn lời đã đọc. Sau khi lưu, bấm <b>Nghe lại voice</b> để căn kịch bản theo voice.</p><textarea class="input" id="wScriptBig" rows="16" maxlength="300000"></textarea>`,
        foot: [{ label: 'Huỷ', cls: 'ghost' }, { label: 'Lưu kịch bản', cls: 'primary', icon: 'check', onClick: async (bg) => { W.data = await api('POST', `/api/war/${d.id}/settings`, { script: $('#wScriptBig', bg).value }); warRenderFilm(); toast('Đã lưu kịch bản gốc', 'success'); } }] });
      return;
    }
    const vr = t.closest('[data-wvoice]');
    if (vr) {
      const [f] = await warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac'); if (!f) return;
      if (!await confirmDialog('Thay file voice? Sau đó cần <b>Nghe lại voice</b> — các cảnh sẽ được chia lại theo voice mới.', { ok: 'Thay' })) return;
      try { W.data = await warUpload(`/api/war/${W.data.id}/audio?kind=voice&name=${encodeURIComponent(f.name)}`, f); W.built = null; warRenderFilm(); toast('Đã thay voice', 'success'); } catch (err) { toast(err.message, 'error'); }
    }
  });
  main.addEventListener('input', (e) => {
    const el = e.target.closest('[data-wk]'); if (!el || el.dataset.wv !== undefined) return;
    const k = el.dataset.wk; const v = warVal(el);
    const out = $(`[data-wout="${k}"]`, el.closest('.w-range')?.parentElement || main);
    if (out && el.type === 'range') { const n = +v; out.textContent = /volume|opacity|size/.test(k) ? Math.round(n * 100) + '%' : k === 'sub_scale' || k === 'wm_scale' ? n + '×' : n + ' giây'; }
    if (W.view === 'new') { if (k === 'name_') { W.nameDraft = el.value; warRenderFrame(); return; } W.draft[k] = v; warSaveDraft(); warRenderFrame(); if (k === 'voice_lang' || k === 'asr_model') $('#wAsrLine').innerHTML = warAsrLine(); }
    else if (el.type !== 'checkbox' && el.tagName !== 'SELECT') { W.data.settings[k] = v; warRenderFrame(W.data.settings, $('#wFrameFilm'), (W.data.shot_list || []).find((s) => s.image_url)?.image_url || ''); warSaveSettingSoon({ [k]: v }); }
  });
  main.addEventListener('change', async (e) => {
    const el = e.target.closest('[data-wk]'); if (!el || el.dataset.wv !== undefined) return;
    const k = el.dataset.wk; const v = warVal(el);
    if (W.view === 'new') {
      if (k === 'name_') return;
      W.draft[k] = v; warSaveDraft();
      if (k === 'auto_pick') { $('#wQuality').innerHTML = warQualityForm(W.draft); hydrateIcons($('#wQuality')); }
      if (['title_card', 'end_card', 'subtitles', 'watermark', 'music_mode'].includes(k)) { $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); }
      if (k === 'voice_lang' || k === 'asr_model') $('#wAsrLine').innerHTML = warAsrLine();
      warRenderFrame(); warRenderEst();
    } else if (el.type === 'checkbox' || el.tagName === 'SELECT') {
      W.data.settings[k] = v; await warSaveSetting({ [k]: v });
      if (['title_card', 'end_card', 'subtitles', 'music_mode', 'auto_pick'].includes(k)) warRenderPane();
    } else if (k === 'watermark') warRenderPane();
  });
  main.addEventListener('focusout', () => setTimeout(() => { if (W.pendingPane && !$('#wPane')?.contains(document.activeElement)) warRenderPane(); }, 60));
  main.addEventListener('dragover', (e) => { const z = e.target.closest('#wDrop'); if (z) { e.preventDefault(); z.classList.add('drag'); } });
  main.addEventListener('dragleave', (e) => { const z = e.target.closest('#wDrop'); if (z) z.classList.remove('drag'); });
  main.addEventListener('drop', (e) => { const z = e.target.closest('#wDrop'); if (!z) return; e.preventDefault(); z.classList.remove('drag'); const f = e.dataTransfer.files?.[0]; if (f) warTakeVoice(f); });
  main.addEventListener('keydown', (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('#wDrop')) { e.preventDefault(); e.target.click(); } if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('[data-wrefsel]')) { e.preventDefault(); e.target.click(); } });
  main.addEventListener('mouseover', (e) => { const v = e.target.closest('.w-shot .media')?.querySelector('video'); if (v && v.getAttribute('src')) v.play().catch(() => {}); });
  main.addEventListener('mouseout', (e) => { const v = e.target.closest('.w-shot .media')?.querySelector('video'); if (v && !e.relatedTarget?.closest?.('.w-shot .media')) v.pause(); });

  const lib = $('#warLibMain');
  lib.addEventListener('click', async (e) => {
    const t = e.target;
    const k = t.closest('[data-wlk]'); if (k) { W.libKind = k.dataset.wlk; warRenderLib(); return; }
    if (t.closest('[data-wrefadd]')) { await warLibModal(); return; }
    const del = t.closest('[data-wlibdel]');
    if (del) { e.stopPropagation(); const x = W.lib.find((y) => y.id === +del.dataset.wlibdel); if (x && await confirmDialog(`Xoá <b>${esc(x.name)}</b> khỏi kho? Phim đã tạo vẫn giữ ảnh riêng.`, { danger: true, ok: 'Xoá' })) { try { await api('DELETE', `/api/war/library/${x.id}`); W.lib = W.lib.filter((y) => y.id !== x.id); W.libSel.delete(x.id); warAfterLib(); } catch (err) { toast(err.message, 'error'); } } return; }
    const ed = t.closest('[data-wlibedit]'); if (ed) { const x = W.lib.find((y) => y.id === +ed.dataset.wlibedit); if (x) await warLibModal(x); }
  });
}
