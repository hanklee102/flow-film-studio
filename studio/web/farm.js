/* =====================================================================
   Nông Trại Studio — trang "Nông trại" (tên cây / quả → video nông trại), 1.1.0 "Tái chế" (tên phế liệu → video nhà
   máy tái chế; CÙNG giao diện này, W.kind đổi API /api/war ↔ /api/recycle và chữ) + "Kho tham chiếu".
   Dùng chung api / toast / openModal / ic / esc / store… của app.js. Giữ tên hàm war* mà app.js gọi
   (warShowPage, warOnProject, warOnTask, warOnLibrary, warOnAsr, warLoadQueue, bindWar) — API vẫn là /api/war.
   ===================================================================== */
'use strict';

const W = {
  opts: null, list: [], lib: [], queue: null, cur: null, data: null, view: 'new', tab: 'shots', draft: null,
  libSel: new Set(), libKind: 'all', libSearch: '', newKind: 'all', upKind: 'person',
  shotFilter: 'all', sel: new Set(), reloadTimer: null, pps: 12, tlShot: null, clipMode: true, clipSound: true,
  logoUrl: '', pendingPane: false, built: null, nameDraft: '', clock: { t: 0, playing: false, raf: 0, last: 0 },
  kind: 'farm', asrJob: null, diskEst: null,
};
Object.assign(ICONS, {
  map: '<path d="m3 6 6-2 6 2 6-2v14l-6 2-6-2-6 2z"/><path d="M9 4v14M15 6v14"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  sprout: '<path d="M12 21v-9"/><path d="M12 12C12 8 9 5 4 5c0 4 3 7 8 7z"/><path d="M12 10c0-3 2.5-6 7-6 0 4-3 6-7 6z"/>',
  leaf: '<path d="M5 19c8 0 14-6 14-14C11 5 5 11 5 19z"/><path d="M5 19l8-8"/>',
  truck: '<path d="M2 6h11v10H2z"/><path d="M13 9h4l3 3v4h-7"/><circle cx="6" cy="17.5" r="1.8"/><circle cx="17" cy="17.5" r="1.8"/>',
  droplet: '<path d="M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z"/>',
  factory: '<path d="M3 20V10l5 3V10l5 3V6h4l1 14z"/><path d="M3 20h18"/>',
  cart: '<path d="M3 4h2l2.5 11h10L20 7H6.5"/><circle cx="9" cy="19" r="1.4"/><circle cx="17" cy="19" r="1.4"/>',
  bell: '<path d="M6 16v-5a6 6 0 0 1 12 0v5l2 2H4z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
  pause: '<path d="M8 5v14M16 5v14"/>',
  recycle: '<path d="M7 19H4.8a1.8 1.8 0 0 1-1.5-2.7l1.9-3.3"/><path d="M11 19h8.2a1.8 1.8 0 0 0 1.5-2.7l-1.2-2.1"/><path d="m14 16-3 3 3 3"/><path d="M8.3 13.4 7.2 9.4 3.2 10.5"/><path d="m9.3 5.6.9-1.6a1.8 1.8 0 0 1 3.1 0l3.4 5.9"/><path d="m13.4 9.6 4.1 1.1 1-4"/>',
  flame: '<path d="M12 3c1 3 4 4.5 4 8.5a4 4 0 0 1-8 0c0-1.6.7-2.6 1.5-3.5 0 1.5.8 2.3 1.5 2.5C11 8 11 5.5 12 3z"/><path d="M18 14a6 6 0 1 1-12 0"/>',
  filter: '<path d="M3 5h18l-7 8v6l-4 2v-8z"/>',
  hammer: '<path d="m14 12-8.5 8.5a2.1 2.1 0 0 1-3-3L11 9"/><path d="m15 13 6-6-4-4-2 2-1-1-3 3 1 1-1 1z"/>',
});
/* nút Nông trại / Tái chế trên thanh điều hướng: app.js vẽ biểu tượng trước khi file này thêm "sprout" / "recycle" → vẽ lại */
for (const [page, name] of [['war', 'sprout'], ['recycle', 'recycle']]) {
  const old = document.querySelector(`.tabs-nav [data-page="${page}"]`)?.querySelector('svg, i[data-icon]');
  if (old) { const tpl = document.createElement('template'); tpl.innerHTML = ic(name, old.getAttribute('class') || ''); if (tpl.content.firstChild) old.replaceWith(tpl.content.firstChild); }
}

/* ------------------------------------------------------------------ 1.1.0: 2 tab cùng 1 giao diện — Nông trại / Tái chế */
const WK = {};
const W_KIND_KEYS = ['opts', 'list', 'lib', 'queue', 'cur', 'data', 'view', 'tab', 'draft', 'libSel', 'libKind', 'libSearch', 'newKind', 'upKind', 'shotFilter', 'built', 'nameDraft', 'logoUrl', 'asrJob', 'diskEst'];
const WAPI = () => (W.kind === 'recycle' ? '/api/recycle' : '/api/war');
const WQ = () => (W.kind === 'recycle' ? 'recycle' : 'war');
const TX = {
  farm: {
    name: 'Nông trại', icon: 'sprout', thing: 'loại cây / quả', Thing: 'Loại cây / quả', sampleMin: 15,
    newTitle: 'Video nông trại mới',
    newLead: 'Chỉ cần gõ tên 1 loại cây hoặc quả. Tool tự nghiên cứu cách trồng, viết kịch bản từ đất hoang tới sản phẩm trên bàn ăn, vẽ cảnh, quay clip có tiếng động thật bằng Muse và dựng thành video hoàn chỉnh.',
    inputHint: 'Gõ tên tiếng Việt hoặc tiếng Anh. Đây là đầu vào duy nhất bắt buộc.',
    inputPh: 'vd: Nha đam, Sầu riêng, Hạt macca, Cà phê…', needInput: 'Nhập tên loại cây / quả trước (vd: Nha đam)',
    productLabel: 'Sản phẩm cuối', productPh: 'vd: nước nha đam đóng chai', brandPh: 'vd: ALOE VERA DRINK',
    nameLabel: 'Tên video <em>(trống = tên cây)</em>', namePh: 'Nha đam sa mạc tập 1',
    refsLead: 'Tải ảnh nhân vật, trang trại, máy móc, cây mẫu, bao bì sản phẩm bạn đã thiết kế — mọi cảnh có mục đó sẽ đính kèm ảnh để giữ <b>đúng mặt, đúng máy, đúng bao bì</b> từ đầu tới cuối. Bỏ qua thì AI tự thiết kế.',
    refsEmpty: 'Kho đang trống — không sao, bỏ qua được, AI tự thiết kế nhân vật, máy móc, bao bì. Muốn giữ đúng thiết kế của bạn thì thả ảnh vào khung phía trên (ảnh rõ, nền trơn càng tốt) — dùng lại được cho mọi video sau.',
    storyTitle: 'Câu chuyện và bối cảnh', storyLead: 'Mặc định như video mẫu: trang trại dựng lên giữa sa mạc, người Âu – Mỹ, đủ 13 giai đoạn từ đất hoang tới ly nước trên tay.',
    settingLabel: 'Vùng trồng', settingTextLabel: 'Mô tả thêm vùng trồng', settingTextPh: 'vd: sa mạc Ả Rập, đất cát đỏ, có vài cây chà là ở xa',
    peopleLabel: 'Người trong video', notesPh: 'vd: thu hoạch bằng máy rung thân cây; nhà máy làm nước ép đóng chai thuỷ tinh; ông chủ trang trại khoảng 60 tuổi, râu bạc',
    storyFilmHint: 'Đổi vùng trồng / người / giai đoạn / ghi chú sau khi đã có kịch bản → vào tab <b>Kịch bản</b> bấm <b>Viết lại toàn bộ kịch bản</b> (cảnh đã vẽ sẽ phải vẽ lại). Đổi thời lượng cũng vậy.',
    qualityLead: 'Làm kỹ vẽ nhiều bản rồi để Muse xem và chọn bản đúng cây, đúng giai đoạn, ít lỗi nhất.',
    lookLead: 'Video mẫu: hình người thật chân thực, nắng gắt, 16:9, mỗi cảnh ~7 giây.',
    postNone: 'Như video mẫu: không lời đọc — tiếng động thật của từng cảnh (máy cày, khoan, nước, gió…) + nhạc nền nhẹ, logo góc dưới phải, nút Đăng ký hiện định kỳ.',
    postVoice: 'Có lời: giọng đọc là kênh chính — tiếng động của clip và nhạc nền nhỏ lại, tự dìm khi có lời; xuất kèm phụ đề .srt.',
    sfxLabel: 'Tiếng động hiện trường (của clip)', sfxSub: 'máy cày, khoan, nước chảy, gió… Muse tạo kèm từng clip',
    noneSub: 'Tiếng động thật của từng cảnh + nhạc nền',
    voiceSub: 'Muse viết lời → bạn thu / tạo voice rồi tải lên → cảnh khớp từng câu',
    listEmpty: 'Chưa có video nào. Bấm <b>Video mới</b>, gõ tên 1 loại cây / quả là bắt đầu.',
    research: 'AI nghiên cứu về', productOut: 'Sản phẩm cuối', scriptEmpty: 'Muse nghiên cứu cách trồng {x} rồi viết từng cảnh.',
    castChars: ['Nhân vật và nhóm người', 'nông dân, thợ khoan, công nhân, người mua'],
    castProps: ['Máy móc, cây và sản phẩm', 'máy cày, xe tải, cây ở từng giai đoạn, bao bì'],
    castLocs: ['Bối cảnh', 'cánh đồng, vườn ươm, nhà máy, siêu thị, bếp'],
    castTab: 'Nhân vật, máy móc & bối cảnh', propKinds: [['machine', 'Máy móc / xe'], ['equipment', 'Thiết bị'], ['crop', 'Cây / quả'], ['product', 'Sản phẩm']],
    bulkPh: 'Nha đam&#10;Sầu riêng&#10;Hạt macca&#10;Cà phê', bulkUnit: 'loại',
    libLead: 'Nhân vật, trang trại, máy móc, cây mẫu, bao bì sản phẩm của riêng bạn (tự thiết kế bên ngoài rồi tải lên). Lúc tạo video chọn mục nào thì mọi cảnh có mục đó được đính kèm ảnh — giữ đúng khuôn mặt, đúng máy, đúng bao bì từ đầu tới cuối và qua nhiều video.',
    libEmpty: 'Bấm <b>Thêm tham chiếu</b> để tải ảnh nhân vật / trang trại / máy móc / cây / bao bì bạn đã thiết kế.',
    frameKinds: ['location', 'crop'], labelSample: 'Drilling A Deep Water Well', qc: 'đúng cây, đúng giai đoạn',
  },
  recycle: {
    name: 'Tái chế', icon: 'recycle', thing: 'loại phế liệu', Thing: 'Phế liệu / nguyên liệu', sampleMin: 8,
    newTitle: 'Video tái chế mới',
    newLead: 'Chỉ cần gõ tên 1 loại phế liệu. Tool tự tìm hiểu quy trình như kỹ sư, viết kịch bản từ bãi phế liệu qua từng cỗ máy trong nhà máy tới sản phẩm mới trên kệ, vẽ cảnh, quay clip có tiếng máy thật bằng Muse và dựng thành video hoàn chỉnh — kiểu kênh "Next Process".',
    inputHint: 'Gõ tên tiếng Việt hoặc tiếng Anh. Muốn ra sản phẩm cụ thể thì ghi ở ô bên dưới, trống = AI chọn sản phẩm hợp lý nhất.',
    inputPh: 'vd: Chai nhựa cũ, Vỏ trứng, Lốp xe cũ, Lon nhôm…', needInput: 'Nhập tên loại phế liệu trước (vd: Chai nhựa cũ)',
    productLabel: 'Tái chế thành', productPh: 'vd: sợi polyester, túi rác, gạch lát sàn', brandPh: 'vd: ECO BAGS',
    nameLabel: 'Tên video <em>(trống = tên phế liệu)</em>', namePh: 'Chai nhựa thành sợi vải',
    refsLead: 'Tải ảnh phế liệu, máy móc, nhà xưởng, đồng phục công nhân, sản phẩm / bao bì bạn đã thiết kế — mọi cảnh có mục đó sẽ đính kèm ảnh để giữ <b>đúng vật liệu, đúng máy, đúng sản phẩm</b> từ đầu tới cuối. Bỏ qua thì AI tự thiết kế.',
    refsEmpty: 'Kho đang trống — không sao, bỏ qua được, AI tự thiết kế máy móc, nhà xưởng, sản phẩm. Muốn giữ đúng thiết kế của bạn thì thả ảnh vào khung phía trên — dùng lại được cho mọi video sau.',
    storyTitle: 'Nhà máy và quy trình', storyLead: 'Mặc định: nhà máy hiện đại sáng sủa, công nhân mũ vàng áo phản quang, đủ 13 bước từ thu gom phế liệu tới sản phẩm trên kệ.',
    settingLabel: 'Nhà máy', settingTextLabel: 'Mô tả thêm nhà máy', settingTextPh: 'vd: nhà máy ở Ohio, Mỹ, mái thép cao, sàn bê tông bóng, lan can vàng',
    peopleLabel: 'Công nhân', notesPh: 'vd: nhựa được ép thành hạt rồi kéo sợi; sản phẩm cuối là áo thun; có cảnh xe nâng chở pallet',
    storyFilmHint: 'Đổi nhà máy / công nhân / các bước / ghi chú sau khi đã có kịch bản → vào tab <b>Kịch bản</b> bấm <b>Viết lại toàn bộ kịch bản</b> (cảnh đã vẽ sẽ phải vẽ lại). Đổi thời lượng cũng vậy.',
    qualityLead: 'Làm kỹ vẽ nhiều bản rồi để Muse xem và chọn bản đúng vật liệu ở đúng bước, đúng loại máy, ít lỗi nhất.',
    lookLead: 'Mặc định: hình chân thực, nhà máy sáng, 16:9, mỗi cảnh ~5 giây.',
    postNone: 'Không lời: tiếng máy thật của từng cảnh (máy nghiền, băng chuyền, lò nung…) + nhạc nền nhẹ, nhãn tên bước góc dưới trái, logo góc dưới phải.',
    postVoice: 'Giọng đọc là kênh chính — tiếng máy và nhạc nền nhỏ lại, tự dìm khi có lời; nhãn tên bước góc dưới trái; xuất kèm phụ đề .srt.',
    sfxLabel: 'Tiếng máy (của clip)', sfxSub: 'máy nghiền, băng chuyền, nước, lò nung… Muse tạo kèm từng clip',
    noneSub: 'Tiếng máy thật của từng cảnh + nhạc nền, nhãn tên bước trên hình',
    voiceSub: 'Muse viết lời → bạn thu / tạo voice rồi tải lên → cảnh khớp từng câu',
    listEmpty: 'Chưa có video nào. Bấm <b>Video mới</b>, gõ tên 1 loại phế liệu là bắt đầu.',
    research: 'AI tìm hiểu quy trình tái chế', productOut: 'Tái chế thành', scriptEmpty: 'Muse tìm hiểu quy trình tái chế {x} rồi viết từng cảnh.',
    castChars: ['Công nhân và nhân vật', 'đội công nhân, kiểm tra chất lượng, lái xe nâng, người dùng'],
    castProps: ['Vật liệu, máy móc và sản phẩm', 'phế liệu ở từng bước, máy nghiền, lò, máy ép, sản phẩm'],
    castLocs: ['Nhà xưởng và bối cảnh', 'bãi phế liệu, khu phân loại, dây chuyền, kho, cửa hàng'],
    castTab: 'Vật liệu, máy móc & nhà xưởng', propKinds: [['material', 'Vật liệu'], ['machine', 'Máy móc / xe'], ['equipment', 'Thiết bị'], ['product', 'Sản phẩm']],
    bulkPh: 'Chai nhựa cũ&#10;Lon nhôm&#10;Vỏ trứng&#10;Lốp xe cũ', bulkUnit: 'loại',
    libLead: 'Phế liệu, máy móc, nhà xưởng, đồng phục công nhân, sản phẩm / bao bì của riêng bạn (tự thiết kế bên ngoài rồi tải lên). Lúc tạo video chọn mục nào thì mọi cảnh có mục đó được đính kèm ảnh — giữ đúng vật liệu, đúng máy, đúng sản phẩm qua nhiều video.',
    libEmpty: 'Bấm <b>Thêm tham chiếu</b> để tải ảnh phế liệu / máy móc / nhà xưởng / sản phẩm bạn đã thiết kế.',
    frameKinds: ['location', 'material', 'machine'], labelSample: 'Shredding Bottles Into Plastic Flakes', qc: 'đúng vật liệu, đúng máy',
  },
};
const T = () => TX[W.kind] || TX.farm;
const NONE_MIX = { clip_volume: 1.0, music_volume: 0.22, duck: false, voice_norm: false };
const WPM = { en: 140, vi: 185, zh: 230, ja: 280, th: 260 };
const isVoice = (st) => (st || {}).narration === 'voice';
const narrWords = (text) => String(text || '').trim().split(/\s+/).filter(Boolean).length;
function warSetKind(kind) {
  if (W.kind === kind) { warKindChrome(); return false; }
  tlPause();
  WK[W.kind] = Object.fromEntries(W_KIND_KEYS.map((k) => [k, W[k]]));
  Object.assign(W, WK[kind] || { opts: null, list: [], lib: [], queue: null, cur: null, data: null, view: 'new', tab: 'shots', draft: null, libSel: new Set(), libKind: 'all', libSearch: '', newKind: 'all', upKind: kind === 'recycle' ? 'material' : 'person', shotFilter: 'all', built: null, nameDraft: '', logoUrl: '', asrJob: null, diskEst: null });
  W.kind = kind; W.sel = new Set(); W.tlShot = null;
  warKindChrome();
  return true;
}
function warKindChrome() {
  document.body.dataset.wkind = W.kind;
  const t = T();
  const nb = $('#warNew'); if (nb) nb.title = `${t.newTitle}: gõ tên ${t.thing} là bắt đầu`;
  const bb = $('#warBulk'); if (bb) bb.title = `Nhiều ${t.thing}, mỗi loại 1 video, chạy lần lượt`;
}
const WAR_BUSY = ['outlining', 'transcribing', 'planning', 'music', 'refs', 'images', 'clips', 'rendering', 'youtube'];
const WAR_STEPS = [
  { k: 'outline', label: 'Kịch bản', st: ['outlining'] },
  { k: 'plan', label: 'Thiết kế cảnh', st: ['planning'] },
  { k: 'music', label: 'Nhạc nền', st: ['music'] },
  { k: 'refs', label: 'Tham chiếu', st: ['refs'] },
  { k: 'images', label: 'Ảnh cảnh', st: ['images'] },
  { k: 'clips', label: 'Clip động', st: ['clips'] },
  { k: 'render', label: 'Dựng video', st: ['rendering'] },
  { k: 'youtube', label: 'YouTube', st: ['youtube'] },
];
/* 1.1.0: có lời thuyết minh → thêm bước Voice (chờ tải voice / nghe voice) sau Kịch bản */
function warSteps(d) { return isVoice(d?.settings) ? [WAR_STEPS[0], { k: 'voice', label: 'Voice', st: ['transcribing'] }, ...WAR_STEPS.slice(1)] : WAR_STEPS; }
const WAR_KIND_ICON = { person: 'user', group: 'users', location: 'map', machine: 'truck', crop: 'sprout', product: 'box', style: 'sparkles', material: 'recycle', equipment: 'settings' };
const PROP_KIND_LABEL = { machine: 'máy móc', equipment: 'thiết bị', crop: 'cây / quả', product: 'sản phẩm', material: 'vật liệu' };
const STAGE_ICON = { hook: 'sparkles', survey: 'map', land: 'truck', water: 'droplet', nursery: 'sprout', planting: 'sprout', care: 'leaf', bloom: 'leaf', harvest: 'box', postharvest: 'box', factory: 'factory', retail: 'cart', home: 'user',
  collect: 'truck', transport: 'truck', sort: 'filter', breakdown: 'scissors', clean: 'droplet', transform: 'flame', material: 'box', forming: 'hammer', finishing: 'sparkles', qc: 'shield', packing: 'box', use: 'user' };
const DRAFT_V = 2;
const WAR_NO_SAVE = ['crop', 'product', 'brand_text', 'title_text', 'title_sub', 'music', 'music_name', 'music_src', 'voice', 'voice_name', 'script'];
const warDur = (sec) => { sec = Math.max(0, Math.round(sec || 0)); const h = Math.floor(sec / 3600), m = Math.floor(sec / 60) % 60, s = sec % 60; return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`; };
const warT = (sec) => { const s = Math.max(0, +sec || 0); return `${Math.floor(s / 60)}:${pad(Math.floor(s % 60))}.${Math.floor((s % 1) * 10)}`; };
const warBusy = (d) => !!d && (d.busy || WAR_BUSY.includes(d.status));
const warStatusLabel = (st) => (W.opts?.status || {})[st] || st || '';
const shotSecOf = (d) => (W.opts?.paces || []).find((p) => p.id === d.pace)?.sec || +d.shot_sec || 7;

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

/* ------------------------------------------------------------------ dữ liệu */
async function warLoad(keepView = false) {
  try {
    const r = await api('GET', WAPI());
    W.opts = r.options; W.list = r.projects || []; W.lib = r.library || []; W.queue = r.queue;
    if (!W.draft) warInitDraft();
    warKindChrome();
    warRenderList(); warRenderQueue();
    if (W.view === 'new' && !keepView) warRenderNew();
    if (W.view === 'film' && W.cur && !keepView) warOpen(W.cur, true);
  } catch (e) { toast(e.message, 'error'); }
}
function warInitDraft() {
  const saved = store.get(`${W.kind}.draft`, {}) || {};
  // 1.0.2: màu video mặc định đổi sang "Trong trẻo" — bản nháp cũ (lưu màu Nắng ấm cũ) không giữ lựa chọn màu cũ
  if ((saved._v || 1) < DRAFT_V) { delete saved.grade; delete saved.sharpen; }
  W.draft = { ...(W.opts?.defaults || {}), ...saved, crop: '', product: '', brand_text: '', title_text: '', title_sub: '', music: '', music_name: '' };
  if (W.draft.music_mode === 'upload') W.draft.music_mode = 'auto';
  if (!Array.isArray(W.draft.stages) || !W.draft.stages.length) W.draft.stages = (W.opts?.stages || []).map((s) => s.id);
  W.libSel = new Set((store.get(`${W.kind}.libsel`, []) || []).filter((id) => W.lib.some((x) => x.id === id)));
  W.logoUrl = saved.logo_url || '';
}
function warSaveDraft() {
  const keep = {};
  for (const [k, v] of Object.entries(W.draft || {})) if (!WAR_NO_SAVE.includes(k)) keep[k] = v;
  keep.logo_url = W.logoUrl;
  keep._v = DRAFT_V;
  store.set(`${W.kind}.draft`, keep);
  store.set(`${W.kind}.libsel`, [...W.libSel]);
}
function warShowPage(page) {
  if (page === 'war' || page === 'recycle') {
    warSetKind(page === 'recycle' ? 'recycle' : 'farm');
    if (!W.opts) warLoad(); else { warRenderList(); warRenderQueue(); if (W.view === 'new') warRenderNew(); else if (W.cur) warOpen(W.cur, true); }
  }
  if (page === 'warlib') { warKindChrome(); if (!W.opts) warLoad(true).then(warRenderLib); else warRenderLib(); }
}
function warOnProject(p) {
  if (!p) return;
  const kind = p.kind || 'farm';
  if (kind !== W.kind) {                     // dự án của tab kia → chỉ cập nhật danh sách đã lưu của tab đó
    const c = WK[kind]; if (c && c.list) { const i = c.list.findIndex((x) => x.id === p.id); if (i >= 0) c.list[i] = { ...c.list[i], ...p }; else c.list.unshift(p); }
    return;
  }
  const i = W.list.findIndex((x) => x.id === p.id);
  if (i >= 0) W.list[i] = { ...W.list[i], ...p }; else W.list.unshift(p);
  warRenderList();
  if (W.view === 'film' && W.cur === p.id) warReloadSoon(700);
}
function warOnTask(t) { if (t && W.view === 'film' && W.data && t.project_id === W.data.project_id) warReloadSoon(1600); }
function warOnLibrary() { api('GET', `${WAPI()}/library`).then((lib) => { W.lib = lib; if (S.page === 'warlib') warRenderLib(); else if (W.view === 'new' && S.page === 'war') warRenderRefs(); }).catch(() => {}); }
function warOnAsr(e) { if (!W.opts?.asr) return; W.asrJob = e; if (e.ok && W.opts.asr.models?.[e.model]) { W.opts.asr.models[e.model].ready = true; W.opts.asr.vad = true; } $$('.f-asr').forEach((b) => { b.innerHTML = farmAsrLine(); hydrateIcons(b); }); }
/* bộ nghe giọng người: tool tự tắt tiếng clip mà Muse lẫn tiếng nói / hô hét (video mẫu chỉ có tiếng động) */
function farmAsrLine() {
  const a = W.opts?.asr; if (!a) return '';
  const m = a.models?.vi || {}; const job = W.asrJob;
  if (!a.engine) return `<span class="w-pill warn">${ic('alert')}Máy chưa có thư viện nghe giọng</span> <span class="w-mut">chạy lại file "Nong Trai Studio.bat" để tự cài</span>`;
  if (job?.running) return `<span class="w-pill run"><i class="w-dot"></i>${esc(job.message || 'Đang tải…')}</span>`;
  if (m.ready && a.vad) return `<span class="w-pill ok">${ic('check')}Đã có bộ nghe giọng người</span> <span class="w-mut">clip nào Muse lẫn tiếng nói sẽ tự tắt tiếng / quay lại</span>`;
  return `<span class="w-pill warn">${ic('download')}Chưa có bộ nghe giọng người (~${m.mb || 60} MB)</span> <button class="btn xs" data-wasr="vi">${ic('download')}Tải ngay</button>${job && job.ok === false ? ` <span class="w-pill err">${esc(job.message)}</span>` : ''}<br><span class="w-mut">Không bắt buộc. Có bộ này tool tự phát hiện clip Muse lẫn tiếng người nói để tắt tiếng / quay lại.</span>`;
}
async function warLoadQueue() { try { W.queue = await api('GET', `/api/queue/${WQ()}`); warRenderQueue(); } catch { /* ignore */ } }
function warReloadSoon(ms) { clearTimeout(W.reloadTimer); W.reloadTimer = setTimeout(() => { if (W.view === 'film' && W.cur) warOpen(W.cur, true); }, ms); }

/* ------------------------------------------------------------------ cột trái */
function warRenderList() {
  const box = $('#warList'); if (!box) return;
  if (!W.list.length) { box.innerHTML = `<div class="war-side-empty">${T().listEmpty}</div>`; return; }
  box.innerHTML = W.list.map((p) => {
    const pct = p.status === 'done' ? 100 : Math.round(p.progress || 0);
    const thumb = p.thumb_url ? `style="background-image:url('${esc(p.thumb_url)}')"` : '';
    const line = warBusy(p) ? `${warStatusLabel(p.status)} · ${pct}%` : p.status === 'done' ? `Xong · ${warDur(p.duration)}` : warStatusLabel(p.status);
    return `<div class="war-film ${W.view === 'film' && W.cur === p.id ? 'on' : ''}" data-wfilm="${p.id}" data-st="${esc(p.status)}">
      <div class="thumb" ${thumb}>${p.thumb_url ? '' : ic(T().icon)}</div>
      <div><b title="${esc(p.name)}">${esc(p.name)}</b><small>${esc(line)}</small><div class="bar"><i style="width:${warBusy(p) || p.status === 'done' ? pct : 0}%"></i></div></div></div>`;
  }).join('');
}
function warRenderQueue() {
  const box = $('#warQueue'); if (!box) return;
  const q = W.queue; const items = (q?.items || []).filter((x) => x.state !== 'done');
  if (!q || !q.items?.length) { box.hidden = true; return; }
  box.hidden = false;
  box.innerHTML = `<div class="w-row"><b>Hàng chờ</b><span class="w-grow"></span><button class="btn ghost xs" data-wq="${q.paused ? 'resume' : 'pause'}">${ic(q.paused ? 'play' : 'square')}${q.paused ? 'Chạy tiếp' : 'Tạm dừng'}</button><button class="btn ghost xs" data-wq="clear" title="Xoá mục đã xong">${ic('trash')}</button></div>
    ${(q.items || []).slice(0, 8).map((x) => `<div class="q-row"><span title="${esc(x.name)}">${esc(x.name)}</span><small class="w-mut">${esc(({ waiting: 'chờ', running: 'đang chạy', need_input: 'chờ voice', done: 'xong', error: 'lỗi', stopped: 'đã dừng' })[x.phase] || x.phase || x.state || '')}</small></div>`).join('')}
    ${items.length > 8 ? `<small class="w-mut">… và ${items.length - 8} video nữa</small>` : ''}`;
}

/* ------------------------------------------------------------------ VIDEO MỚI */
function warOpt(k, v, label, sub = '', extraCls = '') {
  const on = String(W.draft[k]) === String(v);
  return `<button type="button" class="w-opt ${extraCls} ${on ? 'on' : ''}" data-wk="${k}" data-wv="${esc(v)}"><b>${esc(label)}</b>${sub ? `<small>${esc(sub)}</small>` : ''}</button>`;
}
function farmStageChips(st) {
  const sel = new Set(st.stages || []);
  return `<div class="f-stages">${(W.opts?.stages || []).map((s, i) => `<button type="button" class="f-stage ${sel.has(s.id) ? 'on' : ''}" data-fstage="${s.id}" title="${sel.has(s.id) ? 'Bấm để bỏ giai đoạn này' : 'Bấm để thêm giai đoạn này'}">
    <span class="n">${i + 1}</span>${ic(STAGE_ICON[s.id] || 'leaf')}<b>${esc(s.label)}</b><small>~${s.pct}%</small></button>`).join('')}</div>`;
}
function farmStoryForm(st, scope) {
  const o = W.opts || {};
  const opt = (k, v, label, sub = '') => `<button type="button" class="w-opt ${String(st[k]) === String(v) ? 'on' : ''}" data-wk="${k}" data-wv="${esc(v)}"><b>${esc(label)}</b>${sub ? `<small>${esc(sub)}</small>` : ''}</button>`;
  const tx = T();
  return `<div class="w-field"><span>${tx.settingLabel}</span><div class="w-opts">${(o.settings || []).map((s) => opt('setting', s.id, s.label.split(' (')[0], (s.label.match(/\((.*)\)/) || [])[1] || '')).join('')}</div></div>
    <label class="w-field" style="margin-top:10px"><span>${tx.settingTextLabel} <em>(không bắt buộc)</em></span><input class="input" data-wk="setting_text" value="${esc(st.setting_text || '')}" placeholder="${esc(tx.settingTextPh)}"></label>
    <div class="w-field" style="margin-top:14px"><span>${tx.peopleLabel}</span><div class="w-opts">${(o.people || []).map((s) => opt('people', s.id, s.label.split(' (')[0], (s.label.match(/\((.*)\)/) || [])[1] || '')).join('')}</div></div>
    <div class="w-field" style="margin-top:14px"><span>${W.kind === 'recycle' ? 'Các bước trong video' : 'Các giai đoạn trong video'} <em>(bấm để bật / tắt — % là phần thời lượng)</em></span>${farmStageChips(st)}</div>
    <label class="w-field" style="margin-top:12px"><span>Ghi chú cho AI <em>(không bắt buộc)</em></span><textarea class="input" data-wk="notes" rows="2" placeholder="${esc(tx.notesPh)}">${esc(st.notes || '')}</textarea></label>
    ${scope === 'film' ? `<p class="w-hint">${tx.storyFilmHint}</p>` : ''}`;
}
function warRenderNew() {
  W.view = 'new'; W.cur = null; W.data = null; W.built = null;
  warRenderList();
  const o = W.opts; const d = W.draft; if (!o || !d) return;
  const tx = T();
  const main = $('#warMain');
  main.innerHTML = `<div class="w-new">
    <div class="w-new-head"><div><h1 class="w-title">${tx.newTitle}</h1>
      <p class="w-lead">${tx.newLead}</p></div></div>
    <div class="w-steps">
      <section class="w-sec f-hero" id="wSecCrop">
        <div class="w-sec-h"><div class="w-num">1</div><div><h3>${tx.Thing}</h3><p>${tx.inputHint}</p></div></div>
        <div class="f-crop">${ic(tx.icon)}<input class="input" id="wCrop" data-wk="crop" value="${esc(d.crop || '')}" placeholder="${esc(tx.inputPh)}" maxlength="60" autocomplete="off"></div>
        <div class="f-chips">${(o.examples || []).map((x) => `<button type="button" data-fex="${esc(x)}" class="${d.crop === x ? 'on' : ''}">${esc(x)}</button>`).join('')}</div>
        <div class="w-grid3" style="margin-top:14px">
          <label class="w-field"><span>Thời lượng video${isVoice(d) ? ' <em>(độ dài lời Muse viết)</em>' : ''}</span><select class="input select" data-wk="minutes">${(o.minutes || [15]).map((m) => `<option value="${m}" ${+d.minutes === m ? 'selected' : ''}>${m} phút${m === tx.sampleMin ? ' (như video mẫu)' : ''}</option>`).join('')}</select></label>
          <label class="w-field"><span>${tx.productLabel} <em>(trống = AI chọn)</em></span><input class="input" data-wk="product" value="${esc(d.product || '')}" placeholder="${esc(tx.productPh)}"></label>
          <label class="w-field"><span>Chữ trên bao bì <em>(trống = AI đặt)</em></span><input class="input" data-wk="brand_text" value="${esc(d.brand_text || '')}" placeholder="${esc(tx.brandPh)}" maxlength="40"></label>
        </div>
        <div class="w-grid2" style="margin-top:12px">
          <label class="w-field"><span>${tx.nameLabel}</span><input class="input" data-wk="name_" id="wName" value="${esc(W.nameDraft || '')}" placeholder="${esc(tx.namePh)}"></label>
          <label class="w-field"><span>Ngôn ngữ tiêu đề YouTube AI gợi ý</span><select class="input select" data-wk="title_lang"><option value="en" ${d.title_lang !== 'vi' ? 'selected' : ''}>Tiếng Anh</option><option value="vi" ${d.title_lang === 'vi' ? 'selected' : ''}>Tiếng Việt</option></select></label>
        </div>
      </section>

      <section class="w-sec" id="wSecScript">
        <div class="w-sec-h"><div class="w-num">2</div><div><h3>Kịch bản của bạn <span class="w-optional">Không bắt buộc</span></h3><p>Có sẵn kịch bản, dàn ý hay ý tưởng? Dán vào đây hoặc thả file <b>.txt, .docx, .srt</b>. Muse sẽ chia giai đoạn và viết từng cảnh <b>bám theo kịch bản của bạn</b> (thứ tự sự việc, chi tiết, nhân vật, sản phẩm) thay vì tự nghĩ. Bỏ trống thì AI tự viết như bình thường.</p></div></div>
        <div id="wScript">${farmScriptForm(d, 'new')}</div>
      </section>

      <section class="w-sec" id="wSecVoice">
        <div class="w-sec-h"><div class="w-num">3</div><div><h3>Lời thuyết minh</h3><p>Chọn video không lời (như kênh nông trại mẫu) hay có giọng đọc (như kênh tái chế mẫu). Có lời: tool viết lời, bạn tự thu / tạo voice rồi tải lên.</p></div></div>
        <div id="wVoice">${farmVoiceForm(d, 'new')}</div>
      </section>

      <section class="w-sec" id="wSecRefs">
        <div class="w-sec-h"><div class="w-num">4</div><div><h3>Ảnh tham chiếu của bạn <span class="w-optional">Không bắt buộc</span></h3><p>${tx.refsLead}</p></div>
          <button class="btn sm" id="wAddRef">${ic('pencil')}Thêm có mô tả</button></div>
        <div class="f-upkinds"><span class="w-mut">Loại ảnh sắp tải:</span>${Object.entries(o.lib_kinds || {}).map(([k, l]) => `<button type="button" data-fupk="${k}" class="${W.upKind === k ? 'on' : ''}">${ic(WAR_KIND_ICON[k] || 'image')}${esc(l)}</button>`).join('')}</div>
        <div class="w-drop f-drop" id="wImgDrop" tabindex="0" role="button">${ic('upload-cloud')}<b>Thả ảnh vào đây hoặc bấm để chọn (nhiều ảnh cùng lúc)</b><small>Ảnh được thêm vào Kho tham chiếu và chọn sẵn cho video này. Bấm vào thẻ ảnh để bỏ chọn; vào Kho tham chiếu để thêm mô tả / AI mô tả từ ảnh.</small><div class="w-upbar" hidden><i></i></div></div>
        <div id="wRefs" style="margin-top:12px"></div>
      </section>

      <section class="w-sec" id="wSecStory">
        <div class="w-sec-h"><div class="w-num">5</div><div><h3>${tx.storyTitle}</h3><p>${tx.storyLead}</p></div></div>
        <div id="wStory">${farmStoryForm(d, 'new')}</div>
      </section>

      <section class="w-sec" id="wSecQuality">
        <div class="w-sec-h"><div class="w-num">6</div><div><h3>Làm nhanh hay làm kỹ</h3><p>${tx.qualityLead}</p></div></div>
        <div id="wQuality">${warQualityForm(d)}</div>
      </section>

      <section class="w-sec" id="wSecLook">
        <div class="w-sec-h"><div class="w-num">7</div><div><h3>Hình ảnh</h3><p>${tx.lookLead}</p></div></div>
        <div id="wLook">${farmLookForm(d)}</div>
      </section>

      <section class="w-sec" id="wSecPost">
        <div class="w-sec-h"><div class="w-num">8</div><div><h3>Âm thanh và hậu kỳ</h3><p id="wPostLead">${isVoice(d) ? tx.postVoice : tx.postNone}</p></div></div>
        <div id="wPost">${warPostForm(d, 'new')}</div>
      </section>
    </div>
    <aside class="w-aside">
      <div id="wFrame"></div>
      <div class="w-est" id="wEst"></div>
      <div id="wDisk"></div>
      <div class="w-go">
        <button class="war-cta" id="wStart">${ic('play')}Làm video tự động</button>
        <button class="btn" id="wQueue">${ic('list-plus')}Thêm vào hàng chờ</button>
        <button class="btn ghost" id="wCreate">${ic('check')}Chỉ tạo, chạy từng bước sau</button>
      </div>
    </aside></div>`;
  hydrateIcons(main);
  warRenderRefs(); warRenderFrame(); warRenderEst();
}
function farmLookForm(st, scope = 'new') {
  const o = W.opts || {};
  const opt = (k, v, label, sub = '') => `<button type="button" class="w-opt ${String(st[k]) === String(v) ? 'on' : ''}" data-wk="${k}" data-wv="${esc(v)}"><b>${esc(label)}</b>${sub ? `<small>${esc(sub)}</small>` : ''}</button>`;
  return `<div class="w-field"><span>Phong cách hình</span><div class="w-opts">${(o.styles || []).map((s) => `<button type="button" class="w-opt w-style ${st.style === s.id ? 'on' : ''}" data-wk="style" data-wv="${s.id}"><div class="sw sw-${s.id}"></div><span>${esc(s.label)}</span></button>`).join('')}
      <button type="button" class="w-opt w-style ${st.style === 'custom' ? 'on' : ''}" data-wk="style" data-wv="custom"><div class="sw sw-custom"></div><span>Tự mô tả</span></button></div></div>
    <label class="w-field" style="margin-top:10px" ${st.style === 'custom' || scope === 'film' ? '' : 'hidden'} id="wStyleText"><span>${st.style === 'custom' ? 'Mô tả phong cách (tiếng Anh)' : 'Bổ sung phong cách (tiếng Anh, không bắt buộc)'}</span><textarea class="input" data-wk="style_text" rows="2">${esc(st.style_text || '')}</textarea></label>
    <div class="w-grid2" style="margin-top:14px">
      <div class="w-field"><span>Khung hình${scope === 'film' ? ' <em>(đổi sau khi vẽ thì phải vẽ lại)</em>' : ''}</span><div class="w-opts">${[['16:9', 'Ngang 16:9', 'YouTube', 22, 13], ['9:16', 'Dọc 9:16', 'Shorts, TikTok', 11, 19], ['1:1', 'Vuông 1:1', 'Bài đăng', 16, 16]].map(([v, l, s, w, h]) => `<button type="button" class="w-opt ${st.ratio === v ? 'on' : ''}" data-wk="ratio" data-wv="${v}"><span class="w-ratio"><i style="width:${w}px;height:${h}px"></i><span><b>${l}</b><small>${s}</small></span></span></button>`).join('')}</div></div>
      <div class="w-field"><span>Nhịp đổi cảnh${scope === 'film' ? ' <em>(đổi bất kỳ lúc nào — dựng lại là xong)</em>' : ''}</span><div class="w-opts">${(o.paces || []).map((p) => opt('pace', p.id, p.label.split(' (')[0], (p.label.match(/\((.*)\)/) || [])[1] || '')).join('')}</div></div>
    </div>`;
}
function warRenderRefs() {
  const box = $('#wRefs'); if (!box) return;
  const kinds = W.opts?.lib_kinds || {};
  const items = W.lib.filter((x) => W.newKind === 'all' || x.kind === W.newKind);
  const count = (k) => W.lib.filter((x) => k === 'all' || x.kind === k).length;
  box.innerHTML = `<div class="w-libbar"><div class="w-kinds">${[['all', 'Tất cả'], ...Object.entries(kinds)].map(([k, l]) => `<button type="button" data-wnk="${k}" class="${W.newKind === k ? 'on' : ''}">${esc(l)}<b>${count(k)}</b></button>`).join('')}</div>
    <span class="w-grow"></span><span class="w-mut">Đã chọn <b>${W.libSel.size}</b></span>${W.libSel.size ? `<button class="btn ghost xs" data-wrefclear>${ic('x')}Bỏ chọn</button>` : ''}</div>
    ${items.length ? `<div class="w-refs">${items.map((x) => warRefCard(x, true)).join('')}</div>` : `<p class="w-hint">${W.lib.length ? 'Không có mục loại này.' : T().refsEmpty}</p>`}`;
  hydrateIcons(box);
}
function warRefCard(x, selectable) {
  const kinds = W.opts?.lib_kinds || {};
  const on = selectable && W.libSel.has(x.id);
  const wide = x.kind === 'location' || x.kind === 'group' || x.kind === 'style';
  return `<div class="w-ref ${on ? 'on' : ''}" ${selectable ? `data-wrefsel="${x.id}"` : `data-wlibedit="${x.id}"`} tabindex="0">
    <div class="im ${wide ? 'wide' : ''}" ${x.ref_url ? `style="background-image:url('${esc(x.ref_url)}')"` : ''}>${x.ref_url ? '' : ic(WAR_KIND_ICON[x.kind] || 'image')}
      <span class="tag w-pill">${esc(kinds[x.kind] || x.kind)}</span>${selectable ? `<span class="tick">${ic('check')}</span>` : ''}</div>
    <div class="cap"><b title="${esc(x.name)}">${esc(x.name)}</b><small title="${esc(x.look || '')}">${esc(x.role || x.look || (x.ref_url ? 'Có ảnh' : 'Chưa có ảnh'))}</small></div>
    ${selectable ? '' : `<div class="acts"><button class="btn xs" data-wlibedit="${x.id}">${ic('pencil')}Sửa</button><button class="btn xs danger" data-wlibdel="${x.id}">${ic('trash')}</button></div>`}</div>`;
}
async function farmQuickUpload(files) {
  if (!files.length) return;
  const kinds = W.opts?.lib_kinds || {};
  const bar = $('#wImgDrop .w-upbar'); if (bar) bar.hidden = false;
  let ok = 0;
  for (const [i, f] of files.entries()) {
    if (!/^image\//.test(f.type) && !/\.(png|jpe?g|webp)$/i.test(f.name)) continue;
    try {
      const r = await warUploadImage(f);
      const name = f.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ').trim().slice(0, 60) || `${kinds[W.upKind] || 'Ảnh'} ${i + 1}`;
      const saved = await api('POST', `${WAPI()}/library`, { kind: W.upKind, name, ref: r.file, look: '', aliases: '', role: '', notes: 'Tải ở trang Video mới' });
      W.lib.push(saved); W.libSel.add(saved.id); ok++;
    } catch (e) { toast(`${f.name}: ${e.message}`, 'error', 6000); }
    const fill = $('#wImgDrop .w-upbar i'); if (fill) fill.style.width = Math.round((i + 1) / files.length * 100) + '%';
  }
  if (bar) bar.hidden = true;
  warSaveDraft(); warRenderRefs(); warRenderFrame(); warRenderEst();
  if (ok) toast(`Đã thêm ${ok} ảnh (${(kinds[W.upKind] || '').toLowerCase()}) và chọn cho video này. Bấm biểu tượng bút trên ảnh để thêm mô tả hoặc "AI mô tả từ ảnh".`, 'success', 6000);
}

/* ------------------------------------------------------------------ ổ đĩa (1.0.1): ước lượng dung lượng video cần */
function farmDiskBox(x, title = 'Dung lượng ổ đĩa') {
  if (!x || !x.need) return '';
  const pct = Math.min(100, Math.round((x.free / Math.max(1, x.need)) * 100));
  const cls = x.enough ? (x.free < x.need * 1.5 ? 'warn' : '') : 'bad';
  return `<div class="f-disk ${cls}"><h4>${ic('box')}${esc(title)}</h4>
    <div class="w-row" style="justify-content:space-between"><span>Ổ <b>${esc(x.drive)}</b> còn trống</span><b class="${x.enough ? (cls ? 'warn' : 'ok') : 'bad'}">${esc(x.free_text)}</b></div>
    <div class="meter" title="Chỗ trống so với dung lượng video cần"><i style="width:${pct}%"></i></div>
    <div class="w-row" style="justify-content:space-between"><span>Video này cần khoảng</span><b>${esc(x.need_text)}</b></div>
    <p>Ảnh + clip Muse ~${esc(x.media_text)} · dựng video ~${esc(x.render_text)} · Chrome / tạm ~0,6 GB.</p>
    ${x.enough ? (cls ? '<p>Hơi sát — nên dọn bớt trước khi làm nhiều video.</p>' : '') : `<p><b class="bad">Không đủ chỗ.</b> Xoá bớt file, bấm Dọn bộ nhớ tạm hoặc vào Cài đặt › Đầu ra chọn ổ khác. Vẫn chạy được: khi ổ còn dưới ${esc(DISK.state?.pause_text || '1,5 GB')} tool tự tạm dừng chờ, không mất gì đã làm.</p>`}</div>`;
}
const farmDiskEstimate = debounce(async () => {
  const box = $('#wDisk'); if (!box || W.view !== 'new') return;
  try { W.diskEst = await api('POST', '/api/disk/estimate', { settings: W.draft, lib_ids: [...W.libSel], kind: W.kind }); box.innerHTML = farmDiskBox(W.diskEst); hydrateIcons(box); }
  catch { box.innerHTML = ''; }
}, 400);
function farmOnDisk() { if (W.view === 'new') farmDiskEstimate(); }

/* xem trước khung hình + ước lượng */
function warRenderFrame(st = W.draft, box = $('#wFrame'), bgUrl = '') {
  if (!box || !st) return;
  const r = st.ratio === '9:16' ? 'r916' : st.ratio === '1:1' ? 'r11' : '';
  const sel = [...W.libSel].map((id) => W.lib.find((x) => x.id === id)).find((x) => x && x.ref_url && T().frameKinds.includes(x.kind));
  const bg = bgUrl || sel?.ref_url || '';
  const filters = { trong_treo: 'brightness(1.12) saturate(1.12) hue-rotate(-3deg)', sang_tuoi: 'brightness(1.07) saturate(1.18)', nang_vang_sang: 'brightness(1.07) saturate(1.2) sepia(.08)', ruc_ro_dam: 'brightness(1.04) saturate(1.32) contrast(1.06)', nang_am: 'saturate(1.08) contrast(1.05) sepia(.06)', tuoi_sang: 'saturate(1.18) contrast(1.06)', xanh_cam: 'contrast(1.08) hue-rotate(-4deg)', tu_nhien: 'saturate(1.02)', none: 'none' };
  const pos = { center: 'left:50%;top:50%;transform:translate(-50%,-50%)', bottom_right: 'right:3%;bottom:5%', bottom_left: 'left:3%;bottom:5%', top_right: 'right:3%;top:5%', top_left: 'left:3%;top:5%', bottom_center: 'left:50%;bottom:5%;transform:translateX(-50%)' };
  const title = st.title_text || $('#wName')?.value || W.data?.title || W.data?.name || st.crop || 'Tên video của bạn';
  const firstCap = (W.data?.chapters || []).find((c) => c.stage !== 'hook' && c.caption)?.caption || T().labelSample;
  const logoUrl = W.data?.logo_url || W.logoUrl;
  box.innerHTML = `<div class="w-frame ${r} ${st.letterbox && st.ratio === '16:9' ? 'letterbox' : ''} ${st.vignette ? 'vignette' : ''}">
    <div class="bg ${bg ? '' : 'sw-' + (st.style || 'chan_thuc') + ' f-farmbg'}" style="${bg ? `background-image:url('${esc(bg)}');` : ''}filter:${filters[st.grade] || 'none'}"></div>
    <div class="vg"></div>
    ${st.title_card ? `<div class="tt">${st.title_kicker ? `<small>${esc(st.title_kicker)}</small>` : ''}<b>${esc(title)}</b><i></i>${st.title_sub ? `<span>${esc(st.title_sub)}</span>` : ''}</div>` : ''}
    ${st.watermark ? `<div class="wm" style="${pos[st.wm_pos] || pos.center};opacity:${st.wm_opacity};color:${esc(st.wm_color || '#fff')};font-size:${Math.round(12 * (st.wm_scale || 1))}px">${esc(st.watermark)}</div>` : ''}
    ${st.logo && logoUrl ? `<div class="lg" style="${pos[st.logo_pos] || pos.bottom_right};width:${Math.round((st.logo_size || .07) * 100)}%;opacity:${st.logo_opacity};background-image:url('${esc(logoUrl)}')"></div>` : `<div class="lg f-logo-ph" style="${pos[st.logo_pos] || pos.bottom_right};width:${Math.round((st.logo_size || .07) * 100)}%" title="Chỗ logo kênh">${ic('sprout')}</div>`}
    ${st.subscribe ? `<div class="f-sub ${esc(st.sub_pos || 'bottom_center')}" style="--s:${+st.sub_size || 1}"><i class="lk">${ic('check')}</i><b>${esc(st.sub_text || 'SUBSCRIBE')}</b><i class="bl">${ic('bell')}</i></div>` : ''}
    ${st.steplabels ? `<div class="f-steplabel ${esc(st.label_pos || 'bottom_left')} ${st.subscribe && String(st.label_pos || 'bottom_left').startsWith('bottom') && String(st.sub_pos || 'bottom_center').startsWith('bottom') ? 'raised' : ''}" style="--s:${+st.label_size || 1}">${esc(firstCap)}</div>` : ''}
    ${isVoice(st) && st.subtitles ? `<div class="f-subt ${esc(st.subtitle_style || 'box')}">Every day, millions of them are thrown away…</div>` : ''}
    <div class="lb t"></div><div class="lb b"></div>
    <span class="note">Xem trước bố cục logo / nút Đăng ký / nhãn bước / màu</span></div>`;
}
function warRenderEst() {
  const box = $('#wEst'); if (!box) return;
  const d = W.draft; const sec = shotSecOf(d);
  const shots = Math.max(2, Math.round((+d.minutes || T().sampleMin) * 60 / sec));
  const refs = W.libSel.size;
  const stages = (d.stages || []).length;
  const voice = isVoice(d); const lang = d.voice_lang || 'en';
  box.innerHTML = `<h4>Ước lượng</h4><dl>
    <dt>${T().Thing}</dt><dd>${esc(d.crop || '—')}</dd>
    <dt>Thời lượng</dt><dd>${+d.minutes || T().sampleMin} phút${voice ? ' (theo voice)' : ''}</dd>
    <dt>Lời</dt><dd>${voice ? (d.voice ? 'voice của bạn' : `Muse viết ~${Math.round((+d.minutes || T().sampleMin) * (WPM[lang] || 135))} từ`) : 'không lời'}</dd>
    <dt>Số cảnh (~${String(sec).replace('.', ',')} giây/cảnh)</dt><dd>≈ ${shots}</dd>
    <dt>${W.kind === 'recycle' ? 'Các bước' : 'Giai đoạn'}</dt><dd>${stages}/${(W.opts?.stages || []).length}</dd>
    <dt>Chế độ</dt><dd>${d.quality === 'ky' ? `Làm kỹ · ${d.img_candidates || 5} bản/cảnh` : 'Làm nhanh'}</dd>
    <dt>Ảnh cảnh Muse vẽ</dt><dd>${d.quality === 'ky' ? `≈ ${shots * (d.img_candidates || 5)}${d.qc_retry ? '+' : ''}` : shots}</dd>
    <dt>Clip Muse quay</dt><dd>${d.quality === 'ky' && (d.clip_tries || 1) > 1 ? `${shots} + bản quay lại` : shots}</dd>
    <dt>Kịch bản</dt><dd>${d.user_script ? `của bạn · ${narrWords(d.user_script)} từ` : 'AI tự viết'}</dd>
    <dt>Tham chiếu của bạn</dt><dd>${refs} mục</dd>
    <dt>Nhạc nền</dt><dd>${{ auto: 'Muse tạo', upload: 'File của bạn', none: 'Không' }[d.music_mode] || ''}</dd></dl>
    <p class="w-hint">Mỗi tài khoản Muse tạo được khoảng 200 clip / 24 giờ. Video ${shots} cảnh nên dùng ${shots > 150 ? '2 tài khoản trở lên' : '1–2 tài khoản'}; nhiều tài khoản = nhanh hơn.</p>`;
  farmDiskEstimate();
}

/* chế độ Làm nhanh / Làm kỹ */
function warAutoPick(st) {
  const on = st.auto_pick !== false;
  return `<div class="w-auto ${on ? 'on' : ''}">
    <label class="w-switch"><span><b>Tự duyệt và tự chọn bản tốt nhất</b><small>${on ? 'Đang bật — Muse chấm từng bản, tool tự dùng bản đúng nhất' : 'Đang tắt — tool vẽ đủ các bản, bạn tự chọn ở tab Cảnh'}</small></span><input type="checkbox" class="switch" data-wk="auto_pick" ${on ? 'checked' : ''}></label>
    <ul class="w-note">
      <li><b>Bật (khuyên dùng):</b> Muse xem tất cả các bản của mỗi cảnh và chấm điểm — đúng hành động, đúng loại cây và giai đoạn (lá, hoa, quả), đúng máy móc / sản phẩm, đúng ngày–đêm, không ai tạo dáng nhìn ống kính, không lỗi tay / mặt. Tool tự dùng bản điểm cao nhất, cả loạt đều dở thì vẽ thêm; clip biến dạng / có giọng người thì quay lại. Chạy một mạch tới khi dựng xong — bạn chỉ xem lại cảnh có nhãn <b>Cần duyệt</b>.</li>
      <li><b>Tắt:</b> vẽ đủ số bản nhưng không nhờ Muse chấm. Làm video tự động <b>dừng sau bước ảnh</b> để bạn tự chọn ở tab Cảnh, xong bấm <b>Chạy tiếp</b>.</li>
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
      <div style="margin-top:6px" class="${auto ? '' : 'w-off'}">${sw('qc_retry', 'Vẽ thêm 1 loạt khi cả loạt đều chưa đạt', auto ? 'ghi rõ lỗi Muse chỉ ra (sai cây, thiếu hành động, tạo dáng…) để loạt mới tránh' : 'chỉ dùng khi bật Tự duyệt', !auto)}</div>`
    : `<p class="w-hint" style="margin:10px 0 0">Làm nhanh vẫn tự chọn đoạn clip có hành động và tự tắt tiếng clip có giọng người lẫn vào — chỉ không vẽ nhiều bản để chọn.</p>`}`;
}

/* form âm thanh + hậu kỳ (Video mới và tab Âm thanh & hậu kỳ) */
function warPostForm(st, scope) {
  const o = W.opts || {};
  const sel = (k, list) => `<select class="input select" data-wk="${k}">${list.map(([v, l]) => `<option value="${v}" ${String(st[k]) === String(v) ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
  const range = (k, lo, hi, step, fmt) => `<div class="w-range"><input type="range" min="${lo}" max="${hi}" step="${step}" value="${st[k]}" data-wk="${k}" data-wt="num"><b data-wout="${k}">${fmt(st[k])}</b></div>`;
  const pct = (v) => Math.round(v * 100) + '%';
  const sw = (k, label, sub = '') => `<label class="w-switch"><span>${esc(label)}${sub ? `<small>${esc(sub)}</small>` : ''}</span><input type="checkbox" class="switch" data-wk="${k}" ${st[k] ? 'checked' : ''}></label>`;
  const positions = [['bottom_right', 'Góc dưới phải'], ['bottom_left', 'Góc dưới trái'], ['top_right', 'Góc trên phải'], ['top_left', 'Góc trên trái'], ['bottom_center', 'Giữa cạnh dưới'], ['center', 'Giữa khung']];
  const subPos = [['bottom_center', 'Giữa cạnh dưới'], ['bottom_left', 'Góc dưới trái'], ['bottom_right', 'Góc dưới phải'], ['top_left', 'Góc trên trái'], ['top_right', 'Góc trên phải']];
  const musicName = st.music_name ? `<span class="w-pill">${ic('music')}${esc(st.music_name)}</span>` : '';
  const voice = isVoice(st); const tx = T();
  const lpos = [['bottom_left', 'Góc dưới trái'], ['bottom_center', 'Giữa cạnh dưới'], ['bottom_right', 'Góc dưới phải'], ['top_left', 'Góc trên trái'], ['top_right', 'Góc trên phải']];
  return `<div class="w-grid2">
    <div class="w-field"><span>Nhạc nền</span><div class="w-opts" style="grid-template-columns:repeat(3,1fr)">${[['auto', 'Muse tạo'], ['upload', 'File của tôi'], ['none', 'Không nhạc']].map(([v, l]) => `<button type="button" class="w-opt ${st.music_mode === v ? 'on' : ''}" data-wk="music_mode" data-wv="${v}"><b>${l}</b></button>`).join('')}</div>
      <div class="w-row" style="margin-top:6px">${st.music_mode === 'upload' || st.music ? musicName : ''}${st.music_mode === 'upload' ? `<button class="btn xs" data-wmusic="${scope}">${ic('upload')}${st.music ? 'Đổi file nhạc' : 'Chọn file nhạc'}</button>` : ''}${scope === 'film' && st.music_mode === 'auto' ? `<button class="btn xs" data-wrun="music_redo">${ic('rotate')}${st.music ? 'Muse tạo lại nhạc' : 'Muse tạo nhạc ngay'}</button>` : ''}</div></div>
    <div class="w-field"><span>Âm lượng</span>
      ${voice ? `<small class="w-mut">Giọng đọc (voice)</small>${range('voice_volume', 0, 2, 0.05, pct)}` : ''}
      <small class="w-mut">${tx.sfxLabel}</small>${range('clip_volume', 0, 1.5, 0.05, pct)}
      <small class="w-mut">Nhạc nền</small>${range('music_volume', 0, 1, 0.01, pct)}</div>
  </div>
  <div class="w-grid2" style="margin-top:6px">
    <div>${sw('clip_audio', 'Giữ tiếng động của clip', tx.sfxSub)}${sw('sfx_norm', 'San đều độ lớn tiếng động', 'clip Muse to nhỏ thất thường → nghe đều như video mẫu')}</div>
    <div>${sw('sharpen', 'Làm nét hình', 'clip phóng lên 1080p trông sắc hơn')}${sw('vignette', 'Tối 4 góc (vignette)')}</div>
  </div>
  ${voice ? `<div class="w-sub"><h4>${ic('mic')} Giọng đọc và phụ đề</h4><div class="w-grid2"><div>${sw('duck', 'Dìm tiếng clip và nhạc khi có lời', 'lời thuyết minh luôn nghe rõ')}${sw('voice_norm', 'San đều độ lớn giọng đọc', 'voice to nhỏ thất thường → nghe đều')}</div>
    <div>${sw('subtitles', 'Chữ phụ đề trên hình', 'luôn xuất kèm file .srt để đăng YouTube')}${st.subtitles ? `<div class="w-grid2" style="margin-top:6px">${sel('subtitle_style', [['box', 'Nền tối (như YouTube)'], ['yellow_outline', 'Chữ vàng viền đen']])}${range('sub_scale', 0.6, 1.8, 0.1, (v) => (+v).toFixed(1).replace('.', ',') + '×')}</div>` : ''}</div></div></div>` : ''}
  <div class="w-sub"><h4>${ic('list-ordered')} Nhãn bước</h4>${sw('steplabels', 'Hiện tên bước ở đầu mỗi giai đoạn', 'chữ nhỏ trên hình, mờ dần vào / ra — như kênh tái chế mẫu')}
    ${st.steplabels ? `<div class="w-grid3" style="margin-top:8px"><label class="w-field"><span>Vị trí</span>${sel('label_pos', lpos)}</label><div class="w-field"><span>Hiện trong</span>${range('label_sec', 2, 12, 0.5, (v) => v + ' giây')}</div><div class="w-field"><span>Cỡ chữ</span>${range('label_size', 0.6, 1.8, 0.1, (v) => (+v).toFixed(1).replace('.', ',') + '×')}</div></div>
      <p class="w-hint" style="margin:6px 0 0">Chữ lấy từ tên bước Muse viết ở bước Kịch bản (${voice ? 'cùng ngôn ngữ lời thuyết minh' : 'theo ngôn ngữ tiêu đề YouTube'}) — sửa ở tab Kịch bản.</p>` : ''}</div>
  <div class="w-sub"><h4>${ic('bell')} Nút Đăng ký (Subscribe)</h4>${sw('subscribe', 'Hiện nút Đăng ký định kỳ', 'trượt lên → bấm thích + đăng ký + chuông → trượt xuống, như video mẫu')}
    ${st.subscribe ? `<div class="w-grid3" style="margin-top:8px"><div class="w-field"><span>Lần đầu sau</span>${range('sub_first', 10, 300, 5, (v) => v + ' giây')}</div>
      <div class="w-field"><span>Lặp lại mỗi</span>${range('sub_every', 60, 600, 10, (v) => (v / 60).toFixed(1).replace('.0', '').replace('.', ',') + ' phút')}</div>
      <label class="w-field"><span>Vị trí</span>${sel('sub_pos', subPos)}</label></div>
      <div class="w-grid3" style="margin-top:8px"><label class="w-field"><span>Chữ trên nút</span><input class="input" data-wk="sub_text" value="${esc(st.sub_text || 'SUBSCRIBE')}" maxlength="24"></label>
      <label class="w-field"><span>Chữ sau khi bấm</span><input class="input" data-wk="sub_done" value="${esc(st.sub_done || 'SUBSCRIBED')}" maxlength="24"></label>
      <div class="w-field"><span>Cỡ nút</span>${range('sub_size', 0.6, 1.8, 0.1, (v) => (+v).toFixed(1).replace('.', ',') + '×')}</div></div>` : ''}</div>
  <div class="w-sub"><h4>Logo kênh và bản quyền</h4><div class="w-grid2">
    <div class="w-field"><span>Logo kênh <em>(PNG nền trong — video mẫu: logo tròn nhỏ góc dưới phải)</em></span><div class="w-row"><button class="btn sm" data-wlogo="${scope}">${ic('image')}${st.logo ? 'Đổi logo' : 'Chọn logo'}</button>${st.logo ? `<button class="btn ghost sm" data-wlogodel="${scope}">${ic('x')}Bỏ logo</button>` : ''}</div>
      ${st.logo ? `<div class="w-grid2" style="margin-top:6px">${sel('logo_pos', positions)}${range('logo_size', 0.04, 0.3, 0.01, pct)}</div>${range('logo_opacity', 0.1, 1, 0.05, (v) => 'đậm ' + pct(v))}` : ''}</div>
    <div class="w-field"><span>Chữ watermark <em>(trống = không có)</em></span><input class="input" data-wk="watermark" value="${esc(st.watermark || '')}" placeholder="© Kênh của bạn">
      ${st.watermark ? `<div class="w-grid2" style="margin-top:6px">${sel('wm_pos', positions)}<div class="w-row"><input type="color" data-wk="wm_color" value="${esc(st.wm_color || '#ffffff')}" style="width:40px;height:30px;border:0;background:none">${range('wm_opacity', 0.05, 1, 0.05, pct)}</div></div>${range('wm_scale', 0.4, 3, 0.1, (v) => 'cỡ ' + v + '×')}` : ''}</div></div></div>
  <div class="w-sub"><h4>Màu video</h4><div class="w-grid2">
    <label class="w-field"><span>Chỉnh màu</span>${sel('grade', (o.grades || []).map((g) => [g.id, g.label]))}</label>
    <label class="w-field"><span>Hạt film</span>${sel('grain', [['off', 'Tắt'], ['light', 'Nhẹ'], ['medium', 'Vừa'], ['strong', 'Đậm']])}</label></div></div>
  <div class="w-sub"><h4>Chữ tiêu đề mở đầu</h4>${sw('title_card', 'Hiện tên video ở đầu', 'video mẫu không có — bật nếu muốn')}
    ${st.title_card ? `<div class="w-grid3" style="margin-top:8px"><label class="w-field"><span>Dòng nhỏ phía trên</span><input class="input" data-wk="title_kicker" value="${esc(st.title_kicker || '')}" placeholder="From desert to table"></label>
      <label class="w-field"><span>Tên video <em>(trống = AI đặt)</em></span><input class="input" data-wk="title_text" value="${esc(st.title_text || '')}" placeholder="Growing Aloe Vera In The Desert"></label>
      <label class="w-field"><span>Dòng phụ</span><input class="input" data-wk="title_sub" value="${esc(st.title_sub || '')}"></label></div>
      <div class="w-field" style="margin-top:8px;max-width:340px"><span>Hiện trong</span>${range('title_sec', 2, 10, 0.5, (v) => v + ' giây')}</div>` : ''}</div>
  <div class="w-sub"><h4>Thẻ kết</h4>${sw('end_card', 'Thêm thẻ kết cuối video', 'nhạc nền vẫn chạy, video dài thêm')}
    ${st.end_card ? `<div class="w-grid3" style="margin-top:8px"><label class="w-field"><span>Chữ lớn</span><input class="input" data-wk="end_text" value="${esc(st.end_text || '')}"></label>
      <label class="w-field"><span>Dòng phụ</span><input class="input" data-wk="end_sub" value="${esc(st.end_sub || '')}"></label>
      <div class="w-field"><span>Dài</span>${range('end_sec', 1, 15, 0.5, (v) => v + ' giây')}</div></div>` : ''}</div>
  <details class="w-more"><summary>${ic('chevron-right')}Nâng cao</summary><div class="w-grid2">
    <div>${sw('char_refs', 'Ảnh tham chiếu nhân vật', 'vẽ trước rồi đính kèm vào cảnh — giữ đúng mặt')}${sw('loc_refs', 'Ảnh tham chiếu bối cảnh', 'giữ đúng trang trại, nhà máy, bếp')}${sw('prop_refs', 'Ảnh tham chiếu máy móc, cây, sản phẩm', 'máy cày, cây ở từng giai đoạn, bao bì')}${sw('auto_fix', 'Tự sửa prompt bị Muse từ chối')}</div>
    <div><label class="w-field"><span>Số ảnh đính kèm tối đa / cảnh</span>${sel('max_refs', [[0, 'Không đính kèm'], [1, '1'], [2, '2'], [3, '3 (khuyên dùng)'], [4, '4'], [5, '5']])}</label>
      <label class="w-field" style="margin-top:8px"><span>Số chat Muse viết kịch bản song song</span>${sel('plan_threads', [[1, '1'], [2, '2'], [3, '3'], [4, '4']])}</label>
      <div class="w-field" style="margin-top:8px"><span>Tăng tốc clip tối đa <em>(1,0× = tốc độ thật)</em></span>${range('clip_speed_max', 1, 1.4, 0.05, (v) => (+v).toFixed(2).replace('.', ',') + '×')}</div>
      <label class="w-field" style="margin-top:8px"><span>Khung hình / giây</span>${sel('fps', [[24, '24 (điện ảnh)'], [25, '25'], [30, '30 (như video mẫu)']])}</label>
      <label class="w-field" style="margin-top:8px"><span>Chất lượng nén</span>${sel('crf', [[16, 'Rất cao (file lớn)'], [18, 'Cao (khuyên dùng)'], [21, 'Vừa'], [24, 'Nhẹ (file nhỏ)']])}</label>
      ${sw('best_quality', 'Nén chậm, đẹp hơn', 'dựng lâu hơn 2–3 lần')}</div></div>
    <div class="w-hint f-asr" style="margin-top:10px">${farmAsrLine()}</div></details>`;
}

/* đọc giá trị ô nhập */
function warVal(el) {
  if (el.type === 'checkbox') return el.checked;
  if (el.dataset.wt === 'num' || el.type === 'range') return +el.value;
  if (el.tagName === 'SELECT' && /^-?\d+(\.\d+)?$/.test(el.value) && !['style', 'grade', 'grain', 'title_lang', 'sub_pos', 'logo_pos', 'wm_pos', 'label_pos', 'voice_lang', 'subtitle_style'].includes(el.dataset.wk)) return +el.value;
  return el.value;
}
async function warCreate(mode) {
  const crop = ($('#wCrop')?.value || W.draft.crop || '').trim();
  if (!crop) { toast(T().needInput, 'warn'); $('#wCrop')?.focus(); return; }
  if (!(W.draft.stages || []).length) { toast(`Bật ít nhất 1 ${W.kind === 'recycle' ? 'bước' : 'giai đoạn'} ở mục ${T().storyTitle}`, 'warn'); return; }
  const name = $('#wName')?.value.trim() || '';
  const settings = { ...W.draft, crop };
  try {        // 1.0.1: kiểm tra ổ đĩa trước khi làm — không đủ chỗ thì hỏi lại (tool vẫn tự tạm dừng khi sắp đầy)
    const dk = await api('POST', '/api/disk/estimate', { settings, lib_ids: [...W.libSel], kind: W.kind });
    if (!dk.enough && mode !== 'create' && !await confirmDialog(`<b>Có thể không đủ chỗ trống.</b><br>${esc(dk.message)}.<br><br>Nên xoá bớt file / bấm <b>Dọn bộ nhớ tạm</b> / đổi thư mục lưu ở Cài đặt › Đầu ra trước. Vẫn bắt đầu? (khi ổ còn dưới ${esc(dk.state?.pause_text || '1,5 GB')} tool tự tạm dừng chờ, không mất gì đã làm)`, { ok: 'Vẫn bắt đầu', danger: true })) return;
  } catch { /* đo ổ lỗi không chặn tạo video */ }
  const btn = $(mode === 'start' ? '#wStart' : mode === 'queue' ? '#wQueue' : '#wCreate'); if (btn) btn.disabled = true;
  try {
    const p = await api('POST', WAPI(), { name, settings, lib_ids: [...W.libSel], start: mode === 'start', queue: mode === 'queue' });
    warSaveDraft();
    W.nameDraft = ''; Object.assign(W.draft, { crop: '', product: '', brand_text: '', title_text: '', title_sub: '', voice: '', voice_name: '', script: '', user_script: '', user_script_name: '' }); warSaveDraft();
    toast(mode === 'start' ? (isVoice(settings) && !settings.voice ? 'Đã bắt đầu — Muse viết kịch bản và lời thuyết minh, xong sẽ chờ bạn tải voice lên' : 'Đã bắt đầu làm video — theo dõi từng bước ở đây') : mode === 'queue' ? 'Đã thêm vào hàng chờ' : 'Đã tạo video', 'success', 5000);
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
  const items = W.lib.filter((x) => (W.libKind === 'all' || x.kind === W.libKind) && (!q || `${x.name} ${x.look} ${x.role} ${(x.aliases || []).join(' ')}`.toLowerCase().includes(q)));
  const count = (k) => W.lib.filter((x) => k === 'all' || x.kind === k).length;
  main.innerHTML = `<div style="max-width:1320px"><div class="w-row" style="align-items:flex-end;margin-bottom:16px"><div><h1 class="w-title">Kho tham chiếu</h1>
    <div class="f-kindseg" role="tablist" aria-label="Kho của tab">${[['farm', 'Nông trại', 'sprout'], ['recycle', 'Tái chế', 'recycle']].map(([k, l, i]) => `<button type="button" role="tab" aria-selected="${W.kind === k}" data-wlibkind="${k}" class="${W.kind === k ? 'on' : ''}">${ic(i)}${l}</button>`).join('')}</div>
    <p class="w-lead">${T().libLead}</p></div>
    <span class="w-grow"></span><button class="war-cta sm" data-wrefadd>${ic('upload')}Thêm tham chiếu</button></div>
    <div class="w-libbar"><div class="w-kinds">${[['all', 'Tất cả'], ...Object.entries(kinds)].map(([k, l]) => `<button type="button" data-wlk="${k}" class="${W.libKind === k ? 'on' : ''}">${esc(l)}<b>${count(k)}</b></button>`).join('')}</div>
    <span class="w-grow"></span><div class="search"><i data-icon="search"></i><input id="wLibSearch" placeholder="Tìm theo tên, mô tả…" value="${esc(W.libSearch)}"></div></div>
    ${items.length ? `<div class="w-refs">${items.map((x) => warRefCard(x, false)).join('')}</div>` : `<div class="w-empty">${ic('images')}<h3>${W.lib.length ? 'Không có mục khớp' : 'Kho đang trống'}</h3><p>${T().libEmpty}</p></div>`}</div>`;
  hydrateIcons(main);
  const s = $('#wLibSearch'); if (s) s.oninput = debounce(() => { W.libSearch = s.value; const pos = s.selectionStart; warRenderLib(); const n = $('#wLibSearch'); n.focus(); n.setSelectionRange(pos, pos); }, 250);
}
const LIB_HINT_RECYCLE = {
  material: ['Chai nhựa PET cũ', '', 'vd: crushed used clear PET bottles with torn labels, dusty, piled up'],
  machine: ['Máy nghiền nhựa', '', 'vd: large blue industrial plastic shredder with a steel hopper and rotating blades'],
  product: ['Cuộn túi rác tái chế', '', 'vd: roll of black recycled garbage bags with a green ECO BAGS label'],
  location: ['Xưởng tái chế', '', 'vd: huge bright recycling hall, long conveyors, yellow railings, polished concrete floor'],
  group: ['Công nhân nhà máy', 'đội công nhân / nhóm thu gom', 'vd: workers in yellow hard hats, orange hi-vis vests, grey gloves, safety glasses'],
  person: ['Kỹ sư kiểm tra chất lượng', 'kiểm tra chất lượng / lái xe nâng / người dùng', 'vd: female quality inspector in her 30s, white hard hat, blue coat, tablet'],
  style: ['Phong cách của kênh', '', 'vd: bright clean factory light, crisp detail, cool steel tones'],
};
const LIB_HINT = {
  person: ['Bác nông dân Tom', 'ông chủ trang trại / kỹ sư khoan / người mua hàng', 'vd: American farmer in his 60s, grey beard, red cap, khaki shirt, leather gloves'],
  group: ['Công nhân nhà máy', 'nhóm công nhân / thợ khoan / người làm vườn ươm', 'vd: factory workers in white coats, blue hairnets, blue nitrile gloves'],
  location: ['Trang trại sa mạc', '', 'vd: flat red-orange sand desert field with drip lines and a solar pump station'],
  machine: ['Máy cày đỏ', '', 'vd: red four-wheel-drive tractor with large black tyres and a disc harrow'],
  crop: ['Cây nha đam trưởng thành', '', 'vd: mature aloe vera plant, thick serrated grey-green leaves with white specks'],
  product: ['Chai nước nha đam', '', 'vd: 500 ml clear PET bottle, green cap, green label with aloe leaf drawing'],
  style: ['Phong cách của kênh', '', 'vd: warm golden light, slightly desaturated, cinematic 35mm look'],
};
function warLibModal(item = null, defaults = {}) {
  const kinds = W.opts?.lib_kinds || {};
  const x = { kind: W.libKind !== 'all' ? W.libKind : (W.newKind !== 'all' ? W.newKind : Object.keys(kinds)[0] || 'person'), name: '', aliases: [], role: '', look: '', ref: '', notes: '', ref_url: '', ...defaults, ...(item || {}) };
  return new Promise((resolve) => {
    let saved = null;
    const hint = (k) => (W.kind === 'recycle' ? LIB_HINT_RECYCLE[k] || LIB_HINT_RECYCLE.material : LIB_HINT[k] || LIB_HINT.person);
    const body = `<div class="w-libmodal"><div><div class="w-libimg ${x.ref_url ? 'has' : ''}" id="wlImg" style="${x.ref_url ? `background-image:url('${esc(x.ref_url)}')` : ''}" tabindex="0" role="button">${x.ref_url ? '' : `<div>${ic('upload')}<br>Bấm để chọn ảnh<br><small>ảnh rõ, nền trơn càng tốt</small></div>`}</div>
        <button class="btn xs full" id="wlDescribe" style="margin-top:8px" ${x.ref ? '' : 'disabled'}>${ic('wand')}AI mô tả từ ảnh</button>
        <p class="w-hint">Muse xem ảnh và viết mô tả cố định (tiếng Anh) để mọi cảnh vẽ đúng như ảnh. Mất khoảng 1 phút.</p></div>
      <div>
        <div class="w-field"><span>Loại</span><div class="w-opts" style="grid-template-columns:repeat(4,1fr)">${Object.entries(kinds).map(([k, l]) => `<button type="button" class="w-opt ${x.kind === k ? 'on' : ''}" data-wlkind="${k}"><b>${esc(l)}</b></button>`).join('')}</div></div>
        <div class="w-grid2" style="margin-top:10px"><label class="w-field"><span>Tên</span><input class="input" id="wlName" value="${esc(x.name)}" placeholder="${esc(hint(x.kind)[0])}"></label>
          <label class="w-field"><span>Tên gọi khác <em>(cách nhau dấu phẩy)</em></span><input class="input" id="wlAliases" value="${esc((x.aliases || []).join(', '))}"></label></div>
        <label class="w-field wl-person" style="margin-top:10px"><span>Vai trò</span><input class="input" id="wlRole" value="${esc(x.role || '')}" placeholder="${esc(hint('person')[1])}"></label>
        <label class="w-field" style="margin-top:10px"><span>Mô tả hình dáng <em>(tiếng Anh hoặc Việt — AI dùng khi vẽ)</em></span><textarea class="input" id="wlLook" rows="4" placeholder="${esc(hint(x.kind)[2])}">${esc(x.look || '')}</textarea></label>
        <label class="w-field" style="margin-top:10px"><span>Ghi chú</span><input class="input" id="wlNotes" value="${esc(x.notes || '')}"></label>
      </div></div>`;
    const m = openModal({
      title: item ? 'Sửa tham chiếu' : 'Thêm tham chiếu vào kho', icon: 'images', wide: true, body,
      foot: [...(item ? [{ label: 'Xoá khỏi kho', cls: 'danger', icon: 'trash', onClick: async () => { if (!await confirmDialog(`Xoá <b>${esc(x.name)}</b> khỏi kho? Video đã tạo vẫn giữ ảnh riêng.`, { danger: true, ok: 'Xoá' })) return false; await api('DELETE', `${WAPI()}/library/${item.id}`); W.lib = W.lib.filter((y) => y.id !== item.id); W.libSel.delete(item.id); warAfterLib(); } }] : []),
        { label: 'Huỷ', cls: 'ghost' },
        { label: item ? 'Lưu' : 'Thêm vào kho', cls: 'primary', icon: 'check', onClick: async (bg) => {
          const data = { kind: x.kind, name: $('#wlName', bg).value, aliases: $('#wlAliases', bg).value, role: $('#wlRole', bg).value, faction: '', look: $('#wlLook', bg).value, notes: $('#wlNotes', bg).value, ref: x.ref || '' };
          if (!data.name.trim()) { toast('Nhập tên', 'warn'); return false; }
          saved = await api('POST', item ? `${WAPI()}/library/${item.id}` : `${WAPI()}/library`, data);
          const i = W.lib.findIndex((y) => y.id === saved.id); if (i >= 0) W.lib[i] = saved; else W.lib.push(saved);
          if (!item) W.libSel.add(saved.id);
          warAfterLib(); toast(item ? 'Đã lưu' : 'Đã thêm vào kho' + (S.page === 'war' ? ' và chọn cho video này' : ''), 'success');
        } }],
      onOpen: (bg) => {
        const sync = () => { $$('.wl-person', bg).forEach((el) => { el.hidden = !['person', 'group'].includes(x.kind); }); $('#wlName', bg).placeholder = hint(x.kind)[0]; $('#wlLook', bg).placeholder = hint(x.kind)[2]; };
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
          try { const r = await api('POST', `${WAPI()}/describe`, { kind: x.kind === 'machine' ? 'prop' : x.kind, name: $('#wlName', bg).value, ref: x.ref }); $('#wlLook', bg).value = r.look; toast('Đã có mô tả từ ảnh', 'success'); }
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

/* ------------------------------------------------------------------ CHI TIẾT VIDEO */
async function warOpen(id, quiet = false) {
  const sameFilm = W.cur === id && W.view === 'film';
  W.cur = id; W.view = 'film';
  if (!sameFilm) { W.sel.clear(); W.tlShot = null; W.built = null; tlPause(); W.clock.t = 0; const m = $('#warMain'); if (m) m.scrollTop = 0; }
  warRenderList();
  try {
    const d = await api('GET', `${WAPI()}/${id}`);
    if (W.cur !== id) return;
    W.data = d;
    warRenderFilm();
  } catch (e) { if (!quiet) toast(e.message, 'error'); }
}
function warStepState(d) {
  const shots = d.shot_list || []; const n = shots.length || 0;
  const st = d.settings || {};
  const imgs = shots.filter((s) => s.image_url).length, clips = shots.filter((s) => s.clip_url).length, planned = shots.filter((s) => s.scene).length, beats = shots.filter((s) => s.text).length;
  const order = ['new', 'outlining', 'outlined', 'need_voice', 'transcribing', 'transcribed', 'planning', 'planned', 'music', 'refs', 'images', 'clips', 'ready', 'rendering', 'youtube', 'done'];
  const yt = d.youtube || {};
  const after = (k) => order.indexOf(d.status) > order.indexOf(k);
  const voice = isVoice(st); const cues = (d.cue_list || []).length; const words = narrWords(d.script_text);
  const unit = W.kind === 'recycle' ? 'bước' : 'giai đoạn';
  return {
    outline: voice ? { done: (d.chapters || []).length > 0 && (!!st.voice || words > 0), small: (d.chapters || []).length ? `${(d.chapters || []).length} ${unit}${words ? ` · ${words} từ lời` : ''}` : 'chưa viết' }
      : { done: n > 0 && beats === n && (d.chapters || []).length > 0, p: n ? beats / n : 0, small: n ? `${(d.chapters || []).length} ${unit} · ${n} cảnh` : 'chưa viết' },
    voice: { done: cues > 0, small: cues ? `${cues} câu · ${warDur(d.asr?.duration)}` : st.voice ? 'chờ nghe voice' : words ? 'chờ tải voice' : '—' },
    plan: { done: n > 0 && planned === n, p: n ? planned / n : 0, small: n ? `${planned}/${n} cảnh` : '—' },
    music: { done: !!st.music || st.music_mode !== 'auto', small: st.music_mode === 'none' ? 'không dùng' : st.music ? (st.music_src === 'muse' ? 'Muse đã tạo' : 'file của bạn') : 'chưa có' },
    refs: { done: d.refs_done > 0 && (after('refs') || d.refs_done >= d.refs_total), small: `${d.refs_done || 0}/${d.refs_total || 0} có ảnh` },
    images: { done: n > 0 && imgs === n, p: n ? imgs / n : 0, small: `${imgs}/${n}` },
    clips: { done: n > 0 && clips === n, p: n ? clips / n : 0, small: `${clips}/${n}` },
    render: { done: !!d.video_url, small: d.video_url ? warDur(d.duration) : 'chưa dựng' },
    youtube: { done: (yt.thumbs || []).length > 0, small: (yt.titles || []).length ? `${(yt.titles || []).length} tiêu đề · ${(yt.thumbs || []).length} ảnh` : 'tiêu đề + thumbnail' },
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
  const d = W.data; const busy = warBusy(d); const st = d.settings || {};
  const styles = Object.fromEntries((W.opts?.styles || []).map((e) => [e.id, e.label]));
  const settings = Object.fromEntries((W.opts?.settings || []).map((e) => [e.id, e.label.split(' (')[0]]));
  const ql = (W.opts?.qualities || []).find((q) => q.id === st.quality)?.label || '';
  $('#wHead').innerHTML = `<div class="w-head"><div style="min-width:0;flex:1"><h1 class="w-title">${esc(d.name)}</h1>
    <div class="w-head-meta"><span class="w-pill ${d.status === 'done' ? 'ok' : d.status === 'error' ? 'err' : busy ? 'run' : ''}">${busy ? '<i class="w-dot"></i>' : ''}${esc(warStatusLabel(d.status))}</span>
      <span>${ic(T().icon)} ${esc(st.crop || d.crop || '')}${d.scientific ? ` <i class="w-mut">(${esc(d.scientific)})</i>` : ''}</span><span>${ic('clock')} ${warDur(d.duration)}</span>${isVoice(st) ? `<span>${ic('mic')} ${st.voice ? 'có voice' : 'chờ voice'}</span>` : ''}<span>${esc(settings[st.setting] || '')}</span><span>${esc(styles[st.style] || 'Phong cách riêng')}</span>${ql ? `<span>${ic(st.quality === 'ky' ? 'shield' : 'zap')}${esc(ql)}</span>` : ''}<span>${esc(st.ratio || '')}</span></div></div>
    <div class="w-row">${warClockHtml(d)}${busy ? `<button class="btn danger" data-wact="stop">${ic('square')}Dừng</button>`
      : d.status === 'done' ? `<button class="btn" data-wrun="render">${ic('film')}Dựng lại video</button><button class="war-cta sm" data-wrun="continue">${ic('play')}Chạy tiếp phần thiếu</button>`
        : isVoice(st) && !st.voice && (d.status === 'need_voice' || narrWords(d.script_text) > 0) ? `<button class="war-cta sm" data-wvoice="film">${ic('upload')}Tải voice lên</button>`
        : `<button class="war-cta sm" data-wrun="continue">${ic('play')}${d.status === 'new' ? 'Làm video tự động' : 'Chạy tiếp'}</button>`}
      <button class="btn ghost" data-wact="folder" ${d.out_exists ? '' : 'disabled'} title="Mở thư mục video">${ic('folder-open')}</button>
      <button class="btn ghost" data-wact="delete" title="Xoá video" ${busy ? 'disabled' : ''}>${ic('trash')}</button></div></div>`;
  hydrateIcons($('#wHead'));
  warClockStart(d);
}

/* đồng hồ làm video */
function warClockFmt(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
}
function warClockText(d) {
  const c = d.clock || {}; const busy = warBusy(d);
  if (c.skew === undefined) c.skew = c.now ? Date.now() / 1000 - c.now : 0;
  const now = Date.now() / 1000 - c.skew;
  if (busy && c.running && c.t0) {
    const run = now - c.t0;
    const total = (c.total_sec || 0) + run;
    return {
      label: `Đang chạy${c.step ? ` · ${c.step}` : ''}`, value: warClockFmt(total),
      title: `Tổng thời gian làm video này: ${warClockFmt(total)}` + (c.runs ? ` (các lần chạy trước ${warClockFmt(c.total_sec)} + lần này ${warClockFmt(run)})` : '')
        + (c.step && c.step_t0 ? ` · bước ${c.step}: ${warClockFmt(now - c.step_t0)}` : ''),
    };
  }
  if (!c.total_sec) return null;
  return { label: d.status === 'done' ? 'Ra video sau' : 'Đã chạy', value: warClockFmt(c.total_sec), title: `Tổng thời gian máy chạy làm video này: ${warClockFmt(c.total_sec)} — không tính lúc dừng / chờ bạn bấm` };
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
  $('#wStatus').innerHTML = `<div class="w-status ${d.status === 'done' ? 'done' : d.status === 'error' ? 'error' : ''}"><div class="msg">${esc(d.message || '')}</div><b class="w-mut">${warBusy(d) || d.status === 'done' ? pct + '%' : ''}</b><div class="pbar"><i style="width:${warBusy(d) || d.status === 'done' ? pct : 0}%"></i></div></div>${d.stale && !warBusy(d) ? `<div class="w-stale">${ic('alert')}<span><b>File video hoàn chỉnh là bản cũ.</b> Sau lần dựng trước đã có thay đổi (chọn bản ảnh / clip khác, quay lại, vẽ lại, nhịp cảnh, hậu kỳ…) — file chưa có các thay đổi này.</span><button class="war-cta sm" data-wrun="render">${ic('film')}Dựng lại video</button></div>` : ''}`;
  hydrateIcons($('#wStatus'));
}
function warRenderRail() {
  const d = W.data; const s = warStepState(d);
  $('#wRail').innerHTML = warSteps(d).map((x) => {
    const st = s[x.k]; const active = x.st.includes(d.status);
    const waiting = x.k === 'voice' && d.status === 'need_voice';     // chờ khách tải voice: nổi bật nhưng không "đang chạy"
    const cls = active || waiting ? 'active' : st.done ? 'done' : st.p > 0 ? 'part' : '';
    return `<button type="button" class="${cls}" style="${st.p > 0 && !st.done ? `--p:${Math.round(st.p * 100)}%` : ''}" data-wstep="${x.k}" title="${x.k === 'voice' ? 'Tải / nghe voice' : `Chạy riêng bước ${esc(x.label)}`}"><b>${esc(x.label)}</b><small>${esc(active ? 'đang chạy…' : st.small)}</small></button>`;
  }).join('');
}
function warRenderTabs() {
  const d = W.data; const n = (d.shot_list || []).length;
  const cast = (d.characters || []).length + (d.locations || []).length + (d.props || []).length;
  const tabs = [['overview', 'Tổng quan', ''], ['youtube', 'YouTube', (d.youtube?.thumbs || []).length || ''], ...(isVoice(d.settings) ? [['voice', 'Lời thuyết minh', d.settings?.voice ? '✓' : '']] : []), ['script', 'Kịch bản', (d.chapters || []).length], ['shots', 'Cảnh', n], ['cast', T().castTab, cast], ['post', 'Âm thanh & hậu kỳ', ''], ['settings', 'Nội dung & hình', '']];
  if (W.tab === 'voice' && !isVoice(d.settings)) W.tab = 'overview';
  $('#wTabs').innerHTML = tabs.map(([k, l, c]) => `<button type="button" data-wtab="${k}" class="${W.tab === k ? 'on' : ''}">${esc(l)}${c !== '' ? `<b>${c}</b>` : ''}</button>`).join('');
}
function warRenderPane() {
  W.pendingPane = false;
  const pane = $('#wPane'); if (!pane) return;
  releaseMedia(pane);
  const fn = { overview: warPaneOverview, youtube: farmPaneYoutube, voice: farmPaneVoice, shots: warPaneShots, cast: warPaneCast, script: farmPaneScript, post: warPanePost, settings: warPaneSettings }[W.tab] || warPaneShots;
  pane.innerHTML = fn(W.data);
  hydrateIcons(pane);
  lazyMedia(pane);
  if (W.tab === 'post' || W.tab === 'settings') warRenderFrame(W.data.settings, $('#wFrameFilm'), (W.data.shot_list || []).find((s) => s.image_url)?.image_url || '');
}

/* dải cảnh: không có voice → đồng hồ ảo; phát clip có tiếng động như trong video, nhạc nền chạy kèm */
function tlTotal(d) { const shots = d.shot_list || []; return Math.max(shots.length ? shots[shots.length - 1].end : 0, 1); }
function tlTick() {
  // đồng hồ theo thời gian thực (setInterval) — requestAnimationFrame bị dừng khi cửa sổ bị ẩn / thu nhỏ
  const c = W.clock;
  if (!c.playing) return;
  const now = performance.now();
  c.t += Math.max(0, (now - c.last) / 1000); c.last = now;
  const total = W.data ? tlTotal(W.data) : 0;
  if (c.t >= total) { c.t = total; tlPause(); }
  if (!$('#wStrip')) { tlPause(); return; }
  warPlayhead(c.t, true);
}
function tlPlay() {
  const c = W.clock; if (c.playing || !W.data) return;
  if (c.t >= tlTotal(W.data) - 0.05) c.t = 0;
  c.playing = true; c.last = performance.now(); clearInterval(c.raf); c.raf = setInterval(tlTick, 50);
  W.tlShot = null; warPlayhead(c.t, true);
  const mu = $('#wTlMusic'); if (mu && mu.src && mu.duration) { try { mu.currentTime = c.t % mu.duration; mu.volume = Math.min(1, (W.data.settings?.music_volume || .22) * (isVoice(W.data.settings) ? 1.6 : 2.2)); mu.play().catch(() => {}); } catch { /* ignore */ } }
  const vo = $('#wTlVoice'); if (vo && vo.getAttribute('src') && vo.duration) { try { vo.currentTime = Math.min(c.t, vo.duration); vo.volume = Math.min(1, +(W.data.settings?.voice_volume ?? 1)); vo.play().catch(() => {}); } catch { /* ignore */ } }
  tlButton();
}
function tlPause() {
  const c = W.clock; c.playing = false; clearInterval(c.raf);
  const v = $('#wTlPrev video'); if (v) v.pause();
  const mu = $('#wTlMusic'); if (mu) mu.pause();
  const vo = $('#wTlVoice'); if (vo) vo.pause();
  tlButton();
}
function tlSeek(t) {
  W.clock.t = Math.max(0, t); W.tlShot = null; warPlayhead(W.clock.t, false);
  const mu = $('#wTlMusic'); if (mu && W.clock.playing && mu.duration) { try { mu.currentTime = W.clock.t % mu.duration; } catch { /* ignore */ } }
  const vo = $('#wTlVoice'); if (vo && W.clock.playing && vo.duration) { try { vo.currentTime = Math.min(W.clock.t, vo.duration); } catch { /* ignore */ } }
}
function tlButton() { const b = $('#wTlPlay'); if (b) { b.innerHTML = ic(W.clock.playing ? 'pause' : 'play') + (W.clock.playing ? 'Tạm dừng' : 'Phát'); } }
function warBuildTimeline() {
  const d = W.data;
  $('#wTl').innerHTML = `<div class="w-tl-head"><b>Dải cảnh</b><span>Bấm Phát để xem video chạy thử (clip + tiếng động${isVoice(d.settings) ? ' + giọng đọc' : ''} + nhạc nền) trước khi dựng; bấm vào cảnh để nhảy tới.</span><span class="w-grow"></span>
    <label class="w-row" style="gap:6px" title="Phát đúng đoạn clip mà file video dùng (cảnh ảnh tĩnh hiện ảnh)"><input type="checkbox" class="w-chk" id="wTlClip" ${W.clipMode ? 'checked' : ''}>Xem clip như trong video</label>
    <label class="w-row" style="gap:6px" title="Nghe tiếng động của clip khi phát"><input type="checkbox" class="w-chk" id="wTlSound" ${W.clipSound ? 'checked' : ''}>Nghe tiếng clip</label>
    <button class="btn ghost xs" data-wzoom="-1" title="Thu nhỏ">−</button><button class="btn ghost xs" data-wzoom="1" title="Phóng to">+</button></div>
    <div class="w-tl-body"><div class="w-tl-preview" id="wTlPrev"><div class="cap" id="wTlCap"></div></div>
      <div class="w-strip-wrap" id="wStripWrap"><div class="w-strip" id="wStrip"><div class="rul" id="wRul"></div><div class="f-chap" id="wChapTl"></div><div class="shots" id="wShotsTl"></div><div class="ph" id="wPh" style="left:0"></div></div></div></div>
    <div class="w-tl-foot"><button class="btn sm" id="wTlPlay">${ic('play')}Phát</button><span id="wTlTime">0:00.0</span><audio id="wTlMusic" preload="metadata" src="${esc(d.music_url || '')}"></audio><audio id="wTlVoice" preload="metadata" src="${esc(d.voice_url || '')}"></audio><span class="w-grow"></span><span>${ic('check')} vàng = ảnh / ảnh tĩnh · xanh = clip · đỏ = lỗi</span></div>`;
  hydrateIcons($('#wTl'));
  $('#wTlPlay').onclick = () => (W.clock.playing ? tlPause() : tlPlay());
  $('#wStrip').onclick = (e) => {
    const sh = e.target.closest('[data-wtl]');
    const rect = $('#wStrip').getBoundingClientRect();
    tlSeek(sh ? +sh.dataset.start + 0.01 : (e.clientX - rect.left) / W.pps);
  };
  $('#wTlClip').onchange = (e) => { W.clipMode = e.target.checked; W.tlShot = null; warPlayhead(W.clock.t, false); };
  $('#wTlSound').onchange = (e) => { W.clipSound = e.target.checked; const v = $('#wTlPrev video'); if (v) v.muted = !W.clipSound; };
}
function warUpdateTimeline() {
  const d = W.data; if (!d || !$('#wStrip')) return;
  const mu = $('#wTlMusic'); if (mu && (mu.getAttribute('src') || '') !== (d.music_url || '')) mu.src = d.music_url || '';
  const vo = $('#wTlVoice'); if (vo && (vo.getAttribute('src') || '') !== (d.voice_url || '')) { if (d.voice_url) vo.src = d.voice_url; else vo.removeAttribute('src'); }
  const total = tlTotal(d); const width = Math.max(600, Math.round(total * W.pps));
  const strip = $('#wStrip'); strip.style.width = width + 'px';
  const step = W.pps >= 20 ? 5 : W.pps >= 10 ? 10 : 30;
  let marks = ''; for (let t = 0; t <= total; t += step) marks += `<span style="left:${t * W.pps}px">${warDur(t)}</span>`;
  $('#wRul').innerHTML = marks;
  const shots = d.shot_list || [];
  const chaps = []; for (const s of shots) { const last = chaps[chaps.length - 1]; if (last && last.name === s.chapter) last.end = s.end; else chaps.push({ name: s.chapter || '', start: s.start, end: s.end, stage: s.stage }); }
  $('#wChapTl').innerHTML = chaps.map((c) => `<span style="left:${c.start * W.pps}px;width:${Math.max(2, (c.end - c.start) * W.pps - 2)}px" title="${esc(c.name)}">${esc(c.name)}</span>`).join('');
  $('#wShotsTl').innerHTML = shots.map((s) => {
    const w = Math.max(3, (s.end - s.start) * W.pps - 1);
    const cls = [s.clip_url && !s.still ? 'clip' : s.image_url ? 'img' : '', (s.error || s.clip_error) && !s.clip_url ? 'err' : '', W.tlShot === s.id ? 'on' : ''].join(' ');
    const bg = s.image_url && w > 22 ? `background-image:url('${esc(s.image_url)}');` : '';
    return `<div class="sh ${cls}" data-wtl="${s.id}" data-start="${s.start}" style="left:${s.start * W.pps}px;width:${w}px;${bg}" title="#${s.id} ${warT(s.start)}–${warT(s.end)}: ${esc(s.text || '')}"><i>${s.id}</i><em></em></div>`;
  }).join('');
  warPlayhead(W.clock.t || 0, false);
}
function warPlayhead(t, follow) {
  const d = W.data; if (!d) return;
  const ph = $('#wPh'); if (ph) ph.style.left = (t * W.pps) + 'px';
  const tm = $('#wTlTime'); if (tm) tm.textContent = `${warT(t)} / ${warDur(tlTotal(d))}`;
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
      const speed = Math.min(4, Math.max(0.25, +s.clip_speed || 1)); const from = +s.clip_in || 0;
      const v = document.createElement('video'); v.muted = !W.clipSound || !!s.clip_mute; v.playsInline = true; v.src = s.clip_url;
      v.volume = Math.min(1, +(d.settings?.clip_volume ?? 1));
      v.onloadedmetadata = () => { try { v.playbackRate = speed; v.defaultPlaybackRate = speed; v.currentTime = Math.min(from + Math.max(0, t - s.start) * speed, (v.duration || 10) - 0.1); } catch { /* ignore */ } if (W.clock.playing) v.play().catch(() => {}); };
      prev.prepend(v);
    }
  }
  const cap = $('#wTlCap'); if (cap) cap.textContent = `#${s.id} · ${s.chapter ? s.chapter + ' — ' : ''}${isVoice(d.settings) ? (s.text ? `“${s.text}”` : '(chuyển cảnh)') : s.text || ''}`;
  if (W.tab === 'script') $$('.f-beat').forEach((el) => el.classList.toggle('now', +el.dataset.ws === s.id));
}

/* tab: tổng quan */
function warPaneOverview(d) {
  const shots = d.shot_list || []; const n = shots.length;
  const imgs = shots.filter((s) => s.image_url).length, clips = shots.filter((s) => s.clip_url).length;
  const cap = d.capacity || {};
  return `<div class="w-over"><div>
      ${d.video_url ? `<div class="w-player"><video controls preload="metadata" poster="${esc(d.thumb_url || '')}" src="${esc(d.video_url)}"></video></div>
        <div class="w-row" style="margin-top:10px"><button class="btn" data-wact="openvideo">${ic('external')}Mở file video</button><button class="btn" data-wact="folder">${ic('folder-open')}Mở thư mục video</button>
          <a class="btn ghost" href="${WAPI()}/${d.id}/file/youtube" download>${ic('download')}Mô tả YouTube (mốc chương)</a><a class="btn ghost" href="${WAPI()}/${d.id}/file/script" download>${ic('download')}Kịch bản .txt</a><a class="btn ghost" href="${WAPI()}/${d.id}/file/prompts" download>${ic('download')}Prompt .json</a></div>`
      : `<div class="w-player empty"><div>${ic('film')}<p>Video chưa dựng. ${warBusy(d) ? 'Tool đang làm — có thể đóng cửa sổ này, tiến độ vẫn chạy.' : 'Bấm <b>Chạy tiếp</b> ở trên để làm tiếp phần còn thiếu.'}</p></div></div>`}
      ${d.summary_text || d.title ? `<div class="w-box" style="margin-top:14px"><h4>${esc(d.title || 'Tóm tắt')}</h4><p style="margin:0;line-height:1.6;color:var(--text-2)">${esc(d.summary_text || '')}</p></div>` : ''}
      ${farmYtMini(d)}
      ${isVoice(d.settings) ? `<div class="w-box" style="margin-top:14px"><h4>${ic('mic')} Lời thuyết minh</h4><p class="w-hint" style="margin:0 0 8px">${d.settings?.voice ? `Voice: <b>${esc(d.settings.voice_name || '')}</b>${d.asr?.duration ? ` · ${warDur(d.asr.duration)}` : ''}${(d.cue_list || []).length ? ` · ${(d.cue_list || []).length} câu` : ' · chưa nghe'}` : narrWords(d.script_text) ? `Muse đã viết ~${narrWords(d.script_text)} từ — đọc thành file voice rồi tải lên.` : 'Muse viết lời ở bước Kịch bản.'}</p><button class="btn xs" data-wtab="voice">${ic('mic')}Mở tab Lời thuyết minh</button></div>` : ''}
      <div class="w-box" style="margin-top:14px"><h4>${ic(T().icon)} ${T().research} ${esc(d.settings?.crop || '')}</h4>
        ${d.crop_en || d.facts ? `<p style="margin:0;line-height:1.6;color:var(--text-2)">${d.crop_en ? `<b>${esc(d.crop_en)}</b>${d.scientific ? ` <i>(${esc(d.scientific)})</i>` : ''} — ` : ''}${esc(d.facts || '')}</p>
          <p class="w-hint" style="margin:8px 0 0">${T().productOut}: <b>${esc(d.product || d.settings?.product || '—')}</b>${d.label ? ` · chữ trên bao bì: <b>${esc(d.settings?.brand_text || d.label)}</b>` : ''} · Bối cảnh: ${esc(d.period || '—')}</p>`
        : '<p class="w-hint" style="margin:0">Chưa có — có sau bước Kịch bản.</p>'}</div>
    </div><div style="display:flex;flex-direction:column;gap:12px">
      <div class="w-stats"><div class="w-stat"><b>${n}</b><span>cảnh</span></div><div class="w-stat"><b>${imgs}/${n}</b><span>ảnh cảnh</span></div><div class="w-stat"><b>${clips}/${n}</b><span>clip động</span></div><div class="w-stat"><b>${d.refs_done || 0}/${d.refs_total || 0}</b><span>tham chiếu có ảnh</span></div></div>
      ${warQcBox(d)}
      <div class="w-box"><h4>Tài khoản Muse</h4><p class="w-hint" style="margin:0">${cap.accounts ? `${cap.accounts} tài khoản sẵn sàng · ${cap.slots} ảnh và ${cap.vid_slots} clip chạy cùng lúc` : 'Chưa có tài khoản nào sẵn sàng — vào tab <b>Tài khoản Muse</b> để thêm và đăng nhập.'}</p>
        ${(cap.vid_off || []).length ? `<p class="w-hint">${(cap.vid_off || []).slice(0, 4).map((x) => `${esc(x.name)}: ${esc(x.why)}`).join('<br>')}</p>` : ''}</div>
      ${d.status !== 'done' ? farmDiskBox(d.disk, 'Dung lượng còn cần') : ''}
      <div class="w-box"><h4>Thư mục video</h4><p class="w-hint" style="margin:0;word-break:break-all">${esc(d.out_dir || '—')}</p></div>
    </div></div>`;
}
function warQcBox(d) {
  const shots = d.shot_list || [];
  const judged = shots.filter((s) => s.qc?.judged).length;
  const review = shots.filter((s) => s.review).length;
  const muted = shots.filter((s) => s.clip_mute).length;
  const still = shots.filter((s) => s.still).length;
  const ky = d.settings?.quality === 'ky';
  const parts = [judged ? `${judged} cảnh đã chấm chọn ảnh` : '', muted ? `${muted} clip có giọng người lẫn vào → đã tắt tiếng` : '', still ? `${still} cảnh dùng ảnh tĩnh (clip hỏng)` : ''].filter(Boolean);
  return `<div class="w-box"><h4>${ic(ky ? 'shield' : 'zap')} Kiểm tra chất lượng · ${ky ? 'Làm kỹ' : 'Làm nhanh'}</h4>
    <p class="w-hint" style="margin:0">${parts.length ? parts.join(' · ') : ky ? (d.settings?.auto_pick === false ? 'Mỗi cảnh vẽ nhiều bản, Tự duyệt đang tắt — bạn tự chọn bản ưng ý ở tab Cảnh.' : `Mỗi cảnh vẽ nhiều bản, Muse xem và chọn bản ${T().qc} nhất — kết quả hiện ở đây sau bước Ảnh cảnh.`) : 'Làm nhanh không chấm ảnh. Muốn tool tự chọn bản tốt nhất: đổi sang Làm kỹ ở tab Nội dung &amp; hình.'}</p>
    ${review ? `<button class="btn xs" style="margin-top:8px" data-wgoreview>${ic('alert')}Xem ${review} cảnh cần duyệt</button>` : judged ? '<p class="w-hint" style="margin:6px 0 0">Không có cảnh nào cần duyệt.</p>' : ''}</div>`;
}
const warScore = (v) => (v == null ? '' : (Math.round(v * 10) / 10).toString().replace('.', ','));

/* tab: kịch bản (giai đoạn + nhịp hình) */
function farmPaneScript(d) {
  const shots = d.shot_list || []; const chapters = d.chapters || []; const voice = isVoice(d.settings);
  if (!shots.length && voice && chapters.length) return farmScriptVoicePre(d);
  if (!shots.length) return `<div class="w-empty">${ic(T().icon)}<h3>Chưa có kịch bản</h3><p>Bấm <b>Làm video tự động</b> (hoặc bước <b>Kịch bản</b>) — ${esc(T().scriptEmpty.replace('{x}', d.settings?.crop || ''))}</p></div>`;
  const by = {}; for (const s of shots) (by[s.stage] = by[s.stage] || []).push(s);
  const loose = shots.filter((s) => !chapters.some((c) => c.stage === s.stage));
  const busy = warBusy(d);
  const beatText = (s) => (voice ? `${s.text ? `“${esc(s.text)}”` : '<em class="w-mut">(chuyển cảnh)</em>'}${s.vi ? `<small class="f-vi">${esc(s.vi)}</small>` : ''}` : esc(s.text || '…'));
  return `<div class="w-over"><div class="f-script">${chapters.map((c, i) => {
    const list = by[c.stage] || [];
    return `<section class="f-chapter"><div class="f-chapter-h">${ic(STAGE_ICON[c.stage] || 'leaf')}<div><b>${i + 1}. ${esc(c.name)}</b><small>${list.length} cảnh · ${list.length ? warT(list[0].start) : ''}${c.caption ? ` · nhãn: “${esc(c.caption)}”` : ''}</small></div></div>
      <p class="f-plan">${esc(c.plan || '')}</p>${c.script ? `<p class="f-plan f-user-script" title="Đoạn kịch bản của bạn cho giai đoạn này">${ic('pencil')}<span>${esc(c.script)}</span></p>` : ''}
      ${list.map((s) => `<div class="f-beat ${s.fallback_beat ? 'tmp' : ''}" data-ws="${s.id}"><time data-wcue="${s.start}">${warT(s.start)}</time><span>${beatText(s)}${s.fallback_beat ? ' <em class="w-pill warn">nội dung tạm</em>' : ''}</span><button class="btn xs ghost" data-wbeat="${s.id}" title="Sửa nội dung cảnh">${ic('pencil')}</button></div>`).join('')}</section>`;
  }).join('')}${loose.length ? `<section class="f-chapter"><div class="f-chapter-h">${ic('layers')}<div><b>Chưa xếp ${W.kind === 'recycle' ? 'bước' : 'giai đoạn'}</b><small>${loose.length} cảnh — tự xếp ở bước Thiết kế cảnh</small></div></div>${loose.map((s) => `<div class="f-beat" data-ws="${s.id}"><time data-wcue="${s.start}">${warT(s.start)}</time><span>${beatText(s)}</span><button class="btn xs ghost" data-wbeat="${s.id}" title="Sửa nội dung cảnh">${ic('pencil')}</button></div>`).join('')}</section>` : ''}</div>
    <div style="display:flex;flex-direction:column;gap:12px">
      <div class="w-box"><h4>${W.kind === 'recycle' ? 'Các bước' : 'Giai đoạn'}</h4><p class="w-hint" style="margin:0">${chapters.length} ${W.kind === 'recycle' ? 'bước' : 'giai đoạn'} · ${shots.length} cảnh · ${warDur(tlTotal(d))}${voice ? ' (theo voice)' : ''}. Bấm mốc giờ để xem cảnh đó trên dải cảnh.</p></div>
      <div class="w-box"><h4>Viết lại</h4><p class="w-hint" style="margin:0 0 8px">${voice ? 'Có lời: mỗi cảnh = 1 đoạn lời trong voice. Sửa phần <b>hình</b> của cảnh bằng nút bút chì, rồi ở tab Cảnh chọn cảnh đó → <b>AI viết lại mô tả</b> + <b>Vẽ lại</b>. Muốn đổi lời: đổi file voice ở tab Lời thuyết minh (cảnh sẽ chia lại từ đầu).' : 'Sửa nội dung 1 cảnh bằng nút bút chì, rồi ở tab Cảnh chọn cảnh đó → <b>AI viết lại mô tả</b> + <b>Vẽ lại</b>. Đã đổi thời lượng / bối cảnh / các bước / ghi chú ở tab Nội dung: bấm <b>Viết lại toàn bộ kịch bản</b> (bỏ cảnh cũ, giữ mục đã có ảnh).'}</p>
        <div class="w-row"><button class="btn xs" data-wstep="plan" ${busy ? 'disabled' : ''}>${ic('wand')}Thiết kế các cảnh còn thiếu</button>
        ${voice ? `<button class="btn xs" data-wrelisten ${busy || !d.settings?.voice ? 'disabled' : ''}>${ic('rotate')}Nghe lại voice</button>` : `<button class="btn xs" data-wreout ${busy ? 'disabled' : ''}>${ic('rotate')}Viết lại toàn bộ kịch bản</button>`}</div></div>
      <div class="w-box"><h4>Tải về</h4><div class="w-row"><a class="btn xs ghost" href="${WAPI()}/${d.id}/file/script" download>${ic('download')}Kịch bản .txt</a><a class="btn xs ghost" href="${WAPI()}/${d.id}/file/youtube" download>${ic('download')}Mô tả YouTube</a><a class="btn xs ghost" href="${WAPI()}/${d.id}/file/prompts" download>${ic('download')}Prompt .json</a>${voice && (d.cue_list || []).length ? `<a class="btn xs ghost" href="${WAPI()}/${d.id}/file/srt" download>${ic('download')}Phụ đề .srt</a>` : ''}</div></div>
    </div></div>`;
}
function farmBeatModal(id) {
  const d = W.data; const s = (d.shot_list || []).find((x) => x.id === id); if (!s) return;
  const voice = isVoice(d.settings);
  openModal({ title: `Nội dung cảnh #${id}`, icon: 'pencil', wide: true,
    body: `<p class="w-hint" style="margin-top:0">${esc(s.chapter || '')} · ${warT(s.start)}–${warT(s.end)}</p>
      ${voice ? `<div class="w-box" style="margin-bottom:10px"><h4>${ic('mic')} Lời đang đọc ở cảnh này</h4><p style="margin:0">${s.text ? `“${esc(s.text)}”` : '(chuyển cảnh không lời)'}</p></div>` : ''}
      <label class="w-field"><span>Cảnh này cho thấy gì <em>(tiếng Việt, hiện trong danh sách)</em></span><textarea class="input" id="fbVi" rows="2" maxlength="220">${esc(voice ? s.vi || '' : s.text || '')}</textarea></label>
      <label class="w-field" style="margin-top:10px"><span>Hành động bằng tiếng Anh <em>(AI dùng khi thiết kế cảnh)</em></span><textarea class="input" id="fbEn" rows="3" maxlength="400">${esc(s.beat || '')}</textarea></label>
      <p class="w-hint">Lưu xong: muốn hình theo nội dung mới → tab Cảnh, chọn cảnh #${id}, bấm <b>AI viết lại mô tả</b> (Muse thiết kế lại cảnh từ nội dung này) rồi <b>Vẽ lại ảnh + clip</b>.</p>`,
    foot: [{ label: 'Huỷ', cls: 'ghost' }, { label: 'Lưu', cls: 'primary', icon: 'check', onClick: async (bg) => { W.data = await api('POST', `${WAPI()}/${d.id}/shot`, { id, [voice ? 'vi' : 'text']: $('#fbVi', bg).value, beat: $('#fbEn', bg).value }); warRenderFilm(); toast('Đã lưu nội dung cảnh', 'success'); } }] });
}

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
  if (!shots.length) return `<div class="w-empty">${ic(T().icon)}<h3>Chưa có cảnh</h3><p>${isVoice(d.settings) ? 'Có lời: cảnh được chia theo từng câu sau khi tool nghe file voice — tải voice ở tab <b>Lời thuyết minh</b> rồi bấm <b>Chạy tiếp</b>.' : 'Bấm <b>Làm video tự động</b> (hoặc bước <b>Kịch bản</b>) — Muse viết kịch bản rồi chia cảnh.'}</p></div>`;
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
        <span class="num">#${s.id} · ${warT(s.start)}</span>
        <input type="checkbox" class="w-chk chk" data-wsel="${s.id}" ${W.sel.has(s.id) ? 'checked' : ''} aria-label="Chọn cảnh ${s.id}">
        ${imgBusy ? `<div class="busy">${s.task_status === 'running' ? 'Muse đang vẽ…' : 'Chờ vẽ…'}</div>` : ''}
        <div class="state">${s.review ? `<span class="w-pill err">${ic('alert')}cần duyệt</span>` : ''}${s.image_url ? (s.qc?.score != null ? `<span class="w-pill ${s.qc.score >= 6 ? 'ok' : 'warn'}" title="${esc(s.qc.issues || 'Đạt')}">ảnh ${warScore(s.qc.score)}</span>` : '<span class="w-pill ok">ảnh</span>') : s.error ? '<span class="w-pill err">ảnh lỗi</span>' : ''}${s.still ? '<span class="w-pill">ảnh tĩnh</span>' : s.clip_url ? (s.clip_qc?.score != null ? `<span class="w-pill ${s.clip_qc.score >= 6 ? 'ok' : 'warn'}" title="${esc(s.clip_qc.issues || 'Đạt')}">clip ${warScore(s.clip_qc.score)}</span>` : '<span class="w-pill ok">clip</span>') : clipBusy ? `<span class="w-pill run"><i class="w-dot"></i>${s.clip_status === 'running' ? 'đang quay' : 'chờ quay'}</span>` : s.clip_error ? '<span class="w-pill err">clip lỗi</span>' : s.image_url && s.picked ? '<span class="w-pill warn" title="Đã đổi ảnh — bấm Quay lại để có clip khớp ảnh mới">cần quay clip</span>' : ''}${s.clip_mute && s.clip_url && !s.still ? `<span class="w-pill warn" title="Giọng người Muse lẫn vào clip: ${esc(s.clip_speech || '')}">đã tắt tiếng clip</span>` : ''}${s.cands_busy ? `<span class="w-pill run"><i class="w-dot"></i>${s.cands_busy} bản đang chạy</span>` : ''}${s.fallback ? '<span class="w-pill warn">mô tả tạm</span>' : ''}</div></div>
      <div class="body"><div class="f-chap-tag">${ic(STAGE_ICON[s.stage] || 'leaf')}${esc(s.chapter || '')}</div><div class="narr">${isVoice(d.settings) ? `${s.text ? `“${esc(s.text)}”` : '<em class="w-mut">(chuyển cảnh)</em>'}${s.vi ? `<small class="f-vi">${esc(s.vi)}</small>` : ''}` : esc(s.text || '')}</div>
        ${s.scene ? `<div class="scene" title="${esc(s.scene)}">${esc(s.scene)}</div>` : ''}
        ${s.sfx ? `<div class="f-sfx" title="Tiếng động của clip">${ic('music')}${esc(s.sfx)}</div>` : ''}
        ${(s.characters || []).length || s.location || (s.props || []).length ? `<div class="who">${[...(s.characters || []), s.location, ...(s.props || [])].filter(Boolean).map((x) => `<span>${esc(names[x] || x)}</span>`).join('')}</div>` : ''}
        ${!s.image_url && s.error ? `<div class="err">${esc(s.error)}</div>` : ''}${s.image_url && !s.clip_url && s.clip_error ? `<div class="err">${esc(s.clip_error)}</div>` : ''}
        ${s.review && (s.qc?.issues || s.clip_qc?.issues) ? `<div class="qc">${ic('alert')}${esc([s.qc?.issues, s.clip_qc?.issues].filter(Boolean).join(' · '))}</div>` : ''}
        ${warCands(s, 'cands', 'wpick', 'ảnh')}${warCands(s, 'clip_cands', 'wcpick', 'clip')}
        <div class="foot"><button class="btn xs" data-wshotedit="${s.id}">${ic('pencil')}Sửa</button>${s.scene ? `<button class="btn xs" data-wone="reimage|${s.id}" ${busy ? 'disabled' : ''} title="Vẽ lại ảnh cảnh này (Làm kỹ: vẽ nhiều bản rồi chấm chọn)">${ic('image')}Vẽ lại</button>` : ''}${s.image_url ? `<button class="btn xs" data-wone="reclip|${s.id}" ${busy ? 'disabled' : ''} title="Quay lại clip từ ảnh đang chọn">${ic('video')}Quay lại</button>` : ''}
          ${s.image_url ? `<button class="btn xs ghost" data-wtoggle="still|${s.id}" title="${s.still ? 'Dùng lại clip động' : 'Dùng ảnh tĩnh (máy quay trôi nhẹ) thay cho clip'}">${ic(s.still ? 'video' : 'image')}${s.still ? 'Dùng clip' : 'Ảnh tĩnh'}</button>` : ''}${s.clip_url && !s.still ? `<button class="btn xs ghost" data-wtoggle="clip_mute|${s.id}" title="${s.clip_mute ? 'Bật lại tiếng động của clip' : 'Tắt tiếng clip (giữ hình)'}">${ic(s.clip_mute ? 'music' : 'x')}${s.clip_mute ? 'Bật tiếng' : 'Tắt tiếng'}</button>` : ''}</div></div></div>`;
  };
  return `<div class="w-shotbar"><div class="w-kinds">${[['all', 'Tất cả'], ['review', 'Cần duyệt'], ['noimg', 'Thiếu ảnh'], ['noclip', 'Thiếu clip'], ['err', 'Lỗi'], ['sel', 'Đã chọn']].map(([k, l]) => `<button type="button" data-wsf="${k}" class="${W.shotFilter === k ? 'on' : ''}">${l}<b>${cnt[k]}</b></button>`).join('')}</div>
    <span class="w-grow"></span><button class="btn ghost xs" data-wselall>${ic('check')}Chọn cả trang</button>
    ${W.sel.size ? `<button class="btn ghost xs" data-wselnone>${ic('x')}Bỏ chọn</button><button class="btn xs" data-wselrun="redo" ${busy ? 'disabled' : ''}>${ic('rotate')}Vẽ lại ảnh + clip (${W.sel.size})</button><button class="btn xs" data-wselrun="reimage" ${busy ? 'disabled' : ''}>${ic('image')}Chỉ vẽ lại ảnh</button><button class="btn xs" data-wselrun="clips" ${busy ? 'disabled' : ''}>${ic('video')}Quay lại clip</button><button class="btn xs" data-wselrun="replan" ${busy ? 'disabled' : ''}>${ic('wand')}AI viết lại mô tả</button><button class="btn xs" data-wselrun="fixredo" ${busy ? 'disabled' : ''}>${ic('shield')}Sửa prompt bị từ chối</button>` : ''}</div>
    ${vis.length ? `<div class="w-shots">${vis.slice(0, 400).map(card).join('')}</div>` : '<p class="w-hint">Không có cảnh nào trong mục này.</p>'}`;
}
function warCands(s, key, attr, what) {
  const list = (s[key] || []).filter((c) => c.url);
  if (list.length < 2) return '';
  return `<div class="w-cands" aria-label="Các bản ${what}"><small>${list.length} bản ${what} — bấm để chọn${what === 'ảnh' && list.some((c) => c.clip) ? ` · ${ic('video')} = đã có clip` : ''}</small><div>${list.map((c, i) => `<button type="button" class="w-cand ${c.on ? 'on' : ''}" data-${attr}="${s.id}|${i}" ${what === 'ảnh' ? `style="background-image:url('${esc(c.url)}')"` : ''} title="Bản ${i + 1}${c.score != null ? ` · ${warScore(c.score)}/10` : ''}${c.clip === 'done' ? ' · đã có clip' : c.clip === 'run' ? ' · đang quay clip' : ''}${c.note ? ` — ${esc(c.note)}` : ''}${c.speech ? ` · có giọng: ${esc(c.speech)}` : ''}">${what === 'clip' ? `<video muted loop playsinline preload="none" data-src="${esc(c.url)}" poster="${esc(s.image_url || '')}"></video>` : ''}<i>${i + 1}</i>${c.clip ? `<b class="${c.clip}" aria-label="${c.clip === 'run' ? 'đang quay clip' : 'đã có clip'}">${ic('video')}</b>` : ''}${c.score != null ? `<em class="${c.score >= 6 ? 'ok' : ''}">${warScore(c.score)}</em>` : ''}</button>`).join('')}</div></div>`;
}
function warShotModal(id) {
  const d = W.data; const s = (d.shot_list || []).find((x) => x.id === id); if (!s) return;
  const checks = (list, sel, key) => list.length ? `<div class="w-opts" style="grid-template-columns:repeat(auto-fill,minmax(140px,1fr))">${list.map((x) => `<label class="w-opt ${sel.includes(x.id) ? 'on' : ''}" style="display:flex;gap:8px;align-items:center"><input type="checkbox" class="w-chk" data-wsm="${key}" value="${esc(x.id)}" ${sel.includes(x.id) ? 'checked' : ''}><span>${esc(x.name)}</span></label>`).join('')}</div>` : '<small class="w-mut">Chưa có</small>';
  const body = `<p class="w-hint" style="margin:0 0 14px">#${s.id} · ${warT(s.start)}–${warT(s.end)} · ${esc(s.chapter || '')} · <b>${esc(s.text || '')}</b></p>
    <label class="w-field"><span>Hình ảnh của cảnh <em>(tiếng Anh, AI vẽ theo mô tả này)</em></span><textarea class="input" id="wsmScene" rows="5">${esc(s.scene || '')}</textarea></label>
    <div class="w-grid2" style="margin-top:10px"><label class="w-field"><span>Chuyển động trong clip</span><textarea class="input" id="wsmMotion" rows="3">${esc(s.motion || '')}</textarea></label>
      <label class="w-field"><span>Tiếng động của clip</span><textarea class="input" id="wsmSfx" rows="3" placeholder="diesel engine roar, soil crunching">${esc(s.sfx || '')}</textarea></label></div>
    <div class="w-field" style="margin-top:10px"><span>Nhân vật trong cảnh <em>(tối đa 3)</em></span>${checks(d.characters || [], s.characters || [], 'characters')}</div>
    <div class="w-grid2" style="margin-top:10px"><label class="w-field"><span>Bối cảnh</span><select class="input select" id="wsmLoc"><option value="">— không —</option>${(d.locations || []).map((x) => `<option value="${esc(x.id)}" ${s.location === x.id ? 'selected' : ''}>${esc(x.name)}</option>`).join('')}</select></label>
      <div class="w-field"><span>Máy móc / cây / sản phẩm</span>${checks(d.props || [], s.props || [], 'props')}</div></div>`;
  const read = (bg) => ({ id, scene: $('#wsmScene', bg).value, motion: $('#wsmMotion', bg).value, sfx: $('#wsmSfx', bg).value, location: $('#wsmLoc', bg).value,
    characters: $$('[data-wsm="characters"]:checked', bg).map((x) => x.value), props: $$('[data-wsm="props"]:checked', bg).map((x) => x.value) });
  openModal({
    title: `Sửa cảnh #${id}`, icon: 'pencil', wide: true, body,
    foot: [{ label: 'Huỷ', cls: 'ghost' },
      { label: 'Lưu', icon: 'check', onClick: async (bg) => { W.data = await api('POST', `${WAPI()}/${d.id}/shot`, read(bg)); warRenderFilm(); toast('Đã lưu cảnh', 'success'); } },
      { label: 'Lưu + vẽ lại ảnh và clip', cls: 'primary', icon: 'rotate', onClick: async (bg) => { await api('POST', `${WAPI()}/${d.id}/shot`, read(bg)); await warRun('redo', [id]); } }],
    onOpen: (bg) => { $$('label.w-opt input', bg).forEach((c) => { c.onchange = () => c.closest('.w-opt').classList.toggle('on', c.checked); }); },
  });
}

/* tab: nhân vật, máy móc & bối cảnh */
function warPaneCast(d) {
  const group = (key, title, hint, kindLabel) => {
    const items = d[key] || [];
    return `<div class="w-cast-group"><div class="w-row"><h3>${esc(title)}</h3><span class="w-mut">${esc(hint)}</span><span class="w-grow"></span><button class="btn xs" data-witemnew="${key}">${ic('plus')}Thêm ${esc(kindLabel)}</button></div>
      ${items.length ? `<div class="w-casts">${items.map((x) => `<div class="w-cast"><div class="im" data-witemimg="${key}|${esc(x.id)}" title="Bấm để tải ảnh của bạn" ${x.ref_url ? `style="background-image:url('${esc(x.ref_url)}')"` : ''}>${x.ref_url ? '' : (['queued', 'running'].includes(x.ref_status) ? `<span class="w-pill run" style="position:absolute;left:6px;bottom:6px"><i class="w-dot"></i>đang vẽ</span>` : ic(key === 'locations' ? 'map' : key === 'props' ? (WAR_KIND_ICON[x.kind] || 'truck') : x.kind === 'group' ? 'users' : 'user'))}</div>
        <div class="tx"><div class="w-row" style="gap:6px"><b>${esc(x.name)}</b>${x.locked ? '<span class="w-pill ok" title="Ảnh / mô tả của bạn — AI không vẽ lại">của bạn</span>' : ''}${x.kind === 'group' ? '<span class="w-pill">nhóm</span>' : ''}${key === 'props' && PROP_KIND_LABEL[x.kind] ? `<span class="w-pill">${PROP_KIND_LABEL[x.kind]}</span>` : ''}</div>
          <small title="${esc(x.look || '')}">${esc(x.look || x.role || 'Chưa có mô tả')}</small><small>${x.uses || 0} cảnh${x.role ? ' · ' + esc(x.role) : ''}</small>
          <div class="w-row"><button class="btn xs" data-witemedit="${key}|${esc(x.id)}">${ic('pencil')}Sửa</button><button class="btn xs ghost" data-witemlib="${key}|${esc(x.id)}" title="Lưu vào Kho tham chiếu để dùng cho video sau">${ic('download')}Lưu vào kho</button></div></div></div>`).join('')}</div>`
        : `<p class="w-hint">Chưa có — sau bước Kịch bản, AI tự liệt kê.</p>`}</div>`;
  };
  return `<p class="w-hint" style="margin-top:0">Ảnh ở đây được đính kèm vào mọi cảnh có mục đó — giữ đồng nhất nhân vật, máy móc, cây và bao bì. Bấm vào ảnh để thay bằng ảnh của bạn; mục chưa có ảnh sẽ được AI vẽ ở bước <b>Tham chiếu</b>. Đổi ảnh sau khi đã vẽ cảnh → chọn các cảnh liên quan ở tab Cảnh và bấm <b>Vẽ lại ảnh + clip</b>.</p>
    ${group('characters', T().castChars[0], T().castChars[1], 'nhân vật')}${group('props', T().castProps[0], T().castProps[1], 'mục')}${group('locations', T().castLocs[0], T().castLocs[1], 'bối cảnh')}`;
}
function warItemModal(key, id, isNew = false) {
  const d = W.data; const x = isNew ? { id: '', name: '', look: '', aliases: [], role: '', kind: key === 'props' ? 'machine' : 'person' } : (d[key] || []).find((y) => y.id === id);
  if (!x) return;
  const kindOpts = key === 'characters' ? [['person', 'Một người'], ['group', 'Nhóm người (cùng trang phục)']] : key === 'props' ? T().propKinds : [];
  const body = `${kindOpts.length ? `<div class="w-field"><span>Loại</span><div class="w-opts" style="grid-template-columns:repeat(${kindOpts.length},1fr)">${kindOpts.map(([k, l]) => `<button type="button" class="w-opt ${x.kind === k ? 'on' : ''}" data-wikind="${k}"><b>${l}</b></button>`).join('')}</div></div>` : ''}
    <div class="w-grid2" style="margin-top:10px"><label class="w-field"><span>Tên</span><input class="input" id="wiName" value="${esc(x.name)}"></label><label class="w-field"><span>Tên gọi khác</span><input class="input" id="wiAliases" value="${esc((x.aliases || []).join(', '))}"></label></div>
    ${key === 'characters' ? `<label class="w-field" style="margin-top:10px"><span>Vai trò</span><input class="input" id="wiRole" value="${esc(x.role || '')}"></label>` : ''}
    <label class="w-field" style="margin-top:10px"><span>Mô tả hình dáng cố định <em>(lặp lại trong mọi cảnh — tiếng Anh tốt nhất)</em></span><textarea class="input" id="wiLook" rows="5">${esc(x.look || '')}</textarea></label>`;
  let kind = x.kind || (key === 'props' ? 'machine' : 'person');
  openModal({
    title: isNew ? 'Thêm mục' : `Sửa: ${x.name}`, icon: 'pencil', wide: true, body,
    foot: [...(!isNew ? [{ label: 'Xoá khỏi video', cls: 'danger', icon: 'trash', onClick: async () => { if (!await confirmDialog(`Xoá <b>${esc(x.name)}</b> khỏi video? Các cảnh đang dùng sẽ bỏ mục này.`, { danger: true, ok: 'Xoá' })) return false; W.data = await api('POST', `${WAPI()}/${d.id}/item`, { kind: key, id: x.id, remove: true }); warRenderFilm(); } }] : []),
      ...(!isNew && x.ref_url ? [{ label: 'Bỏ ảnh', cls: 'ghost', icon: 'x', onClick: async () => { W.data = await api('POST', `${WAPI()}/${d.id}/item`, { kind: key, id: x.id, ref: '' }); warRenderFilm(); } }] : []),
      { label: 'Huỷ', cls: 'ghost' },
      { label: 'Lưu', cls: 'primary', icon: 'check', onClick: async (bg) => {
        const data = { kind: key, id: x.id, new: isNew, name: $('#wiName', bg).value, aliases: $('#wiAliases', bg).value, look: $('#wiLook', bg).value };
        if (key === 'characters') Object.assign(data, { role: $('#wiRole', bg).value, char_kind: kind });
        if (key === 'props') data.prop_kind = kind;
        if (!data.name.trim()) { toast('Nhập tên', 'warn'); return false; }
        W.data = await api('POST', `${WAPI()}/${d.id}/item`, data);
        warRenderFilm(); toast('Đã lưu', 'success');
      } }],
    onOpen: (bg) => { $$('[data-wikind]', bg).forEach((b) => { b.onclick = () => { kind = b.dataset.wikind; $$('[data-wikind]', bg).forEach((y) => y.classList.toggle('on', y === b)); }; }); },
  });
}

/* tab: hậu kỳ + nội dung */
function warPanePost(d) {
  return `<div class="w-new" style="max-width:none"><div class="w-steps"><section class="w-sec" data-wscope="film">${warPostForm(d.settings, 'film')}
    <div class="w-row" style="margin-top:14px"><span class="w-mut">Đổi xong bấm dựng lại — không tốn lượt Muse.</span><span class="w-grow"></span><button class="war-cta sm" data-wrun="render" ${warBusy(d) || !(d.shot_list || []).some((s) => s.image_url) ? 'disabled' : ''}>${ic('film')}Dựng lại video</button></div></section></div>
    <aside class="w-aside"><div id="wFrameFilm"></div></aside></div>`;
}
function warPaneSettings(d) {
  const st = d.settings;
  return `<div class="w-new" style="max-width:none"><div class="w-steps"><section class="w-sec" data-wscope="film">
    <div class="w-field"><span>Làm nhanh hay làm kỹ <em>(áp dụng cho cảnh vẽ / quay từ giờ)</em></span>${warQualityForm(st)}</div></section>
    <section class="w-sec" data-wscope="film"><h3 style="margin:0 0 12px">Kịch bản của bạn</h3>${farmScriptForm(st, 'film')}</section>
    <section class="w-sec" data-wscope="film"><h3 style="margin:0 0 12px">Lời thuyết minh</h3>${farmVoiceForm(st, 'film')}</section>
    <section class="w-sec" data-wscope="film"><h3 style="margin:0 0 12px">Hình ảnh</h3>${farmLookForm(st, 'film')}</section>
    <section class="w-sec" data-wscope="film"><h3 style="margin:0 0 12px">Câu chuyện</h3>
      <div class="w-grid2"><label class="w-field"><span>${T().productLabel}</span><input class="input" data-wk="product" value="${esc(st.product || '')}"></label><label class="w-field"><span>Chữ trên bao bì</span><input class="input" data-wk="brand_text" value="${esc(st.brand_text || '')}" maxlength="40"></label></div>
      <div style="margin-top:12px">${farmStoryForm(st, 'film')}</div></section>
  </div><aside class="w-aside"><div id="wFrameFilm"></div></aside></div>`;
}

/* ------------------------------------------------------------------ chạy */
async function warRun(action, only = null) {
  const d = W.data; if (!d) return;
  try {
    await api('POST', `${WAPI()}/${d.id}/run`, { action, only: only || [] });
    toast({ youtube: 'Muse đang viết tiêu đề, mô tả, tags và vẽ thumbnail…', thumbs: 'Muse đang vẽ lại thumbnail…', asr: 'Đang nghe voice và chia cảnh theo lời…', relisten: 'Nghe lại voice từ đầu…', continue: 'Đã bắt đầu — tool làm tiếp phần còn thiếu', render: 'Đang dựng video…', redo: `Đang làm lại ${only?.length || 0} cảnh`, reimage: `Đang vẽ lại ${only?.length || 0} cảnh`, reclip: `Đang quay lại ${only?.length || 0} clip`, clips: `Đang quay lại ${only?.length || 'các'} clip`, outline: 'Muse đang viết kịch bản…', reoutline: 'Muse đang viết lại toàn bộ kịch bản…', plan: 'Muse đang thiết kế cảnh…', replan: `Muse đang viết lại ${only?.length || 0} cảnh`, music_redo: 'Muse đang tạo nhạc nền…' }[action] || 'Đã bắt đầu', 'success');
    W.sel.clear();
    warOpen(d.id, true);
  } catch (e) { toast(e.message, 'error', 6000); }
}
async function warSaveSetting(patch) {
  const d = W.data; if (!d) return;
  try { W.data = await api('POST', `${WAPI()}/${d.id}/settings`, patch); warRenderHead(); warUpdateTimeline(); warRenderFrame(W.data.settings, $('#wFrameFilm'), (W.data.shot_list || []).find((s) => s.image_url)?.image_url || ''); }
  catch (e) { toast(e.message, 'error', 6000); warOpen(d.id, true); }
}
const warSaveSettingSoon = (() => { let t, acc = {}; return (patch) => { Object.assign(acc, patch); clearTimeout(t); t = setTimeout(() => { const p = acc; acc = {}; warSaveSetting(p); }, 500); }; })();

/* ------------------------------------------------------------------ hàng loạt */
function warBulkModal() {
  if (!W.opts) return;
  const body = `<p class="w-hint" style="margin-top:0">Mỗi dòng 1 ${T().thing} → mỗi loại 1 video, dùng chung cài đặt + ảnh tham chiếu đang chọn ở trang Video mới (${W.libSel.size} mục). Tool làm lần lượt trong hàng chờ. Kịch bản riêng không áp cho hàng loạt (mỗi video AI tự viết).${isVoice(W.draft) ? ' <b>Có lời thuyết minh:</b> Muse viết lời cho từng video rồi dừng ở Chờ voice — tải voice từng video sau.' : ''}</p>
    <textarea class="input" id="wbCrops" rows="10" placeholder="${T().bulkPh}"></textarea><p class="w-hint" id="wbCount">0 loại</p>`;
  openModal({
    title: 'Làm nhiều video một lần', icon: 'layers', wide: true, body,
    foot: [{ label: 'Huỷ', cls: 'ghost' }, { label: 'Tạo và xếp hàng chờ', cls: 'primary', icon: 'list-plus', onClick: async (bg) => {
      const crops = $('#wbCrops', bg).value.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
      if (!crops.length) { toast(`Nhập ít nhất 1 ${T().thing}`, 'warn'); return false; }
      const r = await api('POST', `${WAPI()}/bulk`, { crops, settings: W.draft, lib_ids: [...W.libSel] });
      toast(`Đã tạo ${r.created.length} video và xếp hàng chờ`, 'success', 5000); warSaveDraft(); warLoad(true); warLoadQueue();
    } }],
    onOpen: (bg) => { const ta = $('#wbCrops', bg); ta.oninput = () => { $('#wbCount', bg).textContent = `${ta.value.split(/\r?\n/).filter((x) => x.trim()).length} loại`; }; ta.focus(); },
  });
}

/* ------------------------------------------------------------------ sự kiện */
function bindWar() {
  if (W.bound) return;          // 1.1.0: chỉ gắn 1 lần (app.js gọi, hoặc chính file này gọi khi app.js đã gắn nút trước)
  W.bound = true;
  $('#warNew').onclick = () => { if (!W.opts) return warLoad(); tlPause(); warRenderNew(); };
  $('#warBulk').onclick = () => (W.opts ? warBulkModal() : warLoad().then(warBulkModal));
  $('#warList').addEventListener('click', (e) => { const f = e.target.closest('[data-wfilm]'); if (f) { W.tab = W.tab || 'shots'; warOpen(+f.dataset.wfilm); } });
  $('#warQueue').addEventListener('click', async (e) => { const b = e.target.closest('[data-wq]'); if (!b) return; try { W.queue = await api('POST', `/api/queue/${WQ()}`, { action: b.dataset.wq }); warRenderQueue(); } catch (err) { toast(err.message, 'error'); } });

  const main = $('#warMain');
  main.addEventListener('click', async (e) => {
    const t = e.target;
    // ---- video mới
    const ex = t.closest('[data-fex]');
    if (ex) { W.draft.crop = ex.dataset.fex; const c = $('#wCrop'); if (c) c.value = W.draft.crop; $$('[data-fex]').forEach((b) => b.classList.toggle('on', b === ex)); warRenderFrame(); warRenderEst(); return; }
    const asrb = t.closest('[data-wasr]');
    if (asrb) { asrb.disabled = true; try { const r = await api('POST', '/api/war/asr', { model: asrb.dataset.wasr }); W.asrJob = (r.jobs || {})[asrb.dataset.wasr]; $$('.f-asr').forEach((b) => { b.innerHTML = farmAsrLine(); hydrateIcons(b); }); } catch (err) { toast(err.message, 'error'); } return; }
    const upk = t.closest('[data-fupk]'); if (upk) { W.upKind = upk.dataset.fupk; $$('[data-fupk]').forEach((b) => b.classList.toggle('on', b === upk)); return; }
    if (t.closest('#wImgDrop')) { const files = await warPick('image/*', true); farmQuickUpload(files); return; }
    const sdrop = t.closest('[data-wscriptdrop]');
    if (sdrop) { const [f] = await warPick(SCRIPT_ACCEPT); if (f) farmScriptLoad(f, sdrop.dataset.wscriptdrop); return; }
    const sclr = t.closest('[data-wscriptclear]');
    if (sclr) { await farmScriptSet('', '', sclr.dataset.wscriptclear); return; }
    // ---- 1.1.2 gói YouTube
    const ytp = t.closest('[data-wytitlepick]'); if (ytp) { await farmYt({ title_pick: +ytp.dataset.wytitlepick }); return; }
    const ytt = t.closest('[data-wythumbpick]'); if (ytt) { await farmYt({ thumb_pick: +ytt.dataset.wythumbpick }); toast('Đã chọn thumbnail', 'success'); return; }
    const ytc = t.closest('[data-wycopy]'); if (ytc) { await farmYtCopy(ytc.dataset.wycopy); return; }
    if (t.closest('[data-wyfolder]')) { const f = W.data?.youtube?.folder; if (f && typeof openPath === 'function') openPath(f); return; }
    // ---- 1.1.0 lời thuyết minh
    const vup = t.closest('[data-wvoice]');
    if (vup) { await farmVoiceUpload(vup.dataset.wvoice); return; }
    const vdel = t.closest('[data-wvoicedel]');
    if (vdel) {
      if (vdel.dataset.wvoicedel === 'new') { Object.assign(W.draft, { voice: '', voice_name: '' }); farmRerenderVoice(); return; }
      const d = W.data; if (!d) return;
      if ((d.shot_list || []).some((s) => s.image_url) && !await confirmDialog('Bỏ file voice? Cảnh đã chia theo voice này sẽ bị bỏ (ảnh / clip vẫn nằm trong thư mục); tải voice mới sẽ chia cảnh lại từ đầu.', { danger: true, ok: 'Bỏ voice' })) return;
      try { W.data = await api('DELETE', `${WAPI()}/${d.id}/audio?kind=voice`); warRenderFilm(); toast('Đã bỏ file voice', 'info'); } catch (err) { toast(err.message, 'error'); }
      return;
    }
    if (t.closest('[data-wnarrsave]')) { await farmNarrSave(); return; }
    if (t.closest('[data-wcopy]')) { const text = farmNarrText(); try { await navigator.clipboard.writeText(text); toast(`Đã sao chép lời thuyết minh (${narrWords(text)} từ)`, 'success'); } catch { toast('Không sao chép được — bấm Tải .txt', 'warn'); } return; }
    if (t.closest('[data-wrelisten]')) { if (await confirmDialog('Nghe lại voice và chia cảnh lại từ đầu? Cảnh đã thiết kế / vẽ theo lần nghe trước sẽ bị bỏ.', { danger: true, ok: 'Nghe lại' })) warRun('relisten'); return; }
    const stg = t.closest('[data-fstage]');
    if (stg) {
      const id = stg.dataset.fstage; const st = W.view === 'new' ? W.draft : W.data?.settings; if (!st) return;
      const set = new Set(st.stages || []); if (set.has(id)) set.delete(id); else set.add(id);
      if (!set.size) { toast('Cần ít nhất 1 giai đoạn', 'warn'); return; }
      st.stages = (W.opts?.stages || []).map((s) => s.id).filter((x) => set.has(x));
      stg.classList.toggle('on', set.has(id));
      if (W.view === 'new') { warSaveDraft(); warRenderEst(); } else await warSaveSetting({ stages: st.stages });
      return;
    }
    if (t.closest('#wStart')) return warCreate('start');
    if (t.closest('#wQueue')) return warCreate('queue');
    if (t.closest('#wCreate')) return warCreate('create');
    if (t.closest('#wAddRef') || t.closest('[data-wrefadd]')) { await warLibModal(null, { kind: W.upKind }); return; }
    const nk = t.closest('[data-wnk]'); if (nk) { W.newKind = nk.dataset.wnk; warRenderRefs(); return; }
    if (t.closest('[data-wrefclear]')) { W.libSel.clear(); warSaveDraft(); warRenderRefs(); warRenderFrame(); warRenderEst(); return; }
    const rs = t.closest('[data-wrefsel]');
    if (rs) { const id = +rs.dataset.wrefsel; if (W.libSel.has(id)) W.libSel.delete(id); else W.libSel.add(id); warSaveDraft(); warRenderRefs(); warRenderFrame(); warRenderEst(); return; }
    // nút lựa chọn dạng thẻ (dùng cho cả video mới và video đang mở)
    const ob = t.closest('[data-wk][data-wv]');
    if (ob) {
      const k = ob.dataset.wk; let v = ob.dataset.wv;
      if (/^\d+(\.\d+)?$/.test(v) && !['ratio'].includes(k)) v = +v;
      if (k === 'narration') { await farmSetNarration(v); return; }
      if (W.view === 'new') {
        W.draft[k] = v;
        if (k === 'quality') { $('#wQuality').innerHTML = warQualityForm(W.draft); hydrateIcons($('#wQuality')); warRenderEst(); }
        else if (k === 'music_mode') { $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); warRenderEst(); }
        else if (k === 'style') { $('#wLook').innerHTML = farmLookForm(W.draft); hydrateIcons($('#wLook')); warRenderFrame(); }
        else { ob.parentElement.querySelectorAll('[data-wk]').forEach((x) => x.classList.toggle('on', x === ob)); warRenderFrame(); warRenderEst(); }
        warSaveDraft();
      } else {
        ob.parentElement.querySelectorAll('[data-wk]').forEach((x) => x.classList.toggle('on', x === ob));
        await warSaveSetting({ [k]: v });
        if (['music_mode', 'quality', 'style', 'pace'].includes(k)) warRenderPane();
      }
      return;
    }
    const mu = t.closest('[data-wmusic]');
    if (mu) {
      const [f] = await warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac'); if (!f) return;
      try {
        if (mu.dataset.wmusic === 'new') { const r = await warUpload(`${WAPI()}/audio?kind=music&name=${encodeURIComponent(f.name)}`, f); Object.assign(W.draft, { music: r.file, music_name: r.name, music_mode: 'upload' }); $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); }
        else { W.data = await warUpload(`${WAPI()}/${W.data.id}/audio?kind=music&name=${encodeURIComponent(f.name)}`, f); warRenderFilm(); }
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
        else { await warSaveSetting({ logo: r.file }); warRenderPane(); }
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const lgd = t.closest('[data-wlogodel]');
    if (lgd) { if (lgd.dataset.wlogodel === 'new') { W.draft.logo = ''; W.logoUrl = ''; warSaveDraft(); $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); warRenderFrame(); } else { await warSaveSetting({ logo: '' }); warRenderPane(); } return; }
    // ---- video đang mở
    const run = t.closest('[data-wrun]');
    if (run) { run.disabled = true; await warRun(run.dataset.wrun); run.disabled = false; return; }
    const step = t.closest('[data-wstep]');
    if (step) {
      const k = step.dataset.wstep; const d = W.data; if (!d) return;
      if (k === 'voice') {             // bước Voice: chưa có voice → mở tab Lời thuyết minh; có rồi → nghe (lại) voice
        if (!d.settings?.voice || warBusy(d)) { W.tab = 'voice'; warRenderTabs(); warRenderPane(); return; }
        if (await confirmDialog((d.cue_list || []).length ? 'Nghe lại voice và chia cảnh lại từ đầu? Cảnh đã thiết kế / vẽ theo lần nghe trước sẽ bị bỏ.' : 'Nghe voice và chia cảnh theo từng câu?', { ok: 'Nghe voice' })) warRun((d.cue_list || []).length ? 'relisten' : 'asr');
        return;
      }
      if (k === 'youtube' && (d.youtube?.titles || []).length) { W.tab = 'youtube'; warRenderTabs(); warRenderPane(); return; }
      if (warBusy(d)) return toast('Video đang chạy — bấm Dừng trước khi chạy riêng 1 bước', 'warn');
      const label = warSteps(d).find((x) => x.k === k)?.label || k;
      const warn = k === 'outline' && (d.shot_list || []).some((s) => s.text) ? '<br><br>Kịch bản đã có: bước này chỉ viết thêm các cảnh còn thiếu nội dung.' : k === 'plan' && (d.shot_list || []).some((s) => s.image_url) ? '<br><br>Chỉ thiết kế các cảnh chưa có mô tả; muốn viết lại cảnh nào hãy chọn cảnh đó ở tab Cảnh → AI viết lại mô tả.' : '';
      if (await confirmDialog(`Chạy riêng bước <b>${esc(label)}</b>?${warn}`, { ok: 'Chạy' })) warRun(k);
      return;
    }
    const act = t.closest('[data-wact]');
    if (act) {
      const d = W.data; const a = act.dataset.wact;
      if (a === 'stop') { try { await api('POST', `${WAPI()}/${d.id}/stop`); toast('Đã dừng', 'info'); warOpen(d.id, true); } catch (err) { toast(err.message, 'error'); } }
      if (a === 'folder') { try { await api('POST', '/api/open', { project: d.project_id }); } catch (err) { toast(err.message, 'error'); } }
      if (a === 'openvideo' && d.video_path) openPath(d.video_path, true);
      if (a === 'delete' && await confirmDialog(`Xoá video <b>${esc(d.name)}</b> khỏi danh sách? (File video, ảnh, clip trong thư mục vẫn giữ.)`, { danger: true, ok: 'Xoá' })) {
        try { await api('DELETE', `${WAPI()}/${d.id}`); W.list = W.list.filter((x) => x.id !== d.id); toast('Đã xoá video', 'success'); tlPause(); warRenderNew(); } catch (err) { toast(err.message, 'error'); }
      }
      return;
    }
    const tab = t.closest('[data-wtab]'); if (tab) { W.tab = tab.dataset.wtab; warRenderTabs(); warRenderPane(); return; }
    const zoom = t.closest('[data-wzoom]'); if (zoom) { const z = [4, 6, 9, 12, 18, 26, 40]; const i = Math.max(0, Math.min(z.length - 1, z.indexOf(W.pps) + +zoom.dataset.wzoom)); W.pps = z[i] || 12; warUpdateTimeline(); return; }
    const sf = t.closest('[data-wsf]'); if (sf) { W.shotFilter = sf.dataset.wsf; warRenderPane(); return; }
    if (t.closest('[data-wselall]')) { (W.data.shot_list || []).filter(warShotVisible).forEach((s) => W.sel.add(s.id)); warRenderPane(); return; }
    if (t.closest('[data-wselnone]')) { W.sel.clear(); warRenderPane(); return; }
    const sr = t.closest('[data-wselrun]');
    if (sr) { const ids = [...W.sel]; const a = sr.dataset.wselrun; const label = { redo: 'vẽ lại ảnh và quay lại clip', reimage: 'vẽ lại ảnh (clip cũ sẽ bỏ)', clips: 'quay lại clip', replan: 'nhờ AI viết lại mô tả hình (sau đó bấm Vẽ lại)', fixredo: 'nhờ AI sửa prompt bị từ chối rồi vẽ lại' }[a]; if (await confirmDialog(`${label[0].toUpperCase() + label.slice(1)} cho <b>${ids.length}</b> cảnh đã chọn?`, { ok: 'Làm' })) warRun(a, ids); return; }
    const chk = t.closest('[data-wsel]');
    if (chk) { const id = +chk.dataset.wsel; if (chk.checked) W.sel.add(id); else W.sel.delete(id); chk.closest('.w-shot')?.classList.toggle('sel', chk.checked); if (W.shotFilter !== 'sel') { const bar = $('.w-shotbar'); if (bar) { const tmp = document.createElement('div'); tmp.innerHTML = warPaneShots(W.data); bar.replaceWith(tmp.firstElementChild); hydrateIcons($('.w-shotbar')); } } return; }
    const se = t.closest('[data-wshotedit]'); if (se) return warShotModal(+se.dataset.wshotedit);
    const be = t.closest('[data-wbeat]'); if (be) return farmBeatModal(+be.dataset.wbeat);
    if (t.closest('[data-wreout]')) { if (await confirmDialog('Viết lại <b>toàn bộ kịch bản</b> theo cài đặt hiện tại? Mọi cảnh cũ (kể cả ảnh / clip đã làm) sẽ bị bỏ; nhân vật, máy móc, bối cảnh đã có ảnh được giữ lại. Sau đó bấm <b>Chạy tiếp</b> để vẽ lại.', { danger: true, ok: 'Viết lại' })) warRun('reoutline'); return; }
    if (t.closest('[data-wgoreview]')) { W.tab = 'shots'; W.shotFilter = 'review'; warRenderTabs(); warRenderPane(); return; }
    const pk = t.closest('[data-wpick],[data-wcpick]');
    if (pk) {
      const clip = 'wcpick' in pk.dataset; const [id, i] = (clip ? pk.dataset.wcpick : pk.dataset.wpick).split('|').map(Number);
      try { W.data = await api('POST', `${WAPI()}/${W.data.id}/shot`, clip ? { id, clip_pick: i } : { id, pick: i }); warRenderFilm(); toast(clip ? `Đã chọn clip bản ${i + 1}` : `Đã chọn ảnh bản ${i + 1} — bấm Quay lại để có clip khớp ảnh mới`, 'success', 5000); } catch (err) { toast(err.message, 'error'); }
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
      try { W.data = await api('POST', `${WAPI()}/${W.data.id}/shot`, { id: +id, [k]: !s[k] }); warRenderFilm(); toast(k === 'still' ? (s.still ? 'Cảnh này dùng lại clip động' : 'Cảnh này dùng ảnh tĩnh') : (s.clip_mute ? 'Đã bật lại tiếng clip' : 'Đã tắt tiếng clip'), 'success'); } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const sh = t.closest('.w-shot .media'); if (sh && !t.closest('input')) { const id = +sh.closest('[data-wshot]').dataset.wshot; const s = (W.data.shot_list || []).find((x) => x.id === id); if (s) tlSeek(s.start + 0.01); return; }
    const ie = t.closest('[data-witemedit]'); if (ie) { const [k, id] = ie.dataset.witemedit.split('|'); return warItemModal(k, id); }
    const inew = t.closest('[data-witemnew]'); if (inew) return warItemModal(inew.dataset.witemnew, '', true);
    const ilib = t.closest('[data-witemlib]');
    if (ilib) { const [k, id] = ilib.dataset.witemlib.split('|'); try { const r = await api('POST', `${WAPI()}/${W.data.id}/item`, { kind: k, id, save_to_library: true }); W.lib.push(r.library); toast('Đã lưu — có sẵn ở bước 3 khi tạo chuyến đi mới', 'success'); } catch (err) { toast(err.message, 'error'); } return; }
    const iimg = t.closest('[data-witemimg]');
    if (iimg) {
      const [k, id] = iimg.dataset.witemimg.split('|');
      const [f] = await warPick('image/*'); if (!f) return;
      try { const r = await warUploadImage(f); W.data = await api('POST', `${WAPI()}/${W.data.id}/item`, { kind: k, id, ref: r.file }); warRenderFilm(); toast('Đã thay ảnh tham chiếu — cảnh vẽ sau sẽ dùng ảnh này', 'success'); } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const cue = t.closest('[data-wcue]'); if (cue) { tlSeek(+cue.dataset.wcue + 0.01); $('#wTl')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); }
  });
  main.addEventListener('input', (e) => {
    const el = e.target.closest('[data-wk]'); if (!el || el.dataset.wv !== undefined) return;
    const k = el.dataset.wk; const v = warVal(el);
    const out = $(`[data-wout="${k}"]`, el.closest('.w-range')?.parentElement || main);
    const times = ['sub_size', 'wm_scale', 'clip_speed_max', 'label_size', 'sub_scale'];
    if (out && el.type === 'range') { const n = +v; out.textContent = /volume|opacity|size/.test(k) && !times.includes(k) ? Math.round(n * 100) + '%' : times.includes(k) ? n.toFixed(k === 'clip_speed_max' ? 2 : 1).replace('.', ',') + '×' : k === 'sub_every' ? (n / 60).toFixed(1).replace('.0', '').replace('.', ',') + ' phút' : n + ' giây'; }
    if (W.view === 'new') {
      if (k === 'name_') { W.nameDraft = el.value; warRenderFrame(); return; }
      W.draft[k] = v; warSaveDraft(); warRenderFrame();
      if (k === 'user_script') { farmScriptCount(el); warRenderEst(); }
      if (k === 'crop') { $$('[data-fex]').forEach((b) => b.classList.toggle('on', b.dataset.fex === v)); warRenderEst(); }
    } else if (el.type !== 'checkbox' && el.tagName !== 'SELECT') { if (k === 'user_script') farmScriptCount(el); W.data.settings[k] = v; warRenderFrame(W.data.settings, $('#wFrameFilm'), (W.data.shot_list || []).find((s) => s.image_url)?.image_url || ''); warSaveSettingSoon({ [k]: v }); }
  });
  main.addEventListener('change', async (e) => {
    const el = e.target.closest('[data-wk]'); if (!el || el.dataset.wv !== undefined) return;
    const k = el.dataset.wk; const v = warVal(el);
    if (W.view === 'new') {
      if (k === 'name_') return;
      W.draft[k] = v; warSaveDraft();
      if (k === 'auto_pick') { $('#wQuality').innerHTML = warQualityForm(W.draft); hydrateIcons($('#wQuality')); }
      if (['title_card', 'end_card', 'watermark', 'music_mode', 'subscribe', 'steplabels', 'subtitles'].includes(k)) { $('#wPost').innerHTML = warPostForm(W.draft, 'new'); hydrateIcons($('#wPost')); }
      if (k === 'voice_lang' || k === 'minutes') farmRerenderVoice();
      warRenderFrame(); warRenderEst();
    } else if (el.type === 'checkbox' || el.tagName === 'SELECT') {
      W.data.settings[k] = v; await warSaveSetting({ [k]: v });
      if (['title_card', 'end_card', 'music_mode', 'auto_pick', 'subscribe', 'steplabels', 'subtitles', 'voice_lang'].includes(k)) warRenderPane();
    } else if (k === 'watermark') warRenderPane();
  });
  main.addEventListener('change', async (e) => {          // 1.1.2 tab Tiêu đề & thumbnail
    const el = e.target; const y = W.data?.youtube; if (!y || !W.data) return;
    if (el.matches('[data-wyusetext]')) return farmYt({ use_text: el.checked });
    if (el.matches('[data-wythumbtext]')) { await farmYt({ k: +el.dataset.wythumbtext, thumb_text: el.value }); toast('Đã vẽ lại chữ trên thumbnail', 'success'); return; }
    if (el.matches('[data-wytitle]')) { const titles = [...y.titles]; titles[+el.dataset.wytitle] = el.value; return farmYt({ titles }); }
    if (el.matches('[data-wy]')) return farmYt({ [el.dataset.wy]: el.value });
  });
  main.addEventListener('focusout', () => setTimeout(() => { if (W.pendingPane && !$('#wPane')?.contains(document.activeElement)) warRenderPane(); }, 60));
  main.addEventListener('dragover', (e) => { const z = e.target.closest('#wImgDrop, [data-wscriptdrop]'); if (z) { e.preventDefault(); z.classList.add('drag'); } });
  main.addEventListener('dragleave', (e) => { const z = e.target.closest('#wImgDrop, [data-wscriptdrop]'); if (z) z.classList.remove('drag'); });
  main.addEventListener('drop', (e) => {
    const sz = e.target.closest('[data-wscriptdrop]');
    if (sz) { e.preventDefault(); sz.classList.remove('drag'); const f = (e.dataTransfer.files || [])[0]; if (f) farmScriptLoad(f, sz.dataset.wscriptdrop); return; }
    const z = e.target.closest('#wImgDrop'); if (!z) return; e.preventDefault(); z.classList.remove('drag'); farmQuickUpload([...(e.dataTransfer.files || [])]);
  });
  main.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('#wImgDrop, [data-wscriptdrop]')) { e.preventDefault(); e.target.click(); }
    if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('[data-wrefsel]')) { e.preventDefault(); e.target.click(); }
    if (e.key === 'Enter' && e.target.matches('#wCrop')) { e.preventDefault(); warCreate('start'); }
  });
  main.addEventListener('mouseover', (e) => { const v = e.target.closest('.w-shot .media')?.querySelector('video'); if (v && v.getAttribute('src')) v.play().catch(() => {}); });
  main.addEventListener('mouseout', (e) => { const v = e.target.closest('.w-shot .media')?.querySelector('video'); if (v && !e.relatedTarget?.closest?.('.w-shot .media')) v.pause(); });

  const lib = $('#warLibMain');
  lib.addEventListener('click', async (e) => {
    const t = e.target;
    const k = t.closest('[data-wlk]'); if (k) { W.libKind = k.dataset.wlk; warRenderLib(); return; }
    const lk = t.closest('[data-wlibkind]');
    if (lk) { if (warSetKind(lk.dataset.wlibkind) || !W.opts) { if (!W.opts) await warLoad(true); } warRenderLib(); return; }
    if (t.closest('[data-wrefadd]')) { await warLibModal(); return; }
    const del = t.closest('[data-wlibdel]');
    if (del) { e.stopPropagation(); const x = W.lib.find((y) => y.id === +del.dataset.wlibdel); if (x && await confirmDialog(`Xoá <b>${esc(x.name)}</b> khỏi kho? Video đã tạo vẫn giữ ảnh riêng.`, { danger: true, ok: 'Xoá' })) { try { await api('DELETE', `${WAPI()}/library/${x.id}`); W.lib = W.lib.filter((y) => y.id !== x.id); W.libSel.delete(x.id); warAfterLib(); } catch (err) { toast(err.message, 'error'); } } return; }
    const ed = t.closest('[data-wlibedit]'); if (ed) { const x = W.lib.find((y) => y.id === +ed.dataset.wlibedit); if (x) await warLibModal(x); }
  });
}

/* ==================================================================== 1.1.0 LỜI THUYẾT MINH */
/* chọn Không lời / Có lời (video mới + tab Nội dung) */
function farmVoiceForm(st, scope) {
  const o = W.opts || {}; const tx = T(); const voice = isVoice(st);
  const opt = (v, title, sub, icon) => `<button type="button" class="w-opt f-narr ${(st.narration || 'none') === v ? 'on' : ''}" data-wk="narration" data-wv="${v}"><b>${ic(icon)}${title}</b><small>${esc(sub)}</small></button>`;
  let html = `<div class="w-opts f-narrs">${opt('none', 'Không lời', tx.noneSub, 'music')}${opt('voice', 'Có lời thuyết minh', tx.voiceSub, 'mic')}</div>`;
  if (!voice) return html + (scope === 'film' ? '<p class="w-hint" style="margin:8px 0 0">Đổi kiểu lời chỉ được khi video chưa thiết kế cảnh.</p>' : '');
  const lang = st.voice_lang || 'en';
  const mins = +st.minutes || tx.sampleMin;
  html += `<div class="w-grid2" style="margin-top:12px"><label class="w-field"><span>Ngôn ngữ lời thuyết minh${scope === 'film' && W.data?.script_text ? ' <em>(Muse đã viết — đổi thì bấm Muse viết lại lời)</em>' : ''}</span><select class="input select" data-wk="voice_lang">${(o.narration_langs || [{ id: 'en', label: 'English' }]).map((l) => `<option value="${l.id}" ${lang === l.id ? 'selected' : ''}>${esc(l.label)}</option>`).join('')}</select></label>`;
  if (scope === 'new') {
    html += `<div class="w-field"><span>File voice của bạn <em>(không bắt buộc lúc này)</em></span>${farmVoiceFile(st, 'new')}</div></div>
      <ol class="f-voice-steps"><li><b>Muse viết lời</b> theo từng ${W.kind === 'recycle' ? 'bước' : 'giai đoạn'}, dài vừa ${mins} phút (~${Math.round(mins * (WPM[lang] || 135))} từ).</li><li><b>Bạn đọc lời đó thành file voice</b> — tự thu, ElevenLabs, CapCut… Tool dừng ở bước <b>Chờ voice</b>.</li><li><b>Tải voice lên → Chạy tiếp</b>: tool nghe voice, chia cảnh theo từng câu, vẽ cảnh minh hoạ đúng câu đang đọc.</li></ol>
      <p class="w-hint" style="margin:6px 0 0">Đã có sẵn voice của bạn? Tải lên ngay — tool bỏ qua bước viết lời, nghe voice rồi làm cảnh theo lời trong voice.</p>`;
  } else {
    html += `<div class="w-field"><span>File voice</span><div class="w-row">${st.voice ? `<span class="w-pill">${ic('mic')}${esc(st.voice_name || '')}</span>` : '<span class="w-mut">chưa có</span>'}<button class="btn xs" data-wtab="voice">${ic('mic')}Tab Lời thuyết minh</button></div></div></div>
      <p class="w-hint" style="margin:8px 0 0">Đổi kiểu lời chỉ được khi video chưa thiết kế cảnh.</p>`;
  }
  return html;
}
function farmVoiceFile(st, scope) {
  return `<div class="w-row">${st.voice_name ? `<span class="w-pill">${ic('mic')}${esc(st.voice_name)}</span>` : ''}<button class="btn xs" data-wvoice="${scope}">${ic('upload')}${st.voice ? 'Đổi file voice' : 'Tải file voice'}</button>${st.voice ? `<button class="btn ghost xs" data-wvoicedel="${scope}">${ic('x')}Bỏ</button>` : ''}</div>`;
}
function farmRerenderVoice() {
  const box = $('#wVoice'); if (box && W.view === 'new') { box.innerHTML = farmVoiceForm(W.draft, 'new'); hydrateIcons(box); }
}
async function farmSetNarration(v) {
  const mix = v === 'voice' ? (W.opts?.voice_mix || {}) : NONE_MIX;
  if (W.view === 'new') {
    if ((W.draft.narration || 'none') === v) return;
    Object.assign(W.draft, { narration: v }, mix);
    if (v === 'none') Object.assign(W.draft, { voice: '', voice_name: '', subtitles: false });
    warSaveDraft(); farmRerenderVoice();
    const post = $('#wPost'); if (post) { post.innerHTML = warPostForm(W.draft, 'new'); hydrateIcons(post); }
    const lead = $('#wPostLead'); if (lead) lead.textContent = v === 'voice' ? T().postVoice : T().postNone;
    warRenderFrame(); warRenderEst();
    return;
  }
  const d = W.data; if (!d || (d.settings?.narration || 'none') === v) return;
  if (!await confirmDialog(v === 'voice' ? 'Chuyển video này sang <b>Có lời thuyết minh</b>? Cảnh viết theo kiểu không lời sẽ bỏ; bấm Chạy tiếp để Muse viết lời rồi tải voice lên.' : 'Chuyển video này sang <b>Không lời</b>? Bấm Chạy tiếp để Muse viết nhịp hình từng cảnh.', { ok: 'Chuyển' })) { warRenderPane(); return; }
  try { W.data = await api('POST', `${WAPI()}/${d.id}/settings`, { narration: v, ...mix }); W.built = null; warRenderFilm(); toast('Đã đổi kiểu lời', 'success'); }
  catch (e) { toast(e.message, 'error', 7000); warRenderPane(); }
}
async function farmVoiceUpload(scope) {
  const d = W.data;
  if (scope === 'film' && d && (d.shot_list || []).some((s) => s.image_url) && !await confirmDialog('Đổi file voice? Cảnh đã chia theo voice cũ sẽ bị bỏ (ảnh / clip vẫn nằm trong thư mục) — tool nghe voice mới và chia cảnh lại từ đầu.', { danger: true, ok: 'Đổi voice' })) return;
  const [f] = await warPick('audio/*,.mp3,.wav,.m4a,.aac,.ogg,.flac,.opus'); if (!f) return;
  const t0 = toast(`Đang tải ${f.name}…`, 'info', 60000);
  try {
    if (scope === 'new') {
      const r = await warUpload(`${WAPI()}/audio?kind=voice&name=${encodeURIComponent(f.name)}`, f);
      Object.assign(W.draft, { voice: r.file, voice_name: r.name });
      farmRerenderVoice(); warRenderEst();
      toast(`Đã gắn voice ${r.name} (${warDur(r.duration)}) — tool sẽ nghe voice này thay vì viết lời mới`, 'success', 6000);
    } else {
      W.data = await warUpload(`${WAPI()}/${d.id}/audio?kind=voice&name=${encodeURIComponent(f.name)}`, f);
      warRenderFilm();
      toast('Đã gắn voice — bấm Chạy tiếp: tool nghe voice, chia cảnh theo từng câu rồi làm tiếp', 'success', 7000);
    }
  } catch (e) { toast(e.message, 'error', 7000); }
  finally { t0?.remove?.(); }
}
function farmNarrText() {
  const d = W.data; if (!d) return '';
  const blocks = d.narration || [];
  return blocks.length ? blocks.map((b) => b.text).join('\n\n') : (d.script_text || '');
}
async function farmNarrSave() {
  const d = W.data; if (!d) return;
  const pane = $('#wPane');
  const parts = $$('[data-wnarr]', pane);
  const all = $('[data-wnarrall]', pane);
  const payload = parts.length ? { blocks: parts.map((x) => ({ stage: x.dataset.wnarr, text: x.value })) } : { script: all ? all.value : '' };
  try { W.data = await api('POST', `${WAPI()}/${d.id}/narration`, payload); warRenderFilm(); toast(`Đã lưu lời thuyết minh (${narrWords(W.data.script_text)} từ)`, 'success'); }
  catch (e) { toast(e.message, 'error', 6000); }
}
function farmAsrVoiceLine(lang) {
  const a = W.opts?.asr; if (!a) return '';
  if (!a.engine) return `<span class="w-pill warn">${ic('alert')}Máy chưa có thư viện nghe voice</span> <span class="w-mut">chạy lại file .bat để tự cài — vẫn làm được: tool rải lời theo các đoạn có tiếng</span>`;
  const key = lang === 'vi' ? 'vi' : ['whisper-small', 'whisper-turbo', 'whisper-base'].find((k) => a.models?.[k]?.ready) || 'whisper-base';
  const m = a.models?.[key] || {}; const job = W.asrJob && W.asrJob.model === key ? W.asrJob : null;
  if (job?.running) return `<span class="w-pill run"><i class="w-dot"></i>${esc(job.message || 'Đang tải…')}</span>`;
  if (m.ready && a.vad) return `<span class="w-pill ok">${ic('check')}Đã có bộ nghe voice</span>`;
  return `<span class="w-pill warn">${ic('download')}Bộ nghe voice ~${m.mb || 210} MB chưa tải</span> <button class="btn xs" data-wasr="${key}">${ic('download')}Tải trước</button><br><span class="w-mut">Không bắt buộc — lần đầu nghe voice tool tự tải.</span>`;
}
/* tab Lời thuyết minh */
function farmPaneVoice(d) {
  const st = d.settings || {}; const blocks = d.narration || []; const lang = st.voice_lang || 'en';
  const heard = (d.cue_list || []).length > 0; const busy = warBusy(d);
  const text = farmNarrText(); const words = narrWords(text);
  const editable = !heard && !busy && !st.voice;
  const voiceBox = `<div class="w-box f-voicebox"><h4>${ic('mic')} File voice</h4>
    ${st.voice ? `<audio controls preload="metadata" src="${esc(d.voice_url || '')}"></audio><p class="w-hint" style="margin:6px 0 0">${esc(st.voice_name || '')}${d.asr?.duration ? ` · ${warDur(d.asr.duration)}` : ''}${d.asr?.match != null ? ` · khớp lời ${Math.round(d.asr.match * 100)}%` : ''}</p>`
      : '<p class="w-hint" style="margin:0 0 4px">Chưa có file voice. Đọc lời bên cạnh thành file MP3 / WAV / M4A rồi tải lên.</p>'}
    <div class="w-row" style="margin-top:8px"><button class="${st.voice ? 'btn' : 'war-cta sm'}" data-wvoice="film" ${busy ? 'disabled' : ''}>${ic('upload')}${st.voice ? 'Đổi file voice' : 'Tải file voice lên'}</button>${st.voice ? `<button class="btn ghost" data-wvoicedel="film" ${busy ? 'disabled' : ''}>${ic('x')}Bỏ voice</button>` : ''}${st.voice && heard ? `<button class="btn ghost" data-wrelisten ${busy ? 'disabled' : ''}>${ic('rotate')}Nghe lại</button>` : ''}</div>
    ${heard ? `<p class="w-hint" style="margin:8px 0 0">${(d.cue_list || []).length} câu lời → ${(d.shot_list || []).length} cảnh. Đổi / nghe lại voice thì cảnh chia lại từ đầu.</p>` : st.voice && !busy ? `<p class="w-hint" style="margin:8px 0 0">Bấm <b>Chạy tiếp</b> ở trên: tool nghe voice, chia cảnh theo từng câu rồi làm tiếp.</p>` : ''}</div>`;
  let list;
  if (blocks.length) {
    list = blocks.map((b, i) => `<section class="f-narr-block"><div class="f-chapter-h">${ic(STAGE_ICON[b.stage] || 'leaf')}<div><b>${i + 1}. ${esc(b.name || b.stage)}</b><small>${narrWords(b.text)} từ</small></div></div>${editable ? `<textarea class="input" rows="${Math.min(9, Math.max(3, Math.ceil(b.text.length / 150)))}" data-wnarr="${esc(b.stage)}">${esc(b.text)}</textarea>` : `<p>${esc(b.text)}</p>`}</section>`).join('');
  } else if (text) {
    list = editable ? `<textarea class="input" rows="16" data-wnarrall>${esc(text)}</textarea>` : `<p class="f-narr-plain">${esc(text)}</p>`;
  } else {
    list = `<div class="w-empty">${ic('mic')}<h3>Chưa có lời thuyết minh</h3><p>${st.voice ? 'Video dùng lời trong file voice của bạn (có sau bước nghe voice).' : 'Bấm <b>Làm video tự động</b> — Muse tìm hiểu rồi viết lời theo từng bước. Hoặc dán lời của bạn (đúng như sẽ đọc) rồi bấm Lưu lời:'}</p>${editable ? '<textarea class="input" rows="8" data-wnarrall placeholder="Dán lời thuyết minh của bạn…"></textarea><div class="w-row" style="justify-content:center;margin-top:8px"><button class="btn xs" data-wnarrsave>' + ic('check') + 'Lưu lời</button></div>' : ''}</div>`;
  }
  return `<div class="w-over"><div><div class="w-row" style="margin-bottom:10px;flex-wrap:wrap"><h3 style="margin:0;font-family:var(--head);font-weight:600">Lời thuyết minh</h3><span class="w-mut">${words ? `~${words} từ · đọc khoảng ${warDur(words / (WPM[lang] || 135) * 60)}` : ''}</span><span class="w-grow"></span>
      ${text ? `<button class="btn xs" data-wcopy>${ic('copy')}Sao chép</button><a class="btn xs ghost" href="${WAPI()}/${d.id}/file/narration" download>${ic('download')}Tải .txt</a>` : ''}
      ${editable && text ? `<button class="btn xs" data-wnarrsave>${ic('check')}Lưu lời đã sửa</button>` : ''}
      ${!st.voice && !busy && blocks.length ? `<button class="btn xs ghost" data-wreout>${ic('rotate')}Muse viết lại</button>` : ''}</div>
      <div class="f-narr">${list}</div></div>
    <div style="display:flex;flex-direction:column;gap:12px">${voiceBox}
      <div class="w-box"><h4>Cách làm voice</h4><ol class="f-voice-steps" style="margin:0"><li>Sao chép / tải lời (đọc liền một mạch, đúng thứ tự).</li><li>Thu bằng micro hoặc tạo giọng AI (ElevenLabs, CapCut…), xuất MP3 / WAV.</li><li>Tải file lên → <b>Chạy tiếp</b>. Tool nghe voice, chia cảnh theo từng câu, minh hoạ đúng câu đang đọc.</li></ol>
        <p class="w-hint" style="margin:8px 0 0">Đọc lệch vài chữ không sao — tool tự căn theo lời. Voice dài / ngắn hơn dự kiến thì video dài / ngắn theo voice.</p>${heard ? '' : `<div class="w-hint f-asr" style="margin-top:8px">${farmAsrVoiceLine(lang)}</div>`}</div>
    </div></div>`;
}
/* tab Kịch bản khi có lời nhưng chưa nghe voice: các bước + lời từng bước */
function farmScriptVoicePre(d) {
  const chapters = d.chapters || []; const by = Object.fromEntries((d.narration || []).map((b) => [b.stage, b.text]));
  return `<div class="w-over"><div class="f-script">${chapters.map((c, i) => `<section class="f-chapter"><div class="f-chapter-h">${ic(STAGE_ICON[c.stage] || 'leaf')}<div><b>${i + 1}. ${esc(c.name)}</b><small>${c.caption ? `nhãn: “${esc(c.caption)}”` : ''}</small></div></div>
      <p class="f-plan">${esc(c.plan || '')}</p>${c.script ? `<p class="f-plan f-user-script">${ic('pencil')}<span>${esc(c.script)}</span></p>` : ''}${by[c.stage] ? `<p class="f-plan f-narr-quote">${ic('mic')} ${esc(by[c.stage])}</p>` : ''}</section>`).join('')}</div>
    <div style="display:flex;flex-direction:column;gap:12px"><div class="w-box"><h4>Chưa chia cảnh</h4><p class="w-hint" style="margin:0 0 8px">Có lời thuyết minh: cảnh được chia theo từng câu sau khi tool nghe file voice. Tải voice ở tab <b>Lời thuyết minh</b> rồi bấm <b>Chạy tiếp</b>.</p><button class="btn xs" data-wtab="voice">${ic('mic')}Tab Lời thuyết minh</button></div></div></div>`;
}

/* 1.1.0: app.js gắn nút ngay sau khi xác thực phiên — tải lại trang khi phiên còn hiệu lực thì việc đó xảy ra TRƯỚC khi file
   này chạy (bindWar chưa có) → cả trang Nông trại / Tái chế không bấm được. Đã gắn nút rồi mà chưa có bindWar → tự gắn. */
if (document.getElementById('btnLicense')?.onclick && !W.bound) {
  bindWar();
  if (typeof S !== 'undefined' && ['war', 'recycle', 'warlib'].includes(S.page)) warShowPage(S.page);
}

/* ==================================================================== 1.1.2 KỊCH BẢN CỦA BẠN (dán / kéo thả file) */
const SCRIPT_ACCEPT = '.txt,.docx,.srt,.md,.vtt,text/plain';
function farmScriptForm(st, scope) {
  const s = st.user_script || '';
  const words = narrWords(s);
  const film = scope === 'film';
  return `<div class="w-drop f-drop f-script-drop" data-wscriptdrop="${scope}" tabindex="0" role="button">${ic('upload-cloud')}<b>${s ? 'Thả file khác vào đây để thay' : 'Thả file kịch bản vào đây hoặc bấm để chọn'}</b><small>.txt · .docx (Word) · .srt (phụ đề) — hoặc dán chữ vào ô bên dưới</small></div>
    <label class="w-field" style="margin-top:10px"><span>Kịch bản${st.user_script_name ? ` <em>· từ file ${esc(st.user_script_name)}</em>` : ''}</span><textarea class="input f-script-text" data-wk="user_script" rows="${s ? 10 : 5}" placeholder="vd: Ông Ba ở Ninh Thuận cải tạo 2 ha đất cát trồng nha đam. Ông khoan giếng, lắp tưới nhỏ giọt, trồng nhánh con cách nhau 60 cm. 8 tháng sau cắt lá già, chở về xưởng làm thạch nha đam đóng hũ…">${esc(s)}</textarea></label>
    <div class="w-row" style="margin-top:6px"><span class="w-mut" id="wScriptCount">${s ? `${words} từ · ${s.length.toLocaleString('vi-VN')} ký tự` : 'Chưa có kịch bản — AI tự viết'}</span><span class="w-grow"></span>${s ? `<button type="button" class="btn ghost xs" data-wscriptclear="${scope}">${ic('x')}Xoá kịch bản</button>` : ''}</div>
    ${film ? `<p class="w-hint" style="margin:8px 0 0">${(W.data?.chapters || []).length ? 'Video đã có kịch bản Muse viết. Sửa / thay kịch bản xong, vào tab <b>Kịch bản</b> bấm <b>Viết lại toàn bộ kịch bản</b> để Muse làm lại theo kịch bản này (cảnh đã vẽ sẽ phải vẽ lại).' : 'Bấm <b>Làm video tự động</b> — Muse chia giai đoạn và viết cảnh theo kịch bản này.'}</p>` : ''}`;
}
function farmScriptCount(el) {
  const out = (el.closest('.w-sec') || document).querySelector('#wScriptCount'); if (!out) return;
  const s = el.value || '';
  out.textContent = s.trim() ? `${narrWords(s)} từ · ${s.length.toLocaleString('vi-VN')} ký tự` : 'Chưa có kịch bản — AI tự viết';
}
async function farmScriptSet(text, name, scope) {
  if (scope === 'film') {
    const d = W.data; if (!d) return;
    try { W.data = await api('POST', `${WAPI()}/${d.id}/settings`, { user_script: text, user_script_name: name }); warRenderPane(); } catch (e) { toast(e.message, 'error'); }
    return;
  }
  Object.assign(W.draft, { user_script: text, user_script_name: name }); warSaveDraft();
  const box = $('#wScript'); if (box) { box.innerHTML = farmScriptForm(W.draft, 'new'); hydrateIcons(box); }
  warRenderEst();
}
async function farmScriptLoad(file, scope) {
  if (file.size > 1400000) { toast('File quá lớn — kịch bản chữ chỉ cần vài chục KB. Lưu thành .txt hoặc dán chữ vào ô.', 'warn', 6000); return; }
  try {
    const buf = new Uint8Array(await file.arrayBuffer());
    let bin = ''; for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
    const r = await api('POST', `${WAPI()}/script`, { name: file.name, data: btoa(bin) });
    await farmScriptSet(r.text, r.name, scope);
    toast(`Đã đọc kịch bản ${r.name}: ${r.words} từ${r.chars >= 30000 ? ' (đã cắt ở 30.000 ký tự)' : ''}`, 'success', 5000);
  } catch (e) { toast(e.message, 'error', 7000); }
}

/* ==================================================================== 1.1.2 TIÊU ĐỀ & THUMBNAIL (gói YouTube) */
async function farmYt(patch) {
  const d = W.data; if (!d) return;
  try { W.data = await api('POST', `${WAPI()}/${d.id}/youtube`, patch); warRenderPane(); warRenderRail(); }
  catch (e) { toast(e.message, 'error', 6000); }
}
async function farmYtCopy(what) {
  const y = W.data?.youtube || {}; let text = '';
  if (what === 'all') text = y.full_text || '';
  else if (what === 'description') text = y.description || '';
  else if (what === 'tags') text = (y.tags || []).join(', ');
  else if (what.startsWith('title:')) text = (y.titles || [])[+what.split(':')[1]] || '';
  if (!text) return toast('Chưa có nội dung để sao chép', 'warn');
  try { await navigator.clipboard.writeText(text); toast('Đã sao chép', 'success', 2000); } catch { toast('Không sao chép được — chọn chữ rồi Ctrl+C', 'warn'); }
}
function farmYtMini(d) {
  const y = d.youtube || {}; const th = (y.thumbs || [])[y.thumb_pick || 0];
  if (!(y.titles || []).length && !th) return '';
  const img = th ? ((y.use_text !== false && th.text_url) || th.url) : '';
  return `<div class="w-box f-yt-mini" style="margin-top:14px"><h4>${ic('image')} Tiêu đề & thumbnail</h4><div class="w-row" style="align-items:flex-start;gap:12px">
    ${img ? `<img src="${esc(img)}" alt="thumbnail">` : ''}<div style="min-width:0;flex:1"><b>${esc((y.titles || [])[y.title_pick || 0] || '')}</b>
    <div class="w-row" style="margin-top:8px"><button class="btn xs" data-wtab="youtube">${ic('pencil')}Xem / chọn</button><button class="btn xs ghost" data-wycopy="all">${ic('copy')}Sao chép tiêu đề + mô tả + tags</button></div></div></div></div>`;
}
function farmPaneYoutube(d) {
  const y = d.youtube || {}; const busy = warBusy(d);
  if (!(y.titles || []).length && !(y.thumbs || []).length) {
    return `<div class="w-empty">${ic('image')}<h3>Chưa có tiêu đề + thumbnail</h3><p>Làm video tự động sẽ tự làm sau bước Dựng video. Hoặc bấm ngay: Muse viết 5 tiêu đề hút người xem, mô tả, tags, hashtag và vẽ 3 thumbnail (bản không chữ + bản có chữ to), rồi chấm gợi ý bản đẹp nhất.</p>
      <button class="war-cta sm" data-wrun="youtube" ${busy || !(d.chapters || []).length ? 'disabled' : ''}>${ic('wand')}Làm tiêu đề + thumbnail</button></div>`;
  }
  const pick = y.thumb_pick || 0; const useText = y.use_text !== false; const tp = y.title_pick || 0;
  const thumbs = (y.thumbs || []).map((th, i) => `<div class="f-thumb ${i === pick ? 'on' : ''}">
      <div class="im" style="background-image:url('${esc((useText && th.text_url) || th.url)}')">${th.score != null ? `<span class="w-pill ${th.score >= 7 ? 'ok' : ''}" title="Muse chấm">${warScore(th.score)}/10</span>` : ''}${i === pick ? `<span class="w-pill ok f-pick">${ic('check')}Đang chọn</span>` : ''}</div>
      <div class="cap">${th.note ? `<small class="w-mut" title="${esc(th.note)}">${esc(th.note)}</small>` : ''}
        <label class="w-field"><span>Chữ trên ảnh <em>(sửa xong bấm ra ngoài)</em></span><input class="input" data-wythumbtext="${i}" value="${esc(th.text)}" maxlength="40" placeholder="(không chữ)"></label>
        <div class="w-row" style="margin-top:6px;flex-wrap:wrap"><button class="btn xs ${i === pick ? 'ghost' : 'primary'}" data-wythumbpick="${i}" ${i === pick ? 'disabled' : ''}>${ic('check')}Dùng bản này</button>
          <a class="btn xs ghost" href="${esc(th.url)}" download="thumbnail_${i + 1}.jpg">${ic('download')}Không chữ</a>${th.text_url ? `<a class="btn xs ghost" href="${esc(th.text_url)}" download="thumbnail_${i + 1}_chu.jpg">${ic('download')}Có chữ</a>` : ''}</div></div></div>`).join('');
  const titles = (y.titles || []).map((s, i) => `<div class="f-yt-title ${i === tp ? 'on' : ''}"><button type="button" class="f-yt-radio" data-wytitlepick="${i}" title="Dùng tiêu đề này" aria-label="Dùng tiêu đề ${i + 1}">${i === tp ? ic('check') : ''}</button>
      <input class="input" data-wytitle="${i}" value="${esc(s)}" maxlength="100"><small class="w-mut">${s.length}</small><button type="button" class="btn xs ghost" data-wycopy="title:${i}" title="Sao chép">${ic('copy')}</button></div>`).join('');
  return `<div class="f-yt">
    <div class="w-row" style="margin-bottom:10px;flex-wrap:wrap"><h3 style="margin:0;font-family:var(--head);font-weight:600">Tiêu đề & thumbnail YouTube</h3><span class="w-grow"></span>
      <button class="btn xs primary" data-wycopy="all">${ic('copy')}Sao chép tiêu đề + mô tả + tags</button>
      <button class="btn xs" data-wrun="thumbs" ${busy ? 'disabled' : ''}>${ic('image')}Vẽ lại 3 thumbnail</button>
      <button class="btn xs" data-wrun="youtube" ${busy ? 'disabled' : ''}>${ic('rotate')}Muse làm lại tất cả</button>
      ${y.folder ? `<button class="btn xs ghost" data-wyfolder title="${esc(y.folder)}">${ic('folder-open')}Thư mục thumbnail</button>` : ''}</div>
    <div class="w-box"><div class="w-row"><h4 style="margin:0">Thumbnail <span class="w-mut" style="font-weight:400">· 1280×720, đã lưu vào thư mục video</span></h4><span class="w-grow"></span>
      <label class="w-row" style="gap:8px;font-size:13px"><input type="checkbox" class="switch" data-wyusetext ${useText ? 'checked' : ''}>Bản có chữ to</label></div>
      <div class="f-thumbs">${thumbs || '<p class="w-hint">Chưa có thumbnail — bấm Vẽ lại 3 thumbnail.</p>'}</div></div>
    <div class="w-grid2" style="margin-top:12px;align-items:start">
      <div class="w-box"><h4>5 tiêu đề <span class="w-mut" style="font-weight:400">· bấm vòng tròn để chọn, sửa trực tiếp được</span></h4>${titles}</div>
      <div class="w-box"><div class="w-row"><h4 style="margin:0">Mô tả</h4><span class="w-grow"></span><button class="btn xs ghost" data-wycopy="description">${ic('copy')}</button></div>
        <textarea class="input" data-wy="description" rows="8" style="width:100%;margin-top:6px">${esc(y.description || '')}</textarea>
        <p class="w-hint" style="margin:4px 0 10px">Nút "Sao chép tiêu đề + mô tả + tags" tự thêm mốc chương (0:00 …) và hashtag vào mô tả.</p>
        <div class="w-row"><h4 style="margin:0">Tags</h4><span class="w-grow"></span><button class="btn xs ghost" data-wycopy="tags">${ic('copy')}</button></div>
        <textarea class="input" data-wy="tags" rows="3" style="width:100%;margin-top:6px">${esc((y.tags || []).join(', '))}</textarea>
        <h4 style="margin:10px 0 6px">Hashtag</h4><input class="input" data-wy="hashtags" value="${esc((y.hashtags || []).join(' '))}" style="width:100%"></div>
    </div></div>`;
}
