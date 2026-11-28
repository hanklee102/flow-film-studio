/* Nút dấu trang "Lấy SP → Muse Studio" (1.8.1). Chạy trong Chrome THƯỜNG của người dùng, khi đang xem trang sản phẩm
   Shopee: đọc lại dữ liệu sản phẩm mà chính trang đã tải (bộ nhớ đệm của trình duyệt, không gửi yêu cầu mới tới Shopee),
   nếu không có thì đọc chữ + ảnh đang hiện trên trang; rồi chép vào clipboard để dán vào tool. Không gửi đi đâu khác. */
(async () => {
  const MARK = 'musestudio-shopee';
  const pick = (o, ks) => Object.fromEntries(ks.filter((k) => o && k in o).map((k) => [k, o[k]]));
  const m = location.href.match(/-i\.(\d+)\.(\d+)|\/product\/(\d+)\/(\d+)/);
  const itemId = m ? (m[2] || m[4]) : '';
  let payload = null;
  if (itemId) {
    const u = performance.getEntriesByType('resource').map((e) => e.name).reverse()
      .find((n) => n.includes('/api/v4/pdp/get_pc') && n.includes('item_id=' + itemId));
    if (u) {
      try {
        const r = await fetch(u, { cache: 'only-if-cached', mode: 'same-origin', credentials: 'include' });
        if (r.ok) {
          const j = await r.json(); const d = j && j.data;
          if (d && d.item) {
            const it = pick(d.item, ['item_id', 'shop_id', 'title', 'image', 'brand', 'currency', 'item_rating', 'attributes',
              'description', 'rich_text_description', 'categories', 'price', 'price_min', 'price_max', 'price_min_before_discount',
              'price_max_before_discount', 'show_discount', 'tier_variations', 'models']);
            it.attributes = (it.attributes || []).map((a) => ({ name: a.name, value: a.value }));
            it.models = (it.models || []).map((x) => ({ name: x.name, price: x.price, extinfo: { tier_index: x.extinfo && x.extinfo.tier_index } }));
            if (it.rich_text_description && it.description) delete it.rich_text_description;
            (it.tier_variations || []).forEach((t) => { delete t.properties; delete t.selling_points_tr; delete t.options_tr; });
            payload = { _: MARK, v: 1, kind: 'get_pc', url: location.href.split('?')[0], data: {
              item: it, product_images: pick(d.product_images || {}, ['images', 'video']),
              product_price: pick(d.product_price || {}, ['price', 'price_before_discount', 'discount']),
              product_review: pick(d.product_review || {}, ['rating_star', 'total_rating_count', 'historical_sold', 'global_sold']),
              shop_detailed: pick(d.shop_detailed || {}, ['shopid', 'name', 'is_official_shop']) } };
          }
        }
      } catch (e) { /* bộ nhớ đệm không còn → đọc trên trang */ }
    }
  }
  if (!payload) {
    const title = (document.querySelector('h1') || {}).innerText || document.title.replace(/\s*\|\s*Shopee.*$/i, '');
    const body = document.body.innerText;
    const price = (body.match(/[\d.]+₫(\s*-\s*[\d.]+₫)?/) || [''])[0];
    const di = body.search(/MÔ TẢ SẢN PHẨM/i);
    const desc = di >= 0 ? body.slice(di + 15, di + 6015).split(/ĐÁNH GIÁ SẢN PHẨM/i)[0] : '';
    const imgs = [...new Set([...document.querySelectorAll('img, source')].map((e) => e.currentSrc || e.src || e.srcset || '')
      .map((s) => s.split(' ')[0]).filter((s) => /susercontent\.com\/file\/vn-11134207-/.test(s))
      .map((s) => s.replace(/@resize_w\d+_nl/, '').replace(/_tn(\.webp)?$/, '').replace(/\.webp$/, '')))].slice(0, 12);
    payload = { _: MARK, v: 1, kind: 'page', url: location.href.split('?')[0], title: title.trim(), price, description: desc.trim(), images: imgs };
  }
  const text = JSON.stringify(payload);
  if (window.__musestudioTest) return text;
  const ok = !!(payload.title || (payload.data && payload.data.item && payload.data.item.title));
  const box = document.createElement('div');
  box.style.cssText = 'position:fixed;z-index:2147483647;right:20px;top:20px;width:360px;background:#16161c;color:#fff;font:14px/1.45 Arial,sans-serif;padding:14px 16px;border-radius:12px;box-shadow:0 10px 30px rgba(0,0,0,.4)';
  const name = payload.kind === 'get_pc' ? payload.data.item.title : payload.title;
  let copied = false;
  try { await navigator.clipboard.writeText(text); copied = true; } catch (e) { copied = false; }
  box.innerHTML = '<b style="color:#ee4d2d">Muse Studio</b><div style="margin:6px 0 8px"></div>'
    + '<textarea readonly style="width:100%;height:70px;font-size:11px;border-radius:6px"></textarea>'
    + '<div style="text-align:right;margin-top:6px"><button style="background:#ee4d2d;color:#fff;border:0;border-radius:6px;padding:5px 12px;cursor:pointer">Đóng</button></div>';
  box.children[1].textContent = !ok ? 'Không thấy sản phẩm trên trang này — hãy mở trang chi tiết sản phẩm Shopee rồi bấm lại.'
    : (copied ? 'Đã chép dữ liệu sản phẩm: ' : 'Bấm vào ô dưới, Ctrl+A rồi Ctrl+C để chép: ') + name
      + (payload.kind === 'page' ? ' (đọc trên trang)' : '') + '. Quay lại Muse Studio, dán (Ctrl+V) vào ô link sản phẩm.';
  box.querySelector('textarea').value = ok ? text : '';
  box.querySelector('button').onclick = () => box.remove();
  document.body.appendChild(box);
  if (!copied && ok) box.querySelector('textarea').select();
})();
