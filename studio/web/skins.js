/* Hành Trình Studio 1.3 — giao diện ẢNH NỀN CHÌM.
   Mặc định: BÌNH MINH (chủ tool chọn 16/11/2026). Nút sáng/tối ở thanh trên cùng: Bình Minh (tối) ⇄ Ban Ngày (sáng).
   Đổi tay: mở tool với ?skin=kinh | dienanh | binhminh | thamhiem | bangay (nhớ trong máy) — ?skin=0 về giao diện cũ
   không ảnh nền. Ảnh nền: khung hình từ video Hà Giang làm bằng chính tool (musestudio/web/bg/hg1..6.jpg), đổi ảnh
   từ từ + zoom chậm (tắt chuyển động khi Windows bật "giảm chuyển động"). */
(function () {
  const SKINS = {
    kinh: { first: 1, theme: 'dark' },
    dienanh: { first: 3, theme: 'dark' },
    binhminh: { first: 4, theme: 'dark' },
    thamhiem: { first: 2, theme: 'dark' },
    bangay: { first: 6, theme: 'light' },
  };
  const DEFAULT_SKIN = 'binhminh';
  const LIGHT_SKIN = 'bangay';
  const CAP = ['', 'Biển mây trên cao nguyên đá', 'Sông Nho Quế giữa hẻm Tu Sản', 'Hẻm vực Mã Pí Lèng lúc hoàng hôn',
    'Bình minh trên bản làng', 'Ruộng bậc thang trong sương', 'Mùa cấy trên ruộng nước'];
  const params = new URLSearchParams(location.search);
  const read = (k) => { try { return localStorage.getItem(k); } catch { return null; } };
  const write = (k, v) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } };

  if (params.has('skin')) write('hts.skin', params.get('skin'));
  let skin = read('hts.skin') || params.get('skin') || DEFAULT_SKIN;
  if (!SKINS[skin]) return;                       // "0" / tên lạ → giao diện cũ
  const cfg = SKINS[skin];
  const root = document.documentElement;
  root.dataset.skin = skin;
  if (cfg.theme === 'dark') write('hts.skin.dark', skin);

  // app.js đã gọi applyTheme() theo lựa chọn cũ → đặt lại theo skin (cập nhật luôn biểu tượng nút sáng/tối)
  const setTheme = (t) => { if (typeof applyTheme === 'function') applyTheme(t); else root.dataset.theme = t; };
  setTheme(cfg.theme);

  const order = [cfg.first, ...[1, 2, 3, 4, 5, 6].filter((n) => n !== cfg.first)];
  const bd = document.createElement('div');
  bd.id = 'tvBackdrop';
  bd.setAttribute('aria-hidden', 'true');
  bd.innerHTML = order.map((n, i) => `<i class="sl${i ? '' : ' on'}" style="background-image:url('/static/bg/hg${n}.jpg')"></i>`).join('')
    + '<b class="fx"></b><b class="fx2"></b><b class="grain"></b>';
  const cap = document.createElement('div');
  cap.className = 'sk-cap';
  cap.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21Z"/><circle cx="12" cy="9.5" r="2.5"/></svg>'
    + `<span><b>Hà Giang · Việt Nam</b><em>${CAP[cfg.first]}</em></span>`;

  function mount() {
    document.body.prepend(bd);
    const side = document.querySelector('.war-side');
    (side || document.body).append(cap);
  }
  if (document.body) mount(); else document.addEventListener('DOMContentLoaded', mount);

  // Bấm nút sáng/tối → đổi skin theo: sáng = Ban Ngày, tối = skin tối dùng gần nhất (mặc định Bình Minh)
  new MutationObserver(() => {
    const t = root.dataset.theme === 'light' ? 'light' : 'dark';
    if (SKINS[skin].theme === t) return;
    skin = t === 'light' ? LIGHT_SKIN : (SKINS[read('hts.skin.dark')] ? read('hts.skin.dark') : DEFAULT_SKIN);
    root.dataset.skin = skin;
    write('hts.skin', skin);
  }).observe(root, { attributes: true, attributeFilter: ['data-theme'] });

  if (params.has('still') || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  let k = 0;
  setInterval(() => {
    if (document.hidden) return;                   // cửa sổ thu nhỏ → không đổi ảnh, đỡ tốn máy
    const s = bd.querySelectorAll('.sl');
    s[k].classList.remove('on');
    k = (k + 1) % s.length;
    s[k].classList.add('on');
    const em = cap.querySelector('em');
    if (em) em.textContent = CAP[order[k]];
  }, 11000);
})();
