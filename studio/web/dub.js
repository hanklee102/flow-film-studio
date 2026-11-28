/* =====================================================================
   1.11.0 — Lồng tiếng video có sẵn sang ngôn ngữ khác (tab "Lồng tiếng")
   Dùng chung tiện ích của app.js ($, api, esc, ic, uiText, uiTemplate, toast, openModal, openPath, S, store).
   ===================================================================== */
'use strict';

const DB = { list: [], langs: [], maxLangs: 8, cur: store.get('dubCur', null), data: null, lang: '', voices: {} };
const DB_STATUS = { new: uiText('Mới tạo'), analyzing: uiText('Đang tách tiếng'), analyzed: uiText('Đã tách câu'),
  transcribing: uiText('Đang nghe lời'), heard: uiText('Đã có lời gốc'), translating: uiText('Đang dịch'),
  translated: uiText('Đã dịch'), voicing: uiText('Đang đọc giọng'), voiced: uiText('Đã có giọng'),
  rendering: uiText('Đang xuất video'), done: uiText('Hoàn thành'), error: uiText('Lỗi'), stopped: uiText('Đã dừng') };
let dbTimer = null;
const dbClock = (t) => { t = Math.max(0, +t || 0); const m = Math.floor(t / 60); return `${m}:${(t - m * 60).toFixed(1).padStart(4, '0')}`; };
const dbLangLabel = (code) => (DB.langs.find((x) => x.id === code) || { label: code }).label;

function dbEditing() {
  const a = document.activeElement;
  return !!(a && a.closest && a.closest('#dbMain') && a.matches('input, textarea, select'));
}
function dbReloadSoon(ms = 600) {
  if (S.page !== 'dub' || !DB.cur) return;
  clearTimeout(dbTimer);
  dbTimer = setTimeout(() => { if (dbEditing()) dbReloadSoon(2000); else loadDubDetail(); }, ms);
}

async function loadDub() {
  try {
    const r = await api('GET', '/api/dub');
    DB.list = r.projects || []; DB.langs = r.langs || []; DB.maxLangs = r.max_langs || 8;
    if (DB.cur && !DB.list.some((p) => p.id === DB.cur)) DB.cur = DB.list[0]?.id || null;
    if (!DB.cur && DB.list.length) DB.cur = DB.list[0].id;
  } catch (e) { toast(e.message, 'error'); }
  renderDubList();
  if (DB.cur) await loadDubDetail(); else renderDubMain();
}

async function loadDubDetail() {
  if (!DB.cur) { renderDubMain(); return; }
  try { DB.data = await api('GET', `/api/dub/${DB.cur}`); } catch (e) { DB.data = null; toast(e.message, 'error'); }
  if (DB.data && !DB.data.settings.targets.includes(DB.lang)) DB.lang = DB.data.settings.targets[0] || '';
  renderDubMain();
}

function onDubProject(p) {
  if (!p) return;
  const i = DB.list.findIndex((x) => x.id === p.id);
  if (i >= 0) DB.list[i] = p; else DB.list.unshift(p);
  if (S.page !== 'dub') return;
  renderDubList();
  if (p.id === DB.cur) {
    if (DB.data) { Object.assign(DB.data, { status: p.status, message: p.message, progress: p.progress, busy: p.busy }); renderDubHead(); }
    dbReloadSoon(['analyzing', 'transcribing', 'translating', 'voicing', 'rendering'].includes(p.status) ? 2000 : 300);
  }
}

function renderDubList() {
  const box = $('#dbList'); if (!box) return;
  box.innerHTML = DB.list.length ? DB.list.map((p) => `<button class="sv-item ${p.id === DB.cur ? 'on' : ''}" data-db="${p.id}">
      <b>${esc(p.name)}</b>
      <small>${p.lines ? uiTemplate`${p.lines} câu · ${p.speakers} người nói` : uiText('chưa tách tiếng')} · ${esc((p.targets || []).map((x) => x.toUpperCase()).join(', '))}</small>
      <span class="sv-st st-${esc(p.status)}">${esc(DB_STATUS[p.status] || p.status)}${p.busy ? ' …' : ''}</span>
    </button>`).join('')
    : uiTemplate`<div class="sv-list-empty">${ic('mic')}<small>Chưa có video nào — bấm Chọn video</small></div>`;
}

function renderDubMain() {
  const main = $('#dbMain'); if (!main) return;
  const d = DB.data;
  if (!d) {
    main.innerHTML = uiTemplate`<div class="empty show"><div class="empty-art">${ic('mic')}</div><h3>Lồng tiếng video sang ngôn ngữ khác</h3>
      <p>Bấm <b>Chọn video</b> (MP4 đã làm xong, kể cả đã sửa trong CapCut). Tool tự tách lời thoại khỏi nhạc nền, nhận ra từng người nói, nghe ra lời, nhờ Muse dịch, đọc lại bằng giọng VoiceTube đúng nam / nữ / tuổi của từng nhân vật rồi xuất mỗi ngôn ngữ 1 video — <b>hình giữ nguyên, nhạc nền giữ nguyên</b>.</p></div>`;
    return;
  }
  main.innerHTML = `<div class="card sv-head" id="dbHead"></div>
    <div class="sv-cols">
      <div class="card sv-set" id="dbSet"></div>
      <div class="fm-side"><div class="card sv-set" id="dbSpk"></div></div>
    </div>
    <div class="card sv-shots"><div id="dbLines"></div></div>`;
  renderDubHead(); renderDubSettings(); renderDubSpeakers(); renderDubLines();
}

function renderDubHead() {
  const d = DB.data; const box = $('#dbHead'); if (!d || !box) return;
  const live = !!d.busy;
  const pct = d.status === 'done' ? 100 : Math.round(d.progress || 0);
  const heard = d.heard || 0;
  const steps = [
    ['analyze', uiText('Tách tiếng'), 'scissors', (d.lines || []).length > 0, uiText('Tìm câu nói, nhận ra người nói, tách lời thoại khỏi nhạc nền'), true],
    ['transcribe', uiText('Nghe lời'), 'captions', heard > 0, uiText('Nghe ra lời tiếng Việt từng câu (sửa tay được)'), (d.lines || []).length > 0],
    ['translate', uiText('Dịch'), 'globe', (d.lines || []).some((x) => Object.keys(x.tr || {}).length), uiText('Muse dịch sang các ngôn ngữ đã chọn, độ dài vừa thời gian nói'), heard > 0],
    ['voice', uiText('Đọc giọng'), 'mic', ['voiced', 'rendering', 'done'].includes(d.status), uiText('VoiceTube đọc từng câu bằng giọng cố định của nhân vật'), heard > 0],
    ['render', uiText('Xuất video'), 'film', Object.keys(d.outputs || {}).length > 0, uiText('Ghép giọng mới vào video, giữ hình + nhạc nền'), heard > 0],
  ];
  const step = ([act, label, icon, done, title, enabled], n) => `<button class="btn sm sv-step ${done ? 'fm-done' : ''}" data-dbrun="${act}" ${live || !enabled ? 'disabled' : ''} title="${esc(title)}"><b>${done ? ic('check') : n}</b>${ic(icon)}${esc(label)}</button>`;
  const outs = Object.entries(d.outputs || {});
  box.innerHTML = uiTemplate`
    <div class="sv-head-top">
      <div class="sv-title"><b>${esc(d.name)}</b><small>${esc(d.video_name || '')} · ${dbClock(d.duration)}${(d.lines || []).length ? uiTemplate` · ${(d.lines || []).length} câu · ${(d.speakers || []).length} người nói` : ''}</small></div>
      <span class="sv-st st-${esc(d.status)}">${esc(DB_STATUS[d.status] || d.status)}</span>
    </div>
    <div class="sv-msg">${esc(uiMessage(d.message))}</div>
    ${d.src_exists ? '' : uiText('<div class="sv-msg af-warn">Không tìm thấy file video gốc (đã xoá / đổi tên?) — tạo dự án mới.</div>')}
    <div class="bar"><i style="width:${Math.max(live ? 3 : 0, pct)}%"></i></div>
    <div class="sv-acts">
      <button class="btn primary-alt sm" data-dbrun="all" ${live ? 'disabled' : ''} title="Tự chạy hết các bước còn thiếu">${ic('play')}Chạy tất cả</button>
      <span class="sv-sep"></span>
      ${steps.map((x, i) => step(x, i + 1)).join('')}
      <div class="grow"></div>
      ${live ? uiTemplate`<button class="btn danger sm" id="dbStop">${ic('square')}Dừng</button>` : ''}
      ${outs.length ? uiTemplate`<button class="btn ghost sm" data-projdir="${d.project_id}" title="Thư mục chứa các video đã xuất">${ic('folder')}Thư mục dự án</button>` : ''}
      <button class="btn ghost sm" id="dbDel" title="Xoá dự án (giữ nguyên video đã xuất)" ${live ? 'disabled' : ''}>${ic('trash')}</button>
    </div>
    ${outs.length ? `<div class="db-outs">${outs.map(([lang, o]) => `<button class="chip ok" data-dbopen="${esc(o.path)}" title="${esc(o.name)}">${ic('play')}${esc(dbLangLabel(lang))}</button>`).join('')}</div>` : ''}`;
}

function renderDubSettings() {
  const d = DB.data; const box = $('#dbSet'); if (!d || !box) return;
  const st = d.settings; const live = !!d.busy;
  const opts = DB.langs.map((l) => `<label class="db-lang ${st.targets.includes(l.id) ? 'on' : ''} ${l.id === st.src_lang ? 'off' : ''}"><input type="checkbox" data-dblang="${l.id}" ${st.targets.includes(l.id) ? 'checked' : ''} ${live || l.id === st.src_lang ? 'disabled' : ''}><span>${esc(l.label)}</span></label>`).join('');
  box.innerHTML = uiTemplate`<h3 class="card-title">${ic('settings')}Cài đặt lồng tiếng</h3>
    <label class="field inline"><span>Lời gốc của video</span><select class="input xs select" id="dbSrc" ${live ? 'disabled' : ''}>${DB.langs.map((l) => `<option value="${l.id}" ${l.id === st.src_lang ? 'selected' : ''}>${esc(l.label)}</option>`).join('')}</select></label>
    <div class="field"><span>Lồng sang <em>(tối đa ${DB.maxLangs} ngôn ngữ — mỗi ngôn ngữ 1 video)</em></span><div class="db-langs">${opts}</div></div>
    <div class="sv-row">
      <label class="field inline"><span>Âm lượng giọng mới</span><input type="range" min="0.4" max="1.6" step="0.05" id="dbVoiceVol" value="${st.voice_volume}"><span class="mono">${Math.round(st.voice_volume * 100)}%</span></label>
      <label class="field inline"><span>Nhạc nền / tiếng động</span><input type="range" min="0" max="1.6" step="0.05" id="dbBgVol" value="${st.bg_volume}"><span class="mono">${Math.round(st.bg_volume * 100)}%</span></label>
    </div>
    <label class="check"><input type="checkbox" id="dbSubs" ${st.subtitles_file ? 'checked' : ''}><span></span><em>Xuất kèm phụ đề .srt ngôn ngữ mới</em></label>
    <p class="hint">Cần API key VoiceTube (Cài đặt › Lồng tiếng VoiceTube) — khoảng 1 credit / ký tự câu dịch. Lời gốc tiếng Việt được tool tự nghe; ngôn ngữ khác thì gõ lời gốc vào từng câu.</p>`;
}

function renderDubSpeakers() {
  const d = DB.data; const box = $('#dbSpk'); if (!d || !box) return;
  const spk = d.speakers || [];
  const lang = DB.lang; const cast = (d.cast || {})[lang] || {};
  box.innerHTML = uiTemplate`<h3 class="card-title">${ic('users')}Người nói &amp; giọng <small>tool tự nhận theo giọng gốc — sửa được</small></h3>
    ${spk.length ? '' : uiText('<p class="hint">Bấm 1 · Tách tiếng để tool nhận ra các người nói.</p>')}
    ${(d.settings.targets || []).length > 1 ? `<div class="seg seg-sm" id="dbLangSeg">${d.settings.targets.map((l) => `<button data-v="${l}" class="${l === lang ? 'on' : ''}">${esc(l.toUpperCase())}</button>`).join('')}</div>` : ''}
    <div class="db-spk">${spk.map((s) => uiTemplate`<div class="db-spk-row" data-spk="${s.id}">
        <input class="input xs" data-spkname value="${esc(s.name)}" title="Tên người nói (chỉ để dễ nhận)">
        <select class="input xs select" data-spkgender><option value="male" ${s.gender === 'male' ? 'selected' : ''}>Nam</option><option value="female" ${s.gender === 'female' ? 'selected' : ''}>Nữ</option></select>
        <input class="input xs num" type="number" min="5" max="90" data-spkage value="${s.age || 30}" title="Tuổi (để chọn giọng trẻ / già)">
        <small>${s.lines} câu · ${s.f0 ? Math.round(s.f0) + ' Hz' : '—'}</small>
        <button class="btn ghost xs" data-spkvoice title="Chọn giọng ${esc(dbLangLabel(lang))} cho người nói này">${ic('mic')}${esc((cast[s.id] || {}).name || uiText('Tự chọn giọng'))}</button>
      </div>`).join('')}</div>`;
}

function renderDubLines() {
  const d = DB.data; const box = $('#dbLines'); if (!d || !box) return;
  const lines = d.lines || []; const lang = DB.lang;
  const names = Object.fromEntries((d.speakers || []).map((s) => [s.id, s.name]));
  box.innerHTML = uiTemplate`<div class="sv-shots-head"><h3 class="card-title">${ic('captions')}Lời thoại <small>${lines.length} câu · sửa lời gốc / bản dịch trực tiếp${lang ? uiTemplate` · đang xem ${esc(dbLangLabel(lang))}` : ''}</small></h3></div>
    ${lines.length ? `<div class="db-lines">${lines.map((x) => `<div class="db-line" data-line="${x.id}">
        <span class="mono">${dbClock(x.start)}</span>
        <select class="input xs select" data-linespk>${(d.speakers || []).map((s) => `<option value="${s.id}" ${s.id === x.speaker ? 'selected' : ''}>${esc(names[s.id] || s.id)}</option>`).join('')}</select>
        <input class="input xs" data-linetext value="${esc(x.text || '')}" placeholder="${esc(uiText('(chưa nghe ra lời — gõ tay hoặc để trống = giữ tiếng gốc)'))}">
        ${lang ? `<input class="input xs" data-linetr value="${esc((x.tr || {})[lang] || '')}" placeholder="${esc(uiText('bản dịch'))} ${esc(lang.toUpperCase())}">` : ''}
      </div>`).join('')}</div>` : uiText('<p class="hint" style="padding:12px">Chưa có câu nào — bấm 1 · Tách tiếng.</p>')}`;
}

async function dubSave(patch) {
  try { DB.data = await api('POST', `/api/dub/${DB.cur}/settings`, patch); renderDubMain(); } catch (e) { toast(e.message, 'error'); }
}

async function dubPickVoice(spk) {
  const lang = DB.lang;
  let r;
  try { r = await api('GET', `/api/dub/${DB.cur}/voices?lang=${encodeURIComponent(lang)}&speaker=${encodeURIComponent(spk)}`); }
  catch (e) { toast(e.message, 'error', 5000); return; }
  const voices = r.voices || [];
  if (!voices.length) { toast(uiTemplate`VoiceTube chưa có giọng ${dbLangLabel(lang)} — tự nhân bản giọng trong tài khoản VoiceTube rồi thử lại`, 'warn', 7000); return; }
  openModal({ title: uiTemplate`Chọn giọng ${dbLangLabel(lang)}`, icon: 'mic', wide: true,
    body: `<div class="db-voices">${voices.map((v) => `<button class="sv-item ${v.gender_ok ? '' : 'dim'}" data-pick="${esc(v.id)}"><b>${esc(v.name)}</b><small>${esc([v.gender === 'male' ? uiText('Nam') : v.gender === 'female' ? uiText('Nữ') : '', v.age, v.kind === 'custom' ? uiText('giọng của bạn') : ''].filter(Boolean).join(' · '))}</small></button>`).join('')}</div>`,
    foot: [{ label: uiText('Đóng'), cls: 'ghost' }],
    onOpen: (bg, close) => {
      bg.addEventListener('click', async (e) => {
        const b = e.target.closest('[data-pick]'); if (!b) return;
        try { DB.data = await api('POST', `/api/dub/${DB.cur}/cast`, { lang, speaker: spk, voice: b.dataset.pick }); renderDubMain(); close(); toast(uiText('Đã đổi giọng — bấm Đọc giọng để đọc lại các câu của người này'), 'success', 3500); }
        catch (err) { toast(err.message, 'error'); }
      });
    } });
}

async function dubCreate() {
  let path = '';
  try { path = (await api('POST', '/api/dub/pick')).path || ''; } catch (e) { toast(e.message, 'error'); return; }
  if (!path) return;
  const name = path.split(/[\\/]/).pop().replace(/\.[^.]+$/, '');
  const prev = store.get('dubTargets', ['en']);
  openModal({ title: uiText('Lồng tiếng video'), icon: 'mic', wide: true,
    body: uiTemplate`<label class="field"><span>Tên dự án</span><input class="input" id="dbNewName" value="${esc(name)}"></label>
      <p class="hint" style="margin-top:0">${esc(path)}</p>
      <div class="field"><span>Lồng sang (chọn được nhiều ngôn ngữ)</span><div class="db-langs">${DB.langs.filter((l) => l.id !== 'vi').map((l) => `<label class="db-lang"><input type="checkbox" data-newlang="${l.id}" ${prev.includes(l.id) ? 'checked' : ''}><span>${esc(l.label)}</span></label>`).join('')}</div></div>`,
    foot: [{ label: uiText('Huỷ'), cls: 'ghost' }, { label: uiText('Tạo + chạy tất cả'), cls: 'primary-alt', icon: 'play', onClick: async (bg) => {
      const targets = [...bg.querySelectorAll('[data-newlang]:checked')].map((x) => x.dataset.newlang);
      if (!targets.length) throw new Error(uiText('Chọn ít nhất 1 ngôn ngữ'));
      store.set('dubTargets', targets);
      const d = await api('POST', '/api/dub', { name: $('#dbNewName', bg).value.trim(), path, settings: { targets, src_lang: 'vi' } });
      DB.cur = d.id; store.set('dubCur', d.id); DB.data = d; DB.lang = targets[0];
      await api('POST', `/api/dub/${d.id}/run`, { action: 'all' });
      toast(uiText('Đã bắt đầu: tách tiếng → nghe lời → dịch → đọc giọng → xuất video'), 'success', 4000);
      await loadDub();
    } }] });
}

function bindDub() {
  const nb = $('#dbNewBtn'); if (!nb) return;
  nb.onclick = dubCreate;
  $('#dbList').onclick = (e) => {
    const b = e.target.closest('[data-db]'); if (!b) return;
    DB.cur = +b.dataset.db; store.set('dubCur', DB.cur); renderDubList(); loadDubDetail();
  };
  const main = $('#dbMain');
  main.addEventListener('input', (e) => {
    if (e.target.matches('input[type=range]')) { const m = e.target.parentElement.querySelector('.mono'); if (m) m.textContent = `${Math.round(e.target.value * 100)}%`; }
  });
  main.addEventListener('click', async (e) => {
    const t = e.target;
    const run = t.closest('[data-dbrun]');
    if (run) {
      try { await api('POST', `/api/dub/${DB.cur}/run`, { action: run.dataset.dbrun }); loadDubDetail(); } catch (err) { toast(err.message, 'error', 5000); }
      return;
    }
    if (t.closest('#dbStop')) { try { await api('POST', `/api/dub/${DB.cur}/stop`); loadDubDetail(); } catch (err) { toast(err.message, 'error'); } return; }
    if (t.closest('#dbDel')) {
      if (!confirm(uiTemplate`Xoá dự án "${DB.data.name}"? Video đã xuất vẫn còn trong thư mục.`)) return;
      try { await api('DELETE', `/api/dub/${DB.cur}`); DB.cur = null; DB.data = null; store.set('dubCur', null); loadDub(); } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const op = t.closest('[data-dbopen]'); if (op) { openPath(op.dataset.dbopen); return; }
    const seg = t.closest('#dbLangSeg [data-v]'); if (seg) { DB.lang = seg.dataset.v; renderDubSpeakers(); renderDubLines(); return; }
    const pv = t.closest('[data-spkvoice]'); if (pv) { dubPickVoice(pv.closest('[data-spk]').dataset.spk); }
  });
  main.addEventListener('change', async (e) => {
    const t = e.target;
    try {
      if (t.id === 'dbSrc') return dubSave({ src_lang: t.value });
      if (t.id === 'dbSubs') return dubSave({ subtitles_file: t.checked });
      if (t.id === 'dbVoiceVol') return dubSave({ voice_volume: +t.value });
      if (t.id === 'dbBgVol') return dubSave({ bg_volume: +t.value });
      if (t.dataset.dblang !== undefined) {
        const targets = [...main.querySelectorAll('[data-dblang]:checked')].map((x) => x.dataset.dblang);
        if (!targets.length) { t.checked = true; toast(uiText('Giữ ít nhất 1 ngôn ngữ'), 'warn'); return; }
        return dubSave({ targets });
      }
      const row = t.closest('[data-spk]');
      if (row) {
        const patch = { id: row.dataset.spk };
        if (t.matches('[data-spkname]')) patch.name = t.value;
        if (t.matches('[data-spkgender]')) patch.gender = t.value;
        if (t.matches('[data-spkage]')) patch.age = +t.value;
        DB.data = await api('POST', `/api/dub/${DB.cur}/speaker`, patch); renderDubSpeakers(); return;
      }
      const ln = t.closest('[data-line]');
      if (ln) {
        const patch = { id: +ln.dataset.line };
        if (t.matches('[data-linetext]')) patch.text = t.value;
        if (t.matches('[data-linespk]')) patch.speaker = t.value;
        if (t.matches('[data-linetr]')) patch.tr = { [DB.lang]: t.value };
        DB.data = await api('POST', `/api/dub/${DB.cur}/line`, patch);
        renderDubHead();
      }
    } catch (err) { toast(err.message, 'error'); }
  });
}

// app.js đã chạy init() trước khi file này nạp → tự gắn nút; mở thẳng tab này (trang nhớ lần trước) thì tự tải.
bindDub();
if (S.page === 'dub') loadDub();
