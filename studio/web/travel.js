/* =====================================================================
   Hành Trình Studio — giao diện phim tài liệu du lịch (1 file voice MP3 → video "How People Live in X").
   Nạp SAU farm.js: dùng lại toàn bộ engine giao diện (danh sách video, dải cảnh, tab Cảnh / Nhân vật / YouTube,
   kho tham chiếu, hàng chờ…) và THAY các phần hiển thị riêng của ngách bằng các hàm cùng tên (khai báo lại hàm =
   ghi đè). Không khai báo lại const của farm.js (W, TX, T, WAPI…) — chỉ bổ sung vào.
   Điểm nhấn thiết kế: "vé lên máy bay" cho file MP3 (đọc sóng âm ngay trên máy), chặng đường các bước như các điểm dừng
   trên tuyến bay, khung xem trước có quả địa cầu / tên nơi / tên chương / logo / nút Đăng ký, khung Độ phân giải ghi rõ
   điều kiện máy (✓ / ✗) trước khi chọn 2K / 4K.
   ===================================================================== */
'use strict';

W.kind = 'travel';
W.upKind = 'location';
W.tab = 'overview';
W.voiceInfo = null;          // {file, name, duration, url, peaks} của voice đang chọn ở trang Video mới
W.upscale = null;            // trạng thái bộ AI nâng độ phân giải (GET /api/war/upscale)

Object.assign(ICONS, {
  camera: '<path d="M14.5 4h-5L7.5 6.5H4a2 2 0 0 0-2 2V18a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8.5a2 2 0 0 0-2-2h-3.5z"/><circle cx="12" cy="13" r="3.5"/>',
  plane: '<path d="M10.5 21 12 15l-7-2v-2l7 .5L12.4 4a1.6 1.6 0 0 1 3.2 0l.4 7.5 7 1v2l-7 1 1.5 6"/>',
  compass: '<circle cx="12" cy="12" r="9"/><path d="m15.5 8.5-2 5-5 2 2-5z"/>',
  pin: '<path d="M12 21s7-6.2 7-11a7 7 0 0 0-14 0c0 4.8 7 11 7 11z"/><circle cx="12" cy="10" r="2.6"/>',
  route: '<circle cx="5" cy="18" r="2"/><circle cx="19" cy="6" r="2"/><path d="M7 18h6a3 3 0 0 0 0-6h-2a3 3 0 0 1 0-6h6" stroke-dasharray="2 2.4"/>',
  ticket: '<path d="M3 8a2 2 0 0 0 2-2h14a2 2 0 0 0 2 2v2a2 2 0 0 0 0 4v2a2 2 0 0 0-2 2H5a2 2 0 0 0-2-2v-2a2 2 0 0 0 0-4z"/><path d="M14 6v12" stroke-dasharray="1.6 2"/>',
  mountain: '<path d="m3 19 6.5-11 4 6.5L16 11l5 8z"/><path d="m8 11.5 1.5 1 1.5-1"/>',
  paw: '<circle cx="7" cy="9" r="1.8"/><circle cx="11" cy="6" r="1.8"/><circle cx="15.5" cy="7" r="1.8"/><circle cx="18" cy="11" r="1.6"/><path d="M8 17c0-3 2.5-5.5 5-5.5s4 2 4 4-1.5 3-3.2 3c-1.4 0-2-.7-3-.7S9.4 19 8.6 19 8 18 8 17z"/>',
  wave: '<path d="M2 12h2M6 8v8M10 4v16M14 7v10M18 10v4M22 12h0"/>',
  scale: '<path d="M4 9V4h5M20 15v5h-5M4 4l6 6M20 20l-6-6"/><rect x="9" y="9" width="6" height="6" rx="1"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/><rect x="9.5" y="9.5" width="5" height="5"/>',
  sunrise: '<path d="M3 18h18M5 14a7 7 0 0 1 14 0"/><path d="M12 3v4M5.5 7.5l1.5 1.5M18.5 7.5 17 9"/>',
});
for (const [page, name] of [['war', 'plane']]) {
  const old = document.querySelector(`.tabs-nav [data-page="${page}"]`)?.querySelector('svg, i[data-icon]');
  if (old) { const tpl = document.createElement('template'); tpl.innerHTML = ic(name, old.getAttribute('class') || ''); if (tpl.content.firstChild) old.replaceWith(tpl.content.firstChild); }
}

TX.travel = {
  name: 'Hành trình', icon: 'plane', thing: 'file voice', Thing: 'Giọng đọc thuyết minh', sampleMin: 35,
  newTitle: 'Chuyến đi mới',
  listEmpty: 'Chưa có video nào. Bấm <b>Chuyến đi mới</b>, thả 1 file MP3 thuyết minh là bắt đầu.',
  castChars: ['Nhân vật & người dân', 'người dẫn, phi công, ngư dân, trẻ em làng…'],
  castProps: ['Phương tiện, động vật, đồ vật', 'thuỷ phi cơ, phà, xe trượt tuyết, nai sừng tấm, món ăn…'],
  castLocs: ['Địa điểm', 'thị trấn, bến cảng, đường băng, chợ, cửa hàng…'],
  castTab: 'Nơi chốn, nhân vật · Ảnh thật',
  propKinds: [['vehicle', 'Phương tiện'], ['animal', 'Động vật'], ['object', 'Đồ vật'], ['food', 'Món ăn'], ['building', 'Công trình']],
  libLead: 'Nhân vật / người dẫn, nhóm người dân, địa điểm, phương tiện, động vật, đồ vật… của riêng bạn (tự thiết kế hoặc chụp bên ngoài rồi tải lên). Lúc tạo video chọn mục nào thì mọi cảnh có mục đó được đính kèm ảnh — giữ đúng khuôn mặt, đúng con tàu, đúng ngôi làng từ đầu tới cuối và qua nhiều video.',
  libEmpty: 'Bấm <b>Thêm tham chiếu</b> để tải ảnh nhân vật / địa điểm / phương tiện bạn đã thiết kế hoặc chụp.',
  refsEmpty: 'Chưa có ảnh nào — không sao, bỏ qua được: AI tự thiết kế người dân, địa điểm, phương tiện theo đúng nơi trong lời. Muốn giữ đúng thiết kế của bạn (người dẫn, con thuyền, ngôi nhà…) thì thả ảnh vào khung phía trên.',
  frameKinds: ['location', 'style'], labelSample: 'The Supermarket With a Runway', qc: 'đúng nơi, đúng mùa',
  scriptEmpty: 'Tool nghe voice, Muse đọc toàn bộ lời rồi chia chương và thiết kế từng cảnh.',
  research: 'Muse tìm hiểu', productOut: '', bulkPh: '', bulkUnit: 'file',
};
Object.assign(LIB_HINT, {
  person: ['Người dẫn Minh', 'người dẫn / phi công / ngư dân / người bán hàng', 'vd: Vietnamese man in his 30s, short black hair, olive parka, grey beanie, backpack'],
  group: ['Dân làng ven biển', 'nhóm người dân / trẻ em / ngư dân', 'vd: Inuit villagers in fur-trimmed parkas, sealskin boots, warm earth tones'],
  location: ['Làng chài Nuuk', '', 'vd: colorful wooden houses on rocky hills above a fjord, snow patches, icebergs in the bay'],
  vehicle: ['Thuỷ phi cơ đỏ trắng', '', 'vd: small red-and-white single-engine float plane with yellow floats'],
  animal: ['Nai sừng tấm', '', 'vd: bull moose with broad palmate antlers, dark brown coat'],
  object: ['Cá hồi hun khói', '', 'vd: strips of deep orange smoked salmon on a wooden rack'],
  style: ['Phong cách kênh', '', 'vd: crisp 4K drone look, deep blue skies, turquoise water, warm sunlight'],
});
Object.assign(WAR_KIND_ICON, { vehicle: 'plane', animal: 'paw', object: 'box', location: 'pin', food: 'box', building: 'mountain', person: 'user', group: 'users' });
Object.assign(PROP_KIND_LABEL, { vehicle: 'phương tiện', animal: 'động vật', object: 'đồ vật', food: 'món ăn', building: 'công trình' });
STAGE_ICON.hook = 'sunrise';
for (let i = 1; i <= 24; i++) STAGE_ICON[`ch${i}`] = 'pin';
for (const s of ['analyzing', 'globe']) if (!WAR_BUSY.includes(s)) WAR_BUSY.push(s);

const TV_STEPS = [
  { k: 'voice', label: 'Nghe voice', st: ['transcribing'], icon: 'mic' },
  { k: 'analyze', label: 'Phân tích lời', st: ['analyzing'], icon: 'compass' },
  { k: 'plan', label: 'Thiết kế cảnh', st: ['planning'], icon: 'wand' },
  { k: 'globe', label: 'Quả địa cầu', st: ['globe'], icon: 'globe' },
  { k: 'music', label: 'Nhạc nền', st: ['music'], icon: 'music' },
  { k: 'refs', label: 'Tham chiếu', st: ['refs'], icon: 'images' },
  { k: 'images', label: 'Ảnh cảnh', st: ['images'], icon: 'image' },
  { k: 'clips', label: 'Clip động', st: ['clips'], icon: 'video' },
  { k: 'render', label: 'Dựng video', st: ['rendering'], icon: 'film' },
  { k: 'youtube', label: 'YouTube', st: ['youtube'], icon: 'sparkles' },
];
const TV_ACCENTS = { cam: ['Cam hoàng hôn', '#ff8040'], ngoc: ['Xanh ngọc', '#40d6c8'], vang: ['Vàng nắng', '#ffc850'], trang: ['Trắng', '#f0f0f0'], hong: ['Hồng san hô', '#ff6e8c'] };
const TV_GLOBES = { hanh_trinh: ['Hành Trình', '#ff5c36', '#0f3d5e'], dai_duong: ['Đại dương', '#2678ff', '#082846'], hoang_hon: ['Hoàng hôn', '#ff545a', '#182246'] };
const TV_STYLE_SW = { tai_lieu_4k: 'linear-gradient(160deg,#5aa9e6 0%,#7fd1c7 45%,#2f6f4f 46%,#1f3d2c 100%)', dien_anh: 'linear-gradient(160deg,#ffb35c,#ff7a45 50%,#3a2433)', bac_au: 'linear-gradient(160deg,#cfe3f2,#8fb3cc 50%,#33475b)', hoai_co: 'linear-gradient(160deg,#d9b98c,#a8845a 55%,#4a3a2a)', ve_tay: 'linear-gradient(160deg,#9fe0ff,#ffe39f 50%,#7cc56b)', hoat_hinh_3d: 'linear-gradient(160deg,#7cc6ff,#c39bff 55%,#ff9bd2)', mau_nuoc: 'linear-gradient(160deg,#f6efe2,#a9d3e8 50%,#e8b6a0)' };
const tvLang = (st) => ((st?.caption_lang && st.caption_lang !== 'voice') ? st.caption_lang : (st?.voice_lang || 'en'));
const tvMin = (sec) => Math.max(1, Math.round((+sec || 0) / 60));
const tvShots = (sec, st) => Math.max(1, Math.round((+sec || 0) / Math.max(2.5, shotSecOf(st || {}))));

/* ------------------------------------------------------------------ chọn trang / dữ liệu */
function warSetKind() { W.kind = 'travel'; warKindChrome(); return false; }
function warKindChrome() {
  document.body.dataset.wkind = 'travel';
  const nb = $('#warNew'); if (nb) nb.title = 'Chuyến đi mới: thả 1 file MP3 thuyết minh là bắt đầu';
  const bb = $('#warBulk'); if (bb) bb.title = 'Nhiều file voice, mỗi file 1 video, chạy lần lượt';
}
function warShowPage(page) {
  W.kind = 'travel';
  if (page === 'war' || page === 'recycle') {
    if (!W.opts) warLoad(); else { warRenderList(); warRenderQueue(); if (W.view === 'new') warRenderNew(); else if (W.cur) warOpen(W.cur, true); }
  }
  if (page === 'warlib') { warKindChrome(); if (!W.opts) warLoad(true).then(warRenderLib); else warRenderLib(); }
}
function warInitDraft() {
  const saved = store.get('travel.draft', {}) || {};
  W.draft = { ...(W.opts?.defaults || {}), ...saved, voice: '', voice_name: '', script: '', destination: '', title_text: '', music: '', music_name: '', tts_text: '', music_tracks: [], music_parts: 0 };
  if (W.draft.music_mode === 'upload') W.draft.music_mode = 'auto';
  W.tvmNewLibOpen = false;
  W.draft.narration = 'voice';
  W.libSel = new Set((store.get('travel.libsel', []) || []).filter((id) => W.lib.some((x) => x.id === id)));
  W.logoUrl = saved.logo_url || '';
  W.hostUrl = saved.host_url || '';
  W.voiceInfo = null;
}
function warSaveDraft() {
  const keep = {};
  const skip = ['voice', 'voice_name', 'script', 'destination', 'title_text', 'music', 'music_name', 'music_src', 'place_notes', 'notes', 'tts_text', 'music_tracks', 'music_parts', 'music_moods'];
  for (const [k, v] of Object.entries(W.draft || {})) if (!skip.includes(k)) keep[k] = v;
  keep.logo_url = W.logoUrl; keep.host_url = W.hostUrl || '';
  store.set('travel.draft', keep);
  store.set('travel.libsel', [...W.libSel]);
}

/* ------------------------------------------------------------------ đọc file voice ngay trên máy: thời lượng + sóng âm */
async function tvPeaks(file, n = 120) {
  try {
    const buf = await file.arrayBuffer();
    const Ctx = window.AudioContext || window.webkitAudioContext; if (!Ctx) return null;
    const ctx = new Ctx();
    const audio = await ctx.decodeAudioData(buf.slice(0));
    const ch = audio.getChannelData(0); const step = Math.max(1, Math.floor(ch.length / n)); const out = [];
    for (let i = 0; i < n; i++) { let m = 0; for (let j = i * step; j < Math.min(ch.length, (i + 1) * step); j += 32) m = Math.max(m, Math.abs(ch[j])); out.push(m); }
    const top = Math.max(...out, 0.01); ctx.close?.();
    return { peaks: out.map((x) => Math.round((x / top) * 100) / 100), duration: audio.duration };
  } catch { return null; }
}
function tvWave(peaks, cls = '') {
  const p = peaks && peaks.length ? peaks : Array.from({ length: 64 }, (_, i) => 0.25 + 0.35 * Math.abs(Math.sin(i * 0.7)) * (i % 5 ? 1 : 0.4));
  const w = 100 / p.length;
  return `<svg class="tv-wave ${cls}" viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true">${p.map((v, i) => `<rect x="${(i * w + w * 0.18).toFixed(2)}" y="${(20 - Math.max(0.06, v) * 18).toFixed(2)}" width="${(w * 0.64).toFixed(2)}" height="${(Math.max(0.06, v) * 36).toFixed(2)}" rx="${(w * 0.3).toFixed(2)}"/>`).join('')}</svg>`;
}
async function tvPickVoice(file, scope = 'new') {
  if (!file) return;
  if (!/^audio\//.test(file.type) && !/\.(mp3|wav|m4a|aac|ogg|flac|opus)$/i.test(file.name)) { toast('Chỉ nhận file âm thanh (MP3, WAV, M4A…)', 'warn'); return; }
  const box = $('#tvPass');
  if (scope === 'new' && box) box.classList.add('loading');
  const meta = await tvPeaks(file);
  try {
    if (scope === 'new') {
      const r = await warUpload(`${WAPI()}/audio?kind=voice&name=${encodeURIComponent(file.name)}`, file, (f) => { const bar = $('#tvPass .tv-upbar i'); if (bar) bar.style.width = Math.round(f * 100) + '%'; });
      W.voiceInfo = { ...r, peaks: meta?.peaks || null, duration: r.duration || meta?.duration || 0 };
      Object.assign(W.draft, { voice: r.file, voice_name: r.name, minutes: Math.max(1, Math.round((W.voiceInfo.duration || 60) / 60)) });
      if (!$('#wName')?.value) W.nameDraft = '';
      tvRenderPass(); warRenderEst(); warRenderFrame(); tvRenderRes();
      toast(`Đã nhận voice ${warDur(W.voiceInfo.duration)} — khoảng ${tvShots(W.voiceInfo.duration, W.draft)} cảnh`, 'success', 4500);
    } else {
      const d = W.data; if (!d) return;
      if ((d.shot_list || []).some((s) => s.image_url) && !await confirmDialog('Thay file voice? Cảnh đã chia / vẽ theo voice cũ sẽ bỏ, tool nghe lại và làm lại từ đầu (ảnh tham chiếu vẫn giữ).', { danger: true, ok: 'Thay voice' })) return;
      W.data = await warUpload(`${WAPI()}/${d.id}/audio?kind=voice&name=${encodeURIComponent(file.name)}`, file);
      warRenderFilm(); toast('Đã thay voice — bấm Chạy tiếp để nghe lại và làm lại', 'success', 5000);
    }
  } catch (e) { toast(e.message, 'error', 6000); }
  finally { box?.classList.remove('loading'); }
}
function farmVoiceUpload(scope) { return warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac,.opus').then(([f]) => tvPickVoice(f, scope)); }

/* ------------------------------------------------------------------ 1.3: CHUYỂN CHỮ THÀNH GIỌNG ĐỌC
   tts.py (bên dưới là Kokoro-82M chạy offline qua sherpa-onnx — chủ tool muốn giao diện KHÔNG ghi tên "Kokoro").
   7 ngôn ngữ: Anh (Mỹ / Anh), Tây Ban Nha, Pháp, Ý, Bồ Đào Nha, Trung, Hindi. Voice tạo ra kèm mốc từng câu → bước Nghe
   voice dùng luôn, chữ đúng 100%. Trạng thái + tiến độ: GET /api/war/tts (hỏi lại mỗi 0,8 giây khi đang tải / đang đọc). */
function tvVoiceSrc() { return W.draft?.voice_src === 'kokoro' ? 'kokoro' : 'file'; }
function tvSrcSwitch() {
  const k = tvVoiceSrc();
  return `<div class="tv-src" role="tablist" aria-label="Nguồn giọng đọc">
    <button type="button" role="tab" aria-selected="${k === 'file'}" data-tvsrc="file" class="${k === 'file' ? 'on' : ''}">${ic('upload-cloud')}<span><b>Thả file MP3</b><small>voice bạn đã thu / làm sẵn</small></span></button>
    <button type="button" role="tab" aria-selected="${k === 'kokoro'}" data-tvsrc="kokoro" class="${k === 'kokoro' ? 'on' : ''}">${ic('wand')}<span><b>Chuyển chữ thành giọng đọc</b><small>tool tự đọc · 7 ngôn ngữ · offline · miễn phí</small></span></button>
  </div>`;
}
function tvTtsWords(text) {      // chữ Hán: mỗi chữ tính 1
  const t = text || '';
  return (t.match(/[\p{L}\p{M}\p{N}]+(?:['’-][\p{L}\p{M}\p{N}]+)*/gu) || []).filter((w) => !/\p{Script=Han}/u.test(w)).length + (t.match(/\p{Script=Han}/gu) || []).length;
}
function tvTtsSecs(text, speed) {
  const t = text || ''; const han = (t.match(/\p{Script=Han}/gu) || []).length; const words = tvTtsWords(t) - han;
  const sents = (t.match(/[.!?…。！？।]+(\s|$)/gu) || []).length || 1;
  return Math.round((words / 2.5 + han / 3.8) / (speed || 1) + sents * 0.4);
}
function tvTtsLangLabel(voice) { const c = (voice || 'af_heart')[0]; return (W.tts?.langs || []).find((l) => l.code === c)?.label || (c === 'b' ? 'Tiếng Anh (Anh)' : 'Tiếng Anh (Mỹ)'); }
function tvTtsMeta() {
  const d = W.draft || {}; const text = d.tts_text || '';
  const words = tvTtsWords(text);
  const lang = `<span class="w-pill">${ic('globe')}${esc(tvTtsLangLabel(tvTtsVoice()))}</span>`;
  if (!words) return `${lang}<span class="w-mut">Dán lời thuyết minh vào ô trên (viết bằng ngôn ngữ của giọng đã chọn) — tool tách câu, đọc từng câu rồi ghép lại.</span>`;
  const speed = +(d.tts_speed || 1) || 1;
  const secs = tvTtsSecs(text, speed);
  const made = W.voiceInfo?.tts && W.ttsFrom && W.ttsFrom !== tvTtsKey();
  return `${lang}<span>${words.toLocaleString('vi-VN')} từ · ${text.length.toLocaleString('vi-VN')} ký tự</span><span>≈ ${warDur(secs)} voice · ≈ ${tvShots(secs, d)} cảnh</span><span class="w-mut">Tool đọc mất ~${secs / 5 < 60 ? `${Math.max(5, Math.round(secs / 5 / 5) * 5)} giây` : `${Math.round(secs / 5 / 60)} phút`} trên máy này</span>${made ? `<span class="w-pill warn">${ic('alert')}Chữ / giọng đã đổi sau khi chuyển — bấm Chuyển lại</span>` : ''}`;
}
function tvTtsTitle() {
  const first = ((W.draft?.tts_text || '').split(/\r?\n/).map((x) => x.trim()).find(Boolean) || '').replace(/[.!?…:]+$/, '');
  return first && first.length <= 80 && tvTtsWords(first) <= 12 ? first : '';
}
function tvTtsVoice() {      // giọng đang chọn; giọng đã bị bỏ khỏi danh sách (lựa chọn cũ nhớ trong máy) → giọng mặc định
  const d = W.draft || {}; const vs = W.tts?.voices;
  if (vs && d.tts_voice && !vs.some((x) => x.id === d.tts_voice)) { d.tts_voice = W.tts.default; warSaveDraft(); }
  return d.tts_voice || W.tts?.default || 'af_heart';
}
function tvTtsKey() { const d = W.draft || {}; return [d.tts_text || '', d.tts_voice || '', d.tts_speed || 1].join('|'); }
function tvTtsModelLine() {
  const t = W.tts; if (!t) return '<span class="w-mut">Đang kiểm tra bộ giọng đọc…</span>';
  if (!t.engine) return `<span class="w-pill warn">${ic('alert')}Máy chưa có thư viện sherpa-onnx</span> <span class="w-mut">chạy lại file "Hanh Trinh Studio.bat" để tự cài</span>`;
  const dl = t.download;
  if (dl?.running) return `<span class="w-pill run"><i class="w-dot"></i>${esc(dl.message || 'Đang tải…')}</span>`;
  if (t.ready) return `<span class="w-pill ok">${ic('check')}Đã có bộ giọng đọc</span> <span class="w-mut">${(t.voices || []).length} giọng · Anh, Tây Ban Nha, Pháp, Ý, Bồ Đào Nha, Trung, Hindi · chạy offline trên máy, không tốn lượt Muse</span>`;
  return `<span class="w-pill warn">${ic('download')}Bộ giọng đọc (~${t.mb || 350} MB) chưa tải</span> <button type="button" class="btn xs" data-tvtts-act="download">${ic('download')}Tải ngay</button> <span class="w-mut">— không tải trước thì bấm Chuyển thành giọng đọc, tool tự tải</span>${dl && dl.ok === false ? ` <span class="w-pill err">${esc(dl.message)}</span>` : ''}`;
}
function tvTtsJobHtml() {
  const j = W.tts?.job; if (!j || (!j.running && j.ok !== false) || j.seen) return '';
  if (j.running) return `<div class="tv-tts-job"><div class="tv-tts-bar"><i style="width:${Math.max(2, j.progress || 0)}%"></i></div><div class="w-row"><span>${esc(j.message || '')}</span><button type="button" class="btn xs ghost" data-tvtts-act="cancel">${ic('x')}Dừng</button></div></div>`;
  return `<div class="tv-tts-job"><span class="w-pill err">${ic('alert')}${esc(j.message || 'Chuyển giọng đọc lỗi')}</span></div>`;
}
function tvTtsVoiceOpts(cur) {
  const vs = W.tts?.voices || [{ id: 'af_heart', label: 'Heart — Nữ Mỹ · ấm, truyền cảm (hay nhất)', featured: true }];
  const opt = (v) => `<option value="${v.id}" ${v.id === cur ? 'selected' : ''}>${esc(v.label)}</option>`;
  const fe = vs.filter((v) => v.featured); const rest = vs.filter((v) => !v.featured);
  const langs = W.tts?.langs || [];
  const groups = langs.map((l) => [l.label, rest.filter((v) => v.id[0] === l.code)]).filter(([, g]) => g.length);
  if (!langs.length && rest.length) groups.push(['Giọng khác', rest]);
  return `<optgroup label="Gợi ý cho phim tài liệu (tiếng Anh)">${fe.map(opt).join('')}</optgroup>${groups.map(([label, g]) => `<optgroup label="${esc(label)}">${g.map(opt).join('')}</optgroup>`).join('')}`;
}
function tvTtsHtml() {
  const d = W.draft || {}; const voice = tvTtsVoice(); const speed = String(+(d.tts_speed || 1) || 1);
  const busy = !!W.tts?.job?.running;
  return `<div class="tv-tts">
    <label class="w-field"><span>Lời thuyết minh <em>(viết bằng ngôn ngữ của giọng đã chọn — để 1 dòng trống giữa các đoạn thì giọng đọc nghỉ lâu hơn)</em></span>
      <textarea class="input tv-tts-text" data-tvtts="text" rows="9" spellcheck="false" placeholder="How People Live in Alaska.&#10;&#10;At the edge of the Arctic, where the sun barely sets in summer, a few thousand people…">${esc(d.tts_text || '')}</textarea></label>
    <div class="tv-tts-meta" id="tvTtsMeta">${tvTtsMeta()}</div>
    <div class="tv-tts-row">
      <label class="w-field"><span>Giọng đọc</span><select class="input select" data-tvtts="voice">${tvTtsVoiceOpts(voice)}</select></label>
      <label class="w-field"><span>Tốc độ đọc</span><select class="input select" data-tvtts="speed">${[['0.85', 'Chậm (0,85×)'], ['0.9', '0,9×'], ['0.95', '0,95× — kể chuyện'], ['1', 'Bình thường'], ['1.05', '1,05×'], ['1.1', '1,1×'], ['1.2', 'Nhanh (1,2×)']].map(([v, l]) => `<option value="${v}" ${v === speed ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      <div class="w-field"><span>Nghe thử</span><button type="button" class="btn" data-tvtts-act="preview" ${busy ? 'disabled' : ''}>${ic('play')}2 câu đầu</button></div>
    </div>
    <div id="tvTtsPrev" class="tv-tts-prev"></div>
    <div class="tv-tts-go"><button type="button" class="war-cta" data-tvtts-act="make" ${busy ? 'disabled' : ''}>${ic('mic')}${W.voiceInfo?.tts ? 'Chuyển lại thành giọng đọc' : 'Chuyển thành giọng đọc'}</button><div class="f-tts">${tvTtsModelLine()}</div></div>
    <div id="tvTtsJob">${tvTtsJobHtml()}</div>
  </div>`;
}
function tvRenderVoiceSec() {
  const sec = $('#wSecVoice'); if (!sec || W.view !== 'new') return;
  const k = tvVoiceSrc(); const d = W.draft || {};
  const sw = $('#tvSrcWrap', sec); if (sw) { sw.innerHTML = tvSrcSwitch(); hydrateIcons(sw); }
  const tw = $('#tvTtsWrap', sec); if (tw) { tw.innerHTML = k === 'kokoro' ? tvTtsHtml() : ''; hydrateIcons(tw); }
  const pw = $('#tvPassWrap', sec); if (pw) pw.hidden = k === 'kokoro' && !d.voice;
  const vw = $('#wVoice', sec); if (vw) { vw.innerHTML = tvVoiceExtras(d, 'new'); hydrateIcons(vw); }
  const lead = $('.w-sec-h p', sec); if (lead) lead.innerHTML = tvVoiceLead();
}
function tvVoiceLead() { return tvVoiceSrc() === 'kokoro' ? 'Dán chữ thuyết minh, chọn giọng — tool chuyển thành giọng đọc ngay trên máy (7 ngôn ngữ). Voice là “đồng hồ” của cả video: mỗi cảnh hiện đúng lúc câu của nó được đọc.' : 'File MP3 là “đồng hồ” của cả video: mỗi cảnh hiện đúng lúc câu của nó được đọc.'; }
function tvTtsRefresh() {
  if (W.view !== 'new' || tvVoiceSrc() !== 'kokoro') return;
  const m = $('#wSecVoice .f-tts'); if (m) { m.innerHTML = tvTtsModelLine(); hydrateIcons(m); }
  const j = $('#tvTtsJob'); if (j) { j.innerHTML = tvTtsJobHtml(); hydrateIcons(j); }
  const busy = !!W.tts?.job?.running;
  $$('#wSecVoice [data-tvtts-act="make"], #wSecVoice [data-tvtts-act="preview"]').forEach((b) => { b.disabled = busy; });
}
async function tvLoadTts() {
  try { W.tts = await api('GET', '/api/war/tts'); } catch { return; }
  if (W.view === 'new' && tvVoiceSrc() === 'kokoro') {
    const sel = $('#wSecVoice [data-tvtts="voice"]'); if (sel) sel.innerHTML = tvTtsVoiceOpts(tvTtsVoice());
    tvTtsRefresh();
  }
  if (W.tts.job?.running || W.tts.download?.running) tvPollTts();
}
function tvPollTts() {
  if (W.ttsTimer) return;
  W.ttsTimer = setInterval(async () => {
    let t; try { t = await api('GET', '/api/war/tts'); } catch { return; }
    const prevJob = W.tts?.job;
    W.tts = { ...t, job: t.job ? { ...t.job, seen: prevJob?.seen && prevJob.started === t.job.started } : null };
    tvTtsRefresh();
    const j = W.tts.job;
    if (j && !j.running && j.ok && j.result && W.ttsDoneFor !== j.started) { W.ttsDoneFor = j.started; j.seen = true; tvTtsDone(j.result); }
    if (j && !j.running && !j.ok && W.ttsAfter) {          // lỗi / bấm Dừng → không tự cất cánh nữa
      W.ttsAfter = null;
      toast(`Chưa cất cánh: ${j.message || 'chuyển chữ thành giọng đọc không xong'}`, 'error', 8000);
    }
    if (!j?.running && !t.download?.running) { clearInterval(W.ttsTimer); W.ttsTimer = null; tvTtsRefresh(); }
  }, 800);
}
async function tvTtsDone(r) {
  const d = W.draft; if (!d) return;
  let meta = null;
  try { const blob = await (await fetch(r.url, { credentials: 'same-origin' })).blob(); meta = await tvPeaks(blob); } catch { /* sóng âm không bắt buộc */ }
  W.voiceInfo = { ...r, peaks: meta?.peaks || null, duration: r.duration || meta?.duration || 0 };
  W.ttsFrom = W.ttsPending || tvTtsKey();
  const title = tvTtsTitle(); const nameBox = $('#wName');
  if (title && !(nameBox?.value || '').trim() && !W.nameDraft) { W.nameDraft = title; if (nameBox) nameBox.value = title; }
  Object.assign(d, { voice: r.file, voice_name: r.name, script: d.tts_text || '', voice_lang: r.lang || 'en', minutes: Math.max(1, Math.round((W.voiceInfo.duration || 60) / 60)) });
  tvRenderVoiceSec(); tvRenderPass(); warRenderEst(); warRenderFrame(); tvRenderRes();
  const after = W.ttsAfter; W.ttsAfter = null;
  if (after && W.view === 'new') {                     // đang chờ để Cất cánh / Thêm vào hàng chờ / Chỉ tạo → làm luôn
    toast(`Đã chuyển chữ thành giọng đọc ${warDur(W.voiceInfo.duration)} — khoảng ${tvShots(W.voiceInfo.duration, d)} cảnh`, 'success', 5000);
    return warCreate(after);
  }
  toast(`Đã chuyển chữ thành giọng đọc ${warDur(W.voiceInfo.duration)} — khoảng ${tvShots(W.voiceInfo.duration, d)} cảnh. Nghe lại ở vé bên dưới rồi bấm Cất cánh.`, 'success', 7000);
  $('#tvPassWrap')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
}
async function tvTtsAct(act, btn) {
  const d = W.draft || {};
  const body = { action: act, text: d.tts_text || '', voice: tvTtsVoice(), speed: +(d.tts_speed || 1) || 1, name: $('#wName')?.value.trim() || tvTtsTitle() || d.destination || '' };
  if ((act === 'make' || act === 'preview') && !tvTtsWords(body.text)) { toast('Dán lời thuyết minh vào ô trước', 'warn'); $('#wSecVoice [data-tvtts="text"]')?.focus(); return; }
  if (btn) btn.disabled = true;
  try {
    if (act === 'preview') {
      const box = $('#tvTtsPrev'); if (box) box.innerHTML = `<span class="w-pill run"><i class="w-dot"></i>Đang đọc thử…</span>`;
      const r = await api('POST', '/api/war/tts', body);
      if (box) { box.innerHTML = `<audio controls autoplay src="${esc(r.url)}"></audio><span class="w-mut">${esc(W.tts?.voices?.find((v) => v.id === body.voice)?.label || body.voice)} · ${String(body.speed).replace('.', ',')}×</span>`; }
      return;
    }
    if (act === 'make' && W.voiceInfo?.tts && W.ttsFrom === tvTtsKey() && !await confirmDialog('Voice này đã được chuyển đúng chữ / giọng / tốc độ hiện tại. Chuyển lại lần nữa?', { ok: 'Chuyển lại' })) return;
    if (act === 'make') W.ttsPending = tvTtsKey();
    W.tts = await api('POST', '/api/war/tts', body);
    if (W.tts.job) W.tts.job.seen = false;
    tvTtsRefresh(); tvPollTts();
  } catch (e) {
    toast(e.message, 'error', 7000);
    if (act === 'preview') { const box = $('#tvTtsPrev'); if (box) box.innerHTML = ''; }
    if (/Chưa tải bộ giọng đọc/.test(e.message)) { const m = $('#wSecVoice .f-tts'); m?.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
  } finally { if (btn && !W.tts?.job?.running) btn.disabled = false; }
}

/* ------------------------------------------------------------------ VIDEO MỚI */
function tvPassHtml() {
  const v = W.voiceInfo; const d = W.draft || {};
  const has = !!(d.voice && v);
  const shots = has ? tvShots(v.duration, d) : 0;
  return `<div class="tv-pass ${has ? 'has' : ''}" id="tvPass" tabindex="0" role="button" aria-label="Chọn file voice MP3">
    <div class="tv-pass-main">
      <div class="tv-pass-top"><span class="tv-air">${ic('plane')} HÀNH TRÌNH STUDIO</span><span class="tv-class">BOARDING PASS · VOICE → 4K</span></div>
      <div class="tv-pass-route">
        <div><small>TỪ</small><b>${has ? esc((v.name || 'voice').replace(/\.[^.]+$/, '').slice(0, 22)) : 'MP3'}</b><span>${has ? (v.tts ? `giọng đọc từ chữ · ${esc(v.voice_label || v.voice || '')}` : 'giọng đọc của bạn') : 'giọng đọc thuyết minh'}</span></div>
        <div class="tv-arc">${ic('plane')}</div>
        <div class="to"><small>ĐẾN</small><b>${has ? warDur(v.duration) : 'VIDEO'}</b><span>${has ? `≈ ${shots} cảnh · ${tvMin(v.duration)} phút` : 'hoàn chỉnh, khớp từng câu'}</span></div>
      </div>
      ${has ? `<div class="tv-pass-wave">${tvWave(v.peaks)}<audio controls preload="metadata" src="${esc(v.url || '')}"></audio></div>`
    : `<div class="tv-pass-drop">${ic('upload-cloud')}<b>Thả file voice thuyết minh vào đây</b><small>hoặc bấm để chọn · MP3, WAV, M4A · tối đa 300 MB · đầu vào DUY NHẤT bắt buộc</small></div>`}
      <div class="tv-upbar" hidden><i></i></div>
    </div>
    <div class="tv-pass-stub">
      <small>CỔNG</small><b>${has ? 'OK' : '—'}</b>
      <small>GHẾ</small><b>${{ 720: '720p', 1080: '1080p', 1440: '2K', 2160: '4K' }[String(d.out_res || '1080')] || '1080p'}</b>
      <div class="tv-barcode" aria-hidden="true"></div>
      ${has ? `<button type="button" class="btn xs ghost" data-tvvoicedel title="Bỏ voice này">${ic('x')}${v.tts ? 'Bỏ voice' : 'Đổi file'}</button>` : ''}
    </div></div>`;
}
function tvRenderPass() { const b = $('#tvPassWrap'); if (b) { b.innerHTML = tvPassHtml(); hydrateIcons(b); } }
function tvVoiceExtras(st, scope) {
  const o = W.opts || {};
  if (scope === 'new' && tvVoiceSrc() === 'kokoro') {
    return `<div class="w-grid2" style="margin-top:14px">
      <label class="w-field"><span>Chữ trên hình (tên nơi, tên chương)</span><select class="input select" data-wk="caption_lang">${[['voice', `Theo ngôn ngữ voice (${tvTtsLangLabel(st.tts_voice || W.tts?.default).toLowerCase()})`], ['en', 'Tiếng Anh'], ['vi', 'Tiếng Việt']].map(([k, l]) => `<option value="${k}" ${(st.caption_lang || 'voice') === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      <label class="w-field"><span>Tên video <em>(trống = tên nơi)</em></span><input class="input" data-wk="name_" id="wName" value="${esc(W.nameDraft || '')}" placeholder="How People Live In Alaska"></label></div>
    <p class="w-hint" style="margin-top:8px">${ic('check')} Voice chuyển từ chữ đã kèm mốc thời gian từng câu → tool không cần nghe lại (không cần bộ Whisper), chữ phụ đề đúng 100% như bạn dán.</p>`;
  }
  const langs = o.narration_langs || [{ id: 'en', label: 'English' }];
  return `<div class="w-grid3" style="margin-top:14px">
      <label class="w-field"><span>Ngôn ngữ voice</span><select class="input select" data-wk="voice_lang">${langs.map((l) => `<option value="${l.id}" ${(st.voice_lang || 'en') === l.id ? 'selected' : ''}>${esc(l.label)}</option>`).join('')}</select></label>
      <label class="w-field"><span>Chữ trên hình (tên nơi, tên chương)</span><select class="input select" data-wk="caption_lang">${[['voice', 'Theo ngôn ngữ voice'], ['en', 'Tiếng Anh'], ['vi', 'Tiếng Việt']].map(([k, l]) => `<option value="${k}" ${(st.caption_lang || 'voice') === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      <label class="w-field"><span>Tên video <em>(trống = tên nơi)</em></span><input class="input" data-wk="name_" id="wName" value="${esc(W.nameDraft || '')}" placeholder="How People Live In Alaska"></label></div>
    <details class="w-more tv-script" ${st.script ? 'open' : ''}><summary>${ic('chevron-right')}Có lời gốc của voice? Dán vào để chữ chính xác 100% <span class="w-optional">Không bắt buộc</span></summary>
      <p class="w-hint" style="margin:6px 0">Tool vẫn lấy MỐC THỜI GIAN từ voice, chỉ thay chữ nhận dạng bằng lời gốc (đúng chính tả, tên riêng) — phụ đề .srt và tên nơi chuẩn hơn.</p>
      <textarea class="input" data-wk="script" rows="4" placeholder="Dán nguyên văn lời đã đọc trong file voice…">${esc(st.script || '')}</textarea></details>
    <div class="w-hint f-asr" style="margin-top:8px">${tvAsrLine(st.voice_lang || 'en')}</div>`;
}
function tvAsrLine(lang) {
  const a = W.opts?.asr; if (!a) return '';
  const key = lang === 'vi' ? 'vi' : 'whisper-small';
  const m = a.models?.[key] || {}; const job = W.asrJob;
  if (!a.engine) return `<span class="w-pill warn">${ic('alert')}Máy chưa có thư viện nghe voice</span> <span class="w-mut">chạy lại file "Hanh Trinh Studio.bat" để tự cài</span>`;
  if (job?.running) return `<span class="w-pill run"><i class="w-dot"></i>${esc(job.message || 'Đang tải…')}</span>`;
  if (m.ready && a.vad) return `<span class="w-pill ok">${ic('check')}Đã có bộ nghe voice ${lang === 'vi' ? 'tiếng Việt' : 'Whisper (đa ngữ)'}</span> <span class="w-mut">chạy offline trên máy, không tốn lượt Muse</span>`;
  return `<span class="w-pill warn">${ic('download')}Bộ nghe voice ${lang === 'vi' ? 'tiếng Việt' : 'Whisper small'} (~${m.mb || (lang === 'vi' ? 60 : 640)} MB) chưa tải</span> <button class="btn xs" data-wasr="${key}">${ic('download')}Tải ngay</button> <span class="w-mut">— không tải trước thì tool tự tải lúc nghe voice lần đầu</span>${job && job.ok === false ? ` <span class="w-pill err">${esc(job.message)}</span>` : ''}`;
}
function tvStoryForm(st, scope) {
  const o = W.opts || {};
  const opt = (k, v, label, sub = '') => `<button type="button" class="w-opt ${String(st[k]) === String(v) ? 'on' : ''}" data-wk="${k}" data-wv="${esc(v)}"><b>${esc(label)}</b>${sub ? `<small>${esc(sub)}</small>` : ''}</button>`;
  return `<label class="w-field"><span>Điểm đến <em>(trống = AI tự nhận từ lời)</em></span><div class="tv-dest">${ic('pin')}<input class="input" data-wk="destination" value="${esc(st.destination || '')}" placeholder="vd: Alaska, Na Uy, Maldives, Hà Giang…" maxlength="80"></div></label>
    ${scope === 'new' ? `<div class="f-chips tv-chips">${(o.examples || []).map((x) => `<button type="button" data-tvex="${esc(x)}" class="${st.destination === x ? 'on' : ''}">${esc(x)}</button>`).join('')}</div>` : ''}
    <div class="w-field" style="margin-top:14px"><span>Mùa / thời tiết trên hình</span><div class="w-opts tv-seasons">${(o.seasons || []).map((s) => opt('season', s.id, s.label)).join('')}</div></div>
    <label class="w-field" style="margin-top:12px"><span>Mô tả thêm nơi chốn, thời đại <em>(không bắt buộc)</em></span><input class="input" data-wk="place_notes" value="${esc(st.place_notes || '')}" placeholder="vd: làng chài ven biển phía Bắc, nhà gỗ sơn màu, hiện đại, có cảnh lịch sử đầu thế kỷ 20"></label>
    <label class="w-field" style="margin-top:12px"><span>Người dân trên hình <em>(trống = AI chọn đúng người bản địa)</em></span><input class="input" data-wk="people_text" value="${esc(st.people_text || '')}" placeholder="vd: người Inuit và người Đan Mạch, áo phao dày, mũ len"></label>
    <div class="w-field" style="margin-top:14px"><span>Người dẫn trên hình</span><div class="w-opts" style="grid-template-columns:repeat(2,1fr)">${(o.hosts || []).map((h) => opt('host', h.id, h.label.split(' (')[0], (h.label.match(/\((.*)\)/) || [])[1] || (h.id === 'traveler' ? 'dùng ảnh nhân vật bạn tải ở bước 3' : ''))).join('')}</div></div>
    ${st.host === 'traveler' ? `<label class="w-field" style="margin-top:10px"><span>Mô tả người dẫn <em>(hoặc chọn ảnh nhân vật ở mục Ảnh tham chiếu)</em></span><input class="input" data-wk="host_text" value="${esc(st.host_text || '')}" placeholder="vd: nữ du khách châu Á 28 tuổi, áo khoác đỏ, ba lô xám"></label>` : ''}
    <label class="w-field" style="margin-top:12px"><span>Ghi chú cho AI <em>(không bắt buộc)</em></span><textarea class="input" data-wk="notes" rows="2" placeholder="vd: nhiều cảnh flycam hơn; đường phố lát đá; thuyền màu xanh; tránh cảnh đêm">${esc(st.notes || '')}</textarea></label>`;
}
function farmLookForm(st, scope = 'new') {
  const o = W.opts || {};
  const opt = (k, v, label, sub = '') => `<button type="button" class="w-opt ${String(st[k]) === String(v) ? 'on' : ''}" data-wk="${k}" data-wv="${esc(v)}"><b>${esc(label)}</b>${sub ? `<small>${esc(sub)}</small>` : ''}</button>`;
  return `<div class="w-field"><span>Phong cách hình</span><div class="w-opts tv-styles">${(o.styles || []).map((s) => `<button type="button" class="w-opt w-style ${st.style === s.id ? 'on' : ''}" data-wk="style" data-wv="${s.id}"><div class="sw" style="background:${TV_STYLE_SW[s.id] || 'var(--panel-3)'}"></div><span>${esc(s.label)}</span></button>`).join('')}
      <button type="button" class="w-opt w-style ${st.style === 'custom' ? 'on' : ''}" data-wk="style" data-wv="custom"><div class="sw sw-custom"></div><span>Tự mô tả</span></button></div></div>
    <label class="w-field" style="margin-top:10px" ${st.style === 'custom' || scope === 'film' ? '' : 'hidden'} id="wStyleText"><span>${st.style === 'custom' ? 'Mô tả phong cách (tiếng Anh)' : 'Bổ sung phong cách (tiếng Anh, không bắt buộc)'}</span><textarea class="input" data-wk="style_text" rows="2">${esc(st.style_text || '')}</textarea></label>
    <div class="w-grid2" style="margin-top:14px">
      <div class="w-field"><span>Khung hình${scope === 'film' ? ' <em>(đổi sau khi vẽ thì phải vẽ lại)</em>' : ''}</span><div class="w-opts">${[['16:9', 'Ngang 16:9', 'YouTube', 22, 13], ['9:16', 'Dọc 9:16', 'Shorts, TikTok', 11, 19], ['1:1', 'Vuông 1:1', 'Bài đăng', 16, 16]].map(([v, l, s, w, h]) => `<button type="button" class="w-opt ${st.ratio === v ? 'on' : ''}" data-wk="ratio" data-wv="${v}"><span class="w-ratio"><i style="width:${w}px;height:${h}px"></i><span><b>${l}</b><small>${s}</small></span></span></button>`).join('')}</div></div>
      <div class="w-field"><span>Nhịp đổi cảnh${scope === 'film' ? ' <em>(đổi được khi chưa thiết kế cảnh)</em>' : ''}</span><div class="w-opts">${(o.paces || []).map((p) => opt('pace', p.id, p.label.split(' (')[0], (p.label.match(/\((.*)\)/) || [])[1] || '')).join('')}</div></div>
    </div>`;
}
function warRenderNew() {
  W.view = 'new'; W.cur = null; W.data = null; W.built = null;
  warRenderList();
  const o = W.opts; const d = W.draft; if (!o || !d) return;
  const main = $('#warMain');
  const sec = (n, id, icon, title, lead, body, extra = '') => `<section class="w-sec tv-stop" id="${id}"><div class="w-sec-h"><div class="w-num tv-pin">${ic(icon)}<i>${n}</i></div><div><h3>${title}</h3>${lead ? `<p>${lead}</p>` : ''}</div>${extra}</div>${body}</section>`;
  main.innerHTML = `<div class="w-new tv-new">
    <div class="w-new-head tv-hero"><div>
      <div class="tv-kicker">${ic('route')} 1 file voice → 1 phim du lịch 4K</div>
      <h1 class="w-title">Chuyến đi mới</h1>
      <p class="w-lead">Thả file MP3 thuyết minh — hoặc dán chữ để tool chuyển thành giọng đọc ngay trên máy. Tool nghe từng câu, Muse đọc toàn bộ lời để hiểu nơi chốn, chia chương, thiết kế từng cảnh (flycam, đời sống, chi tiết), vẽ ảnh, quay clip có tiếng môi trường — rồi dựng thành video khớp đúng từng lời, có quả địa cầu, tên nơi, tên chương và nhạc nền theo từng chương.</p></div>
      <div class="tv-hero-globe" aria-hidden="true"><div class="g"><i></i><i></i><i></i></div><span class="orbit">${ic('plane')}</span></div></div>
    <div class="w-steps tv-route">
      ${sec(1, 'wSecVoice', 'mic', 'Giọng đọc thuyết minh', tvVoiceLead(), `<div id="tvSrcWrap">${tvSrcSwitch()}</div><div id="tvTtsWrap">${tvVoiceSrc() === 'kokoro' ? tvTtsHtml() : ''}</div><div id="tvPassWrap" ${tvVoiceSrc() === 'kokoro' && !d.voice ? 'hidden' : ''}>${tvPassHtml()}</div><div id="wVoice">${tvVoiceExtras(d, 'new')}</div>`)}
      ${sec(2, 'wSecStory', 'pin', 'Điểm đến & câu chuyện', 'Không bắt buộc — Muse tự nhận nơi chốn, mùa, thời đại từ lời. Ghi thêm nếu muốn hình bám sát ý bạn.', `<div id="wStory">${tvStoryForm(d, 'new')}</div>`)}
      ${sec(3, 'wSecRefs', 'images', 'Ảnh tham chiếu của bạn <span class="w-optional">Không bắt buộc</span>', 'Tải ảnh người dẫn, nhân vật, ngôi làng, con thuyền, máy bay… bạn đã thiết kế hoặc chụp — mọi cảnh có mục đó sẽ đính kèm ảnh để giữ <b>đúng mặt, đúng nơi, đúng phương tiện</b> từ đầu tới cuối. Bỏ qua thì AI tự thiết kế.',
    `${tvRealCta(d)}<div class="f-upkinds"><span class="w-mut">Loại ảnh sắp tải:</span>${Object.entries(o.lib_kinds || {}).map(([k, l]) => `<button type="button" data-fupk="${k}" class="${W.upKind === k ? 'on' : ''}">${ic(WAR_KIND_ICON[k] || 'image')}${esc(l)}</button>`).join('')}</div>
        <div class="w-drop f-drop" id="wImgDrop" tabindex="0" role="button">${ic('upload-cloud')}<b>Thả ảnh vào đây hoặc bấm để chọn (nhiều ảnh cùng lúc)</b><small>Ảnh được lưu lại để dùng cho cả các video sau và chọn sẵn cho video này. Bấm bút trên ảnh để thêm mô tả / AI mô tả từ ảnh.</small><div class="w-upbar" hidden><i></i></div></div>
        <div id="wRefs" style="margin-top:12px"></div>`, `<button class="btn sm" id="wAddRef">${ic('pencil')}Thêm có mô tả</button>`)}
      ${sec(4, 'wSecQuality', 'shield', 'Làm nhanh hay làm kỹ', 'Làm kỹ vẽ nhiều bản rồi để Muse xem và chọn bản đúng nơi, đúng mùa, ít lỗi nhất.', `<div id="wQuality">${warQualityForm(d)}</div>`)}
      ${sec(5, 'wSecLook', 'mountain', 'Hình ảnh', 'Flycam + đời sống chân thực 4K, 16:9, đổi cảnh ~4 giây — nhịp phim tài liệu du lịch.', `<div id="wLook">${farmLookForm(d)}</div>`)}
      ${sec(6, 'wSecPost', 'sparkles', 'Dấu ấn kênh, âm thanh & hậu kỳ', 'Quả địa cầu tới nơi đó, tên nơi cỡ lớn, tên chương góc trên trái, logo góc trên phải, nút Đăng ký định kỳ, màn kết; giọng đọc rõ, nhạc nền dìm dưới lời.', `<div id="wPost">${warPostForm(d, 'new')}</div>`)}
      ${sec(7, 'wSecRes', 'scale', 'Độ phân giải & nâng cấp', 'Clip Muse gốc 1248×704. Chọn 720p (nhẹ), 1080p (chuẩn) hoặc nâng lên 2K / 4K; chọn dựng bằng card đồ hoạ hay CPU và chất lượng nén — điều kiện máy ghi rõ bên dưới.', `<div id="tvRes">${tvResForm(d, 'new')}</div>`)}
    </div>
    <aside class="w-aside">
      <div id="wFrame"></div>
      <div class="w-est" id="wEst"></div>
      <div id="wDisk"></div>
      <div class="w-go">
        <button class="war-cta" id="wStart">${ic('plane')}Cất cánh — làm video tự động</button>
        <button class="btn" id="wQueue">${ic('list-plus')}Thêm vào hàng chờ</button>
        <button class="btn ghost" id="wCreate">${ic('check')}Chỉ tạo, chạy từng bước sau</button>
      </div>
    </aside></div>`;
  hydrateIcons(main);
  warRenderRefs(); warRenderFrame(); warRenderEst(); tvLoadUpscale();
  if (tvVoiceSrc() === 'kokoro' || !W.tts) tvLoadTts();
}

/* ------------------------------------------------------------------ hậu kỳ (Video mới + tab Hậu kỳ & xuất) */
function warPostForm(st, scope) {
  const o = W.opts || {};
  const sel = (k, list) => `<select class="input select" data-wk="${k}">${list.map(([v, l]) => `<option value="${v}" ${String(st[k]) === String(v) ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
  const range = (k, lo, hi, step, fmt) => `<div class="w-range"><input type="range" min="${lo}" max="${hi}" step="${step}" value="${st[k]}" data-wk="${k}" data-wt="num"><b data-wout="${k}">${fmt(st[k])}</b></div>`;
  const pct = (v) => Math.round(v * 100) + '%';
  const sec = (v) => String(v).replace('.', ',') + ' giây';
  const times = (v) => (+v).toFixed(1).replace('.', ',') + '×';
  const sw = (k, label, sub = '') => `<label class="w-switch"><span>${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ''}</span><input type="checkbox" class="switch" data-wk="${k}" ${st[k] ? 'checked' : ''}></label>`;
  const positions = [['top_right', 'Góc trên phải'], ['top_left', 'Góc trên trái'], ['bottom_right', 'Góc dưới phải'], ['bottom_left', 'Góc dưới trái'], ['bottom_center', 'Giữa cạnh dưới'], ['center', 'Giữa khung']];
  const lpos = [['top_left', 'Góc trên trái'], ['top_right', 'Góc trên phải'], ['bottom_left', 'Góc dưới trái'], ['bottom_right', 'Góc dưới phải'], ['bottom_center', 'Giữa cạnh dưới']];
  const subPos = [['bottom_center', 'Giữa cạnh dưới'], ['bottom_left', 'Góc dưới trái'], ['bottom_right', 'Góc dưới phải'], ['top_left', 'Góc trên trái'], ['top_right', 'Góc trên phải']];
  const hostUrl = scope === 'film' ? W.data?.host_photo_url : W.hostUrl;
  const isWT = st.chapter_style === 'toi_gian' && !st.dest_title && !st.subscribe;
  const isTD = st.chapter_style !== 'toi_gian' && st.dest_title && st.subscribe;
  return `<div class="tv-presets"><span class="tv-presets-l">${ic('wand')} Chọn nhanh kiểu kênh</span>
    <button type="button" class="tv-preset ${isTD ? 'on' : ''}" data-tvpreset="td"><b>Kiểu nổi bật</b><small>tên nơi cỡ lớn · chương góc trên · nút Đăng ký · màu du lịch tươi</small></button>
    <button type="button" class="tv-preset ${isWT ? 'on' : ''}" data-tvpreset="wt"><b>Kiểu tối giản</b><small>chỉ tên địa danh nhỏ ở góc · màu tài liệu thật · để cảnh tự kể</small></button></div>
  <div class="tv-brand">
    <div class="w-sub tv-card"><h4>${ic('globe')} Quả địa cầu 3D</h4>${sw('globe', 'Quả địa cầu xoay tới nơi trong video', 'tool tự vẽ (không tốn lượt Muse) đúng lúc người dẫn tả vị trí — nước được tô sáng, cắm ghim + toạ độ')}
      ${st.globe ? `<div class="w-grid2" style="margin-top:8px"><div class="w-field"><span>Màu quả địa cầu</span><div class="tv-swatches">${Object.entries(TV_GLOBES).map(([k, [l, a, b]]) => `<button type="button" class="tv-sw ${st.globe_palette === k ? 'on' : ''}" data-wk="globe_palette" data-wv="${k}" title="${esc(l)}"><i style="background:radial-gradient(circle at 35% 35%, ${a} 0 22%, ${b} 23%)"></i><span>${esc(l)}</span></button>`).join('')}</div></div>
        <div class="w-field"><span>Dài khoảng</span>${range('globe_sec', 4, 12, 0.5, sec)}</div></div>` : ''}</div>
    <div class="w-sub tv-card"><h4>${ic('pin')} Tên nơi cỡ lớn</h4>${sw('dest_title', 'Hiện tên nơi giữa khung', 'đúng lúc người dẫn nói “This is Alaska.”')}
      ${st.dest_title ? `<div class="w-grid3" style="margin-top:8px"><label class="w-field"><span>Dòng nhỏ phía trên</span><input class="input" data-wk="dest_kicker" value="${esc(st.dest_kicker || '')}" placeholder="${tvLang(st) === 'vi' ? 'CUỘC SỐNG Ở' : 'HOW PEOPLE LIVE IN'}"></label>
        <div class="w-field"><span>Hiện trong</span>${range('dest_sec', 2, 8, 0.5, sec)}</div><div class="w-field"><span>Cỡ chữ</span>${range('dest_size', 0.6, 1.6, 0.1, times)}</div></div>${sw('dest_coords', 'Ghi toạ độ địa lý dưới tên nơi', 'vd 61.40°N · 152.30°W')}` : ''}</div>
    <div class="w-sub tv-card"><h4>${ic('list-ordered')} Tên chương</h4>${sw('chapters', 'Hiện tên chương ở đầu mỗi chương', 'Muse đặt tên chương theo lời (vd “The Supermarket With a Runway”) — sửa được ở tab Chương')}
      ${st.chapters ? `<div class="w-opts tv-chstyle" style="margin-top:8px;grid-template-columns:1fr 1fr"><button type="button" class="w-opt ${st.chapter_style !== 'toi_gian' ? 'on' : ''}" data-wk="chapter_style" data-wv="lon"><b>Lớn</b><small>CHAPTER 02 ── + tên đậm</small></button><button type="button" class="w-opt ${st.chapter_style === 'toi_gian' ? 'on' : ''}" data-wk="chapter_style" data-wv="toi_gian"><b>Tối giản</b><small>TÊN NHỎ GIÃN CÁCH Ở GÓC</small></button></div>
        <div class="w-grid3" style="margin-top:8px"><label class="w-field"><span>Vị trí</span>${sel('chapter_pos', lpos)}</label><div class="w-field"><span>Hiện trong</span>${range('chapter_sec', 2, 10, 0.5, sec)}</div><div class="w-field"><span>Cỡ chữ</span>${range('chapter_size', 0.6, 1.8, 0.1, times)}</div></div>` : ''}</div>
    <div class="w-sub tv-card"><h4>${ic('sparkles')} Màu nhấn của chữ</h4><div class="tv-swatches">${Object.entries(TV_ACCENTS).map(([k, [l, c]]) => `<button type="button" class="tv-sw ${st.accent === k ? 'on' : ''}" data-wk="accent" data-wv="${k}" title="${esc(l)}"><i style="background:${c}"></i><span>${esc(l)}</span></button>`).join('')}</div></div>
  </div>
  <div class="w-sub"><h4>${ic('image')} Logo kênh & màn kết</h4><div class="w-grid2">
    <div class="w-field"><span>Logo kênh <em>(PNG nền trong — đẹp nhất: logo tròn, góc trên phải)</em></span><div class="w-row"><button class="btn sm" data-wlogo="${scope}">${ic('image')}${st.logo ? 'Đổi logo' : 'Chọn logo'}</button>${st.logo ? `<button class="btn ghost sm" data-wlogodel="${scope}">${ic('x')}Bỏ logo</button>` : ''}</div>
      ${st.logo ? `<div class="w-grid2" style="margin-top:6px">${sel('logo_pos', positions)}${range('logo_size', 0.04, 0.3, 0.01, pct)}</div>${range('logo_opacity', 0.1, 1, 0.05, (v) => 'đậm ' + pct(v))}` : ''}</div>
    <div class="w-field">${sw('end_screen', 'Màn kết cuối video', 'ảnh người dẫn / logo tròn + lời chào + nút Đăng ký, đè lên cảnh cuối (không kéo dài video)')}
      ${st.end_screen ? `<div class="w-row tv-host"><div class="tv-hostimg" ${hostUrl ? `style="background-image:url('${esc(hostUrl)}')"` : ''}>${hostUrl ? '' : ic('user')}</div><div style="display:flex;flex-direction:column;gap:6px"><button class="btn xs" data-tvhost="${scope}">${ic('upload')}${st.host_photo ? 'Đổi ảnh người dẫn' : 'Ảnh người dẫn'}</button>${st.host_photo ? `<button class="btn xs ghost" data-tvhostdel="${scope}">${ic('x')}Bỏ ảnh</button>` : '<small class="w-mut">không có ảnh → dùng logo</small>'}</div></div>
        <div class="w-grid2" style="margin-top:8px"><label class="w-field"><span>Lời chào</span><input class="input" data-wk="end_text" value="${esc(st.end_text || '')}"></label><label class="w-field"><span>Dòng phụ</span><input class="input" data-wk="end_sub" value="${esc(st.end_sub || '')}"></label></div>
        <div class="w-field" style="margin-top:6px"><span>Hiện trong (giây cuối)</span>${range('end_sec', 5, 30, 1, sec)}</div>` : ''}</div></div></div>
  <div class="w-sub"><h4>${ic('bell')} Nút Đăng ký (Subscribe)</h4>${sw('subscribe', 'Hiện nút Đăng ký định kỳ', 'trượt lên → thích + đăng ký + chuông → trượt xuống')}
    ${st.subscribe ? `<div class="w-grid3" style="margin-top:8px"><div class="w-field"><span>Lần đầu sau</span>${range('sub_first', 10, 600, 5, (v) => v + ' giây')}</div>
      <div class="w-field"><span>Lặp lại mỗi</span>${range('sub_every', 60, 900, 10, (v) => (v / 60).toFixed(1).replace('.0', '').replace('.', ',') + ' phút')}</div>
      <label class="w-field"><span>Vị trí</span>${sel('sub_pos', subPos)}</label></div>` : ''}</div>
  <div class="w-sub"><h4>${ic('music')} Âm thanh</h4><div class="w-grid2">
    <div class="w-field ${scope === 'new' ? 'tvm-field' : ''}"><span>Nhạc nền</span>${scope === 'new' ? tvmNewForm(st) : tvmPostSummary(st)}</div>
    <div class="w-field"><span>Âm lượng</span><small class="w-mut">Giọng đọc (voice)</small>${range('voice_volume', 0, 2, 0.05, pct)}
      <small class="w-mut">Tiếng môi trường của clip (gió, sóng, động cơ…)</small>${range('clip_volume', 0, 1.5, 0.05, pct)}
      <small class="w-mut">Nhạc nền</small>${range('music_volume', 0, 1, 0.01, pct)}</div></div>
    <div class="w-grid2" style="margin-top:6px"><div>${sw('duck', 'Dìm tiếng clip và nhạc khi có lời', 'lời thuyết minh luôn nghe rõ')}${sw('voice_norm', 'San đều độ lớn giọng đọc', 'chuẩn YouTube -14 LUFS, không to nhỏ thất thường')}</div>
      <div>${sw('clip_audio', 'Giữ tiếng môi trường của clip', 'Muse tạo kèm từng clip — sóng, gió, chim, động cơ')}${sw('sfx_norm', 'San đều tiếng môi trường', 'clip Muse to nhỏ thất thường → nghe đều')}${sw('subtitles', 'Chữ phụ đề trên hình', 'thường để tắt — luôn xuất kèm file .srt để đăng YouTube')}</div></div></div>
  ${tvColorForm(st, scope, sw, sel)}
  ${tvFilmForm(st, scope, sw, range, sel)}
  <details class="w-more"><summary>${ic('chevron-right')}Nâng cao</summary><div class="w-grid2">
    <div>${sw('char_refs', 'Ảnh tham chiếu nhân vật', 'vẽ trước rồi đính kèm vào cảnh — giữ đúng mặt')}${sw('loc_refs', 'Ảnh tham chiếu địa điểm', 'giữ đúng ngôi làng, bến cảng, cửa hàng')}${scope === 'film' ? sw('real_refs', 'Tự tìm ẢNH THẬT của địa danh (Wikimedia Commons)', 'đính kèm ảnh chụp thật của nơi đó khi Muse vẽ → cảnh giống nơi thật; không tìm được thì Muse tự vẽ') : ''}${sw('prop_refs', 'Ảnh tham chiếu phương tiện / động vật / đồ vật', 'thuỷ phi cơ, phà, nai sừng tấm…')}${sw('auto_fix', 'Tự sửa prompt bị Muse từ chối')}</div>
    <div><label class="w-field"><span>Số ảnh đính kèm tối đa / cảnh</span>${sel('max_refs', [[0, 'Không đính kèm'], [1, '1'], [2, '2'], [3, '3 (khuyên dùng)'], [4, '4'], [5, '5']])}</label>
      <label class="w-field" style="margin-top:8px"><span>Số chat Muse thiết kế cảnh song song</span>${sel('plan_threads', [[1, '1'], [2, '2'], [3, '3 (khuyên dùng)'], [4, '4']])}</label>
      <div class="w-field" style="margin-top:8px"><span>Tăng tốc clip tối đa <em>(1,0× = tốc độ thật)</em></span>${range('clip_speed_max', 1, 1.4, 0.05, (v) => (+v).toFixed(2).replace('.', ',') + '×')}</div>
      <label class="w-field" style="margin-top:8px"><span>Khung hình / giây</span>${sel('fps', [[24, '24 — khớp clip Muse, mượt nhất (khuyên dùng)'], [25, '25'], [30, '30 (clip Muse phải chèn khung lặp → hơi giật)']])}</label>
      <label class="w-field" style="margin-top:8px"><span>Chất lượng nén</span>${sel('crf', [[16, 'Rất cao (file lớn)'], [18, 'Cao (khuyên dùng)'], [21, 'Vừa'], [24, 'Nhẹ (file nhỏ)']])}</label>
      ${sw('best_quality', 'Nén chậm, đẹp hơn', 'dựng lâu hơn 2–3 lần')}</div></div></details>`;
}

/* ------------------------------------------------------------------ MÀU VIDEO (1.1: bộ máy màu) */
const TV_PRESETS = {
  td: { chapter_style: 'lon', chapter_pos: 'top_left', dest_title: true, subscribe: true, grade: 'du_lich' },
  wt: { chapter_style: 'toi_gian', chapter_pos: 'bottom_left', dest_title: false, subscribe: false, grade: 'tai_lieu_that' },
};
function tvLookUrl(look, w) { const d = W.data; return d && W.view !== 'new' ? `${WAPI()}/${d.id}/look.jpg?look=${encodeURIComponent(look)}&w=${w}&pick=${W.lookPick || 0}` : ''; }
function tvColorForm(st, scope, sw, sel) {
  const looks = (W.opts?.grades || []).filter((g) => g.id !== 'none');
  const film = scope === 'film' && (W.data?.shot_list || []).some((s) => s.image_url || s.image);
  const cur = looks.find((g) => g.id === st.grade) || looks[0] || { id: 'none', label: 'Giữ nguyên màu' };
  const card = (g) => {
    const sw4 = (g.swatch || []).join(', ');
    const img = film ? `<img alt="" src="${esc(tvLookUrl(g.id, 360))}" onerror="this.remove()">` : '';
    return `<button type="button" class="tv-look ${st.grade === g.id ? 'on' : ''}" data-wk="grade" data-wv="${esc(g.id)}"><span class="tv-look-img" style="background:linear-gradient(120deg, ${sw4})">${img}<i>${ic('check')}</i></span><b>${esc(g.label.split(' — ')[0])}</b><small>${esc(g.note || '')}</small></button>`;
  };
  const ba = film ? `<div class="tv-ba" style="--x:50%"><img class="before" alt="" src="${esc(tvLookUrl('goc', 960))}"><img class="after" alt="" src="${esc(tvLookUrl(cur.id, 960))}"><span class="tv-ba-tag l">GỐC MUSE</span><span class="tv-ba-tag r">SAU · ${esc(cur.label.split(' — ')[0].toUpperCase())}</span><input type="range" class="tv-ba-range" min="0" max="100" value="50" aria-label="Kéo để so trước / sau"><button type="button" class="btn xs tv-ba-next" data-tvlookpick="1">${ic('refresh')}Đổi ảnh xem thử</button></div>` : '';
  return `<div class="w-sub tv-color"><h4>${ic('sunrise')} Màu video <em class="tv-new">bộ máy màu mới</em></h4>
    <p class="w-hint" style="margin:0 0 10px">Hình AI hay “lộ” vì màu quá rực, trời nhuộm, vùng tối đen kịt, mỗi cảnh một tông. Tool <b>cân từng cảnh cho đồng đều</b> rồi phủ <b>look phim</b> (LUT 3D) — mở vùng tối, trắng không cháy, nén màu gắt, giữ da người — để hình như quay bằng máy điện ảnh.${film ? ' Ảnh dưới đây là cảnh thật của video này.' : ' Mở video đã có ảnh cảnh để xem từng look trên chính hình của bạn.'}</p>
    ${ba}
    <div class="tv-looks">${looks.map(card).join('')}<button type="button" class="tv-look tv-look-none ${st.grade === 'none' ? 'on' : ''}" data-wk="grade" data-wv="none"><span class="tv-look-img">${ic('x')}</span><b>Giữ nguyên</b><small>Màu gốc của Muse, không chỉnh</small></button></div>
    <div class="w-grid2" style="margin-top:10px"><div>${sw('shot_match', 'Cân màu từng cảnh cho đồng đều', 'đo từng clip: sáng / tối, ám màu lạ, độ rực → kéo về chung 1 chuẩn (giữ cảnh đêm, tuyết, nắng chiều)')}${sw('clarity', 'Độ trong (tương phản cục bộ)', 'hình có chiều sâu như ống kính tốt, không tăng gắt tổng thể')}</div>
      <div>${sw('sharpen', 'Làm nét thích ứng', 'nét chi tiết nhỏ, không viền trắng quanh vật')}${sw('vignette', 'Tối 4 góc (vignette)')}<label class="w-field" style="margin-top:6px"><span>Hạt film</span>${sel('grain', [['off', 'Tắt (khuyên dùng)'], ['light', 'Nhẹ'], ['medium', 'Vừa'], ['strong', 'Đậm']])}</label></div></div></div>`;
}
function tvRefreshLooks() {
  const st = W.view === 'new' ? W.draft : W.data?.settings; if (!st) return;
  const box = $('.tv-color'); if (!box) return;
  const looks = W.opts?.grades || []; const cur = looks.find((g) => g.id === st.grade);
  const ba = box.querySelector('.tv-ba');
  if (ba) {
    ba.querySelector('.before').src = tvLookUrl('goc', 960);
    ba.querySelector('.after').src = tvLookUrl(st.grade || 'none', 960);
    ba.querySelector('.tv-ba-tag.r').textContent = 'SAU · ' + ((cur?.label || 'Giữ nguyên').split(' — ')[0].toUpperCase());
  }
  box.querySelectorAll('.tv-look').forEach((b) => { b.classList.toggle('on', b.dataset.wv === st.grade); const im = b.querySelector('img'); if (im) im.src = tvLookUrl(b.dataset.wv, 360); });
}

/* ------------------------------------------------------------------ ĐỘ PHÂN GIẢI + ĐIỀU KIỆN */
async function tvLoadUpscale() { try { W.upscale = await api('GET', '/api/war/upscale'); tvRenderRes(); } catch { /* ignore */ } }
const TV_UP = ['1440', '2160'];          // 1.1.2: mức cần phóng to (720p / 1080p thì không)
function tvEncItem(st) {                // 1.1.2: dòng "Dựng bằng" — card đồ hoạ tool tự nhận diện / CPU
  const mode = st.render_device || 'auto'; const e = (W.upscale || {}).encoder || {};
  if (mode === 'cpu') return [true, 'Dựng bằng CPU (đã chọn) — máy nào cũng chạy, nhưng CPU chạy hết công suất khi dựng'];
  if (!e.checked) return [null, 'Đang nhận diện card đồ hoạ để mã hoá video…'];
  if (e.encoder) return [true, `Dựng bằng ${e.label} (${e.encoder}) — CPU và RAM nhẹ hơn nhiều, nhanh hơn`];
  return [mode === 'auto' ? null : false, 'Không thấy card đồ hoạ mã hoá được (NVIDIA / Intel / AMD) — dựng bằng CPU'];
}
function tvResCond(st, total) {
  const res = String(st.out_res || '1080'); const ai = !!st.upscale_ai && TV_UP.includes(res);
  const u = W.upscale || {}; const k = res === '2160' ? 2 : res === '1440' ? 4 / 3 : 1;
  const frames = Math.round((+total || 0) * 24); const fps = Math.round((+u.fps || 7) * 0.8 * 10) / 10;
  const items = [tvEncItem(st)];
  if (res === '720') { items.push([true, '720p — nhẹ nhất, dựng nhanh nhất, file nhỏ (~½ bản 1080p) — hợp Facebook / TikTok; đăng YouTube thì nên 1080p trở lên']); return { items, ok: true }; }
  if (res === '1080') { items.push([true, '1080p — chuẩn YouTube, máy nào cũng dựng được, không cần gì thêm']); return { items, ok: true }; }
  items.push([true, `Nguồn clip Muse 1248×704 → ${res === '2160' ? '3840×2160' : '2560×1440'} (phóng ×${(1080 * k / 704).toFixed(2).replace('.', ',')})`]);
  items.push([true, `File nặng hơn ~${(k * k).toFixed(1).replace('.', ',')} lần, dựng lâu hơn ~${(k * k * 0.8).toFixed(1).replace('.', ',')} lần so với 1080p`]);
  if (!ai) { items.push([true, 'Cách Thường (ffmpeg Lanczos + làm nét): chạy mọi máy. Hình không thêm chi tiết thật, nhưng YouTube cấp chuẩn nén VP9 bitrate cao cho video 2K / 4K → bản xem trên YouTube nét, ít vỡ hơn']); return { items, ok: true }; }
  items.push([u.platform_ok !== false, u.platform_ok === false ? 'AI chỉ chạy trên Windows' : 'Windows 64-bit']);
  items.push([!!u.ready, u.ready ? 'Đã có bộ AI Real-ESRGAN (realesr-animevideov3 ×2)' : `Cần tải bộ AI ~${u.mb || 45} MB (1 lần) — bấm “Tải bộ AI”`]);
  if (u.checked_at) items.push([!!u.gpu_ok, u.gpu_ok ? `Card đồ hoạ: ${u.gpu} — chạy được, đo thật ~${u.fps} khung/giây` : (u.error || 'Card đồ hoạ không chạy được AI')]);
  else items.push([null, 'Chưa kiểm tra card đồ hoạ: cần card hỗ trợ Vulkan (NVIDIA GTX 900 / RTX, AMD RX 400+, Intel Arc / Iris Xe), VRAM ≥ 4 GB, driver mới — bấm “Kiểm tra máy”']);
  const smart = st.ai_smart !== false; const fr = Math.round(frames * (smart ? 0.75 : 1));
  items.push([true, frames ? `Thời gian AI thêm ≈ ${Math.max(1, Math.round(fr / fps / 60))} phút (${fr.toLocaleString('vi-VN')} khung ÷ ${fps} khung/giây${smart ? ' · đã trừ ~25% cảnh trơn' : ''})` : 'Thời gian AI thêm ≈ số giây video × 24 ÷ tốc độ card (RTX 3060: ~5 khung/giây gồm cả nén → video 10 phút ≈ 50 phút)']);
  if (smart) items.push([true, 'Chỉ nâng AI cảnh nhiều chi tiết (làng, rừng, phố…) — cảnh trơn (trời, biển, tuyết, cận cảnh mịn) phóng thường: nhanh hơn, mắt thường khó thấy khác']);
  items.push([true, 'Ổ trống thêm ~1,5 GB cho khung hình tạm (tự xoá sau khi xong)']);
  return { items, ok: !!(u.ready && u.gpu_ok) };
}
function tvResForm(st, scope) {
  const total = scope === 'film' ? (W.data?.duration || 0) : (W.voiceInfo?.duration || 0);
  const res = String(st.out_res || '1080');
  const card = (id, name, sub, px) => `<button type="button" class="w-opt tv-res ${res === id ? 'on' : ''}" data-wk="out_res" data-wv="${id}"><b>${name}</b><small>${px}</small><em>${sub}</em></button>`;
  const cond = tvResCond(st, total); const u = W.upscale || {}; const job = u.jobs || {};
  const dev = st.render_device || 'auto'; const q = st.enc_quality || (st.best_quality ? 'best' : 'balanced');
  const e = u.encoder || {}; const gpuName = e.encoder ? e.label.replace('card đồ hoạ ', '') : '';
  const opt = (key, id, cur, name, sub) => `<button type="button" class="w-opt ${cur === id ? 'on' : ''}" data-wk="${key}" data-wv="${id}"><b>${name}</b><small>${sub}</small></button>`;
  return `<div class="w-opts tv-reses">${card('720', 'HD 720p', 'nhẹ nhất · Facebook / TikTok', '1280×720')}${card('1080', 'Full HD 1080p', 'chuẩn YouTube', '1920×1080')}${card('1440', '2K 1440p', 'YouTube nét hơn', '2560×1440')}${card('2160', '4K 2160p', 'khuyên dùng khi đăng YouTube', '3840×2160')}</div>
    <p class="tv-yt4k">${ic('video')}<span><b>Đăng YouTube nên xuất 4K</b> — kể cả nâng bằng ffmpeg: YouTube cấp bộ nén chất lượng cao (VP9 / AV1, bitrate gấp nhiều lần) cho video tải lên 4K, nên <b>người xem 1080p cũng thấy nét hơn</b> rõ rệt. Các kênh phim tài liệu du lịch lớn đều tải lên 4K. File nặng hơn ~2,5 lần, dựng lâu hơn ~2 lần.</span></p>
    <div class="tv-encrow"><span class="tv-encl">${ic('cpu')}Dựng bằng</span><div class="w-opts tv-encs">${opt('render_device', 'auto', dev, 'Tự động', e.checked ? (e.encoder ? `máy có ${esc(gpuName)} → dùng card` : 'không thấy card → CPU') : 'tự nhận card đồ hoạ')}${opt('render_device', 'gpu', dev, 'Card đồ hoạ (VGA)', 'NVIDIA / Intel / AMD · CPU, RAM nhẹ')}${opt('render_device', 'cpu', dev, 'CPU', 'như bản cũ · máy nào cũng chạy')}</div></div>
    <div class="tv-encrow"><span class="tv-encl">${ic('sliders')}Chất lượng nén</span><div class="w-opts tv-encs">${opt('enc_quality', 'fast', q, 'Nhanh', 'file nhỏ hơn ~35%')}${opt('enc_quality', 'balanced', q, 'Cân bằng', 'khuyên dùng')}${opt('enc_quality', 'best', q, 'Cao nhất', 'nét nhất · file to hơn')}</div></div>
    ${TV_UP.includes(res) ? `<div class="w-opts tv-ways" style="grid-template-columns:repeat(2,1fr);margin-top:10px">
        <button type="button" class="w-opt ${!st.upscale_ai ? 'on' : ''}" data-tvai="0"><b>${ic('zap')}Thường (ffmpeg)</b><small>mọi máy · nhanh · không thêm chi tiết thật</small></button>
        <button type="button" class="w-opt ${st.upscale_ai ? 'on' : ''}" data-tvai="1"><b>${ic('cpu')}AI Real-ESRGAN (GPU)</b><small>vẽ thêm chi tiết · cần card đồ hoạ · lâu hơn</small></button></div>
      ${st.upscale_ai ? `<label class="w-switch" style="margin-top:10px"><span>Chỉ nâng AI cảnh nhiều chi tiết<small>bỏ qua cảnh trời / biển / tuyết trơn — thường nhanh hơn 20–40%</small></span><input type="checkbox" class="switch" data-wk="ai_smart" ${st.ai_smart !== false ? 'checked' : ''}></label>` : ''}
      ${st.upscale_ai ? `<div class="w-field" style="margin-top:10px"><span>Độ AI <em>(phần còn lại trộn bản Lanczos để giữ kết cấu tự nhiên — 70% khuyên dùng)</em></span><div class="w-range"><input type="range" min="0.3" max="1" step="0.05" value="${st.ai_blend}" data-wk="ai_blend" data-wt="num"><b data-wout="ai_blend">${Math.round(st.ai_blend * 100)}%</b></div></div>` : ''}` : ''}
    <div class="tv-cond ${cond.ok ? 'ok' : 'warn'}"><h5>${ic(cond.ok ? 'check' : 'alert')} Điều kiện để ${!TV_UP.includes(res) ? `xuất ${res}p` : `nâng lên ${res === '2160' ? '4K' : '2K'}${st.upscale_ai ? ' bằng AI' : ''}`}</h5>
      <ul>${cond.items.map(([okv, text]) => `<li class="${okv === true ? 'y' : okv === false ? 'n' : 'q'}">${ic(okv === true ? 'check' : okv === false ? 'x' : 'alert')}<span>${esc(text)}</span></li>`).join('')}</ul>
      ${TV_UP.includes(res) && st.upscale_ai ? `<div class="w-row" style="margin-top:8px">${!u.ready ? `<button class="btn xs" data-tvup="download" ${job.running ? 'disabled' : ''}>${ic('download')}Tải bộ AI (~${u.mb || 45} MB)</button>` : ''}<button class="btn xs" data-tvup="check" ${job.running ? 'disabled' : ''}>${ic('cpu')}Kiểm tra máy</button>${job.message ? `<span class="w-pill ${job.running ? 'run' : job.ok ? 'ok' : 'err'}">${job.running ? '<i class="w-dot"></i>' : ''}${esc(job.message)}</span>` : ''}</div>
        ${!cond.ok ? '<p class="w-hint" style="margin:8px 0 0">Chưa đủ điều kiện: tool vẫn dựng được — lúc dựng sẽ tự chuyển sang cách Thường (ffmpeg) và ghi chú trong nhật ký.</p>' : ''}` : ''}</div>`;
}
function tvRenderRes() {
  const box = $('#tvRes'); if (!box) return;
  const st = W.view === 'new' ? W.draft : W.data?.settings; if (!st) return;
  box.innerHTML = tvResForm(st, W.view === 'new' ? 'new' : 'film'); hydrateIcons(box);
}

/* ------------------------------------------------------------------ xem trước khung hình + ước lượng */
function warRenderFrame(st = W.draft, box = $('#wFrame'), bgUrl = '') {
  if (!box || !st) return;
  const r = st.ratio === '9:16' ? 'r916' : st.ratio === '1:1' ? 'r11' : '';
  const sel = [...W.libSel].map((id) => W.lib.find((x) => x.id === id)).find((x) => x && x.ref_url && ['location', 'style'].includes(x.kind));
  const bg = bgUrl || sel?.ref_url || '';
  const filters = { tai_lieu_that: 'contrast(.96) saturate(.86) brightness(1.03)', dien_anh_am: 'contrast(1.04) saturate(.88) sepia(.12)', trong_veo: 'brightness(1.06) saturate(.84) hue-rotate(4deg)', du_lich: 'brightness(1.04) saturate(1.05)', gio_vang: 'brightness(1.03) saturate(.95) sepia(.2)', bac_au_lanh: 'brightness(1.04) saturate(.9) hue-rotate(6deg)', dien_anh_teal: 'contrast(1.08) saturate(1.06) hue-rotate(-6deg)', trong_treo: 'brightness(1.1) saturate(1.12)', sang_tuoi: 'brightness(1.06) saturate(1.18)', tu_nhien: 'saturate(1.02)', none: 'none' };
  const pos = { center: 'left:50%;top:50%;transform:translate(-50%,-50%)', bottom_right: 'right:3%;bottom:5%', bottom_left: 'left:3%;bottom:5%', top_right: 'right:3%;top:5%', top_left: 'left:3%;top:5%', bottom_center: 'left:50%;bottom:5%;transform:translateX(-50%)' };
  const dest = (W.data?.destination || st.destination || 'ALASKA').toUpperCase();
  const vi = tvLang(st) === 'vi';
  const firstCap = (W.data?.chapters || []).find((c) => !c.intro && c.caption)?.caption || (vi ? 'Siêu thị có đường băng' : TX.travel.labelSample);
  const logoUrl = W.data?.logo_url || W.logoUrl;
  const acc = (TV_ACCENTS[st.accent] || TV_ACCENTS.cam)[1];
  const g = TV_GLOBES[st.globe_palette] || TV_GLOBES.hanh_trinh;
  box.innerHTML = `<div class="w-frame tv-frame ${r} ${st.vignette ? 'vignette' : ''}" style="--acc:${acc}">
    <div class="bg ${bg ? '' : 'tv-sky'}" style="${bg ? `background-image:url('${esc(bg)}');` : ''}filter:${filters[st.grade] || 'none'}"></div>
    <div class="vg"></div>
    ${st.chapters ? (st.chapter_style === 'toi_gian' ? `<div class="tv-chap tv-chap-min ${esc(st.chapter_pos || 'bottom_left')}" style="--s:${+st.chapter_size || 1}">${esc(firstCap)}</div>` : `<div class="tv-chap ${esc(st.chapter_pos || 'top_left')}" style="--s:${+st.chapter_size || 1}"><small>${vi ? 'CHƯƠNG' : 'CHAPTER'} 01 <i></i></small><b>${esc(firstCap)}</b></div>`) : ''}
    ${st.dest_title ? `<div class="tv-dtitle" style="--s:${+st.dest_size || 1}"><small><i></i>${esc(st.dest_kicker || (vi ? 'CUỘC SỐNG Ở' : 'HOW PEOPLE LIVE IN'))}<i></i></small><b>${esc(dest)}</b>${st.dest_coords ? '<em>61.40°N · 152.30°W</em>' : ''}</div>` : ''}
    ${st.globe ? `<div class="tv-miniglobe" title="Quả địa cầu 3D (tool tự vẽ)" style="--ga:${g[1]};--gb:${g[2]}"><i></i></div>` : ''}
    ${st.logo && logoUrl ? `<div class="lg" style="${pos[st.logo_pos] || pos.top_right};width:${Math.round((st.logo_size || .06) * 100)}%;opacity:${st.logo_opacity};background-image:url('${esc(logoUrl)}')"></div>` : `<div class="lg f-logo-ph" style="${pos[st.logo_pos] || pos.top_right};width:${Math.round((st.logo_size || .06) * 100)}%" title="Chỗ logo kênh">${ic('compass')}</div>`}
    ${st.subscribe ? `<div class="f-sub ${esc(st.sub_pos || 'bottom_center')}" style="--s:1"><i class="lk">${ic('check')}</i><b>${esc(st.sub_text || 'SUBSCRIBE')}</b><i class="bl">${ic('bell')}</i></div>` : ''}
    ${st.subtitles ? '<div class="f-subt box">Here, the road simply ends.</div>' : ''}
    <span class="note">Xem trước bố cục: tên nơi · tên chương · logo · nút Đăng ký · màu</span></div>`;
}
function warRenderEst() {
  const box = $('#wEst'); if (!box) return;
  const d = W.draft; const v = W.voiceInfo; const sec = shotSecOf(d);
  const dur = v?.duration || 0; const shots = dur ? tvShots(dur, d) : 0;
  const ky = d.quality === 'ky'; const n = d.img_candidates || 3;
  const accounts = shots ? Math.max(1, Math.ceil((shots * (ky && (d.clip_tries || 1) > 1 ? 1.35 : 1.05)) / 190)) : 0;
  const resLabel = { 720: 'HD 720p', 1080: '1080p', 1440: '2K 1440p', 2160: '4K 2160p' }[String(d.out_res || '1080')];
  box.innerHTML = `<h4>${ic('ticket')} Lịch trình chuyến đi</h4><dl>
    <dt>Voice</dt><dd>${v ? `<span class="tv-fn" title="${esc(v.name || '')}">${esc(v.name || '')}</span> · ${warDur(dur)}` : '<span class="w-mut">chưa có — thả file MP3</span>'}</dd>
    <dt>Điểm đến</dt><dd>${esc(d.destination || 'AI tự nhận từ lời')}</dd>
    <dt>Số cảnh (~${String(sec).replace('.', ',')} giây/cảnh)</dt><dd>${shots ? `≈ ${shots}` : '—'}</dd>
    <dt>Chế độ</dt><dd>${ky ? `Làm kỹ · ${n} bản/cảnh` : 'Làm nhanh'}</dd>
    <dt>Ảnh cảnh Muse vẽ</dt><dd>${shots ? `≈ ${ky ? shots * n : shots}` : '—'}</dd>
    <dt>Clip Muse quay</dt><dd>${shots ? `≈ ${shots}${ky && (d.clip_tries || 1) > 1 ? ' + bản quay lại' : ''}` : '—'}</dd>
    <dt>Quả địa cầu</dt><dd>${d.globe ? 'tool tự vẽ · 0 lượt Muse' : 'tắt'}</dd>
    <dt>Tham chiếu của bạn</dt><dd>${W.libSel.size} mục</dd>
    <dt>Nhạc nền</dt><dd>${{ auto: 'Muse soạn', local: 'Tool tự soạn', upload: `Nhạc của bạn (${(d.music_tracks || []).length} bài)`, none: 'Không' }[d.music_mode] || ''}</dd>
    <dt>Xuất</dt><dd>${resLabel}${d.upscale_ai && TV_UP.includes(String(d.out_res)) ? ' · AI' : ''}</dd></dl>
    <p class="w-hint">${shots ? `Mỗi tài khoản Muse quay được khoảng 200 clip / 24 giờ → video ${shots} cảnh cần khoảng <b>${accounts} tài khoản</b> để xong trong 1 ngày; nhiều tài khoản = nhanh hơn.` : 'Thả file voice để biết video dài bao nhiêu, bao nhiêu cảnh, cần mấy tài khoản Muse.'}</p>`;
  hydrateIcons(box);
  farmDiskEstimate();
}
async function warCreate(mode) {
  const d = W.draft;
  // 1.3: chế độ chuyển chữ — đã dán chữ mà chưa chuyển (hoặc chữ / giọng / tốc độ đổi sau lần chuyển trước) → tự chuyển
  // thành giọng đọc rồi làm tiếp đúng nút đã bấm (chủ tool: bấm Cất cánh là tool tự lo, không bắt quay lại bấm nút)
  if (tvVoiceSrc() === 'kokoro' && tvTtsWords(d.tts_text) && (!d.voice || !W.voiceInfo?.tts || W.ttsFrom !== tvTtsKey())) {
    W.ttsAfter = mode;
    if (!W.tts?.job?.running) await tvTtsAct('make', null);
    if (!W.tts?.job?.running) { W.ttsAfter = null; return; }        // không bắt đầu được (lỗi đã báo)
    const what = { start: 'cất cánh', queue: 'thêm vào hàng chờ', create: 'tạo video' }[mode] || 'làm tiếp';
    toast(`Đang chuyển chữ thành giọng đọc — xong tool tự ${what}`, 'info', 6000);
    $('#tvTtsJob')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    return;
  }
  if (!d.voice) {
    if (tvVoiceSrc() === 'kokoro') { toast('Dán lời thuyết minh vào ô trước — voice là đầu vào duy nhất bắt buộc', 'warn'); $('#wSecVoice [data-tvtts="text"]')?.scrollIntoView({ behavior: 'smooth', block: 'center' }); $('#wSecVoice [data-tvtts="text"]')?.focus(); return; }
    toast('Thả file voice MP3 trước — đây là đầu vào duy nhất bắt buộc', 'warn'); $('#tvPass')?.focus(); $('#tvPass')?.scrollIntoView({ behavior: 'smooth', block: 'center' }); return;
  }
  const name = $('#wName')?.value.trim() || '';
  const settings = { ...d, narration: 'voice' };
  delete settings.tts_text;
  try {
    const dk = await api('POST', '/api/disk/estimate', { settings, lib_ids: [...W.libSel], kind: 'travel' });
    if (!dk.enough && mode !== 'create' && !await confirmDialog(`<b>Có thể không đủ chỗ trống.</b><br>${esc(dk.message)}.<br><br>Vẫn bắt đầu? (khi ổ sắp đầy tool tự tạm dừng chờ, không mất gì đã làm)`, { ok: 'Vẫn bắt đầu', danger: true })) return;
  } catch { /* đo ổ lỗi không chặn tạo video */ }
  const btn = $(mode === 'start' ? '#wStart' : mode === 'queue' ? '#wQueue' : '#wCreate'); if (btn) btn.disabled = true;
  try {
    const p = await api('POST', WAPI(), { name, settings, lib_ids: [...W.libSel], start: mode === 'start', queue: mode === 'queue' });
    warSaveDraft();
    W.nameDraft = ''; Object.assign(W.draft, { voice: '', voice_name: '', script: '', destination: '', title_text: '', place_notes: '', notes: '', tts_text: '' }); W.voiceInfo = null; W.ttsFrom = '';
    toast(mode === 'start' ? 'Cất cánh! Tool đang nghe voice, Muse sẽ đọc lời và thiết kế từng cảnh' : mode === 'queue' ? 'Đã thêm vào hàng chờ' : 'Đã tạo video', 'success', 5000);
    if (!W.list.some((x) => x.id === p.id)) W.list.unshift(p);
    W.tab = 'overview';
    warOpen(p.id);
    if (mode === 'queue') warLoadQueue();
  } catch (e) { toast(e.message, 'error', 6000); }
  finally { if (btn) btn.disabled = false; }
}

/* ------------------------------------------------------------------ CHI TIẾT VIDEO */
function warSteps() { return TV_STEPS; }
function warStepState(d) {
  const shots = d.shot_list || []; const n = shots.length || 0; const st = d.settings || {};
  const imgs = shots.filter((s) => s.image_url).length, clips = shots.filter((s) => s.clip_url).length, planned = shots.filter((s) => s.scene).length;
  const order = ['new', 'need_voice', 'transcribing', 'transcribed', 'analyzing', 'analyzed', 'planning', 'planned', 'globe', 'music', 'refs', 'images', 'clips', 'ready', 'rendering', 'youtube', 'done'];
  const after = (k) => order.indexOf(d.status) > order.indexOf(k);
  const cues = (d.cue_list || []).length; const yt = d.youtube || {}; const g = (d.globe_shots || []).length;
  const gdone = shots.filter((s) => s.globe && s.clip_url).length;
  return {
    voice: { done: cues > 0, small: cues ? `${cues} câu · ${warDur(d.asr?.duration)}` : st.voice ? 'chờ nghe' : 'chưa có voice' },
    analyze: { done: (d.chapters || []).length > 0, small: (d.chapters || []).length ? `${esc(d.destination || '?')} · ${(d.chapters || []).length} chương` : '—' },
    plan: { done: n > 0 && planned === n, p: n ? planned / n : 0, small: n ? `${planned}/${n} cảnh` : '—' },
    globe: { done: !st.globe || (g > 0 && gdone === g), small: !st.globe ? 'tắt' : g ? (gdone === g ? 'đã vẽ' : `${g} cảnh`) : '—' },
    music: (() => {           // 1.3.0: theo từng phần nhạc (tab Nhạc nền)
      const mp = d.music_plan?.parts || []; const hv = mp.filter((x) => x.track).length; const gen = ['auto', 'local'].includes(st.music_mode);
      if (st.music_mode === 'none') return { done: true, small: 'không dùng' };
      if (!mp.length) return { done: !!st.music || !gen, small: st.music ? 'đã có' : 'chưa có' };
      return { done: hv === mp.length || (!gen && hv > 0), p: mp.length ? hv / mp.length : 0, small: hv ? `${hv}/${mp.length} phần · bấm để chỉnh` : gen ? 'chưa có' : 'chọn nhạc của bạn' };
    })(),
    refs: { done: d.refs_done > 0 && (after('refs') || d.refs_done >= d.refs_total), small: `${d.refs_done || 0}/${d.refs_total || 0} có ảnh` },
    images: { done: n > 0 && imgs === n, p: n ? imgs / n : 0, small: `${imgs}/${n}` },
    clips: { done: n > 0 && clips === n, p: n ? clips / n : 0, small: `${clips}/${n}` },
    render: { done: !!d.video_url, small: d.video_url ? warDur(d.duration) : 'chưa dựng' },
    youtube: { done: (yt.thumbs || []).length > 0, small: (yt.titles || []).length ? `${(yt.titles || []).length} tiêu đề · ${(yt.thumbs || []).length} ảnh` : 'tiêu đề + thumbnail' },
  };
}
function warRenderRail() {
  const d = W.data; const s = warStepState(d);
  $('#wRail').innerHTML = warSteps(d).map((x, i) => {
    const st = s[x.k]; const active = x.st.includes(d.status) || (x.k === 'voice' && d.status === 'need_voice');
    const cls = active ? 'active' : st.done ? 'done' : st.p > 0 ? 'part' : '';
    return `<button type="button" class="${cls}" style="${st.p > 0 && !st.done ? `--p:${Math.round(st.p * 100)}%` : ''}" data-wstep="${x.k}" title="Chạy riêng bước ${esc(x.label)}"><span class="tv-stopno">${ic(x.icon)}</span><b>${esc(x.label)}</b><small>${active ? 'đang chạy…' : st.small}</small></button>`;
  }).join('');
  hydrateIcons($('#wRail'));
}
function warRenderHead() {
  const d = W.data; const busy = warBusy(d); const st = d.settings || {};
  const styles = Object.fromEntries((W.opts?.styles || []).map((e) => [e.id, e.label]));
  const ql = (W.opts?.qualities || []).find((q) => q.id === st.quality)?.label || '';
  const res = { 720: '720p', 1080: '1080p', 1440: '2K', 2160: '4K' }[String(st.out_res || '1080')];
  $('#wHead').innerHTML = `<div class="w-head tv-head"><div style="min-width:0;flex:1"><div class="tv-kicker">${ic('pin')} ${esc(d.destination || st.destination || 'Điểm đến chưa rõ')}${d.country && d.country !== d.destination ? ` · ${esc(d.country)}` : ''}${d.lat != null ? ` · ${Math.abs(d.lat).toFixed(2)}°${d.lat >= 0 ? 'N' : 'S'} ${Math.abs(d.lon).toFixed(2)}°${d.lon >= 0 ? 'E' : 'W'}` : ''}</div><h1 class="w-title">${esc(d.name)}</h1>
    <div class="w-head-meta"><span class="w-pill ${d.status === 'done' ? 'ok' : d.status === 'error' ? 'err' : busy ? 'run' : ''}">${busy ? '<i class="w-dot"></i>' : ''}${esc(warStatusLabel(d.status))}</span>
      <span>${ic('mic')} ${st.voice ? esc((st.voice_name || 'voice').slice(0, 40)) : 'chưa có voice'}</span><span>${ic('clock')} ${warDur(d.duration)}</span><span>${esc(styles[st.style] || 'Phong cách riêng')}</span>${ql ? `<span>${ic(st.quality === 'ky' ? 'shield' : 'zap')}${esc(ql)}</span>` : ''}<span>${esc(st.ratio || '')} · ${res}${st.upscale_ai && res !== '1080p' ? ' AI' : ''}</span></div></div>
    <div class="w-row">${warClockHtml(d)}${busy ? `<button class="btn danger" data-wact="stop">${ic('square')}Dừng</button>`
      : d.status === 'done' ? `<button class="btn" data-wrun="render">${ic('film')}Dựng lại video</button><button class="war-cta sm" data-wrun="continue">${ic('play')}Chạy tiếp phần thiếu</button>`
        : !st.voice ? `<button class="war-cta sm" data-wvoice="film">${ic('upload')}Tải voice lên</button>`
          : `<button class="war-cta sm" data-wrun="continue">${ic('plane')}${d.status === 'new' ? 'Cất cánh — làm video tự động' : 'Chạy tiếp'}</button>`}
      <button class="btn tv-folder-btn" data-wact="folder" title="Mở thư mục chứa video, ảnh, clip, nhạc, thumbnail của phim này">${ic('folder-open')}Thư mục video</button>
      <button class="btn ghost" data-wact="delete" title="Xoá video" ${busy ? 'disabled' : ''}>${ic('trash')}</button></div></div>`;
  hydrateIcons($('#wHead'));
  warClockStart(d);
}
function warRenderTabs() {
  const d = W.data; const n = (d.shot_list || []).length;
  const cast = (d.characters || []).length + (d.locations || []).length + (d.props || []).length;
  const tabs = [['overview', 'Tổng quan', ''], ['voice', 'Voice & lời', (d.cue_list || []).length || ''], ['script', 'Chương', (d.chapters || []).length || ''], ['shots', 'Cảnh', n || ''], ['cast', TX.travel.castTab, cast || ''], ['youtube', 'YouTube', (d.youtube?.thumbs || []).length || ''], ['post', 'Hậu kỳ & xuất', ''], ['settings', 'Nội dung & hình', '']];
  $('#wTabs').innerHTML = tabs.map(([k, l, c]) => `<button type="button" data-wtab="${k}" class="${W.tab === k ? 'on' : ''}">${esc(l)}${c !== '' ? `<b>${c}</b>` : ''}</button>`).join('');
}
function tvGlobeUrl(d, w = '') {
  if (d.lat == null || d.lon == null) return '';
  const names = (d.highlight || []).join('|');
  return `/api/war/globe.png?lat=${encodeURIComponent(d.lat)}&lon=${encodeURIComponent(d.lon)}&names=${encodeURIComponent(names)}&label=${encodeURIComponent(d.destination || '')}&palette=${encodeURIComponent(d.settings?.globe_palette || 'hanh_trinh')}${w}`;
}
function warPaneOverview(d) {
  const shots = d.shot_list || []; const n = shots.length;
  const imgs = shots.filter((s) => s.image_url).length, clips = shots.filter((s) => s.clip_url).length;
  const cap = d.capacity || {};
  const gurl = tvGlobeUrl(d);
  return `<div class="w-over"><div>
      ${d.video_url ? `<div class="w-player"><video controls preload="metadata" poster="${esc(d.thumb_url || '')}" src="${esc(d.video_url)}"></video></div>
        <div class="w-row" style="margin-top:10px"><button class="btn" data-wact="openvideo">${ic('external')}Mở file video</button><button class="btn" data-wact="folder">${ic('folder-open')}Mở thư mục video</button>
          <a class="btn ghost" href="${WAPI()}/${d.id}/file/youtube" download>${ic('download')}Mô tả YouTube (mốc chương)</a><a class="btn ghost" href="${WAPI()}/${d.id}/file/srt" download>${ic('download')}Phụ đề .srt</a><a class="btn ghost" href="${WAPI()}/${d.id}/file/prompts" download>${ic('download')}Prompt .json</a></div>`
      : `<div class="w-player empty tv-empty"><div>${ic('plane')}<p>Video chưa dựng. ${warBusy(d) ? 'Tool đang làm — có thể đóng cửa sổ này, tiến độ vẫn chạy.' : 'Bấm <b>Chạy tiếp</b> ở trên để làm tiếp phần còn thiếu.'}</p></div></div>`}
      ${farmYtMini(d)}
      <div class="w-box tv-destbox" style="margin-top:14px">${gurl ? `<img class="tv-globeimg" src="${esc(gurl)}" alt="Quả địa cầu: ${esc(d.destination || '')}" loading="lazy">` : ''}
        <div><h4>${ic('compass')} ${d.destination ? `${esc(d.destination)}${d.destination_vi && d.destination_vi !== d.destination ? ` <i class="w-mut">(${esc(d.destination_vi)})</i>` : ''}` : 'Điểm đến'}</h4>
        ${d.period || d.summary_text ? `<p style="margin:0;line-height:1.6;color:var(--text-2)">${esc(d.summary_text || '')}</p><p class="w-hint" style="margin:8px 0 0">${esc(d.period || '')}</p>${d.locals ? `<p class="w-hint" style="margin:4px 0 0">${ic('users')} ${esc(d.locals)}</p>` : ''}${(d.corrections || []).length ? `<p class="w-hint" style="margin:6px 0 0">${ic('pencil')} Đã sửa tên nghe nhầm: ${d.corrections.map((f) => `${esc(f.from)} → <b>${esc(f.to)}</b>`).join(', ')}</p>` : ''}`
        : '<p class="w-hint" style="margin:0">Chưa có — có sau bước Phân tích lời (Muse đọc toàn bộ lời thuyết minh).</p>'}</div></div>
    </div><div style="display:flex;flex-direction:column;gap:12px">
      <div class="w-stats"><div class="w-stat"><b>${n}</b><span>cảnh</span></div><div class="w-stat"><b>${(d.chapters || []).length}</b><span>chương</span></div><div class="w-stat"><b>${imgs}/${n}</b><span>ảnh cảnh</span></div><div class="w-stat"><b>${clips}/${n}</b><span>clip động</span></div></div>
      ${warQcBox(d)}
      ${tvRealBox(d)}
      <div class="w-box"><h4>${ic('users')} Tài khoản Muse</h4><p class="w-hint" style="margin:0">${cap.accounts ? `${cap.accounts} tài khoản sẵn sàng · ${cap.slots} ảnh và ${cap.vid_slots} clip chạy cùng lúc` : 'Chưa có tài khoản nào sẵn sàng — vào tab <b>Tài khoản Muse</b> để thêm và đăng nhập.'}</p>
        ${(cap.vid_off || []).length ? `<p class="w-hint">${(cap.vid_off || []).slice(0, 4).map((x) => `${esc(x.name)}: ${esc(x.why)}`).join('<br>')}</p>` : ''}</div>
      ${d.status !== 'done' ? farmDiskBox(d.disk, 'Dung lượng còn cần') : ''}
      <div class="w-box"><h4>${ic('folder')} Thư mục video</h4><p class="w-hint" style="margin:0;word-break:break-all">${esc(d.out_dir || '—')}</p></div>
    </div></div>`;
}
function farmPaneScript(d) {
  const shots = d.shot_list || []; const chapters = d.chapters || [];
  if (!chapters.length) return `<div class="w-empty">${ic('compass')}<h3>Chưa có chương</h3><p>${esc(TX.travel.scriptEmpty)} Bấm <b>Cất cánh — làm video tự động</b> ở trên.</p></div>`;
  const by = {}; for (const s of shots) (by[s.stage] = by[s.stage] || []).push(s);
  const busy = warBusy(d); const vi = tvLang(d.settings) === 'vi';
  return `<div class="w-over"><div class="f-script tv-chapters">${chapters.map((c, i) => {
    const list = by[c.stage] || [];
    return `<section class="f-chapter ${c.intro ? 'intro' : ''}"><div class="f-chapter-h"><span class="tv-chno">${c.intro ? ic('sunrise') : String(i).padStart(2, '0')}</span><div style="flex:1;min-width:0">
        <div class="w-row" style="gap:8px"><input class="input tv-capin" data-tvcap="${esc(c.stage)}" value="${esc(c.caption || '')}" placeholder="${c.intro ? (vi ? 'Mở đầu (không hiện chữ)' : 'Cold open (no title)') : 'Tên chương hiện trên hình'}" ${c.intro ? 'disabled' : ''} maxlength="60" title="Tên chương hiện trên hình — sửa xong bấm Dựng lại video"></div>
        <small>${esc(c.name || '')} · ${list.length} cảnh${list.length ? ` · từ ${warT(list[0].start)}` : ''}${c.era === 'past' ? ' · <b>lịch sử (ảnh tư liệu)</b>' : ''}</small></div></div>
      <p class="f-plan">${esc(c.plan || '')}</p>
      ${list.map((s) => `<div class="f-beat ${s.globe ? 'tv-globebeat' : ''}" data-ws="${s.id}"><time data-wcue="${s.start}">${warT(s.start)}</time><span>${s.globe ? `${ic('globe')}<b>Quả địa cầu</b> · ` : ''}${s.text ? `“${esc(s.text)}”` : '<em class="w-mut">(nhạc / flycam chuyển cảnh)</em>'}${s.vi ? `<small class="f-vi">${esc(s.vi)}</small>` : ''}</span><button class="btn xs ghost" data-wbeat="${s.id}" title="Sửa nội dung cảnh">${ic('pencil')}</button></div>`).join('')}</section>`;
  }).join('')}</div>
    <div style="display:flex;flex-direction:column;gap:12px">
      <div class="w-box"><h4>${ic('list-ordered')} Chương</h4><p class="w-hint" style="margin:0">${chapters.length} chương · ${shots.length} cảnh · ${warDur(tlTotal(d))}. Sửa <b>tên chương</b> ngay trong ô (tự lưu) rồi bấm <b>Dựng lại video</b> — không tốn lượt Muse. Bấm mốc giờ để xem cảnh trên dải cảnh.</p></div>
      <div class="w-box"><h4>${ic('rotate')} Làm lại</h4><p class="w-hint" style="margin:0 0 8px">Muse chia chương / đặt tên chưa ưng: <b>Phân tích lại lời</b> (cảnh sẽ được thiết kế lại). Muốn sửa hình 1 cảnh: tab Cảnh → chọn cảnh → AI viết lại mô tả + Vẽ lại.</p>
        <div class="w-row"><button class="btn xs" data-tvreanalyze ${busy ? 'disabled' : ''}>${ic('compass')}Phân tích lại lời</button><button class="btn xs" data-wstep="plan" ${busy ? 'disabled' : ''}>${ic('wand')}Thiết kế lại các cảnh</button></div></div>
      <div class="w-box"><h4>${ic('download')} Tải về</h4><div class="w-row"><a class="btn xs ghost" href="${WAPI()}/${d.id}/file/script" download>${ic('download')}Kịch bản .txt</a><a class="btn xs ghost" href="${WAPI()}/${d.id}/file/youtube" download>${ic('download')}Mô tả YouTube</a><a class="btn xs ghost" href="${WAPI()}/${d.id}/file/prompts" download>${ic('download')}Prompt .json</a>${(d.cue_list || []).length ? `<a class="btn xs ghost" href="${WAPI()}/${d.id}/file/srt" download>${ic('download')}Phụ đề .srt</a>` : ''}</div></div>
    </div></div>`;
}
function farmPaneVoice(d) {
  const st = d.settings || {}; const cues = d.cue_list || []; const busy = warBusy(d);
  return `<div class="w-over"><div>
      <div class="w-box tv-voicebox"><h4>${ic('mic')} File voice</h4>
        ${st.voice ? `<p class="w-hint" style="margin:0 0 8px"><b>${esc(st.voice_name || '')}</b>${d.asr?.duration ? ` · ${warDur(d.asr.duration)}` : ''}${d.asr?.model ? ` · nghe bằng ${esc(d.asr.model)}` : ''}${d.asr?.match != null ? ` · khớp lời gốc ${Math.round(d.asr.match * 100)}%` : ''}</p>${d.voice_url ? `<audio controls preload="metadata" src="${esc(d.voice_url)}" style="width:100%"></audio>` : ''}` : '<p class="w-hint" style="margin:0">Chưa có file voice.</p>'}
        <div class="w-row" style="margin-top:10px"><button class="btn xs" data-wvoice="film" ${busy ? 'disabled' : ''}>${ic('upload')}${st.voice ? 'Thay file voice' : 'Tải voice lên'}</button>${st.voice ? `<button class="btn xs" data-wrelisten ${busy ? 'disabled' : ''}>${ic('rotate')}Nghe lại voice</button>` : ''}</div></div>
      <div class="w-box" style="margin-top:14px"><h4>${ic('list-ordered')} Lời nghe được (${cues.length} câu)</h4>
        ${cues.length ? `<div class="tv-cues">${cues.map((c) => `<div class="tv-cue" data-wcue="${c.start}"><time>${warT(c.start)}</time><span>${esc(c.text || '')}</span></div>`).join('')}</div>` : '<p class="w-hint" style="margin:0">Chưa nghe voice — bấm Chạy tiếp.</p>'}</div>
    </div><div style="display:flex;flex-direction:column;gap:12px">
      <div class="w-box"><h4>Ngôn ngữ</h4>${tvVoiceExtras(st, 'film')}</div>
      <div class="w-box"><h4>${ic('download')} Phụ đề</h4><p class="w-hint" style="margin:0 0 8px">File .srt luôn được xuất kèm video (đăng lên YouTube làm phụ đề).</p>${cues.length ? `<a class="btn xs ghost" href="${WAPI()}/${d.id}/file/srt" download>${ic('download')}Tải phụ đề .srt</a>` : ''}</div>
    </div></div>`;
}
function warPanePost(d) {
  return `<div class="w-new" style="max-width:none"><div class="w-steps"><section class="w-sec" data-wscope="film">${warPostForm(d.settings, 'film')}</section>
    <section class="w-sec" data-wscope="film"><h3 style="margin:0 0 12px">${ic('scale')} Độ phân giải & nâng cấp</h3><div id="tvRes">${tvResForm(d.settings, 'film')}</div>
    <div class="w-row" style="margin-top:14px"><span class="w-mut">Đổi xong bấm dựng lại — không tốn lượt Muse.</span><span class="w-grow"></span><button class="war-cta sm" data-wrun="render" ${warBusy(d) || !(d.shot_list || []).some((s) => s.image_url) ? 'disabled' : ''}>${ic('film')}Dựng lại video</button></div></section></div>
    <aside class="w-aside"><div id="wFrameFilm"></div></aside></div>`;
}
function warPaneSettings(d) {
  const st = d.settings;
  return `<div class="w-new" style="max-width:none"><div class="w-steps"><section class="w-sec" data-wscope="film">
    <div class="w-field"><span>Làm nhanh hay làm kỹ <em>(áp dụng cho cảnh vẽ / quay từ giờ)</em></span>${warQualityForm(st)}</div></section>
    <section class="w-sec" data-wscope="film"><h3 style="margin:0 0 12px">Hình ảnh</h3>${farmLookForm(st, 'film')}</section>
    <section class="w-sec" data-wscope="film"><h3 style="margin:0 0 12px">Điểm đến & câu chuyện</h3>${tvStoryForm(st, 'film')}
      <p class="w-hint">Đổi ở đây sau khi đã phân tích: bấm <b>Phân tích lại lời</b> (tab Chương) để Muse dùng ghi chú mới.</p></section>
  </div><aside class="w-aside"><div id="wFrameFilm"></div></aside></div>`;
}
function warRenderLib() {
  const main = $('#warLibMain'); if (!main) return;
  const kinds = W.opts?.lib_kinds || {};
  const q = W.libSearch.toLowerCase();
  const items = W.lib.filter((x) => (W.libKind === 'all' || x.kind === W.libKind) && (!q || `${x.name} ${x.look} ${x.role} ${(x.aliases || []).join(' ')}`.toLowerCase().includes(q)));
  const count = (k) => W.lib.filter((x) => k === 'all' || x.kind === k).length;
  main.innerHTML = `<div style="max-width:1320px"><div class="w-row" style="align-items:flex-end;margin-bottom:16px"><div><div class="tv-kicker">${ic('images')} Dùng lại cho mọi chuyến đi</div><h1 class="w-title">Kho tham chiếu</h1>
    <p class="w-lead">${TX.travel.libLead}</p></div>
    <span class="w-grow"></span><button class="war-cta sm" data-wrefadd>${ic('upload')}Thêm tham chiếu</button></div>
    <div class="w-libbar"><div class="w-kinds">${[['all', 'Tất cả'], ...Object.entries(kinds)].map(([k, l]) => `<button type="button" data-wlk="${k}" class="${W.libKind === k ? 'on' : ''}">${esc(l)}<b>${count(k)}</b></button>`).join('')}</div>
    <span class="w-grow"></span><div class="search"><i data-icon="search"></i><input id="wLibSearch" placeholder="Tìm theo tên, mô tả…" value="${esc(W.libSearch)}"></div></div>
    ${items.length ? `<div class="w-refs">${items.map((x) => warRefCard(x, false)).join('')}</div>` : `<div class="w-empty">${ic('images')}<h3>${W.lib.length ? 'Không có mục khớp' : 'Kho đang trống'}</h3><p>${TX.travel.libEmpty}</p></div>`}</div>`;
  hydrateIcons(main);
  const s = $('#wLibSearch'); if (s) s.oninput = debounce(() => { W.libSearch = s.value; const pos = s.selectionStart; warRenderLib(); const n = $('#wLibSearch'); n.focus(); n.setSelectionRange(pos, pos); }, 250);
}
function warBulkModal() {
  if (!W.opts) return;
  const body = `<p class="w-hint" style="margin-top:0">Chọn nhiều file voice MP3 → mỗi file 1 video, dùng chung cài đặt + ảnh tham chiếu đang chọn ở trang Chuyến đi mới (${W.libSel.size} mục). Tool làm lần lượt trong hàng chờ; Muse tự nhận nơi chốn từ lời của từng file.</p>
    <div class="w-drop f-drop" id="tvBulkDrop" tabindex="0" role="button">${ic('upload-cloud')}<b>Bấm để chọn nhiều file voice</b><small>MP3, WAV, M4A…</small></div><div id="tvBulkList" class="tv-bulklist"></div>`;
  let files = [];
  openModal({
    title: 'Làm nhiều video một lần', icon: 'layers', wide: true, body,
    foot: [{ label: 'Huỷ', cls: 'ghost' }, { label: 'Tải lên và xếp hàng chờ', cls: 'primary', icon: 'list-plus', onClick: async (bg) => {
      if (!files.length) { toast('Chọn ít nhất 1 file voice', 'warn'); return false; }
      let ok = 0;
      for (const [i, f] of files.entries()) {
        const row = $(`[data-tvb="${i}"]`, bg);
        try {
          if (row) row.classList.add('run');
          const r = await warUpload(`${WAPI()}/audio?kind=voice&name=${encodeURIComponent(f.name)}`, f);
          await api('POST', WAPI(), { name: '', settings: { ...W.draft, voice: r.file, voice_name: r.name, narration: 'voice' }, lib_ids: [...W.libSel], queue: true });
          ok++; if (row) { row.classList.remove('run'); row.classList.add('ok'); }
        } catch (e) { if (row) { row.classList.remove('run'); row.classList.add('err'); } toast(`${f.name}: ${e.message}`, 'error', 6000); }
      }
      toast(`Đã tạo ${ok} video và xếp hàng chờ`, 'success', 5000); warSaveDraft(); warLoad(true); warLoadQueue();
    } }],
    onOpen: (bg) => {
      $('#tvBulkDrop', bg).onclick = async () => {
        files = await warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac,.opus', true);
        $('#tvBulkList', bg).innerHTML = files.map((f, i) => `<div data-tvb="${i}">${ic('mic')}<span>${esc(f.name)}</span><small>${(f.size / 1e6).toFixed(1).replace('.', ',')} MB</small></div>`).join('');
        hydrateIcons($('#tvBulkList', bg));
      };
    },
  });
}

/* ------------------------------------------------------------------ sự kiện riêng của giao diện du lịch */
function bindTravel() {
  if (W.tvBound) return;
  W.tvBound = true;
  const main = $('#warMain'); if (!main) return;
  main.addEventListener('click', async (e) => {
    const t = e.target;
    const pass = t.closest('#tvPass');
    if (pass && !t.closest('[data-tvvoicedel]') && !t.closest('audio') && !W.draft?.voice) { const [f] = await warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac,.opus'); tvPickVoice(f, 'new'); return; }
    if (t.closest('[data-tvvoicedel]')) { Object.assign(W.draft, { voice: '', voice_name: '' }); if (W.voiceInfo?.tts) W.draft.script = ''; W.voiceInfo = null; W.ttsFrom = ''; tvRenderPass(); tvRenderVoiceSec(); warRenderEst(); tvRenderRes(); return; }
    const src = t.closest('[data-tvsrc]');
    if (src) { if (W.draft.voice_src !== src.dataset.tvsrc) { W.draft.voice_src = src.dataset.tvsrc; warSaveDraft(); tvRenderVoiceSec(); if (src.dataset.tvsrc === 'kokoro') { tvLoadTts(); setTimeout(() => $('#wSecVoice [data-tvtts="text"]')?.focus(), 30); } } return; }
    const ta = t.closest('[data-tvtts-act]');
    if (ta) { tvTtsAct(ta.dataset.tvttsAct, ta); return; }
    const ex = t.closest('[data-tvex]');
    if (ex) { W.draft.destination = ex.dataset.tvex; const inp = $('[data-wk="destination"]', main); if (inp) inp.value = W.draft.destination; $$('[data-tvex]').forEach((b) => b.classList.toggle('on', b === ex)); warSaveDraft(); warRenderFrame(); warRenderEst(); return; }
    const ai = t.closest('[data-tvai]');
    if (ai) {
      const v = ai.dataset.tvai === '1';
      if (W.view === 'new') { W.draft.upscale_ai = v; warSaveDraft(); tvRenderRes(); warRenderEst(); }
      else { await warSaveSetting({ upscale_ai: v }); tvRenderRes(); }
      return;
    }
    const up = t.closest('[data-tvup]');
    if (up) { up.disabled = true; try { W.upscale = await api('POST', '/api/war/upscale', { action: up.dataset.tvup }); tvRenderRes(); } catch (err) { toast(err.message, 'error'); } return; }
    const hp = t.closest('[data-tvhost]');
    if (hp) {
      const [f] = await warPick('image/*'); if (!f) return;
      try { const r = await warUploadImage(f); if (hp.dataset.tvhost === 'new') { W.draft.host_photo = r.file; W.hostUrl = r.url; warSaveDraft(); $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); } else { await warSaveSetting({ host_photo: r.file }); warRenderPane(); } toast('Đã gắn ảnh người dẫn cho màn kết', 'success'); } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const hd = t.closest('[data-tvhostdel]');
    if (hd) { if (hd.dataset.tvhostdel === 'new') { W.draft.host_photo = ''; W.hostUrl = ''; warSaveDraft(); $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); } else { await warSaveSetting({ host_photo: '' }); warRenderPane(); } return; }
    if (t.closest('[data-tvreanalyze]')) { if (await confirmDialog('Muse <b>phân tích lại toàn bộ lời</b> (nơi chốn, chương, nhân vật, địa điểm)? Mô tả cảnh sẽ được thiết kế lại; ảnh / clip đã vẽ giữ nguyên tới khi bạn bấm Vẽ lại.', { ok: 'Phân tích lại' })) warRun('reanalyze'); return; }
    const cue = t.closest('.tv-cue'); if (cue) { tlSeek(+cue.dataset.wcue + 0.01); $('#wTl')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }
  });
  main.addEventListener('keydown', (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('#tvPass')) { e.preventDefault(); e.target.click(); } });
  main.addEventListener('dragover', (e) => { const z = e.target.closest('#tvPass'); if (z) { e.preventDefault(); z.classList.add('drag'); } });
  main.addEventListener('dragleave', (e) => { const z = e.target.closest('#tvPass'); if (z) z.classList.remove('drag'); });
  main.addEventListener('drop', (e) => { const z = e.target.closest('#tvPass'); if (!z) return; e.preventDefault(); z.classList.remove('drag'); const f = (e.dataTransfer.files || [])[0]; if (f) tvPickVoice(f, 'new'); });
  main.addEventListener('change', async (e) => {
    const cap = e.target.closest('[data-tvcap]');
    if (cap && W.data) { try { W.data = await api('POST', `${WAPI()}/${W.data.id}/chapters`, { chapters: [{ stage: cap.dataset.tvcap, caption: cap.value }] }); warRenderStatus(); toast('Đã lưu tên chương — bấm Dựng lại video để áp dụng', 'success'); } catch (err) { toast(err.message, 'error'); } return; }
    const el = e.target.closest('[data-wk]'); if (!el || el.dataset.wv !== undefined) return;
    const k = el.dataset.wk;
    const rerender = ['globe', 'dest_title', 'chapters', 'end_screen', 'subscribe', 'music_mode', 'logo', 'map_zoom', 'duck'];
    if (k === 'ai_smart') setTimeout(() => tvRenderRes(), 30);
    if (W.view === 'new') {
      if (rerender.includes(k)) { $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); }
      if (k === 'voice_lang') { const a = $('.f-asr'); if (a) { a.innerHTML = tvAsrLine(W.draft.voice_lang); hydrateIcons(a); } }
      if (k === 'host') { $('#wStory').innerHTML = tvStoryForm(W.draft, 'new'); hydrateIcons($('#wStory')); }
      warRenderFrame(); warRenderEst();
    } else if (rerender.includes(k) || k === 'host') setTimeout(() => warRenderPane(), 350);
  });
  main.addEventListener('click', async (e) => {
    const pr = e.target.closest('[data-tvpreset]');
    if (pr) {
      const v = TV_PRESETS[pr.dataset.tvpreset]; if (!v) return;
      if (W.view === 'new') { Object.assign(W.draft, v); warSaveDraft(); $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); warRenderFrame(); warRenderEst(); }
      else { try { await warSaveSetting(v); warRenderPane(); } catch (err) { toast(err.message, 'error'); } }
      toast(pr.dataset.tvpreset === 'wt' ? 'Đã chọn kiểu tối giản' : 'Đã chọn kiểu nổi bật', 'success');
      return;
    }
    const nx = e.target.closest('[data-tvlookpick]');
    if (nx) { W.lookPick = (W.lookPick || 0) + 1; tvRefreshLooks(); return; }
  });
  main.addEventListener('input', (e) => {
    const r = e.target.closest('.tv-ba-range'); if (r) r.closest('.tv-ba').style.setProperty('--x', r.value + '%');
    const tt = e.target.closest('[data-tvtts="text"]');
    if (tt && W.draft) { W.draft.tts_text = tt.value; clearTimeout(W.ttsMetaT); W.ttsMetaT = setTimeout(() => { const m = $('#tvTtsMeta'); if (m) { m.innerHTML = tvTtsMeta(); hydrateIcons(m); } }, 180); }
  });
  main.addEventListener('change', (e) => {
    const el = e.target.closest('[data-tvtts="voice"], [data-tvtts="speed"]'); if (!el || !W.draft) return;
    if (el.dataset.tvtts === 'voice') W.draft.tts_voice = el.value; else W.draft.tts_speed = +el.value || 1;
    warSaveDraft(); const m = $('#tvTtsMeta'); if (m) { m.innerHTML = tvTtsMeta(); hydrateIcons(m); }
    if (el.dataset.tvtts === 'voice' && !W.draft.voice) { const vw = $('#wVoice'); if (vw) { vw.innerHTML = tvVoiceExtras(W.draft, 'new'); hydrateIcons(vw); } }
    const p = $('#tvTtsPrev'); if (p) p.innerHTML = '';
  });
  main.addEventListener('click', (e) => {          // nút dạng thẻ: vẽ lại phần phụ thuộc (sau khi farm.js đã lưu giá trị)
    const ob = e.target.closest('[data-wk][data-wv]'); if (!ob) return;
    const k = ob.dataset.wk;
    if (k === 'grade') setTimeout(() => { tvRefreshLooks(); if (W.view === 'new') warRenderFrame(); }, 30);
    if (k === 'chapter_style') setTimeout(() => { if (W.view === 'new') warRenderFrame(); }, 30);
    if (k === 'out_res') setTimeout(() => { tvRenderRes(); warRenderEst(); tvRenderPass(); }, 30);
    if (['render_device', 'enc_quality'].includes(k)) setTimeout(() => tvRenderRes(), 30);     // 1.1.2
    if (W.view === 'new' && ['globe_palette', 'accent'].includes(k)) setTimeout(() => { $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); warRenderFrame(); }, 30);
    if (W.view === 'new' && k === 'host') setTimeout(() => { $('#wStory').innerHTML = tvStoryForm(W.draft, 'new'); hydrateIcons($('#wStory')); }, 30);
    if (W.view === 'new' && k === 'pace') setTimeout(() => { warRenderEst(); tvRenderPass(); }, 30);
    if (W.view !== 'new' && ['globe_palette', 'accent', 'host'].includes(k)) setTimeout(() => warRenderPane(), 350);
  });
}
function tvOnUpscale(e) { W.upscale = { ...(W.upscale || {}), jobs: e }; if (!e.running) tvLoadUpscale(); else tvRenderRes(); }
function warOnAsr(e) {
  if (!W.opts?.asr) return; W.asrJob = e;
  if (e.ok && W.opts.asr.models?.[e.model]) { W.opts.asr.models[e.model].ready = true; W.opts.asr.vad = true; }
  const st = W.view === 'new' ? W.draft : W.data?.settings;
  $$('.f-asr').forEach((b) => { b.innerHTML = tvAsrLine(st?.voice_lang || 'en'); hydrateIcons(b); });
}
bindTravel();
if (typeof S !== 'undefined' && ['war', 'recycle', 'warlib'].includes(S.page) && W.opts) {
  if (!W.draft || W.draft.narration !== 'voice' || !('globe' in W.draft)) warInitDraft();
  warShowPage(S.page);
}

/* ------------------------------------------------------------------ 1.1: ẢNH THẬT (Wikimedia Commons) */
const TV_REAL_PROP = ['vehicle', 'building', 'animal'];
function tvCanReal(key, x) { return key === 'locations' || (key === 'props' && TV_REAL_PROP.includes(x.kind)); }
function warPaneCast(d) {
  const group = (key, title, hint, kindLabel) => {
    const items = d[key] || [];
    return `<div class="w-cast-group"><div class="w-row"><h3>${esc(title)}</h3><span class="w-mut">${esc(hint)}</span><span class="w-grow"></span><button class="btn xs" data-witemnew="${key}">${ic('plus')}Thêm ${esc(kindLabel)}</button></div>
      ${items.length ? `<div class="w-casts">${items.map((x) => {
        const real = x.real || null; const can = tvCanReal(key, x);
        const credit = real ? `${real.title} — ${real.author}, ${real.license}` : '';
        return `<div class="w-cast ${real ? 'tv-real' : ''}"><div class="im" data-witemimg="${key}|${esc(x.id)}" title="${real ? esc('Ảnh thật: ' + credit) : 'Bấm để tải ảnh của bạn'}" ${x.ref_url ? `style="background-image:url('${esc(x.ref_url)}')"` : ''}>${x.ref_url ? (real ? `<span class="tv-real-tag">${ic('camera')}ảnh thật</span>` : '') : (['queued', 'running'].includes(x.ref_status) ? `<span class="w-pill run" style="position:absolute;left:6px;bottom:6px"><i class="w-dot"></i>đang vẽ</span>` : ic(key === 'locations' ? 'map' : key === 'props' ? (WAR_KIND_ICON[x.kind] || 'truck') : x.kind === 'group' ? 'users' : 'user'))}</div>
        <div class="tx"><div class="w-row" style="gap:6px"><b>${esc(x.name)}</b>${x.locked && !real ? '<span class="w-pill ok" title="Ảnh / mô tả của bạn — AI không vẽ lại">của bạn</span>' : ''}${x.kind === 'group' ? '<span class="w-pill">nhóm</span>' : ''}${key === 'props' && PROP_KIND_LABEL[x.kind] ? `<span class="w-pill">${PROP_KIND_LABEL[x.kind]}</span>` : ''}</div>
          <small title="${esc(x.look || '')}">${esc(x.look || x.role || 'Chưa có mô tả')}</small>${real ? `<small class="tv-credit" title="${esc(credit)}">${ic('camera')}${esc(real.author)} · ${esc(real.license)}</small>` : `<small>${x.uses || 0} cảnh${x.role ? ' · ' + esc(x.role) : ''}</small>`}
          <div class="w-row">${can ? `<button class="btn xs tv-realbtn" data-tvreal="${key}|${esc(x.id)}" title="Tìm ảnh chụp thật của nơi này trên Wikimedia Commons làm tham chiếu cho Muse">${ic('camera')}Ảnh thật</button>` : ''}<button class="btn xs" data-witemedit="${key}|${esc(x.id)}">${ic('pencil')}Sửa</button><button class="btn xs ghost" data-witemlib="${key}|${esc(x.id)}" title="Lưu để dùng lại cho video sau (hiện ở bước 3 khi tạo chuyến đi mới)">${ic('download')}Lưu dùng lại</button></div></div></div>`;
      }).join('')}</div>`
        : `<p class="w-hint">Chưa có — sau bước phân tích lời, Muse tự liệt kê.</p>`}</div>`;
  };
  const nReal = [...(d.locations || []), ...(d.props || [])].filter((x) => x.real).length;
  return `<div class="tv-realbar"><div class="tv-realbar-ic">${ic('camera')}</div><div class="tv-realbar-tx"><b>Bám theo nơi có thật</b><span>Tool tìm <b>ảnh chụp thật</b> của từng địa điểm, phương tiện, công trình, động vật trên <b>Wikimedia Commons</b> (ảnh giấy phép tự do) rồi đính kèm khi Muse vẽ → cảnh giống nơi thật: dáng nhà, màu sơn, núi, sông. Ảnh thật chỉ để hướng dẫn Muse, không chèn vào video.${nReal ? ` Đang dùng <b>${nReal}</b> ảnh thật.` : ''}</span></div>
    <div class="tv-realbar-act"><button class="btn sm primary" data-tvrealauto="0">${ic('wand')}Tự tìm cho mục chưa có ảnh</button><button class="btn sm ghost" data-tvrealauto="1" title="Thay cả ảnh Muse đã vẽ bằng ảnh thật (không đụng ảnh bạn tự tải lên)">${ic('refresh')}Tìm lại tất cả</button></div></div>
    <p class="w-hint" style="margin-top:10px">Ảnh ở đây được đính kèm vào mọi cảnh có mục đó — giữ đồng nhất người, phương tiện, nơi chốn. Bấm vào ảnh để thay bằng ảnh của bạn; mục chưa có ảnh sẽ được tìm ảnh thật hoặc Muse vẽ ở bước <b>Tham chiếu</b>. Đổi ảnh sau khi đã vẽ cảnh → chọn các cảnh liên quan ở tab Cảnh và bấm <b>Vẽ lại ảnh + clip</b>.</p>
    ${group('locations', T().castLocs[0], T().castLocs[1], 'địa điểm')}${group('props', T().castProps[0], T().castProps[1], 'mục')}${group('characters', T().castChars[0], T().castChars[1], 'nhân vật')}`;
}
function tvRealModal(key, id) {
  const d = W.data; const x = (d[key] || []).find((y) => y.id === id); if (!x) return;
  const body = `<p class="w-hint" style="margin:0 0 10px">Ảnh chụp thật từ <b>Wikimedia Commons</b> — chọn ảnh giống nơi trong video nhất (ưu tiên ảnh ngang, rõ, chụp gần đây). Ảnh chỉ dùng làm tham chiếu cho Muse; tác giả + giấy phép được lưu kèm.</p>
    <div class="w-row tv-realq"><input class="input" id="tvRealQ" placeholder="Từ khoá tiếng Anh, vd: Kotzebue Alaska, Juneau harbor…" value="${esc(x.search || '')}"><button class="btn sm primary" id="tvRealGo">${ic('search')}Tìm</button></div>
    <div class="tv-realtried" id="tvRealTried"></div>
    <div class="tv-realgrid" id="tvRealGrid"><div class="tv-realwait"><i class="w-dot"></i>Đang tìm ảnh thật của “${esc(x.name)}”…</div></div>`;
  openModal({
    title: `Ảnh thật: ${x.name}`, icon: 'camera', wide: true, body,
    foot: [...(x.real ? [{ label: 'Bỏ ảnh thật', cls: 'ghost', icon: 'x', onClick: async () => { W.data = await api('POST', `${WAPI()}/${d.id}/realref`, { action: 'clear', kind: key, id }); warRenderFilm(); } }] : []), { label: 'Đóng', cls: 'ghost' }],
    onOpen: (bg, close) => {
      let items = [];
      const grid = $('#tvRealGrid', bg);
      const draw = () => {
        grid.innerHTML = items.length ? items.map((it, i) => `<button type="button" class="tv-realcard" data-i="${i}"><span class="ph"><img src="${esc(it.thumb)}" alt="" referrerpolicy="no-referrer"></span><b title="${esc(it.title)}">${esc(it.title.replace(/\.(jpe?g|png|webp)$/i, ''))}</b><small>${esc(it.author)} · ${esc(it.license)} · ${it.w}×${it.h}</small><em>${ic('check')}Dùng ảnh này</em></button>`).join('')
          : '<div class="tv-realwait">Không tìm thấy ảnh phù hợp — thử từ khoá khác (tên thị trấn / địa danh thật gần giống, tiếng Anh).</div>';
        hydrateIcons(grid);
      };
      const go = async (q) => {
        grid.innerHTML = '<div class="tv-realwait"><i class="w-dot"></i>Đang tìm trên Wikimedia Commons…</div>';
        try {
          const r = await api('POST', `${WAPI()}/${d.id}/realref`, { action: 'search', kind: key, id, query: q || '' });
          items = r.items || []; $('#tvRealQ', bg).value = r.query || q || '';
          $('#tvRealTried', bg).innerHTML = !q && (r.tried || []).length > 1 ? `Đã thử: ${r.tried.map((t) => `<span class="w-pill">${esc(t)}</span>`).join(' ')}` : '';
          draw();
        } catch (e) { grid.innerHTML = `<div class="tv-realwait err">${esc(e.message)}</div>`; }
      };
      $('#tvRealGo', bg).onclick = () => go($('#tvRealQ', bg).value.trim());
      $('#tvRealQ', bg).onkeydown = (e) => { if (e.key === 'Enter') go($('#tvRealQ', bg).value.trim()); };
      grid.onclick = async (e) => {
        const c = e.target.closest('.tv-realcard'); if (!c) return;
        const it = items[+c.dataset.i]; c.classList.add('busy');
        try { W.data = await api('POST', `${WAPI()}/${d.id}/realref`, { action: 'pick', kind: key, id, cand: it }); warRenderFilm(); toast(`Đã gắn ảnh thật cho ${x.name}`, 'success'); close(); }
        catch (err) { c.classList.remove('busy'); toast(err.message, 'error'); }
      };
      go('');
    },
  });
}
(function bindReal() {
  const main = document.querySelector('.war-main') || document.body;
  main.addEventListener('click', async (e) => {
    const rb = e.target.closest('[data-tvreal]');
    if (rb) { const [k, id] = rb.dataset.tvreal.split('|'); tvRealModal(k, id); return; }
    const ra = e.target.closest('[data-tvrealauto]');
    if (ra && W.data) {
      ra.disabled = true; const old = ra.innerHTML; ra.innerHTML = '<i class="w-dot"></i>Đang tìm ảnh thật…';
      try {
        const r = await api('POST', `${WAPI()}/${W.data.id}/realref`, { action: 'auto', replace: ra.dataset.tvrealauto === '1' });
        W.data = r.project; warRenderFilm();
        const s = r.result || {}; toast(`Ảnh thật: gắn ${s.done || 0}${s.none ? `, không tìm thấy ${s.none}` : ''}${s.failed ? `, lỗi ${s.failed}` : ''}`, s.done ? 'success' : 'warn');
      } catch (err) { toast(err.message, 'error'); ra.disabled = false; ra.innerHTML = old; }
    }
  });
})();


/* ------------------------------------------------------------------ 1.1: bỏ trang Kho tham chiếu → sửa / xoá ngay ở bước 3 */
function warRefCard(x, selectable) {
  const kinds = W.opts?.lib_kinds || {};
  const on = selectable && W.libSel.has(x.id);
  const wide = x.kind === 'location' || x.kind === 'group' || x.kind === 'style';
  return `<div class="w-ref ${on ? 'on' : ''}" ${selectable ? `data-wrefsel="${x.id}"` : `data-wlibedit="${x.id}"`} tabindex="0">
    <div class="im ${wide ? 'wide' : ''}" ${x.ref_url ? `style="background-image:url('${esc(x.ref_url)}')"` : ''}>${x.ref_url ? '' : ic(WAR_KIND_ICON[x.kind] || 'image')}
      <span class="tag w-pill">${esc(kinds[x.kind] || x.kind)}</span>${selectable ? `<span class="tick">${ic('check')}</span><span class="tv-refacts"><button type="button" class="tv-refbtn" data-tvlibedit="${x.id}" title="Sửa tên, mô tả, AI mô tả từ ảnh">${ic('pencil')}</button><button type="button" class="tv-refbtn del" data-tvlibdel="${x.id}" title="Xoá ảnh này">${ic('trash')}</button></span>` : ''}</div>
    <div class="cap"><b title="${esc(x.name)}">${esc(x.name)}</b><small title="${esc(x.look || '')}">${esc(x.role || x.look || (x.ref_url ? 'Có ảnh' : 'Chưa có ảnh'))}</small></div>
    ${selectable ? '' : `<div class="acts"><button class="btn xs" data-wlibedit="${x.id}">${ic('pencil')}Sửa</button><button class="btn xs danger" data-wlibdel="${x.id}">${ic('trash')}</button></div>`}</div>`;
}
document.addEventListener('click', async (e) => {      // chạy trước (capture) để không bật / tắt chọn ảnh
  const ed = e.target.closest('[data-tvlibedit]');
  const del = e.target.closest('[data-tvlibdel]');
  if (!ed && !del) return;
  e.preventDefault(); e.stopPropagation();
  if (ed) { const x = W.lib.find((y) => y.id === +ed.dataset.tvlibedit); if (x) await warLibModal(x); return; }
  const x = W.lib.find((y) => y.id === +del.dataset.tvlibdel); if (!x) return;
  if (!await confirmDialog(`Xoá <b>${esc(x.name)}</b>? Video đã tạo vẫn giữ ảnh riêng.`, { danger: true, ok: 'Xoá' })) return;
  try { await api('DELETE', `${WAPI()}/library/${x.id}`); W.lib = W.lib.filter((y) => y.id !== x.id); W.libSel.delete(x.id); warAfterLib(); } catch (err) { toast(err.message, 'error'); }
}, true);


/* ------------------------------------------------------------------ 1.1: ảnh thật dễ thấy (bước 3 + Tổng quan) */
function tvRealCta(d) {
  const on = d.real_refs !== false;
  return `<label class="tv-realcta ${on ? 'on' : ''}"><span class="ic">${ic('camera')}</span><span class="tx"><b>Bám theo nơi có thật — tự tìm ẢNH THẬT của địa danh</b><small>Muse gợi ý địa danh thật (vd làng Kotzebue, sân bay Bethel) → tool lấy ảnh chụp thật trên <b>Wikimedia Commons</b> làm tham chiếu khi vẽ → cảnh giống nơi thật: dáng nhà, màu sơn, núi, sông. Xem / đổi từng ảnh ở tab <b>“Nơi chốn, nhân vật · Ảnh thật”</b> của video.</small></span><input type="checkbox" class="switch" data-wk="real_refs" ${on ? 'checked' : ''}></label>`;
}
function tvRealBox(d) {
  const all = [...(d.locations || []), ...(d.props || [])];
  if (!all.length) return '';
  const real = all.filter((x) => x.real);
  const thumbs = real.slice(0, 4).map((x) => `<i style="background-image:url('${esc(x.ref_url || '')}')" title="${esc(x.name)} — ${esc(x.real.title || '')}"></i>`).join('');
  return `<div class="w-box tv-realbox"><h4>${ic('camera')} Ảnh thật của địa danh</h4>
    <p class="w-hint" style="margin:0 0 8px">${real.length ? `<b>${real.length}</b> địa điểm / phương tiện đang dùng ảnh chụp thật (Wikimedia Commons) làm tham chiếu.` : 'Chưa dùng ảnh thật — tìm để cảnh giống nơi thật hơn.'}</p>
    ${thumbs ? `<div class="tv-realthumbs">${thumbs}</div>` : ''}
    <button class="btn sm" data-wtab="cast">${ic('camera')}${real.length ? 'Xem / đổi ảnh thật' : 'Tìm ảnh thật'}</button></div>`;
}


/* ------------------------------------------------------------------ 1.1: dựng phim như quay thật */
function tvFilmForm(st, scope, sw, range, sel) {
  const sec = (v) => (+v >= 60 ? (+v / 60).toFixed(1).replace('.0', '').replace('.', ',') + ' phút' : v + ' giây');
  return `<div class="w-sub tv-film"><h4>${ic('film')} Dựng phim như quay thật <em class="tv-new">mới</em></h4>
    <div class="w-grid2"><div>
      ${sw('soft_cuts', 'Chuyển cảnh mờ khi đổi nơi chốn', 'tan 0,5 giây như phim tài liệu — đoạn mở đầu vẫn cắt thẳng cho nhanh')}
      ${sw('hook_fast', 'Mở đầu cắt nhanh (~2,7 giây / cảnh)', 'đoạn mở đầu dồn dập giữ chân người xem, sau đó về nhịp thường' + (scope === 'film' ? ' — áp dụng khi phân tích lời' : ''))}
      ${sw('smooth_motion', 'Clip chạy đúng tốc độ thật', 'không tua nhanh / chậm → chuyển động mượt, hết giật')}
      ${sw('calm_camera', 'Camera êm như flycam thật', 'mỗi clip lấy đoạn camera trôi chậm nhất + dặn Muse quay chậm, giữ máy (phim quay thật ~1,3 % khung / giây, clip Muse thường nhanh gấp 4–6 lần)')}</div>
    <div>
      ${sw('place_labels', 'Tên địa danh nhỏ khi đổi nơi', 'vd “BUSH VILLAGE, ALASKA” ở góc dưới — tên thật khi lời có nhắc')}
      ${sw('map_zoom', 'Cảnh vệ tinh phóng tới địa điểm', 'ảnh vệ tinh thật Sentinel-2, phóng từ cả vùng xuống tận thị trấn + ghim tên — tool tự dựng, không tốn Muse')}
      ${st.map_zoom ? `<div class="w-grid2" style="margin-top:6px"><div class="w-field"><span>Cách nhau ít nhất</span>${range('map_every', 60, 600, 30, sec)}</div><label class="w-field"><span>Tối đa</span>${sel('map_max', [[1, '1 cảnh'], [2, '2 cảnh'], [3, '3 cảnh'], [4, '4 cảnh'], [6, '6 cảnh (khuyên dùng)'], [8, '8 cảnh'], [12, '12 cảnh']])}</label></div>
        <p class="w-hint" style="margin:6px 0 0">Ảnh vệ tinh: Sentinel-2 cloudless 2016 · EOX · Copernicus (CC BY 4.0) — tool tự ghi nguồn nhỏ trên cảnh và trong mô tả YouTube.</p>` : ''}</div></div></div>`;
}


/* ------------------------------------------------------------------ 1.3.0: NHẠC NỀN — tab riêng
   Nguồn (Muse soạn / tool tự soạn ngay trên máy / nhạc của tôi / không nhạc) · phong cách (nghe mẫu) · nhịp · nhạc cụ ·
   dặn Muse · nhạc riêng cho TỪNG PHẦN theo chương (cảm xúc, soạn lại, tải file, chọn từ kho) · trộn với giọng đọc + nghe
   thử 40 giây bản trộn thật · Kho nhạc của tôi dùng lại cho mọi video. 1 trình phát chung cho cả tab (bấm bản khác là
   chuyển, phát tiếp khi giao diện vẽ lại). */
Object.assign(ICONS, {
  pause: '<rect x="6.5" y="5" width="3.6" height="14" rx="1"/><rect x="13.9" y="5" width="3.6" height="14" rx="1"/>',
  headphones: '<path d="M4 15v-3a8 8 0 0 1 16 0v3"/><rect x="3" y="14" width="4.5" height="6.5" rx="1.6"/><rect x="16.5" y="14" width="4.5" height="6.5" rx="1.6"/>',
  disc: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.6"/><path d="M12 5.5a6.5 6.5 0 0 1 6.5 6.5" opacity=".55"/>',
  shelf: '<path d="M5 4v15M9.5 4v15"/><path d="m13 5.4 3.6-1 3.9 14.2-3.6 1z"/><path d="M3 20h18"/>',
});
const TVM_MOOD_COLOR = { open: '#ffb547', life: '#ff8a65', explore: '#4fb8f0', reflect: '#a07ee0', farewell: '#7cc98a', peace: '#5fcfc0', mystery: '#7486f0', joy: '#f2709c' };
const TVM_STYLE_BG = {
  auto: 'conic-gradient(from 210deg at 30% 60%, #ffb547, #f2709c, #7486f0, #4fb8f0, #7cc98a, #ffb547)',
  dien_anh: 'linear-gradient(135deg,#ffc26e 0%,#e8643c 48%,#3a2140 100%)', piano: 'linear-gradient(135deg,#f5f0e6 0%,#a1958a 50%,#25212a 100%)',
  acoustic: 'linear-gradient(135deg,#f8cf86 0%,#c47c3a 50%,#4a2c1a 100%)', ambient: 'linear-gradient(135deg,#c4f5ec 0%,#5fb3c9 50%,#1f3a52 100%)',
  lofi: 'linear-gradient(135deg,#f8b8cc 0%,#8f6fc9 50%,#29224a 100%)', dien_tu: 'linear-gradient(135deg,#86f2ff 0%,#5a7cff 50%,#2a1a5e 100%)',
  a_dong: 'linear-gradient(135deg,#fadcae 0%,#d0503c 50%,#3a1414 100%)', nhiet_doi: 'linear-gradient(135deg,#fff38a 0%,#2ed3c0 50%,#0b5a6b 100%)',
  bac_au: 'linear-gradient(135deg,#eef6fc 0%,#86aac6 50%,#243445 100%)', hung_trang: 'linear-gradient(135deg,#ffd77e 0%,#b0482c 50%,#1c1020 100%)',
};
const TVM_SRC = [['auto', 'sparkles', 'Muse soạn', 'Hay nhất — Muse soạn riêng từng phần theo ý bạn · 2–4 phút, tốn lượt Muse'],
  ['local', 'cpu', 'Tool tự soạn', 'Ngay trên máy — vài giây mỗi bản · không tốn lượt, không cần mạng'],
  ['upload', 'upload', 'Nhạc của tôi', 'Tải file của bạn hoặc chọn từ kho, gắn riêng cho từng chương'],
  ['none', 'x', 'Không nhạc', 'File voice đã có nhạc sẵn, hoặc chỉ giữ tiếng môi trường']];
const TVM_SRC_BADGE = { muse: ['Muse soạn', 'sparkles'], local: ['Tool tự soạn', 'cpu'], upload: ['Của bạn', 'upload'] };
const TVM = { audio: null, url: '', busy: new Set(), lib: null, libLoading: false, samples: {}, sampling: '', prevUrl: '', prevBusy: false, sid: 0 };
const tvmT = (sec) => { const s = Math.max(0, Math.round(+sec || 0)); const h = Math.floor(s / 3600); const m = Math.floor((s % 3600) / 60); return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`; };
const tvmMoodShort = (id) => ((W.opts?.music?.moods || []).find((m) => m.id === id)?.label || id || '').split(' — ').pop();
const tvmMoodLabel = (id) => (W.opts?.music?.moods || []).find((m) => m.id === id)?.label || id || '';

/* ---- trình phát chung */
function tvmPlayer() {
  if (!TVM.audio) {
    const a = new Audio(); a.preload = 'none';
    a.addEventListener('timeupdate', tvmProgress);
    a.addEventListener('ended', () => { TVM.url = ''; tvmMark(); });
    a.addEventListener('pause', tvmMark); a.addEventListener('play', tvmMark);
    a.addEventListener('error', () => { if (TVM.url) toast('Không phát được file nhạc này', 'warn'); TVM.url = ''; tvmMark(); });
    TVM.audio = a;
  }
  return TVM.audio;
}
function tvmPlay(url) {
  if (!url) return;
  const a = tvmPlayer();
  if (TVM.url === url && !a.paused) { a.pause(); return; }
  if (TVM.url !== url) { a.src = url; TVM.url = url; }
  if (typeof tlPause === 'function') try { tlPause(); } catch { /* dải cảnh chưa dựng */ }
  a.play().catch(() => {});
  tvmMark();
}
function tvmStop() { if (TVM.audio) TVM.audio.pause(); TVM.url = ''; tvmMark(); }
function tvmMark() {
  const a = TVM.audio; const playing = !!(a && TVM.url && !a.paused);
  $$('[data-tvmplay]').forEach((b) => {
    const on = playing && b.dataset.tvmplay === TVM.url;
    if (b.classList.contains('on') !== on || !b.firstElementChild) { b.classList.toggle('on', on); b.innerHTML = ic(on ? 'pause' : 'play'); hydrateIcons(b); }
  });
  $$('.tvm-disc').forEach((d) => d.classList.toggle('spin', playing));
  tvmProgress();
}
function tvmProgress() {
  const a = TVM.audio;
  $$('[data-tvmprog]').forEach((el) => {
    const mine = !!(a && TVM.url && el.dataset.tvmprog === TVM.url && a.duration);
    el.style.setProperty('--p', mine ? (a.currentTime / a.duration * 100).toFixed(2) + '%' : '0%');
    const t = el.parentElement?.querySelector('.tvm-time');
    if (t && mine) t.textContent = `${tvmT(a.currentTime)} / ${tvmT(a.duration)}`;
  });
}

/* ---- tab Nhạc nền */
function tvmSw(st, k, label, sub = '') {
  return `<label class="w-switch"><span>${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ''}</span><input type="checkbox" class="switch" data-wk="${k}" ${st[k] ? 'checked' : ''}></label>`;
}
function tvmRange(st, k, lo, hi, step, fmt) {
  return `<div class="w-range"><input type="range" min="${lo}" max="${hi}" step="${step}" value="${st[k]}" data-wk="${k}" data-wt="num"><b data-wout="${k}">${fmt(st[k])}</b></div>`;
}
function tvmStyles(st, scope, mp) {
  const mo = W.opts?.music || {};
  const cur = st.music_style || 'auto';
  const list = [{ id: 'auto', label: 'Hợp với nơi chốn', desc: scope === 'film' && mp?.style_label ? `Muse gợi ý theo điểm đến — hiện: ${mp.style_label}` : 'Muse gợi ý theo điểm đến sau khi phân tích lời' }, ...(mo.styles || [])];
  return `<div class="tvm-styles">${list.map((s) => {
    const url = TVM.samples[tvmSampleKey(s.id, st)];
    return `<div class="tvm-style ${cur === s.id ? 'on' : ''}"><button type="button" class="tvm-style-card" data-tvmstyle="${s.id}"><i class="sw" style="background:${TVM_STYLE_BG[s.id] || TVM_STYLE_BG.auto}"></i><b>${esc(s.label)}</b><small>${esc(s.desc)}</small>${cur === s.id ? `<span class="tick">${ic('check')}</span>` : ''}</button>${s.id !== 'auto' ? `<button type="button" class="tvm-sample ${TVM.sampling === s.id ? 'wait' : ''}" data-tvmsample="${s.id}" ${url ? `data-tvmplay="${esc(url)}"` : ''} title="Nghe mẫu ${esc(s.label)} (tool tự soạn ~25 giây)">${TVM.sampling === s.id ? '<i class="w-dot"></i>' : ic('play')}</button>` : ''}</div>`;
  }).join('')}</div>`;
}
function tvmTune(st, scope) {
  const mo = W.opts?.music || {}; const sel = new Set(st.music_instruments || []); const max = mo.max_instruments || 4;
  return `<div class="tvm-tune"><div class="w-field"><span>Nhịp</span><div class="tvm-seg">${(mo.tempos || []).map((t) => `<button type="button" class="${(st.music_tempo || 'auto') === t.id ? 'on' : ''}" data-tvmtempo="${t.id}">${esc(t.label)}</button>`).join('')}</div></div>
    <div class="w-field"><span>Nhạc cụ ưu tiên <em>(tối đa ${max} · bỏ trống = theo phong cách)</em></span><div class="tvm-chips">${(mo.instruments || []).map((x) => `<button type="button" class="${sel.has(x.id) ? 'on' : ''}" data-tvminst="${x.id}">${sel.has(x.id) ? ic('check') : ''}${esc(x.label)}</button>`).join('')}</div></div>
    ${st.music_mode === 'auto' ? `<label class="w-field"><span>Dặn Muse thêm <em>(tiếng Việt hoặc tiếng Anh, không bắt buộc)</em></span><textarea class="input" rows="2" maxlength="240" data-wk="music_note" placeholder="vd: nhẹ như nhạc phim hoạt hình Nhật, có tiếng sáo trúc, không có trống">${esc(st.music_note || '')}</textarea></label>
      ${tvmSw(st, 'music_fallback', 'Muse lỗi hoặc hết lượt → tool tự soạn bù', 'video không bao giờ thiếu nhạc; bấm Muse soạn lại phần đó sau')}` : ''}</div>`;
}
function tvmPartCard(d, x, mode, known) {
  const t = x.track; const key = `${d.id}:${x.i}`; const busy = TVM.busy.has(key);
  const badge = t ? (TVM_SRC_BADGE[t.src] || ['Nhạc nền', 'music']) : null;
  const moods = W.opts?.music?.moods || [];
  return `<div class="tvm-part ${t ? '' : 'empty'} ${busy ? 'busy' : ''}" style="--mc:${TVM_MOOD_COLOR[x.mood] || '#ffb547'}">
    <div class="tvm-part-h"><span class="tvm-no">${x.i + 1}</span>
      <div class="tvm-when"><b>${known ? `${tvmT(x.from)} – ${tvmT(x.to)}` : `Phần ${x.i + 1}`}</b><small>${x.chapters?.length ? esc(x.chapters.join(' · ')) : known ? 'đoạn mở đầu' : 'thời gian có sau bước Nghe voice'}</small></div>
      <label class="tvm-mood" title="Cảm xúc của phần này — dùng khi soạn bản mới"><i></i><select data-tvmmood="${x.i}">${moods.map((m) => `<option value="${m.id}" ${m.id === x.mood ? 'selected' : ''}>${esc(m.label)}${m.id === x.auto ? ' · tự động' : ''}</option>`).join('')}</select></label></div>
    <div class="tvm-track">${busy ? '<div class="tvm-wait"><i class="w-dot"></i>Tool đang soạn bản mới cho phần này…</div>'
      : t ? `<button type="button" class="tvm-play" data-tvmplay="${esc(t.url)}" title="Nghe">${ic('play')}</button><div class="tvm-tinfo"><b title="${esc(t.name || '')}">${esc(t.name || t.label || 'Nhạc nền')}</b><div class="tvm-prog" data-tvmprog="${esc(t.url)}"><i></i></div><small><span class="tvm-badge ${esc(t.src || '')}">${ic(badge[1])}${badge[0]}</span><span class="tvm-time"></span></small></div>`
        : `<div class="tvm-none">${ic('music')}<span>${mode === 'auto' || mode === 'local' ? 'Chưa có nhạc — bấm <b>Tạo nhạc</b> ở trên hoặc soạn riêng phần này' : 'Chưa có nhạc — tải file, chọn từ kho hoặc để tool soạn'}</span></div>`}</div>
    <div class="tvm-acts">
      <button class="btn xs" data-tvmcompose="${x.i}" ${busy ? 'disabled' : ''} title="Tool soạn bản mới ngay trên máy (vài giây, không tốn lượt Muse) — mỗi lần bấm 1 bản khác">${ic('cpu')}${t?.src === 'local' ? 'Tool soạn bản khác' : 'Tool soạn'}</button>
      <button class="btn xs" data-tvmmuse="${x.i}" ${warBusy(d) ? 'disabled' : ''} title="Muse soạn riêng phần này (2–4 phút, tốn 1 lượt)">${ic('sparkles')}Muse soạn</button>
      <button class="btn xs" data-tvmup="${x.i}" title="Tải file nhạc của bạn cho phần này (tự lưu vào kho)">${ic('upload')}Tải file</button>
      <button class="btn xs" data-tvmpick="${x.i}" title="Chọn bản trong Kho nhạc của tôi">${ic('shelf')}Từ kho</button>
      ${t && !t.in_lib ? `<button class="btn xs ghost" data-tvmsave="${esc(t.file)}" title="Lưu vào Kho nhạc để dùng cho video khác">${ic('download')}Lưu vào kho</button>` : ''}
      ${t ? `<button class="btn xs ghost tvm-x" data-tvmclear="${x.i}" title="Bỏ nhạc phần này (đoạn đó dùng bản phần bên cạnh)">${ic('x')}</button>` : ''}</div></div>`;
}
function tvPaneMusic(d) {
  const st = d.settings || {}; const mp = d.music_plan || { parts: [], known: false };
  const mode = st.music_mode || 'auto'; const parts = mp.parts || [];
  if (TVM.sid !== d.id) { tvmStop(); TVM.sid = d.id; TVM.prevUrl = ''; }
  const have = parts.filter((x) => x.track).length; const missing = parts.length - have;
  const gen = mode === 'auto' || mode === 'local';
  const pct = (v) => Math.round(v * 100) + '%';
  const sec = (v) => String(v).replace('.', ',') + ' giây';
  const styleLabel = st.music_style && st.music_style !== 'auto' ? ((W.opts?.music?.styles || []).find((s) => s.id === st.music_style)?.label || '') : `Hợp với nơi chốn${mp.style_label ? ` (${mp.style_label})` : ''}`;
  const summary = mode === 'none' ? 'Video không có nhạc nền — chỉ giọng đọc và tiếng môi trường của clip.'
    : `${have}/${parts.length} phần đã có nhạc · ${TVM_SRC.find((s) => s[0] === mode)?.[2] || ''}${gen ? ` · ${styleLabel}` : ''}`;
  const t0s = [...parts.map((x) => [x.from, `Đầu phần ${x.i + 1} · ${tvmT(x.from)} · ${tvmMoodShort(x.mood)}`]), ...parts.slice(0, -1).map((x) => [Math.max(0, x.to - 15), `Chỗ đổi bản ${x.i + 1}→${x.i + 2} · ${tvmT(x.to)}`])].sort((a, b) => a[0] - b[0]);
  return `<div class="tvm">
    <div class="tvm-head"><div class="tvm-disc ${TVM.audio && TVM.url && !TVM.audio.paused ? 'spin' : ''}">${ic('disc')}</div>
      <div class="tvm-head-tx"><h3>Nhạc nền của video</h3><p>${esc(summary)}</p></div>
      <div class="tvm-head-act">${gen && missing > 0 ? `<button class="war-cta sm" data-tvmrun="music" ${warBusy(d) ? 'disabled' : ''}>${ic(mode === 'auto' ? 'sparkles' : 'cpu')}Tạo nhạc cho ${missing} phần còn thiếu</button>` : ''}${gen && parts.length ? `<button class="btn" data-tvmrun="music_redo" ${warBusy(d) ? 'disabled' : ''} title="Soạn lại toàn bộ theo phong cách / cảm xúc đang chọn — bản cũ vẫn nằm trong thư mục">${ic('rotate')}Soạn lại tất cả</button>` : ''}${d.video_url && mode !== 'none' ? `<button class="btn ghost" data-wrun="render" ${warBusy(d) ? 'disabled' : ''} title="Dựng lại video với nhạc mới — không tốn lượt Muse">${ic('film')}Dựng lại video</button>` : ''}</div></div>
    <div class="tvm-src">${TVM_SRC.map(([k, icn, l, s]) => `<button type="button" class="tvm-srccard ${mode === k ? 'on' : ''}" data-tvmsrc="${k}"><span class="ic">${ic(icn)}</span><b>${l}</b><small>${s}</small></button>`).join('')}</div>
    ${mode === 'none' ? `<div class="tvm-off">${ic('music')}<p>Đang tắt nhạc nền. Chọn <b>Muse soạn</b>, <b>Tool tự soạn</b> hoặc <b>Nhạc của tôi</b> để có nhạc — nhạc đã có của video vẫn được giữ.</p></div>` : `
    <div class="tvm-cols"><div class="tvm-main">
      ${gen ? `<section class="tvm-sec"><div class="tvm-sec-h"><h4>${ic('music')} Phong cách</h4><small>áp dụng cho các bản soạn từ giờ · bấm ${ic('play')} nghe mẫu do tool soạn</small></div>${tvmStyles(st, 'film', mp)}</section>
      <section class="tvm-sec"><div class="tvm-sec-h"><h4>${ic('sliders')} Tinh chỉnh</h4></div>${tvmTune(st, 'film')}</section>` : ''}
      <section class="tvm-sec"><div class="tvm-sec-h"><h4>${ic('layers')} Nhạc theo chương</h4><small>${mp.known ? `mỗi phần 1 cảm xúc · đổi bản đúng đầu chương, chồng mờ ${String(st.music_xfade || 4).replace('.', ',')} giây` : 'chưa nghe voice — thời gian từng phần có sau bước Nghe voice'}</small>
        <label class="tvm-count">Số phần <select data-tvmparts>${[[0, `Tự chọn theo độ dài`], [1, '1 bản cho cả video'], [2, '2 phần'], [3, '3 phần'], [4, '4 phần'], [5, '5 phần'], [6, '6 phần']].map(([v, l]) => `<option value="${v}" ${+(st.music_parts || 0) === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div>
        ${parts.length > 1 ? `<div class="tvm-bar">${parts.map((x) => `<div style="flex:${Math.max(0.6, (x.to - x.from) || 1)};--mc:${TVM_MOOD_COLOR[x.mood] || '#ffb547'}" class="${x.track ? '' : 'empty'}" title="Phần ${x.i + 1}: ${esc(tvmMoodLabel(x.mood))}"><span>${x.i + 1}</span><em>${esc(tvmMoodShort(x.mood))}</em></div>`).join('')}</div>` : ''}
        <div class="tvm-parts">${parts.map((x) => tvmPartCard(d, x, mode, mp.known)).join('')}</div></section>
    </div>
    <aside class="tvm-side">
      <div class="w-box tvm-mix"><h4>${ic('headphones')} Trộn với giọng đọc</h4>
        <div class="tvm-vol"><small>Giọng đọc</small>${tvmRange(st, 'voice_volume', 0, 2, 0.05, pct)}</div>
        <div class="tvm-vol"><small>Nhạc nền</small>${tvmRange(st, 'music_volume', 0, 1, 0.01, pct)}</div>
        <div class="tvm-vol"><small>Tiếng môi trường của clip</small>${tvmRange(st, 'clip_volume', 0, 1.5, 0.05, pct)}</div>
        ${tvmSw(st, 'duck', 'Dìm nhạc khi có lời', 'lời thuyết minh luôn nghe rõ, nhạc lên lại ở khoảng lặng')}
        ${st.duck ? `<div class="tvm-seg tvm-duck">${[['nhe', 'Dìm nhẹ'], ['vua', 'Vừa'], ['sau', 'Dìm sâu']].map(([v, l]) => `<button type="button" class="${(st.duck_depth || 'vua') === v ? 'on' : ''}" data-wk="duck_depth" data-wv="${v}">${l}</button>`).join('')}</div>` : ''}
        <div class="tvm-vol"><small>Chồng mờ khi đổi bản</small>${tvmRange(st, 'music_xfade', 1.5, 8, 0.5, sec)}</div>
        <div class="tvm-try"><select class="input select" id="tvmT0">${t0s.map(([v, l]) => `<option value="${v}">${esc(l)}</option>`).join('')}</select>
          <button class="war-cta sm" data-tvmpreview ${have && !TVM.prevBusy ? '' : 'disabled'}>${TVM.prevBusy ? '<i class="w-dot"></i>Đang trộn…' : `${ic('headphones')}Nghe thử 40 giây`}</button></div>
        <div id="tvmPrev">${tvmPrevHtml()}</div>
        <p class="w-hint" style="margin:8px 0 0">Nghe đúng như trong video: giọng chuẩn hoá, nhạc dìm dưới lời, chồng mờ giữa các phần. Chỉnh xong nghe lại ngay, không phải dựng video.</p></div>
      <div class="w-box tvm-lib"><div class="tvm-lib-h"><h4>${ic('shelf')} Kho nhạc của tôi</h4><button class="btn xs" data-tvmlibup>${ic('upload')}Thêm nhạc</button></div>
        <div id="tvmLib">${tvmLibHtml(parts)}</div>
        <p class="w-hint" style="margin:8px 0 0">Nhạc bạn tải lên tự vào kho; bản Muse / tool soạn hay thì bấm <b>Lưu vào kho</b> — dùng lại cho mọi video, không tốn lượt.</p></div>
      <div class="w-box tvm-tip"><h4>${ic('info')} Lưu ý bản quyền</h4><p class="w-hint" style="margin:0">Nhạc Muse soạn và nhạc tool tự soạn là bản mới của riêng bạn. Nhạc tải lên phải là nhạc bạn có quyền dùng (tự sáng tác, đã mua bản quyền, thư viện miễn phí bản quyền) — nhạc có bản quyền của người khác dễ bị YouTube chặn kiếm tiền.</p></div>
    </aside></div>`}</div>`;
}
function tvmPrevHtml() {
  if (!TVM.prevUrl) return '';
  return `<div class="tvm-prev"><button type="button" class="tvm-play big" data-tvmplay="${esc(TVM.prevUrl)}">${ic('play')}</button><div class="tvm-tinfo"><b>Bản trộn nghe thử</b><div class="tvm-prog" data-tvmprog="${esc(TVM.prevUrl)}"><i></i></div><small><span class="tvm-time">40 giây · giọng đọc + nhạc nền</span></small></div></div>`;
}
function tvmLibHtml(parts) {
  if (!TVM.lib) { if (!TVM.libLoading) tvmLoadLib(); return '<p class="w-hint" style="margin:0"><i class="w-dot"></i> Đang mở kho…</p>'; }
  if (!TVM.lib.length) return '<p class="w-hint" style="margin:0">Kho đang trống. Bấm <b>Thêm nhạc</b> để tải các bài bạn hay dùng.</p>';
  return `<div class="tvm-libl">${TVM.lib.map((x) => {
    const b = TVM_SRC_BADGE[x.src] || ['Nhạc', 'music'];
    return `<div class="tvm-libi"><button type="button" class="tvm-play sm" data-tvmplay="${esc(x.url)}">${ic('play')}</button><div class="tvm-tinfo"><b title="${esc(x.name)}">${esc(x.name)}</b><div class="tvm-prog" data-tvmprog="${esc(x.url)}"><i></i></div><small><span class="tvm-badge ${esc(x.src)}">${ic(b[1])}${b[0]}</span>${x.seconds ? `<span>${tvmT(x.seconds)}</span>` : ''}<span class="tvm-time"></span></small></div>
      <div class="tvm-libact">${parts && parts.length ? `<select class="input select" data-tvmlibuse="${esc(x.file)}" title="Gắn bản này cho 1 phần của video"><option value="">Dùng cho…</option>${parts.map((p) => `<option value="${p.i}">Phần ${p.i + 1} · ${esc(tvmMoodShort(p.mood))}</option>`).join('')}</select>` : ''}<button class="btn xs ghost" data-tvmlibdel="${esc(x.id)}" title="Bỏ khỏi kho (không xoá file — video đang dùng vẫn giữ)">${ic('trash')}</button></div></div>`;
  }).join('')}</div>`;
}
async function tvmLoadLib(force = false) {
  if (TVM.libLoading && !force) return;
  TVM.libLoading = true;
  try { TVM.lib = (await api('GET', '/api/war/music/library')).items || []; } catch (e) { TVM.lib = []; toast(e.message, 'error'); }
  TVM.libLoading = false;
  tvmRefreshLib();
}
function tvmRefreshLib() {
  const box = $('#tvmLib');
  if (box) { box.innerHTML = tvmLibHtml(W.view === 'new' ? null : W.data?.music_plan?.parts || []); hydrateIcons(box); tvmMark(); }
  const nb = $('#tvmNewLib'); if (nb) { nb.innerHTML = tvmNewLibHtml(); hydrateIcons(nb); tvmMark(); }
}
function tvmSampleKey(style, st) { return [style, (st.music_tempo || 'auto'), ...(st.music_instruments || [])].join('|'); }
async function tvmSample(style) {
  const st = W.view === 'new' ? W.draft : W.data?.settings; if (!st) return;
  const key = tvmSampleKey(style, st);
  if (TVM.samples[key]) { tvmPlay(TVM.samples[key]); return; }
  if (TVM.sampling) return toast('Đang soạn 1 bản mẫu khác — chờ vài giây', 'info');
  TVM.sampling = style; tvmRerenderStyles();
  try {
    const r = await api('POST', '/api/war/music/sample', { style, mood: 'open', tempo: st.music_tempo || 'auto', instruments: st.music_instruments || [] });
    TVM.samples[key] = r.url; TVM.sampling = ''; tvmRerenderStyles(); tvmPlay(r.url);
  } catch (e) { TVM.sampling = ''; tvmRerenderStyles(); toast(e.message, 'error'); }
}
function tvmRerenderStyles() {
  const box = $('.tvm-styles'); if (!box) return;
  const st = W.view === 'new' ? W.draft : W.data?.settings; if (!st) return;
  const tpl = document.createElement('template'); tpl.innerHTML = tvmStyles(st, W.view === 'new' ? 'new' : 'film', W.data?.music_plan);
  box.replaceWith(tpl.content.firstElementChild); hydrateIcons($('.tvm-styles')); tvmMark();
}
async function tvmPost(body) { const d = W.data; W.data = await api('POST', `${WAPI()}/${d.id}/music`, body); warRenderFilm(); return W.data; }
function tvmAfterRender() { tvmMark(); }

/* ---- form "Chuyến đi mới": chọn nguồn + phong cách (+ file của bạn theo thứ tự) */
function tvmNewForm(st) {
  const mode = st.music_mode || 'auto'; const gen = mode === 'auto' || mode === 'local';
  const files = st.music_tracks || [];
  return `<div class="tvm-new"><div class="tvm-src sm">${TVM_SRC.map(([k, icn, l, s]) => `<button type="button" class="tvm-srccard ${mode === k ? 'on' : ''}" data-wk="music_mode" data-wv="${k}" title="${esc(s)}"><span class="ic">${ic(icn)}</span><b>${l}</b><small>${s}</small></button>`).join('')}</div>
    ${gen ? `<div class="tvm-sub"><span class="tvm-lbl">Phong cách <em>· bấm ${ic('play')} nghe mẫu</em></span>${tvmStyles(st, 'new', null)}</div><div class="tvm-sub">${tvmTune(st, 'new')}</div>` : ''}
    ${mode === 'upload' ? `<div class="tvm-sub"><span class="tvm-lbl">Nhạc của bạn <em>· 1 bài = cả video · nhiều bài = mỗi bài 1 đoạn theo chương, đúng thứ tự</em></span>
      <div class="tvm-files">${files.length ? files.map((f, i) => `<div class="tvm-file"><span class="tvm-no">${i + 1}</span><button type="button" class="tvm-play sm" data-tvmplay="${esc(f.url || '')}">${ic('play')}</button><div class="tvm-tinfo"><b>${esc(f.name || f.file)}</b><div class="tvm-prog" data-tvmprog="${esc(f.url || '')}"><i></i></div></div>${i ? `<button class="btn xs ghost" data-tvmnewup="${i}" title="Đưa lên trước">↑</button>` : ''}<button class="btn xs ghost" data-tvmnewdel="${i}" title="Bỏ">${ic('x')}</button></div>`).join('') : '<p class="w-hint" style="margin:0">Chưa chọn bài nào.</p>'}</div>
      <div class="w-row" style="margin-top:8px"><button class="btn xs" data-tvmnewadd>${ic('upload')}Tải file nhạc</button><button class="btn xs" data-tvmnewlib>${ic('shelf')}Chọn từ kho</button></div>
      <div id="tvmNewLib" class="tvm-newlib" ${W.tvmNewLibOpen ? '' : 'hidden'}>${W.tvmNewLibOpen ? tvmNewLibHtml() : ''}</div></div>` : ''}
    ${mode === 'none' ? '<p class="w-hint" style="margin:8px 0 0">File voice đã có nhạc sẵn → chọn Không nhạc.</p>' : '<p class="w-hint" style="margin:8px 0 0">Đổi / nghe / soạn lại từng phần ở tab <b>Nhạc nền</b> của video sau khi tạo.</p>'}</div>`;
}
function tvmNewLibHtml() {
  if (!TVM.lib) { if (!TVM.libLoading) tvmLoadLib(); return '<p class="w-hint" style="margin:0"><i class="w-dot"></i> Đang mở kho…</p>'; }
  if (!TVM.lib.length) return '<p class="w-hint" style="margin:0">Kho đang trống — bấm Tải file nhạc.</p>';
  const chosen = new Set((W.draft?.music_tracks || []).map((f) => f.file));
  return `<div class="tvm-libl">${TVM.lib.map((x) => `<div class="tvm-libi"><button type="button" class="tvm-play sm" data-tvmplay="${esc(x.url)}">${ic('play')}</button><div class="tvm-tinfo"><b>${esc(x.name)}</b><div class="tvm-prog" data-tvmprog="${esc(x.url)}"><i></i></div><small>${x.seconds ? tvmT(x.seconds) : ''}</small></div><div class="tvm-libact"><button class="btn xs ${chosen.has(x.file) ? 'ghost' : ''}" data-tvmnewpick="${esc(x.file)}" ${chosen.has(x.file) ? 'disabled' : ''}>${chosen.has(x.file) ? 'Đã chọn' : `${ic('plus')}Chọn`}</button></div></div>`).join('')}</div>`;
}
function tvmNewRender() { const b = $('#wPost'); if (b) { b.innerHTML = warPostForm(W.draft, 'new'); hydrateIcons(b); tvmMark(); } }
function tvmNewSetFiles(files) { W.draft.music_tracks = files.map((f, i) => ({ ...f, part: i })); W.draft.music_parts = files.length > 1 ? files.length : 0; warSaveDraft(); tvmNewRender(); }

/* ---- bước Nhạc nền trên dải các bước → mở tab Nhạc nền (không hỏi chạy lại) */
document.addEventListener('click', (e) => {
  const st = e.target.closest('[data-wstep="music"]');
  if (!st || W.kind !== 'travel' || !W.data) return;
  e.preventDefault(); e.stopPropagation();
  W.tab = 'music'; warRenderTabs(); warRenderPane();
  $('#wPane')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
}, true);

(function bindMusic() {
  const main = document.querySelector('.war-main') || $('#warMain')?.parentElement || document.body;
  main.addEventListener('click', async (e) => {
    const t = e.target;
    const play = t.closest('[data-tvmplay]');
    if (play && !play.matches('[data-tvmsample]')) { tvmPlay(play.dataset.tvmplay); return; }
    const prog = t.closest('[data-tvmprog]');
    if (prog && TVM.audio && prog.dataset.tvmprog === TVM.url && TVM.audio.duration) { const r = prog.getBoundingClientRect(); TVM.audio.currentTime = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * TVM.audio.duration; return; }
    const smp = t.closest('[data-tvmsample]');
    if (smp) { e.stopPropagation(); if (smp.dataset.tvmplay) tvmPlay(smp.dataset.tvmplay); else tvmSample(smp.dataset.tvmsample); return; }
    const sty = t.closest('[data-tvmstyle]');
    if (sty) {
      const v = sty.dataset.tvmstyle;
      if (W.view === 'new') { W.draft.music_style = v; warSaveDraft(); tvmRerenderStyles(); return; }
      W.data.settings.music_style = v; tvmRerenderStyles(); await warSaveSetting({ music_style: v }); return;
    }
    const tp = t.closest('[data-tvmtempo]');
    if (tp) {
      const v = tp.dataset.tvmtempo; $$('[data-tvmtempo]').forEach((b) => b.classList.toggle('on', b === tp));
      if (W.view === 'new') { W.draft.music_tempo = v; warSaveDraft(); tvmRerenderStyles(); return; }
      W.data.settings.music_tempo = v; await warSaveSetting({ music_tempo: v }); tvmRerenderStyles(); return;
    }
    const ins = t.closest('[data-tvminst]');
    if (ins) {
      const st = W.view === 'new' ? W.draft : W.data?.settings; if (!st) return;
      const k = ins.dataset.tvminst; const list = [...(st.music_instruments || [])]; const max = W.opts?.music?.max_instruments || 4;
      const at = list.indexOf(k); if (at >= 0) list.splice(at, 1); else { if (list.length >= max) return toast(`Chọn tối đa ${max} nhạc cụ`, 'warn'); list.push(k); }
      st.music_instruments = list;
      ins.classList.toggle('on', list.includes(k)); ins.innerHTML = (list.includes(k) ? ic('check') : '') + esc((W.opts?.music?.instruments || []).find((x) => x.id === k)?.label || k); hydrateIcons(ins);
      if (W.view === 'new') { warSaveDraft(); } else await warSaveSetting({ music_instruments: list });
      tvmRerenderStyles(); return;
    }
    const src = t.closest('[data-tvmsrc]');
    if (src && W.data) {
      const v = src.dataset.tvmsrc; if (W.data.settings.music_mode === v) return;
      try { W.data = await api('POST', `${WAPI()}/${W.data.id}/settings`, { music_mode: v }); warRenderFilm(); toast(v === 'none' ? 'Đã tắt nhạc nền — bấm Dựng lại video để áp dụng' : 'Đã đổi nguồn nhạc nền', 'success'); } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const run = t.closest('[data-tvmrun]');
    if (run && W.data) {
      const a = run.dataset.tvmrun; const n = (W.data.music_plan?.parts || []).length;
      if (a === 'music_redo' && !await confirmDialog(`Soạn lại toàn bộ <b>${n}</b> phần nhạc theo phong cách và cảm xúc đang chọn?${W.data.settings.music_mode === 'auto' ? ' Muse soạn song song, tốn ' + n + ' lượt (2–4 phút).' : ' Tool soạn ngay trên máy, không tốn lượt.'}<br>Bản cũ vẫn nằm trong thư mục / kho.`, { ok: 'Soạn lại' })) return;
      run.disabled = true; await warRun(a); return;
    }
    const comp = t.closest('[data-tvmcompose]');
    if (comp && W.data) {
      const i = +comp.dataset.tvmcompose; const key = `${W.data.id}:${i}`; if (TVM.busy.has(key)) return;
      TVM.busy.add(key); warRenderPane();
      try { await tvmPost({ action: 'compose', part: i }); toast(`Tool đã soạn bản mới cho phần ${i + 1}`, 'success'); const t2 = W.data.music_plan?.parts?.[i]?.track; if (t2) tvmPlay(t2.url); }
      catch (err) { toast(err.message, 'error', 6000); }
      finally { TVM.busy.delete(key); warRenderPane(); }
      return;
    }
    const mu = t.closest('[data-tvmmuse]');
    if (mu && W.data) {
      const i = +mu.dataset.tvmmuse;
      if (!await confirmDialog(`Muse soạn riêng <b>phần ${i + 1}</b> (${esc(tvmMoodLabel(W.data.music_plan?.parts?.[i]?.mood))})? Mất 2–4 phút, tốn 1 lượt Muse.`, { ok: 'Muse soạn' })) return;
      await warRun('music_part', [i]); return;
    }
    const up = t.closest('[data-tvmup]');
    if (up && W.data) {
      const [f] = await warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac,.opus'); if (!f) return;
      const i = +up.dataset.tvmup; up.disabled = true; up.innerHTML = '<i class="w-dot"></i>Đang tải…';
      try { W.data = await warUpload(`${WAPI()}/${W.data.id}/audio?kind=music&part=${i}&name=${encodeURIComponent(f.name)}`, f); TVM.lib = null; warRenderFilm(); toast(`Đã gắn “${f.name}” cho phần ${i + 1} (đã lưu vào kho)`, 'success'); }
      catch (err) { toast(err.message, 'error'); warRenderPane(); }
      return;
    }
    const pk = t.closest('[data-tvmpick]');
    if (pk && W.data) { tvmPickModal(+pk.dataset.tvmpick); return; }
    const sv = t.closest('[data-tvmsave]');
    if (sv && W.data) {
      try { const r = await api('POST', `${WAPI()}/${W.data.id}/music`, { action: 'save_lib', file: sv.dataset.tvmsave }); W.data = r.project; TVM.lib = null; warRenderFilm(); toast('Đã lưu vào Kho nhạc của tôi', 'success'); } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const cl = t.closest('[data-tvmclear]');
    if (cl && W.data) { try { await tvmPost({ action: 'clear', part: +cl.dataset.tvmclear }); } catch (err) { toast(err.message, 'error'); } return; }
    if (t.closest('[data-tvmpreview]') && W.data) {
      const t0 = +($('#tvmT0')?.value || 0);
      TVM.prevBusy = true; const pb = $('[data-tvmpreview]'); if (pb) { pb.disabled = true; pb.innerHTML = '<i class="w-dot"></i>Đang trộn…'; }
      try { const r = await api('POST', `${WAPI()}/${W.data.id}/music`, { action: 'preview', t0, dur: 40 }); TVM.prevUrl = r.url; TVM.prevBusy = false; const box = $('#tvmPrev'); if (box) { box.innerHTML = tvmPrevHtml(); hydrateIcons(box); } tvmPlay(r.url); }
      catch (err) { TVM.prevBusy = false; toast(err.message, 'error', 6000); }
      finally { TVM.prevBusy = false; const b2 = $('[data-tvmpreview]'); if (b2) { b2.disabled = false; b2.innerHTML = `${ic('headphones')}Nghe thử 40 giây`; hydrateIcons(b2); } }
      return;
    }
    if (t.closest('[data-tvmlibup]')) {
      const files = await warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac,.opus', true); if (!files.length) return;
      let n = 0; for (const f of files) { try { await warUpload(`/api/war/music/audio?name=${encodeURIComponent(f.name)}`, f); n++; } catch (err) { toast(`${f.name}: ${err.message}`, 'error'); } }
      if (n) toast(`Đã thêm ${n} bài vào kho`, 'success'); await tvmLoadLib(true); return;
    }
    const ld = t.closest('[data-tvmlibdel]');
    if (ld) {
      const x = (TVM.lib || []).find((y) => y.id === ld.dataset.tvmlibdel); if (!x) return;
      if (!await confirmDialog(`Bỏ <b>${esc(x.name)}</b> khỏi kho? File vẫn giữ trên máy — video đang dùng không bị ảnh hưởng.`, { ok: 'Bỏ khỏi kho' })) return;
      try { TVM.lib = (await api('DELETE', `/api/war/music/library?id=${encodeURIComponent(x.id)}`)).items || []; tvmRefreshLib(); } catch (err) { toast(err.message, 'error'); }
      return;
    }
    // ---- Chuyến đi mới: file nhạc của bạn
    if (t.closest('[data-tvmnewadd]')) {
      const files = await warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac,.opus', true); if (!files.length) return;
      const cur = [...(W.draft.music_tracks || [])];
      for (const f of files.slice(0, 6 - cur.length)) {
        try { const r = await warUpload(`/api/war/music/audio?name=${encodeURIComponent(f.name)}`, f); cur.push({ file: r.file, name: r.name, src: 'upload', url: r.url }); } catch (err) { toast(`${f.name}: ${err.message}`, 'error'); }
      }
      if (files.length > 6) toast('Tối đa 6 bài (6 phần)', 'warn');
      TVM.lib = null; tvmNewSetFiles(cur); return;
    }
    if (t.closest('[data-tvmnewlib]')) { W.tvmNewLibOpen = !W.tvmNewLibOpen; tvmNewRender(); return; }
    const np = t.closest('[data-tvmnewpick]');
    if (np) { const x = (TVM.lib || []).find((y) => y.file === np.dataset.tvmnewpick); const cur = [...(W.draft.music_tracks || [])]; if (!x || cur.length >= 6) return toast('Tối đa 6 bài', 'warn'); cur.push({ file: x.file, name: x.name, src: x.src, url: x.url }); tvmNewSetFiles(cur); return; }
    const nd = t.closest('[data-tvmnewdel]');
    if (nd) { const cur = [...(W.draft.music_tracks || [])]; cur.splice(+nd.dataset.tvmnewdel, 1); tvmNewSetFiles(cur); return; }
    const nu = t.closest('[data-tvmnewup]');
    if (nu) { const cur = [...(W.draft.music_tracks || [])]; const i = +nu.dataset.tvmnewup; [cur[i - 1], cur[i]] = [cur[i], cur[i - 1]]; tvmNewSetFiles(cur); }
  });
  main.addEventListener('change', async (e) => {
    const t = e.target;
    const md = t.closest('[data-tvmmood]');
    if (md && W.data) { try { await tvmPost({ action: 'mood', part: +md.dataset.tvmmood, mood: md.value }); toast('Đã đổi cảm xúc — bấm Tool soạn / Muse soạn để có bản mới theo cảm xúc này', 'success', 4500); } catch (err) { toast(err.message, 'error'); } return; }
    const pc = t.closest('[data-tvmparts]');
    if (pc && W.data) { try { await tvmPost({ action: 'parts', count: +pc.value }); } catch (err) { toast(err.message, 'error'); } return; }
    const lu = t.closest('[data-tvmlibuse]');
    if (lu && W.data && lu.value !== '') { const i = +lu.value; try { await tvmPost({ action: 'assign', part: i, file: lu.dataset.tvmlibuse }); toast(`Đã gắn cho phần ${i + 1}`, 'success'); } catch (err) { toast(err.message, 'error'); } }
  });
})();
function tvmPickModal(part) {
  const d = W.data; if (!d) return;
  const x = d.music_plan?.parts?.[part];
  let draw = () => {};
  openModal({
    title: `Kho nhạc → phần ${part + 1}`, icon: 'shelf', wide: true,
    body: `<p class="w-hint" style="margin:0 0 10px">Chọn bài cho <b>phần ${part + 1}</b>${x ? ` (${esc(tvmMoodLabel(x.mood))}${d.music_plan?.known ? ` · ${tvmT(x.from)}–${tvmT(x.to)}` : ''})` : ''}. Bài ngắn hơn phần của nó được nối vòng có chồng mờ.</p><div id="tvmPickList"></div>`,
    foot: [{ label: 'Thêm nhạc vào kho', icon: 'upload', cls: 'ghost', onClick: async (bg) => { const files = await warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac,.opus', true); for (const f of files) { try { await warUpload(`/api/war/music/audio?name=${encodeURIComponent(f.name)}`, f); } catch (err) { toast(err.message, 'error'); } } await tvmLoadLib(true); draw(bg); return false; } }, { label: 'Đóng', cls: 'ghost' }],
    onOpen: (bg, close) => {
      const box = $('#tvmPickList', bg);
      const draw2 = () => {
        if (!TVM.lib) { box.innerHTML = '<p class="w-hint"><i class="w-dot"></i> Đang mở kho…</p>'; tvmLoadLib().then(draw2); return; }
        box.innerHTML = TVM.lib.length ? `<div class="tvm-libl big">${TVM.lib.map((y) => { const b = TVM_SRC_BADGE[y.src] || ['Nhạc', 'music']; return `<div class="tvm-libi"><button type="button" class="tvm-play sm" data-tvmplay="${esc(y.url)}">${ic('play')}</button><div class="tvm-tinfo"><b>${esc(y.name)}</b><div class="tvm-prog" data-tvmprog="${esc(y.url)}"><i></i></div><small><span class="tvm-badge ${esc(y.src)}">${ic(b[1])}${b[0]}</span>${y.seconds ? `<span>${tvmT(y.seconds)}</span>` : ''}<span class="tvm-time"></span></small></div><div class="tvm-libact"><button class="btn xs primary" data-tvmuse="${esc(y.file)}">${ic('check')}Dùng cho phần ${part + 1}</button></div></div>`; }).join('')}</div>`
          : '<p class="w-hint">Kho đang trống — bấm <b>Thêm nhạc vào kho</b> ở dưới.</p>';
        hydrateIcons(box); tvmMark();
      };
      draw = draw2;
      box.addEventListener('click', async (ev) => {
        const pl = ev.target.closest('[data-tvmplay]'); if (pl) { tvmPlay(pl.dataset.tvmplay); return; }
        const us = ev.target.closest('[data-tvmuse]'); if (!us) return;
        us.disabled = true;
        try { await tvmPost({ action: 'assign', part, file: us.dataset.tvmuse }); toast(`Đã gắn cho phần ${part + 1}`, 'success'); close(); } catch (err) { us.disabled = false; toast(err.message, 'error'); }
      });
      draw2();
    },
  });
}

/* ---- gắn tab Nhạc nền vào trang video */
function warRenderTabs() {
  const d = W.data; const n = (d.shot_list || []).length;
  const cast = (d.characters || []).length + (d.locations || []).length + (d.props || []).length;
  const parts = d.music_plan?.parts || []; const mode = d.settings?.music_mode;
  const mbadge = mode === 'none' ? 'tắt' : parts.length ? `${parts.filter((x) => x.track).length}/${parts.length}` : '';
  const tabs = [['overview', 'Tổng quan', ''], ['voice', 'Voice & lời', (d.cue_list || []).length || ''], ['script', 'Chương', (d.chapters || []).length || ''], ['shots', 'Cảnh', n || ''], ['cast', TX.travel.castTab, cast || ''], ['music', 'Nhạc nền', mbadge], ['youtube', 'YouTube', (d.youtube?.thumbs || []).length || ''], ['post', 'Hậu kỳ & xuất', ''], ['settings', 'Nội dung & hình', '']];
  $('#wTabs').innerHTML = tabs.map(([k, l, c]) => `<button type="button" data-wtab="${k}" class="${W.tab === k ? 'on' : ''}">${esc(l)}${c !== '' ? `<b>${c}</b>` : ''}</button>`).join('');
}
function warRenderPane() {
  W.pendingPane = false;
  const pane = $('#wPane'); if (!pane) return;
  releaseMedia(pane);
  const fn = { overview: warPaneOverview, youtube: farmPaneYoutube, voice: farmPaneVoice, shots: warPaneShots, cast: warPaneCast, script: farmPaneScript, post: warPanePost, settings: warPaneSettings, music: tvPaneMusic }[W.tab] || warPaneShots;
  pane.innerHTML = fn(W.data);
  hydrateIcons(pane);
  lazyMedia(pane);
  if (W.tab === 'post' || W.tab === 'settings') warRenderFrame(W.data.settings, $('#wFrameFilm'), (W.data.shot_list || []).find((s) => s.image_url)?.image_url || '');
  if (W.tab === 'music') tvmAfterRender();
}

function tvmPostSummary(st) {
  const d = W.data || {}; const parts = d.music_plan?.parts || []; const have = parts.filter((x) => x.track).length;
  const src = TVM_SRC.find((x) => x[0] === (st.music_mode || 'auto'));
  return `<div class="tvm-mini"><span class="tvm-mini-ic">${ic(src ? src[1] : 'music')}</span><div><b>${esc(src ? src[2] : '')}</b><small>${st.music_mode === 'none' ? 'video không có nhạc nền' : parts.length ? `${have}/${parts.length} phần đã có nhạc` : 'chưa có nhạc'}</small></div><button class="btn xs" data-wtab="music">${ic('music')}Mở tab Nhạc nền</button></div>`;
}

/* ---- dải cảnh (Phát thử): nhạc đúng phần theo thời gian — trước chỉ lặp bản đầu suốt video */
function tvmTlPart(t) {
  const parts = W.data?.music_plan?.parts || []; let cur = null;
  for (const x of parts) if (x.track && t >= x.from - 0.01) cur = x;
  return cur || parts.find((x) => x.track) || null;
}
function tvmTlSync(play) {
  const mu = $('#wTlMusic'); const d = W.data; if (!mu || !d) return;
  const x = tvmTlPart(W.clock.t); const url = x?.track?.url || d.music_url || '';
  if (d.settings?.music_mode === 'none' || !url) { mu.pause(); return; }
  W.tvmTlUrl = url; d.music_url = url;              // để warUpdateTimeline không đặt lại về bản đầu
  const off = x ? Math.max(0, W.clock.t - x.from) : W.clock.t;
  const go = () => { try { if (mu.duration) mu.currentTime = off % mu.duration; mu.volume = Math.min(1, (d.settings?.music_volume || .16) * 1.6); if (play && W.clock.playing) mu.play().catch(() => {}); } catch { /* chưa nạp xong */ } };
  if ((mu.getAttribute('src') || '') !== url) { mu.src = url; mu.addEventListener('loadedmetadata', go, { once: true }); } else go();
}
if (typeof tlPlay === 'function' && typeof tlSeek === 'function' && typeof tlTick === 'function') {
  const tvmOrigPlay = tlPlay, tvmOrigSeek = tlSeek, tvmOrigTick = tlTick;
  tlPlay = function () { tvmStop(); tvmOrigPlay(); tvmTlSync(true); };          // eslint-disable-line no-global-assign
  tlSeek = function (t) { tvmOrigSeek(t); if (W.clock.playing) tvmTlSync(true); }; // eslint-disable-line no-global-assign
  tlTick = function () {                                                          // eslint-disable-line no-global-assign
    tvmOrigTick();
    if (W.clock?.playing) { const url = tvmTlPart(W.clock.t)?.track?.url; if (url && url !== W.tvmTlUrl) tvmTlSync(true); }
  };
}
