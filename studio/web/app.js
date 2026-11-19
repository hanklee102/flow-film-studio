/* ==========================================================================
   Flow Film Studio — Frontend SPA Controller (Vietnamese Cinema Studio A–Z)
   ========================================================================== */

(() => {
  "use strict";

  const VIEW_META = {
    films: {
      heading: "Làm Phim Lẻ A–Z",
      subtitle:
        "Quy trình khép kín 5 giai đoạn: Kịch bản & Xưng hô → Nhân vật & Đạo cụ → Khung hình đầu → Clip thoại Veo → Dựng phim hoàn chỉnh",
    },
    series: {
      heading: "Phim Bộ Nhiều Tập",
      subtitle:
        "Dùng chung kho nhân vật & đạo cụ 00_nhan_vat_dao_cu, tự động nối 'Tập trước…' và Cliffhanger cuối tập",
    },
    flow: {
      heading: "Google Flow · Chrome DevTools MCP",
      subtitle:
        "Điều khiển trực tiếp trình duyệt Chrome thật với Google Flow (Imagen + Veo) & trình soi cấu trúc UID trực tiếp",
    },
    settings: {
      heading: "Cài Đặt & Nhật Ký Trực Tiếp",
      subtitle:
        "Cấu hình thông số hệ thống mặc định và theo dõi luồng sự kiện SSE thời gian thực",
    },
  };

  const SELECTOR_LABELS = {
    project_button: "Nút tạo dự án mới (New Project)",
    composer_textarea: "Ô nhập câu lệnh Prompt trên Flow",
    mode_switcher: "Menu chuyển chế độ (Text/Frames/Ingredients)",
    mode_frames: "Nhãn chế độ Frames to Video",
    mode_ingredients: "Nhãn chế độ Ingredients to Video",
    mode_text_to_video: "Nhãn chế độ Text to Video",
    mode_image: "Nhãn chế độ Tạo Hình Ảnh (Imagen)",
    aspect_ratio_selector: "Bộ chọn tỷ lệ khung hình (16:9 / 9:16)",
    file_upload_input: "Nút tải ảnh tham chiếu / khung hình đầu",
    crop_confirm_button: "Nút xác nhận cắt ảnh trên Flow (Crop and Save)",
    clear_attachment_button: "Nút gỡ ảnh đính kèm khỏi Prompt",
    settings_button: "Nút mở cài đặt Model / Thông số Flow",
    veo_audio_model: "Tùy chọn Model Veo có âm thanh (Veo 3 / 3.1)",
    outputs_count_1: "Số lượng đầu ra mỗi lần tạo (1 output)",
    generate_button: "Nút Bắt đầu tạo (Generate)",
    video_result: "CSS tìm thẻ Video kết quả",
    image_result: "CSS tìm thẻ Ảnh kết quả",
    download_button: "Nút Tải xuống trên Flow",
    gemini_prompt_box: "Ô nhập câu lệnh trên Gemini Web",
    gemini_send_button: "Nút Gửi trên Gemini Web",
    gemini_new_chat: "Nút Tạo cuộc trò chuyện mới (New chat)",
    gemini_stop_button: "Nút Dừng tạo phản hồi Gemini",
    gemini_response_container: "CSS vùng chứa phản hồi Gemini",
  };

  const state = {
    activeView: "films",
    settings: {},
    defaultFlowSelectors: {},
    flow: {},
    films: [],
    series: [],
    accounts: [],
    queue: { items: [], counts: {}, state: "idle", running: false, paused: false },
    health: null,
    selectedShotIds: new Set(),
    activeFilmId: null,
    activeFilm: null,
    activeSeriesId: null,
    activeSeries: null,
    logs: [],
    inspectorElements: [],
    sse: null,
    refreshTimer: null,
    healthTimer: null,
    mediaCacheToken: 1,
    shotFilter: "all",
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function readFileAsDataUrl(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("Không đọc được tệp đã chọn."));
      reader.readAsDataURL(file);
    });
  }

  function isEditingInside(containerSelector) {
    const container = $(containerSelector);
    const active = document.activeElement;
    if (!container || !active || active === document.body) return false;
    if (!container.contains(active)) return false;
    return ["INPUT", "TEXTAREA", "SELECT"].includes(active.tagName);
  }

  function mediaUrl(filePath, cacheBust = "") {
    if (!filePath) return "";
    const base = `/api/media?path=${encodeURIComponent(String(filePath))}`;
    return cacheBust ? `${base}&t=${encodeURIComponent(cacheBust)}` : base;
  }

  function showToast(message, variant = "normal") {
    const container = $("#toast-container");
    if (!container) return;
    const item = document.createElement("div");
    item.className = `toast ${
      variant === "error" ? "toast-error" : variant === "gold" ? "toast-gold" : ""
    }`;
    item.textContent = message;
    container.appendChild(item);
    setTimeout(() => {
      item.remove();
    }, 4200);
  }

  async function api(url, options = {}) {
    const opts = {
      method: options.method || "GET",
      headers: { ...(options.headers || {}) },
    };
    if (options.body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(options.body);
    }
    const resp = await fetch(url, opts);
    let data = null;
    const ctype = resp.headers.get("content-type") || "";
    if (ctype.includes("application/json")) {
      data = await resp.json();
    } else {
      const txt = await resp.text();
      data = { raw: txt };
    }
    if (!resp.ok) {
      const err = new Error((data && data.error) || `HTTP ${resp.status}`);
      err.status = resp.status;
      err.payload = data;
      throw err;
    }
    return data;
  }

  // ------------------------------------------------------------------------
  // Navigation & Global Header
  // ------------------------------------------------------------------------

  function switchView(viewName) {
    if (!VIEW_META[viewName]) return;
    state.activeView = viewName;
    $$(".nav-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.nav === viewName);
    });
    $$(".studio-view").forEach((sec) => {
      const match = sec.dataset.view === viewName;
      sec.classList.toggle("active", match);
      sec.classList.toggle("hidden", !match);
    });
    const meta = VIEW_META[viewName];
    $("#topbar-heading").textContent = meta.heading;
    $("#topbar-subtitle").textContent = meta.subtitle;
  }

  function statusBadgeClass(st) {
    const s = String(st || "idle").toLowerCase();
    if (s === "completed" || s === "ready" || s === "done") return "badge-emerald";
    if (s === "running") return "badge-jade";
    if (s === "error" || s === "failed") return "badge-danger";
    if (s === "stopped") return "badge-gold";
    return "badge-outline";
  }

  function statusLabelVi(st) {
    const map = {
      idle: "Sẵn sàng",
      pending: "Chờ xử lý",
      queued: "Đang chờ",
      paused: "Tạm dừng",
      waiting_network: "Chờ mạng",
      running: "Đang chạy...",
      ready: "Đã chuẩn bị",
      completed: "Hoàn thành",
      stopped: "Đã tạm dừng",
      error: "Gặp lỗi",
    };
    const key = String(st || "idle").toLowerCase();
    return map[key] || st;
  }

  // ------------------------------------------------------------------------
  // Bootstrap & Periodic Sync
  // ------------------------------------------------------------------------

  async function loadInitialState() {
    try {
      const data = await api("/api/state");
      state.settings = data.settings || {};
      state.defaultFlowSelectors = data.default_flow_selectors || {};
      state.flow = data.flow || {};
      state.films = Array.isArray(data.films) ? data.films : [];
      state.series = Array.isArray(data.series) ? data.series : [];
      state.accounts = Array.isArray(data.accounts) ? data.accounts : [];
      state.queue = data.queue || { items: [], counts: {}, state: "idle", running: false, paused: false };
      state.health = data.health || null;
      state.logs = Array.isArray(data.logs) ? data.logs : [];

      syncSettingsUI();
      syncFlowStatusUI();
      renderSystemHealth();
      renderQueuePanel();
      renderAccountsPanel();
      renderFilmsList();
      renderSeriesList();
      renderLogsConsole();

      if (!state.activeFilmId && state.films.length > 0) {
        await selectFilm(state.films[0].id, false);
      } else if (state.activeFilmId) {
        await selectFilm(state.activeFilmId, false);
      }

      if (!state.activeSeriesId && state.series.length > 0) {
        await selectSeries(state.series[0].id, false);
      } else if (state.activeSeriesId) {
        await selectSeries(state.activeSeriesId, false);
      }
    } catch (err) {
      showToast(`Không tải được trạng thái Studio: ${err.message}`, "error");
    }
  }

  function scheduleDetailRefresh(target = "both") {
    if (state.refreshTimer) return;
    state.refreshTimer = setTimeout(async () => {
      state.refreshTimer = null;
      try {
        if ((target === "film" || target === "both") && state.activeFilmId) {
          const f = await api(`/api/films/${state.activeFilmId}`);
          state.activeFilm = f;
          renderActiveFilm({ fromBackground: true });
        }
        if ((target === "series" || target === "both") && state.activeSeriesId) {
          const s = await api(`/api/series/${state.activeSeriesId}`);
          state.activeSeries = s;
          renderActiveSeries({ fromBackground: true });
        }
        const [films, seriesList] = await Promise.all([
          api("/api/films"),
          api("/api/series"),
        ]);
        state.films = Array.isArray(films) ? films : [];
        state.series = Array.isArray(seriesList) ? seriesList : [];
        renderFilmsList();
        renderSeriesList();
      } catch (_e) {
        // Ignore transient refresh errors
      }
    }, 380);
  }

  // ------------------------------------------------------------------------
  // SSE Event Stream
  // ------------------------------------------------------------------------

  function connectSSE() {
    if (state.sse) {
      state.sse.close();
    }
    const dot = $("#sse-dot");
    const label = $("#sse-label");
    const es = new EventSource("/api/events");
    state.sse = es;

    es.onopen = () => {
      dot.className = "status-dot connected";
      label.textContent = "Luồng trực tiếp SSE: Đang hoạt động";
    };

    es.onerror = () => {
      dot.className = "status-dot error";
      label.textContent = "Mất kết nối SSE — đang tự nối lại...";
    };

    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        handleRealtimeEvent(msg);
      } catch (_err) {
        // Ignore malformed frame
      }
    };
  }

  function handleRealtimeEvent(msg) {
    const type = msg.type || "";
    const payload = msg.payload || {};

    if (type === "log") {
      appendLogItem(payload);
      return;
    }

    if (type === "logs_cleared") {
      state.logs = [];
      renderLogsConsole();
      return;
    }

    if (type === "flow_status") {
      state.flow = payload;
      syncFlowStatusUI();
      return;
    }

    if (type === "queue_updated") {
      state.queue = payload;
      renderQueuePanel();
      scheduleDetailRefresh("both");
      return;
    }

    if (type === "health_updated") {
      state.health = payload;
      renderSystemHealth();
      return;
    }

    if (type === "settings_updated" && payload.settings) {
      state.settings = payload.settings;
      syncSettingsUI();
      return;
    }

    if (type.startsWith("film_") || type === "shot_updated") {
      if (type === "shot_updated" || type === "film_completed" || type === "film_stage_done") {
        state.mediaCacheToken += 1;
      }
      const fid = Number(payload.film_id || (payload.film && payload.film.id) || 0);
      if (payload.film && fid === Number(state.activeFilmId)) {
        state.activeFilm = payload.film;
        renderActiveFilm({ fromBackground: true });
      } else {
        scheduleDetailRefresh("both");
      }
      if (type === "film_completed") {
        showToast("🎉 Đã hoàn tất bước sản xuất phim!", "gold");
        scheduleDetailRefresh("both");
      } else if (type === "film_error") {
        showToast(`Lỗi sản xuất phim: ${payload.error || ""}`, "error");
        scheduleDetailRefresh("both");
      }
      return;
    }

    if (type.startsWith("series_")) {
      if (type === "series_completed" || type === "series_episode_done") {
        state.mediaCacheToken += 1;
      }
      const sid = Number(payload.series_id || (payload.series && payload.series.id) || 0);
      if (payload.series && sid === Number(state.activeSeriesId)) {
        state.activeSeries = payload.series;
        renderActiveSeries({ fromBackground: true });
      } else {
        scheduleDetailRefresh("series");
      }
      if (type === "series_completed") {
        showToast("🏮 Đã hoàn tất sản xuất Phim Bộ Nhiều Tập!", "gold");
        scheduleDetailRefresh("both");
      } else if (type === "series_error") {
        showToast(`Lỗi Phim Bộ: ${payload.error || ""}`, "error");
        scheduleDetailRefresh("series");
      }
    }
  }

  // ------------------------------------------------------------------------
  // VIEW 1: LÀM PHIM LẺ A–Z
  // ------------------------------------------------------------------------

  function renderFilmsList() {
    const wrap = $("#films-list");
    if (!state.films.length) {
      wrap.innerHTML = `<div class="empty-hint">Chưa có phim lẻ nào. Hãy tạo dự án đầu tiên bên dưới!</div>`;
      return;
    }
    wrap.innerHTML = state.films
      .map((f) => {
        const active = Number(f.id) === Number(state.activeFilmId) ? "active" : "";
        const cfg = f.settings || {};
        const ratio = cfg.aspect_ratio || "16:9";
        const mins = cfg.minutes || 1;
        return `
          <div class="entity-item ${active}" data-film-item="${f.id}">
            <div>
              <div class="entity-item-title">${esc(f.name)}</div>
              <div class="entity-item-sub">${esc(ratio)} · ${esc(mins)} phút · ${f.shot_count || 0} cảnh</div>
            </div>
            <span class="badge ${statusBadgeClass(f.status)}">${esc(statusLabelVi(f.status))}</span>
          </div>
        `;
      })
      .join("");

    wrap.querySelectorAll("[data-film-item]").forEach((el) => {
      el.addEventListener("click", () => {
        selectFilm(Number(el.dataset.filmItem), true);
      });
    });
  }

  async function selectFilm(filmId, switchTab = false) {
    try {
      if (Number(state.activeFilmId) !== Number(filmId)) {
        state.selectedShotIds.clear();
      }
      const detail = await api(`/api/films/${filmId}`);
      state.activeFilmId = detail.id;
      state.activeFilm = detail;
      renderFilmsList();
      renderActiveFilm();
      if (switchTab) switchView("films");
    } catch (err) {
      showToast(`Không mở được phim #${filmId}: ${err.message}`, "error");
    }
  }

  function updateFilmLiveChrome(f) {
    const cfg = f.settings || {};
    const running = Boolean(f.is_running || f.status === "running");
    const shots = Array.isArray(f.shots) ? f.shots : [];
    const refs = Array.isArray(f.refs) ? f.refs : [];

    const stBadge = $("#active-film-status");
    stBadge.className = `badge ${statusBadgeClass(f.status)}`;
    stBadge.textContent = statusLabelVi(f.status);

    const accentLabel =
      cfg.accent === "bac"
        ? "Giọng Bắc"
        : cfg.accent === "trung"
        ? "Giọng Trung (Huế)"
        : "Giọng Nam";
    const resLabel = cfg.resolution || "720p";
    $("#active-film-meta").textContent = `${cfg.aspect_ratio || "16:9"} · ${resLabel} · ${accentLabel} · ${Number(
      cfg.drama_speed || 1.05
    ).toFixed(2)}x${cfg.cold_open !== false ? " · ⚡ Hook 3s" : ""}${
      cfg.burn_subtitles ? " · Phụ đề" : ""
    }${cfg.tight_cut ? " · Tight Cut" : ""}`;

    $("#btn-film-run-all").disabled = running;
    $("#btn-film-stop").classList.toggle("hidden", !running);
    const openBtn = $("#btn-film-open-folder");
    if (openBtn) openBtn.disabled = !f.output_dir && !f.final_video_path;

    const doneMap = {
      script: shots.length > 0,
      refs: refs.length > 0 && refs.every((r) => Boolean(r.image_path)),
      frames: shots.length > 0 && shots.every((s) => Boolean(s.frame_path)),
      clips: shots.length > 0 && shots.every((s) => Boolean(s.clip_path)),
      render: Boolean(f.has_video || f.final_video_path),
    };
    const activeStep = running ? String(f.step || "") : "";
    $$("#film-pipeline-stepper .stage-step").forEach((btn) => {
      const st = btn.dataset.step;
      btn.classList.toggle("done", Boolean(doneMap[st]));
      btn.classList.toggle("active", activeStep === st);
      btn.disabled = running;
    });

    const pct = Math.max(0, Math.min(100, Math.round(Number(f.progress || 0))));
    const strip = $("#film-progress-strip");
    if (strip) {
      strip.classList.toggle("hidden", !running && pct === 0);
      $("#film-progress-bar").style.width = `${running ? Math.max(4, pct) : pct}%`;
      $("#film-progress-pct").textContent = `${pct}%`;
    }
  }

  function renderActiveFilm(options = {}) {
    const f = state.activeFilm;
    if (!f) {
      $("#film-empty-state").classList.remove("hidden");
      $("#film-workspace").classList.add("hidden");
      return;
    }
    $("#film-empty-state").classList.add("hidden");
    $("#film-workspace").classList.remove("hidden");

    const cfg = f.settings || {};
    const bible = f.bible || {};
    const shots = Array.isArray(f.shots) ? f.shots : [];
    const refs = Array.isArray(f.refs) ? f.refs : [];

    updateFilmLiveChrome(f);

    if (options.fromBackground && isEditingInside("#film-workspace")) {
      return;
    }

    // Episode banner if linked to a Series
    const epBanner = $("#film-series-banner");
    if (f.series_id) {
      epBanner.classList.remove("hidden");
      $("#film-episode-badge").textContent = `Tập ${f.episode_num || 1}`;
      $("#film-series-banner-text").textContent = `Thuộc Phim Bộ #${f.series_id} — Dùng chung kho nhân vật & xưng hô xuyên suốt`;
      $("#btn-back-to-series").onclick = () => {
        selectSeries(Number(f.series_id), true);
      };
    } else {
      epBanner.classList.add("hidden");
    }

    $("#active-film-title").textContent = f.name || "Dự án Phim";
    $("#active-film-idea").textContent = f.idea || cfg.idea || bible.logline || "";

    // Sync Edit Settings Drawer
    $("#edit-film-minutes").value = cfg.minutes || 1.0;
    $("#edit-film-ratio").value = cfg.aspect_ratio || "16:9";
    $("#edit-film-accent").value = cfg.accent || "nam";
    $("#edit-film-bgm").value = cfg.bgm_mood || "warm";
    $("#edit-film-style").value = cfg.visual_style || cfg.style || "";
    $("#edit-film-resolution").value = cfg.resolution || "720p";
    const spd = Number(cfg.drama_speed || 1.05);
    $("#edit-film-speed").value = spd;
    $("#edit-film-speed-label").textContent = `${spd.toFixed(2)}x`;
    $("#edit-film-cold-open").checked = cfg.cold_open !== false;
    $("#edit-film-burn-subtitles").checked = Boolean(cfg.burn_subtitles);
    $("#edit-film-tight-cut").checked = Boolean(cfg.tight_cut);
    const editQcEl = $("#edit-film-speech-qc");
    if (editQcEl) editQcEl.checked = cfg.speech_qc_enabled !== false;
    const editParEl = $("#edit-film-parallel-workers");
    if (editParEl) editParEl.value = String(cfg.parallel_workers || 2);

    // Master Video & Downloads
    const mp4Link = $("#link-download-mp4");
    const srtLink = $("#link-download-srt");
    const videoWrap = $("#film-master-video-wrap");
    const videoEl = $("#film-master-video");
    const cacheTag = `${f.updated_at || "v"}_${state.mediaCacheToken}`;

    if (f.has_video) {
      const vUrl = `/api/films/${f.id}/video?t=${encodeURIComponent(cacheTag)}`;
      mp4Link.href = `/api/films/${f.id}/video`;
      mp4Link.classList.remove("disabled");
      videoWrap.classList.remove("hidden");
      if (videoEl.dataset.loadedSrc !== vUrl) {
        videoEl.src = vUrl;
        videoEl.dataset.loadedSrc = vUrl;
      }
      $("#film-master-status-text").textContent =
        "Phim thành phẩm đã dựng xong! Xem trực tiếp bên dưới hoặc tải MP4 / phụ đề .SRT.";
    } else {
      mp4Link.href = "#";
      mp4Link.classList.add("disabled");
      videoWrap.classList.add("hidden");
      videoEl.removeAttribute("src");
      videoEl.dataset.loadedSrc = "";
      $("#film-master-status-text").textContent =
        f.error
          ? `Lỗi gần nhất: ${f.error}`
          : "Chạy trọn gói A–Z hoặc bấm Bước 5 (Dựng phim) để xuất bản MP4 & phụ đề .SRT.";
    }

    if (f.has_srt) {
      srtLink.href = `/api/films/${f.id}/srt`;
      srtLink.classList.remove("disabled");
    } else {
      srtLink.href = "#";
      srtLink.classList.add("disabled");
    }

    // Cast & Props
    renderCastAndPropsGrid(
      $("#film-cast-grid"),
      bible.characters || f.cast || [],
      bible.props || [],
      refs,
      async (itemId, patch) => {
        const updated = await api(`/api/films/${f.id}/characters/${encodeURIComponent(itemId)}`, {
          method: "PUT",
          body: patch,
        });
        state.activeFilm = updated;
        renderActiveFilm();
        showToast("Đã cập nhật hồ sơ nhân vật / đạo cụ & đồng bộ prompt!");
      },
      async (itemId, filename, dataUrl) => {
        const updated = await api(`/api/films/${f.id}/upload-ref`, {
          method: "POST",
          body: { ref_id: itemId, filename, data_base64: dataUrl },
        });
        state.mediaCacheToken += 1;
        state.activeFilm = updated;
        renderActiveFilm();
        showToast("Đã tải lên ảnh tham chiếu riêng!");
      }
    );

    // Pronoun Matrix
    renderPronounTable($("#film-pronoun-table-wrap"), bible.address_table || f.address_table || []);

    // Overview & Director Lint
    renderFilmOverview($("#film-overview-content"), f, bible);

    // Storyboard Grid
    renderStoryboard(f, shots);
  }

  function renderCastAndPropsGrid(container, characters, props, refs, onSaveItem, onUploadRef) {
    const refMap = {};
    (refs || []).forEach((r) => {
      if (r && r.id) refMap[String(r.id)] = r;
      if (r && r.name) refMap[String(r.name).toLowerCase()] = r;
    });

    const cards = [];

    (characters || []).forEach((ch) => {
      const cid = ch.id || ch.name;
      const ref = refMap[String(cid)] || refMap[String(ch.name || "").toLowerCase()] || {};
      const imgPath = ref.image_path || ch.image_path || "";
      const voice = ch.voice_brief || `${ch.accent || ""} · ${ch.voice_timbre || ch.timbre || "rõ nét"}`;
      cards.push(`
        <div class="cast-card" data-char-card="${esc(cid)}">
          <div class="cast-thumb">
            ${
              imgPath
                ? `<img src="${esc(mediaUrl(imgPath, state.mediaCacheToken))}" alt="${esc(ch.name)}" loading="lazy" />`
                : `<div class="media-placeholder">👤 Chưa tạo ảnh tham chiếu<br/><small>${esc(ch.name)}</small></div>`
            }
          </div>
          <div class="cast-body">
            <div class="cast-head">
              <strong>${esc(ch.name)}</strong>
              <span class="badge badge-jade">${esc(ch.gender === "female" ? "Nữ" : "Nam")} · ${esc(
                ch.age || 25
              )}t</span>
            </div>
            <div class="badge badge-gold" title="Khóa giọng tương phản âm sắc">🎙 ${esc(voice)}</div>
            <input type="text" class="char-edit-appearance" value="${esc(
              ch.appearance || ""
            )}" placeholder="Ngoại hình khuôn mặt, kiểu tóc..." />
            <input type="text" class="char-edit-wardrobe" value="${esc(
              ch.wardrobe || ""
            )}" placeholder="Trang phục cố định..." />
            <div class="cast-actions">
              <button type="button" class="btn btn-emerald-outline btn-xs btn-save-char" data-cid="${esc(cid)}">
                💾 Lưu Nhân Vật
              </button>
              <input type="file" class="ref-file-input hidden" accept="image/*" />
              <button type="button" class="btn btn-gold-outline btn-xs btn-upload-ref" data-cid="${esc(cid)}">
                📤 Tải ảnh
              </button>
            </div>
          </div>
        </div>
      `);
    });

    (props || []).forEach((pr) => {
      const pid = pr.id || pr.name;
      const ref = refMap[String(pid)] || refMap[String(pr.name || "").toLowerCase()] || {};
      const imgPath = ref.image_path || pr.image_path || "";
      cards.push(`
        <div class="cast-card" data-char-card="${esc(pid)}">
          <div class="cast-thumb">
            ${
              imgPath
                ? `<img src="${esc(mediaUrl(imgPath, state.mediaCacheToken))}" alt="${esc(pr.name)}" loading="lazy" />`
                : `<div class="media-placeholder">🗡 Đạo cụ chuẩn<br/><small>${esc(pr.name)}</small></div>`
            }
          </div>
          <div class="cast-body">
            <div class="cast-head">
              <strong>${esc(pr.name)}</strong>
              <span class="badge badge-outline">Đạo cụ</span>
            </div>
            <textarea rows="2" class="prop-edit-desc" placeholder="Mô tả chi tiết đạo cụ...">${esc(
              pr.description || ""
            )}</textarea>
            <div class="cast-actions">
              <button type="button" class="btn btn-emerald-outline btn-xs btn-save-prop" data-cid="${esc(pid)}">
                💾 Lưu Đạo Cụ
              </button>
              <input type="file" class="ref-file-input hidden" accept="image/*" />
              <button type="button" class="btn btn-gold-outline btn-xs btn-upload-ref" data-cid="${esc(pid)}">
                📤 Tải ảnh
              </button>
            </div>
          </div>
        </div>
      `);
    });

    if (!cards.length) {
      container.innerHTML = `<div class="empty-hint">Chưa có danh sách nhân vật & đạo cụ. Hãy chạy Bước 1 (Kịch bản & Xưng hô).</div>`;
      return;
    }

    container.innerHTML = cards.join("");

    container.querySelectorAll(".btn-save-char").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const card = btn.closest(".cast-card");
        try {
          await onSaveItem(btn.dataset.cid, {
            appearance: card.querySelector(".char-edit-appearance").value,
            wardrobe: card.querySelector(".char-edit-wardrobe").value,
          });
        } catch (err) {
          showToast(`Lỗi lưu nhân vật: ${err.message}`, "error");
        }
      });
    });

    container.querySelectorAll(".btn-save-prop").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const card = btn.closest(".cast-card");
        try {
          await onSaveItem(btn.dataset.cid, {
            description: card.querySelector(".prop-edit-desc").value,
          });
        } catch (err) {
          showToast(`Lỗi lưu đạo cụ: ${err.message}`, "error");
        }
      });
    });

    container.querySelectorAll(".btn-upload-ref").forEach((btn) => {
      const card = btn.closest(".cast-card");
      const fileInput = card ? card.querySelector(".ref-file-input") : null;
      if (!fileInput || !onUploadRef) return;
      btn.addEventListener("click", () => {
        fileInput.click();
      });
      fileInput.addEventListener("change", async () => {
        const file = fileInput.files && fileInput.files[0];
        if (!file) return;
        try {
          const dataUrl = await readFileAsDataUrl(file);
          await onUploadRef(btn.dataset.cid, file.name, dataUrl);
        } catch (err) {
          showToast(`Lỗi tải ảnh tham chiếu: ${err.message}`, "error");
        } finally {
          fileInput.value = "";
        }
      });
    });
  }

  function renderPronounTable(container, addressTable) {
    if (!Array.isArray(addressTable) || !addressTable.length) {
      container.innerHTML = `<div class="empty-hint">Chưa có dữ liệu Bảng xưng hô khóa cứng.</div>`;
      return;
    }
    const rows = addressTable
      .map(
        (r) => `
        <tr>
          <td><strong>${esc(r.from)}</strong></td>
          <td><strong>${esc(r.to)}</strong></td>
          <td><span class="badge badge-emerald">${esc(r.self)}</span></td>
          <td><span class="badge badge-jade">${esc(r.other)}</span></td>
          <td>Từ cảnh ${esc(r.from_scene || 1)}</td>
        </tr>
      `
      )
      .join("");

    container.innerHTML = `
      <table class="studio-table">
        <thead>
          <tr>
            <th>Người nói (From)</th>
            <th>Người nghe (To)</th>
            <th>Tự xưng (Self)</th>
            <th>Gọi đối phương (Other)</th>
            <th>Hiệu lực</th>
          </tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
    `;
  }

  function renderFilmOverview(container, film, bible) {
    const lint = bible.lint_report || {};
    const issues = Array.isArray(lint.issues) ? lint.issues : [];
    const budget = fBudgetText(film.budget || bible.budget);

    container.innerHTML = `
      <div class="form-group">
        <label>Logline & Câu hỏi kịch tính trung tâm</label>
        <div class="hook-callout">
          <div><strong>Logline:</strong> ${esc(bible.logline || film.idea || "Chưa sinh kịch bản")}</div>
          ${
            bible.central_question
              ? `<div style="margin-top:4px;"><strong>Câu hỏi trung tâm:</strong> ${esc(bible.central_question)}</div>`
              : ""
          }
          <div style="margin-top:4px;"><strong>Ngân sách cảnh 8s:</strong> ${esc(budget)} · <strong>Cảnh Cold Open Hook 3s:</strong> Shot #${esc(
            bible.hook_shot_num || "Tự động"
          )}</div>
        </div>
      </div>
      <div>
        <strong style="color:#6EE7B7;">Kiểm duyệt Đạo diễn & Bảng xưng hô (${issues.length} lưu ý):</strong>
        ${
          issues.length
            ? `<ul style="margin:8px 0 0;padding-left:18px;color:#FDE68A;">${issues
                .map((it) => `<li>${esc(it.message || JSON.stringify(it))}</li>`)
                .join("")}</ul>`
            : `<p class="subtext">✓ Toàn bộ cảnh đạt chuẩn mở đầu toàn cảnh, có nhịp phản ứng, giữ trục 180° và đúng 100% đại từ xưng hô.</p>`
        }
      </div>
    `;
  }

  function fBudgetText(b) {
    if (!b) return "Tự động theo thời lượng";
    return `${b.shot_count || 0} shot · ${b.scene_count || 0} phân cảnh · tối đa ${
      b.max_characters || 3
    } nhân vật`;
  }

  function formatSidesBadges(sides) {
    const entries = Object.entries(sides || {});
    if (!entries.length) {
      return `<span>◀ Trục 180° tự động</span><span>Cân bằng khung hình ▶</span>`;
    }
    const lefts = entries.filter(([, pos]) => pos === "left").map(([n]) => n);
    const rights = entries.filter(([, pos]) => pos === "right").map(([n]) => n);
    const centers = entries.filter(([, pos]) => pos === "center").map(([n]) => n);
    return `
      <span>◀ Trái: <strong>${esc(lefts.join(", ") || "—")}</strong></span>
      ${centers.length ? `<span>Giữa: ${esc(centers.join(", "))}</span>` : ""}
      <span>Phải: <strong>${esc(rights.join(", ") || "—")}</strong> ▶</span>
    `;
  }

  function formatShotLinesForTextarea(shot) {
    if (Array.isArray(shot.lines) && shot.lines.length) {
      return shot.lines
        .map((ln) => `${ln.speaker ? ln.speaker + ": " : ""}${ln.text || ""}`)
        .join("\n");
    }
    return shot.dialogue_text || "";
  }

  function matchesShotFilter(sh, filterMode) {
    if (filterMode === "no_frame") return !sh.frame_path;
    if (filterMode === "no_clip") return !sh.clip_path;
    if (filterMode === "has_dialogue") {
      return (Array.isArray(sh.lines) && sh.lines.length > 0) || Boolean((sh.dialogue_text || "").trim());
    }
    return true;
  }

  function updateBatchBar(shots = []) {
    const validIds = new Set(shots.map((s) => Number(s.id)));
    Array.from(state.selectedShotIds).forEach((id) => {
      if (!validIds.has(Number(id))) state.selectedShotIds.delete(id);
    });
    const count = state.selectedShotIds.size;
    const countEl = $("#batch-selected-count");
    if (countEl) countEl.textContent = `Đã chọn: ${count}`;
    const allBox = $("#batch-select-all-shots");
    if (allBox) {
      allBox.checked = shots.length > 0 && count === shots.length;
    }
    const aiBtn = $("#btn-batch-ai-rewrite");
    const regenBtn = $("#btn-batch-regen");
    if (aiBtn) aiBtn.disabled = count === 0;
    if (regenBtn) regenBtn.disabled = count === 0;
  }

  function renderStoryboard(film, shots) {
    const grid = $("#film-storyboard-grid");
    const countBadge = $("#film-shots-count-badge");
    const filterMode = state.shotFilter || "all";

    $$("#film-shot-filters .pill-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.shotFilter === filterMode);
    });

    if (!shots.length) {
      updateBatchBar([]);
      if (countBadge) countBadge.textContent = "0 cảnh quay";
      grid.innerHTML = `<div class="empty-hint">Chưa có cảnh quay nào. Hãy bấm "⚡ Sản Xuất Trọn Gói A–Z" để khởi tạo phân cảnh!</div>`;
      return;
    }

    const filteredShots = shots.filter((sh) => matchesShotFilter(sh, filterMode));
    if (countBadge) {
      countBadge.textContent =
        filterMode === "all"
          ? `${shots.length} cảnh quay`
          : `${filteredShots.length}/${shots.length} cảnh`;
    }

    if (!filteredShots.length) {
      updateBatchBar(shots);
      grid.innerHTML = `<div class="empty-hint">Không có cảnh nào khớp bộ lọc hiện tại.</div>`;
      return;
    }

    const cacheKey = `${film.updated_at || "v"}_${state.mediaCacheToken}`;
    grid.innerHTML = filteredShots
      .map((sh) => {
        const shotNo = sh.shot_num || (sh.idx ?? 0) + 1;
        const isHook = Boolean(sh.is_hook);
        const isSelected = state.selectedShotIds.has(Number(sh.id));
        const frameUrl = sh.frame_path ? mediaUrl(sh.frame_path, `${cacheKey}_${sh.updated_at || ""}`) : "";
        const clipUrl = sh.clip_path ? mediaUrl(sh.clip_path, `${cacheKey}_${sh.updated_at || ""}`) : "";
        const dlg = formatShotLinesForTextarea(sh);
        const promptVal = sh.clip_prompt || sh.veo_prompt || sh.frame_prompt || sh.action || "";
        const qc = sh.qc && typeof sh.qc === "object" ? sh.qc : null;
        const qcScore = qc ? Math.round(Number(qc.qa_score ?? 0)) : null;
        const qcClass = !qc ? "" : qc.passed ? "qc-pass" : qcScore >= 60 ? "qc-warn" : "qc-fail";
        const qcTitle = qc
          ? `QC: ${qc.passed ? "Đạt" : "Cần kiểm tra"} (${qc.reason || ""})${
              qc.transcript ? " · Thoại: " + qc.transcript : ""
            }`
          : "";

        return `
          <article class="shot-card ${isHook ? "is-hook" : ""}" data-shot-id="${sh.id}">
            <div class="shot-badges">
              <input type="checkbox" class="shot-batch-check" data-sid="${sh.id}" title="Chọn cảnh để xử lý hàng loạt" ${
                isSelected ? "checked" : ""
              } />
              <span class="badge badge-emerald">Shot #${shotNo} · Cảnh ${esc(sh.scene_num || 1)}</span>
              <span class="badge badge-jade">🎥 ${esc(sh.camera || "gentle pan")}</span>
              <span class="badge ${statusBadgeClass(sh.status)}">${esc(statusLabelVi(sh.status))}</span>
              ${qc ? `<span class="qc-badge ${qcClass}" title="${esc(qcTitle)}">🎙 QC ${qcScore}đ</span>` : ""}
              ${isHook ? `<span class="badge badge-gold">⚡ Hook 3s</span>` : ""}
            </div>

            <div class="axis-strip" title="Khóa trục 180 độ Trái / Phải">
              ${formatSidesBadges(sh.sides)}
            </div>

            <div class="shot-media-grid">
              <div class="shot-media-slot">
                ${
                  frameUrl
                    ? `<img src="${esc(frameUrl)}" alt="Shot ${shotNo} Opening Frame" loading="lazy" />`
                    : `<div class="media-placeholder">🖼 Khung hình đầu<br/><small>Chưa sinh</small></div>`
                }
              </div>
              <div class="shot-media-slot">
                ${
                  clipUrl
                    ? `<video src="${esc(clipUrl)}" controls preload="metadata"></video>`
                    : `<div class="media-placeholder">🎬 Clip Veo 8s<br/><small>Chưa quay</small></div>`
                }
              </div>
            </div>

            <div class="form-group" style="margin-bottom:6px;">
              <label>Lời thoại tiếng Việt (Speaker: câu thoại)</label>
              <textarea rows="2" class="shot-input-dialogue" placeholder="Không thoại (nhịp phản ứng / hành động)">${esc(
                dlg
              )}</textarea>
            </div>

            <div class="form-group" style="margin-bottom:6px;">
              <label>Hành động & Prompt Veo / Khung hình</label>
              <textarea rows="2" class="shot-input-prompt" data-orig-prompt="${esc(promptVal)}">${esc(
                promptVal
              )}</textarea>
            </div>

            <div class="shot-actions">
              <button type="button" class="btn btn-ghost btn-xs btn-shot-save" data-sid="${sh.id}">
                💾 Lưu Cảnh
              </button>
              <div style="display:flex;gap:5px;">
                <button type="button" class="btn btn-emerald-outline btn-xs btn-shot-regen-frame" data-sid="${sh.id}">
                  🖼 Vẽ lại Ảnh
                </button>
                <button type="button" class="btn btn-gold-outline btn-xs btn-shot-regen-clip" data-sid="${sh.id}">
                  🎬 Quay lại Veo
                </button>
              </div>
            </div>
          </article>
        `;
      })
      .join("");

    const collectPatch = (card, regenerate = null) => {
      const dlgEl = card.querySelector(".shot-input-dialogue");
      const promptEl = card.querySelector(".shot-input-prompt");
      const patch = {
        dialogue_text: dlgEl ? dlgEl.value : "",
      };
      if (promptEl && promptEl.value !== (promptEl.dataset.origPrompt ?? "")) {
        patch.clip_prompt = promptEl.value;
      }
      if (regenerate) patch.regenerate = regenerate;
      return patch;
    };

    grid.querySelectorAll(".btn-shot-save").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const card = btn.closest(".shot-card");
        try {
          const res = await api(`/api/films/${film.id}/shots/${btn.dataset.sid}`, {
            method: "PUT",
            body: collectPatch(card),
          });
          if (res.film) {
            state.activeFilm = res.film;
            renderActiveFilm();
          }
          if (res.lint_warnings && res.lint_warnings.length) {
            showToast(`Lưu cảnh kèm cảnh báo xưng hô: ${res.lint_warnings[0].message}`, "gold");
          } else {
            showToast("Đã lưu lời thoại & prompt cảnh quay!");
          }
        } catch (err) {
          showToast(`Lỗi lưu cảnh: ${err.message}`, "error");
        }
      });
    });

    grid.querySelectorAll(".btn-shot-regen-frame").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const card = btn.closest(".shot-card");
        try {
          state.mediaCacheToken += 1;
          await api(`/api/films/${film.id}/shots/${btn.dataset.sid}`, {
            method: "PUT",
            body: collectPatch(card, "frame"),
          });
          showToast("Đang vẽ lại khung hình đầu cho cảnh này...", "gold");
          scheduleDetailRefresh("film");
        } catch (err) {
          showToast(`Lỗi tạo lại ảnh: ${err.message}`, "error");
        }
      });
    });

    grid.querySelectorAll(".shot-batch-check").forEach((chk) => {
      chk.addEventListener("change", () => {
        const sid = Number(chk.dataset.sid);
        if (chk.checked) {
          state.selectedShotIds.add(sid);
        } else {
          state.selectedShotIds.delete(sid);
        }
        updateBatchBar(shots);
      });
    });

    updateBatchBar(shots);

    grid.querySelectorAll(".btn-shot-regen-clip").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const card = btn.closest(".shot-card");
        try {
          state.mediaCacheToken += 1;
          await api(`/api/films/${film.id}/shots/${btn.dataset.sid}`, {
            method: "PUT",
            body: collectPatch(card, "clip"),
          });
          showToast("Đang quay lại clip thoại Veo cho cảnh này...", "gold");
          scheduleDetailRefresh("film");
        } catch (err) {
          showToast(`Lỗi quay lại clip: ${err.message}`, "error");
        }
      });
    });
  }

  // ------------------------------------------------------------------------
  // VIEW 2: PHIM BỘ NHIỀU TẬP
  // ------------------------------------------------------------------------

  function syncSeriesSynopsisInputs() {
    const count = Math.max(2, Math.min(20, Number($("#series-ep-count").value || 2)));
    const wrap = $("#series-custom-synopses");
    const existing = Array.from(wrap.querySelectorAll("input")).map((i) => i.value);
    const html = [];
    for (let i = 1; i <= count; i++) {
      html.push(`
        <input
          type="text"
          class="series-syn-input"
          data-ep="${i}"
          value="${esc(existing[i - 1] || "")}"
          placeholder="Tập ${i}: Tóm tắt diễn biến chính & điểm gay cấn cuối tập (để trống nếu muốn AI tự triển khai)..."
        />
      `);
    }
    wrap.innerHTML = html.join("");
  }

  function renderSeriesList() {
    const wrap = $("#series-list");
    if (!state.series.length) {
      wrap.innerHTML = `<div class="empty-hint">Chưa có phim bộ nào. Tạo phim bộ dài tập bên dưới!</div>`;
      return;
    }
    wrap.innerHTML = state.series
      .map((s) => {
        const active = Number(s.id) === Number(state.activeSeriesId) ? "active" : "";
        const epCount = s.episode_count || (s.episodes || []).length || 2;
        return `
          <div class="entity-item ${active}" data-series-item="${s.id}">
            <div>
              <div class="entity-item-title">${esc(s.name)}</div>
              <div class="entity-item-sub">${epCount} tập · Kho nhân vật chung</div>
            </div>
            <span class="badge ${statusBadgeClass(s.status)}">${esc(statusLabelVi(s.status))}</span>
          </div>
        `;
      })
      .join("");

    wrap.querySelectorAll("[data-series-item]").forEach((el) => {
      el.addEventListener("click", () => {
        selectSeries(Number(el.dataset.seriesItem), true);
      });
    });
  }

  async function selectSeries(seriesId, switchTab = false) {
    try {
      const detail = await api(`/api/series/${seriesId}`);
      state.activeSeriesId = detail.id;
      state.activeSeries = detail;
      renderSeriesList();
      renderActiveSeries();
      if (switchTab) switchView("series");
    } catch (err) {
      showToast(`Không mở được Phim Bộ #${seriesId}: ${err.message}`, "error");
    }
  }

  function updateSeriesLiveChrome(s) {
    const running = Boolean(s.is_running || s.status === "running");
    const episodes = Array.isArray(s.episodes) ? s.episodes : [];

    $("#active-series-ep-badge").textContent = `${episodes.length || s.episode_count || 2} tập`;
    const stBadge = $("#active-series-status");
    stBadge.className = `badge ${statusBadgeClass(s.status)}`;
    stBadge.textContent = statusLabelVi(s.status);

    $("#btn-series-run-all").disabled = running;
    $("#btn-series-stop").classList.toggle("hidden", !running);
    $$("[data-series-step]").forEach((btn) => {
      btn.disabled = running;
    });
    const openBtn = $("#btn-series-open-folder");
    if (openBtn) openBtn.disabled = !s.output_dir && !s.shared_vault_dir;

    const pct = Math.max(0, Math.min(100, Math.round(Number(s.progress || 0))));
    const strip = $("#series-progress-strip");
    if (strip) {
      strip.classList.toggle("hidden", !running && pct === 0);
      $("#series-progress-bar").style.width = `${running ? Math.max(4, pct) : pct}%`;
      $("#series-progress-pct").textContent = `${pct}%`;
    }
  }

  function renderActiveSeries(options = {}) {
    const s = state.activeSeries;
    if (!s) {
      $("#series-empty-state").classList.remove("hidden");
      $("#series-workspace").classList.add("hidden");
      return;
    }
    $("#series-empty-state").classList.add("hidden");
    $("#series-workspace").classList.remove("hidden");

    const bible = s.bible || {};
    const episodes = Array.isArray(s.episodes) ? s.episodes : [];

    updateSeriesLiveChrome(s);

    if (options.fromBackground && isEditingInside("#series-workspace")) {
      return;
    }

    $("#active-series-title").textContent = s.name || "Phim Bộ Nhiều Tập";
    $("#active-series-idea").textContent = s.idea || bible.logline || "";

    $("#series-overarching-question").textContent = s.central_question
      ? `Câu hỏi xuyên suốt cả bộ: "${s.central_question}" — Thư mục gốc: ${s.shared_vault_dir || "00_nhan_vat_dao_cu"}`
      : `Kho tham chiếu dùng chung: ${s.shared_vault_dir || "00_nhan_vat_dao_cu"}`;

    renderCastAndPropsGrid(
      $("#series-cast-grid"),
      bible.characters || s.cast || [],
      bible.props || s.props || [],
      s.refs || [],
      async (itemId, patch) => {
        const updated = await api(
          `/api/series/${s.id}/characters/${encodeURIComponent(itemId)}`,
          {
            method: "PUT",
            body: patch,
          }
        );
        state.activeSeries = updated;
        renderActiveSeries();
        showToast("Đã cập nhật nhân vật / đạo cụ dùng chung cho toàn bộ các tập!");
      },
      async (itemId, filename, dataUrl) => {
        const updated = await api(`/api/series/${s.id}/upload-ref`, {
          method: "POST",
          body: { ref_id: itemId, filename, data_base64: dataUrl },
        });
        state.mediaCacheToken += 1;
        state.activeSeries = updated;
        renderActiveSeries();
        showToast("Đã tải lên ảnh tham chiếu dùng chung cho cả bộ!");
      }
    );

    renderPronounTable($("#series-pronoun-wrap"), bible.address_table || s.address_table || []);

    const epGrid = $("#series-episodes-grid");
    if (!episodes.length) {
      epGrid.innerHTML = `<div class="empty-hint">Chưa có tập phim nào.</div>`;
      return;
    }

    const cacheTag = `${s.updated_at || "v"}_${state.mediaCacheToken}`;
    epGrid.innerHTML = episodes
      .map((ep) => {
        const epNo = ep.episode_num || 1;
        const videoReady = Boolean(ep.has_video && ep.film_id);
        return `
          <article class="episode-card" data-ep-card="${epNo}">
            <div class="cast-head">
              <div style="display:flex;align-items:center;gap:8px;">
                <span class="badge badge-gold">Tập ${epNo}</span>
                <strong>${esc(ep.title || `Tập ${epNo}`)}</strong>
              </div>
              <span class="badge ${statusBadgeClass(ep.status)}">${esc(statusLabelVi(ep.status))}</span>
            </div>

            <div class="form-group" style="margin-bottom:6px;">
              <label>Tiêu đề Tập ${epNo}</label>
              <input type="text" class="ep-edit-title" value="${esc(ep.title || `Tập ${epNo}`)}" />
            </div>

            <div class="form-group" style="margin-bottom:6px;">
              <label>Tóm tắt nội dung tập</label>
              <textarea rows="2" class="ep-edit-synopsis">${esc(
                ep.synopsis || ep.summary || ""
              )}</textarea>
            </div>

            <div class="hook-callout">
              <strong>⚡ Cliffhanger Hook cuối Tập ${epNo}:</strong>
              <input
                type="text"
                class="ep-edit-hook"
                style="margin-top:5px;"
                value="${esc(ep.hook || "")}"
                placeholder="Điểm treo kịch tính kéo khán giả sang tập kế tiếp..."
              />
            </div>

            ${
              videoReady
                ? `<div class="master-video-wrap"><video src="/api/films/${ep.film_id}/video?t=${encodeURIComponent(
                    cacheTag
                  )}" controls preload="metadata"></video></div>`
                : ""
            }

            <div class="shot-actions" style="margin-top:4px;">
              <button type="button" class="btn btn-ghost btn-xs btn-save-ep" data-ep="${epNo}">
                💾 Lưu Tập ${epNo}
              </button>
              <div style="display:flex;gap:6px;flex-wrap:wrap;">
                <button type="button" class="btn btn-emerald-outline btn-xs btn-run-single-ep" data-ep="${epNo}">
                  ▶ Chạy Tập ${epNo}
                </button>
                <button type="button" class="btn btn-primary btn-xs btn-open-ep-storyboard" data-ep="${epNo}">
                  🎬 Mở Storyboard Tập ${epNo}
                </button>
              </div>
            </div>
          </article>
        `;
      })
      .join("");

    epGrid.querySelectorAll(".btn-save-ep").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const epNo = Number(btn.dataset.ep);
        const card = btn.closest(".episode-card");
        try {
          const updated = await api(`/api/series/${s.id}/episodes/${epNo}`, {
            method: "PUT",
            body: {
              title: card.querySelector(".ep-edit-title").value,
              synopsis: card.querySelector(".ep-edit-synopsis").value,
              hook: card.querySelector(".ep-edit-hook").value,
            },
          });
          state.activeSeries = updated;
          renderActiveSeries();
          showToast(`Đã lưu nội dung Tập ${epNo}!`);
        } catch (err) {
          showToast(`Lỗi lưu Tập ${epNo}: ${err.message}`, "error");
        }
      });
    });

    epGrid.querySelectorAll(".btn-run-single-ep").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const epNo = Number(btn.dataset.ep);
        try {
          await api(`/api/series/${s.id}/run`, {
            method: "POST",
            body: { step: `episode:${epNo}` },
          });
          showToast(`Đang sản xuất Tập ${epNo}...`, "gold");
          scheduleDetailRefresh("series");
        } catch (err) {
          showToast(`Lỗi chạy Tập ${epNo}: ${err.message}`, "error");
        }
      });
    });

    epGrid.querySelectorAll(".btn-open-ep-storyboard").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const epNo = Number(btn.dataset.ep);
        try {
          const res = await api(`/api/series/${s.id}/open-episode`, {
            method: "POST",
            body: { episode_num: epNo },
          });
          await selectFilm(Number(res.film_id), true);
          showToast(`Đã mở Storyboard của Tập ${epNo}!`);
        } catch (err) {
          showToast(`Không mở được Tập ${epNo}: ${err.message}`, "error");
        }
      });
    });
  }

  // ------------------------------------------------------------------------
  // VIEW 3: GOOGLE FLOW · CHROME DEVTOOLS MCP
  // ------------------------------------------------------------------------

  function syncFlowStatusUI() {
    const fl = state.flow || {};
    const mode = fl.mode || state.settings.mode || "mcp";

    $("#sidebar-mode-badge").textContent = `MODE: ${String(mode).toUpperCase()}`;
    const mcpBadge = $("#sidebar-mcp-badge");
    if (fl.mcp_connected) {
      mcpBadge.className = "badge badge-emerald";
      mcpBadge.textContent = "MCP: Đã kết nối";
    } else if (mode === "mock") {
      mcpBadge.className = "badge badge-gold";
      mcpBadge.textContent = "MOCK OFFLINE";
    } else {
      mcpBadge.className = "badge badge-outline";
      mcpBadge.textContent = "MCP: Chờ kết nối";
    }

    $("#flow-stat-mode").textContent = mode.toUpperCase();
    $("#flow-stat-port").textContent = `${fl.chrome_debug_port || 9222} (${
      fl.chrome_running ? "Đang mở" : "Chưa mở"
    })`;
    $("#flow-stat-connected").textContent = fl.mcp_connected
      ? `Đã kết nối (${(fl.mcp_tools || []).length} tools)`
      : "Chưa kết nối";
    $("#flow-stat-url").textContent = fl.flow_url || "https://labs.google/fx/tools/flow";

    const authAlert = $("#flow-auth-alert");
    if (fl.auth_required) {
      authAlert.classList.remove("hidden");
      if (fl.last_error) {
        $("#flow-auth-alert-msg").textContent = fl.last_error;
      }
    } else {
      authAlert.classList.add("hidden");
    }

    $$("#engine-mode-cards .mode-card").forEach((card) => {
      const isSelected = card.dataset.modeCard === mode;
      card.classList.toggle("selected", isSelected);
      const radio = card.querySelector("input[type='radio']");
      if (radio) radio.checked = isSelected;
    });
    $("#quick-engine-select").value = mode;
  }

  function renderSelectorOverridesForm() {
    const current = {
      ...(state.defaultFlowSelectors || {}),
      ...((state.settings && state.settings.flow_selectors) || {}),
    };
    const container = $("#flow-selectors-fields");
    container.innerHTML = Object.keys(current)
      .map((key) => {
        const label = SELECTOR_LABELS[key] || key;
        return `
          <div class="form-group" style="margin-bottom:4px;">
            <label>${esc(label)} <small style="color:#6EA894;">(${esc(key)})</small></label>
            <input type="text" data-selector-key="${esc(key)}" value="${esc(current[key] || "")}" />
          </div>
        `;
      })
      .join("");

    $("#flow-selectors-json").value = JSON.stringify(current, null, 2);

    container.querySelectorAll("[data-selector-key]").forEach((inp) => {
      inp.addEventListener("input", () => {
        const updatedObj = {};
        container.querySelectorAll("[data-selector-key]").forEach((el) => {
          updatedObj[el.dataset.selectorKey] = el.value;
        });
        $("#flow-selectors-json").value = JSON.stringify(updatedObj, null, 2);
      });
    });
  }

  function renderInspectorResults(info) {
    const pagesWrap = $("#flow-open-pages");
    const pages = Array.isArray(info.pages) ? info.pages : [];
    pagesWrap.innerHTML = pages
      .map(
        (p) => `
        <span class="badge ${p.selected ? "badge-jade" : "badge-outline"}">
          Tab #${esc(p.idx ?? 0)}: ${esc(p.url || p.title || "about:blank")}
        </span>
      `
      )
      .join("");

    state.inspectorElements = Array.isArray(info.interactive_elements) && info.interactive_elements.length
      ? info.interactive_elements
      : Array.isArray(info.elements)
      ? info.elements
      : [];

    filterAndRenderUidTable();
  }

  function filterAndRenderUidTable() {
    const q = ($("#uid-search-input").value || "").trim().toLowerCase();
    const tbody = $("#flow-uid-tbody");
    const items = state.inspectorElements.filter((el) => {
      if (!q) return true;
      const hay = `${el.uid || ""} ${el.role || ""} ${el.name || ""} ${el.text || ""}`.toLowerCase();
      return hay.includes(q);
    });

    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="4" class="empty-cell">Không có phần tử nào khớp bộ lọc hiện tại.</td></tr>`;
      return;
    }

    tbody.innerHTML = items
      .slice(0, 150)
      .map((el) => {
        const label = el.name || el.text || "";
        return `
          <tr>
            <td><code>${esc(el.uid)}</code></td>
            <td><span class="badge badge-outline">${esc(el.role)}</span></td>
            <td>${esc(label)}</td>
            <td>
              <button type="button" class="btn btn-ghost btn-xs btn-copy-uid" data-copy="${esc(
                label || el.uid
              )}">
                Sao chép nhãn
              </button>
            </td>
          </tr>
        `;
      })
      .join("");

    tbody.querySelectorAll(".btn-copy-uid").forEach((btn) => {
      btn.addEventListener("click", () => {
        navigator.clipboard?.writeText(btn.dataset.copy || "");
        showToast(`Đã chép: ${btn.dataset.copy}`);
      });
    });
  }

  function renderSystemHealth() {
    const h = state.health || {};
    const pill = $("#system-health-pill");
    const diskEl = $("#health-disk-badge");
    const netEl = $("#health-net-badge");
    if (!pill || !diskEl || !netEl) return;

    const freeGb = typeof h.free_gb === "number" ? `${h.free_gb.toFixed(1)} GB` : "-- GB";
    diskEl.textContent = `💾 Trống ${freeGb}`;
    const online = h.network_online !== false;
    netEl.textContent = online ? "🌐 Mạng OK" : "⚠ Mất mạng";

    pill.classList.toggle("is-warning", Boolean(h.disk_warning) && !h.disk_critical);
    pill.classList.toggle("is-critical", Boolean(h.disk_critical) || !online);
  }

  function renderQueuePanel() {
    const q = state.queue || { items: [], counts: {}, state: "idle", running: false, paused: false };
    const items = Array.isArray(q.items) ? q.items : [];
    const counts = q.counts || {};
    const badge = $("#queue-status-badge");
    const startBtn = $("#btn-queue-start");
    const pauseBtn = $("#btn-queue-pause");
    const listEl = $("#studio-queue-list");
    if (!listEl) return;

    const queuedN = Number(counts.queued || 0);
    const runningN = Number(counts.running || 0);
    if (badge) {
      const stateLabel =
        q.state === "running"
          ? `Đang chạy (${runningN})`
          : q.state === "waiting_network"
          ? "Chờ mạng..."
          : q.state === "disk_critical"
          ? "Đầy ổ đĩa!"
          : q.state === "paused"
          ? "Tạm dừng"
          : "Rảnh";
      badge.textContent = `${stateLabel} · ${queuedN} chờ`;
    }
    if (startBtn) startBtn.classList.toggle("hidden", Boolean(q.running && !q.paused));
    if (pauseBtn) pauseBtn.classList.toggle("hidden", !q.running || Boolean(q.paused));

    if (!items.length) {
      listEl.innerHTML = `<div class="empty-hint">Chưa có tác vụ nào trong hàng đợi qua đêm.</div>`;
      return;
    }

    listEl.innerHTML = items
      .map((it) => {
        const title = it.project_name || `${it.project_type === "series" ? "Phim Bộ" : "Phim Lẻ"} #${it.project_id}`;
        const errHint = it.error ? ` · ${it.error}` : "";
        return `
          <div class="queue-item" data-qid="${it.id}">
            <div class="queue-item-meta">
              <strong>${esc(title)}</strong>
              <small>${esc(it.project_type === "series" ? "Phim bộ" : "Phim lẻ")} · ${esc(it.step || "all")}${esc(
                errHint
              )}</small>
            </div>
            <div class="queue-item-right">
              <span class="badge ${statusBadgeClass(it.status)}">${esc(statusLabelVi(it.status))}</span>
              <button type="button" class="btn btn-danger-ghost btn-xs btn-queue-del" data-qid="${it.id}" title="Xóa khỏi hàng đợi">✕</button>
            </div>
          </div>
        `;
      })
      .join("");

    listEl.querySelectorAll(".btn-queue-del").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api(`/api/queue/${btn.dataset.qid}`, { method: "DELETE" });
          if (res.queue) {
            state.queue = res.queue;
            renderQueuePanel();
          }
        } catch (err) {
          showToast(`Lỗi xóa mục hàng đợi: ${err.message}`, "error");
        }
      });
    });
  }

  function renderAccountsPanel() {
    const listEl = $("#flow-accounts-list");
    const summaryEl = $("#flow-accounts-summary");
    if (!listEl) return;

    const accounts = Array.isArray(state.accounts) ? state.accounts : [];
    if (summaryEl) {
      const connectedN = accounts.filter((a) => a.mcp_connected).length;
      summaryEl.textContent = `${accounts.length} hồ sơ (${connectedN} kết nối)`;
    }

    if (!accounts.length) {
      listEl.innerHTML = `<div class="empty-hint">Chưa có hồ sơ Chrome nào.</div>`;
      return;
    }

    listEl.innerHTML = accounts
      .map((acc) => {
        const isDefault = Number(acc.id) === 1 || acc.profile_slug === "default";
        const used = Number(acc.used_24h || 0);
        const limit = Number(acc.daily_limit || 150);
        const cooldown = Number(acc.cooldown_remaining_sec || 0);
        const statusBadge = acc.mcp_connected
          ? `<span class="badge badge-emerald">MCP Đã nối</span>`
          : acc.chrome_running
          ? `<span class="badge badge-jade">Chrome Mở</span>`
          : `<span class="badge badge-outline">Chưa nối</span>`;
        return `
          <div class="account-card" data-acc-id="${acc.id}">
            <div class="account-card-head">
              <div class="account-card-title">
                <strong>${esc(acc.name || acc.profile_slug)}</strong>
                <span class="badge badge-outline">Port ${esc(acc.debug_port)}</span>
                ${statusBadge}
                <span class="badge badge-gold">Hạn mức 24h: ${used}/${limit}</span>
                ${cooldown > 0 ? `<span class="badge badge-danger">Nghỉ ${cooldown}s</span>` : ""}
              </div>
              <div class="account-card-actions">
                <label class="inline-check" title="Mở Chrome ngoài màn hình chính (-32000)">
                  <input type="checkbox" class="acc-offscreen-toggle" data-acc-id="${acc.id}" ${
                    acc.offscreen ? "checked" : ""
                  } />
                  <span>Ẩn cửa sổ (-32000)</span>
                </label>
                <button type="button" class="btn btn-emerald btn-xs btn-acc-launch" data-acc-id="${acc.id}">
                  Mở Chrome
                </button>
                <button type="button" class="btn btn-primary btn-xs btn-acc-connect" data-acc-id="${acc.id}">
                  Kết Nối
                </button>
                ${
                  isDefault
                    ? ""
                    : `<button type="button" class="btn btn-danger-ghost btn-xs btn-acc-delete" data-acc-id="${acc.id}">Xóa</button>`
                }
              </div>
            </div>
            <div class="account-card-meta">
              <span>Thư mục: <code>${esc(acc.profile_dir || acc.profile_slug)}</code></span>
              ${acc.proxy_server ? `<span>Proxy: <code>${esc(acc.proxy_server)}</code></span>` : ""}
              ${acc.last_error ? `<span style="color:#FCA5A5;">Lỗi: ${esc(acc.last_error)}</span>` : ""}
            </div>
          </div>
        `;
      })
      .join("");

    listEl.querySelectorAll(".acc-offscreen-toggle").forEach((chk) => {
      chk.addEventListener("change", async () => {
        try {
          await api(`/api/accounts/${chk.dataset.accId}`, {
            method: "PUT",
            body: { offscreen: chk.checked },
          });
          state.accounts = await api("/api/accounts");
          renderAccountsPanel();
        } catch (err) {
          showToast(`Lỗi cập nhật hồ sơ: ${err.message}`, "error");
        }
      });
    });

    listEl.querySelectorAll(".btn-acc-launch").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api(`/api/accounts/${btn.dataset.accId}/launch`, {
            method: "POST",
            body: {},
          });
          state.accounts = await api("/api/accounts");
          renderAccountsPanel();
          showToast(`Đã mở Chrome cho ${res.name || "#" + btn.dataset.accId}!`);
        } catch (err) {
          showToast(`Không mở được Chrome hồ sơ: ${err.message}`, "error");
        }
      });
    });

    listEl.querySelectorAll(".btn-acc-connect").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await api(`/api/accounts/${btn.dataset.accId}/connect`, {
            method: "POST",
            body: {},
          });
          state.accounts = await api("/api/accounts");
          state.flow = await api("/api/flow/status");
          renderAccountsPanel();
          syncFlowStatusUI();
          showToast(`Đã kết nối MCP cho ${res.name || "#" + btn.dataset.accId}!`);
        } catch (err) {
          showToast(`Không kết nối được MCP hồ sơ: ${err.message}`, "error");
        }
      });
    });

    listEl.querySelectorAll(".btn-acc-delete").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/accounts/${btn.dataset.accId}`, { method: "DELETE" });
          state.accounts = await api("/api/accounts");
          renderAccountsPanel();
          showToast("Đã xóa hồ sơ Chrome!");
        } catch (err) {
          showToast(`Không xóa được hồ sơ: ${err.message}`, "error");
        }
      });
    });
  }

  // ------------------------------------------------------------------------
  // VIEW 4: CÀI ĐẶT & NHẬT KÝ TRỰC TIẾP
  // ------------------------------------------------------------------------

  function syncSettingsUI() {
    const s = state.settings || {};
    $("#set-mode").value = s.mode || "mcp";
    $("#set-chrome-port").value = s.chrome_debug_port || 9222;
    $("#set-npx-cmd").value = s.npx_command || "npx";
    $("#set-mcp-pkg").value = s.mcp_package || "chrome-devtools-mcp@latest";
    $("#set-gemini-key").value = s.gemini_api_key || "";
    $("#set-default-ratio").value = s.default_ratio || "16:9";
    $("#set-default-accent").value = s.default_accent || "nam";
    $("#set-default-resolution").value = s.resolution || "720p";
    const spd = Number(s.drama_speed || 1.05);
    $("#set-drama-speed").value = spd;
    $("#set-drama-speed-val").textContent = `${spd.toFixed(2)}x`;
    $("#set-music-mode").value = s.music_mode || "procedural";
    $("#set-burn-subtitles").checked = Boolean(s.burn_subtitles);
    $("#set-tight-cut").checked = Boolean(s.tight_cut);
    const setQcEl = $("#set-speech-qc");
    if (setQcEl) setQcEl.checked = s.speech_qc_enabled !== false;
    const setParEl = $("#set-parallel-workers");
    if (setParEl) setParEl.value = String(s.parallel_workers || 2);
    const filmQcEl = $("#film-speech-qc");
    if (filmQcEl) filmQcEl.checked = s.speech_qc_enabled !== false;
    const filmParEl = $("#film-parallel-workers");
    if (filmParEl) filmParEl.value = String(s.parallel_workers || 2);
    $("#quick-engine-select").value = s.mode || "mcp";

    renderSelectorOverridesForm();
    syncFlowStatusUI();
  }

  function appendLogItem(entry) {
    if (!entry || !entry.message) return;
    state.logs.push(entry);
    if (state.logs.length > 400) {
      state.logs.shift();
    }
    $("#sidebar-last-log").textContent = entry.message;

    const filter = $("#log-level-filter").value;
    const lvl = String(entry.level || "info").toLowerCase();
    if (filter !== "all" && !lvl.startsWith(filter)) return;

    const consoleEl = $("#live-log-console");
    const row = document.createElement("div");
    row.className = `log-entry level-${lvl}`;
    const timeStr = entry.ts ? new Date(entry.ts).toLocaleTimeString("vi-VN") : "";
    row.innerHTML = `<span class="log-time">[${esc(timeStr)}]</span><strong>[${esc(
      lvl.toUpperCase()
    )}]</strong> ${esc(entry.message)}`;
    consoleEl.appendChild(row);

    if ($("#log-autoscroll").checked) {
      consoleEl.scrollTop = consoleEl.scrollHeight;
    }
  }

  function renderLogsConsole() {
    const consoleEl = $("#live-log-console");
    consoleEl.innerHTML = "";
    const filter = $("#log-level-filter").value;
    state.logs.forEach((entry) => {
      const lvl = String(entry.level || "info").toLowerCase();
      if (filter !== "all" && !lvl.startsWith(filter)) return;
      const row = document.createElement("div");
      row.className = `log-entry level-${lvl}`;
      const timeStr = entry.ts ? new Date(entry.ts).toLocaleTimeString("vi-VN") : "";
      row.innerHTML = `<span class="log-time">[${esc(timeStr)}]</span><strong>[${esc(
        lvl.toUpperCase()
      )}]</strong> ${esc(entry.message)}`;
      consoleEl.appendChild(row);
    });
    if ($("#log-autoscroll").checked) {
      consoleEl.scrollTop = consoleEl.scrollHeight;
    }
    if (state.logs.length) {
      $("#sidebar-last-log").textContent = state.logs[state.logs.length - 1].message;
    }
  }

  // ------------------------------------------------------------------------
  // Event Listeners Wiring
  // ------------------------------------------------------------------------

  function bindEvents() {
    // Main navigation
    $$(".nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.nav));
    });

    $("#btn-refresh-state").addEventListener("click", () => {
      loadInitialState();
      showToast("Đã đồng bộ dữ liệu Studio mới nhất!");
    });

    $("#btn-clean-temp").addEventListener("click", async () => {
      try {
        const res = await api("/api/system/clean-temp", { method: "POST" });
        const freedMb = (Number(res.freed_bytes || 0) / (1024 * 1024)).toFixed(1);
        state.health = await api("/api/system/health");
        renderSystemHealth();
        showToast(`Đã dọn ${res.removed_count || 0} file tạm (${freedMb} MB)!`);
      } catch (err) {
        showToast(`Lỗi dọn file tạm: ${err.message}`, "error");
      }
    });

    $("#quick-engine-select").addEventListener("change", async (e) => {
      try {
        const updated = await api("/api/settings", {
          method: "PUT",
          body: { mode: e.target.value },
        });
        state.settings = updated;
        state.flow.mode = updated.mode;
        syncSettingsUI();
        showToast(`Đã chuyển chế độ Engine sang: ${updated.mode.toUpperCase()}`);
      } catch (err) {
        showToast(`Không đổi được chế độ: ${err.message}`, "error");
      }
    });

    // Range Sliders Live Labels
    $("#film-drama-speed").addEventListener("input", (e) => {
      $("#film-drama-speed-val").textContent = `${Number(e.target.value).toFixed(2)}x`;
    });
    $("#edit-film-speed").addEventListener("input", (e) => {
      $("#edit-film-speed-label").textContent = `${Number(e.target.value).toFixed(2)}x`;
    });
    $("#series-drama-speed").addEventListener("input", (e) => {
      $("#series-drama-speed-val").textContent = `${Number(e.target.value).toFixed(2)}x`;
    });
    $("#set-drama-speed").addEventListener("input", (e) => {
      $("#set-drama-speed-val").textContent = `${Number(e.target.value).toFixed(2)}x`;
    });

    // Sample Presets
    $("#btn-sample-film").addEventListener("click", () => {
      $("#film-name").value = "Chưởng Thiên Huyền Lục — Huyết Ngọc Khai Thiên";
      $("#film-idea").value =
        "Tại cổ động Thanh Vân mù sương ngọc lục bảo, thiếu niên Hàn Lập phát hiện chiếc bình cổ phát sáng kim lôi nhưng bị đại sư huynh Mặc Phong truy sát để đoạt bảo vật. Giữa vách đá hiểm trở, Hàn Lập buộc phải kích hoạt linh lực ẩn giấu để lật ngược thế cờ.";
      $("#film-minutes").value = "0.5";
      showToast("Đã điền mẫu Phim Lẻ 3D Tiên Hiệp!");
    });

    $("#btn-sample-series").addEventListener("click", () => {
      $("#series-name").value = "Chưởng Thiên Huyền Lục — Bí Cảnh Cổ Thần";
      $("#series-idea").value =
        "Hành trình của Lâm Vũ cùng nữ kiếm khách Tô Thanh giải mã chiếc lệnh bài Huyền Lục qua các tầng bí cảnh cổ xưa, nơi mỗi tầng hé lộ sự thật chấn động về sư môn của cả hai.";
      $("#series-ep-count").value = "2";
      $("#series-ep-minutes").value = "0.5";
      syncSeriesSynopsisInputs();
      const inputs = $$("#series-custom-synopses .series-syn-input");
      if (inputs[0]) {
        inputs[0].value =
          "Tập 1: Cửa đá ngàn năm mở ra, Lâm Vũ và Tô Thanh chạm trán hộ vệ khôi lỗi và nhặt được mảnh lệnh bài đầu tiên.";
      }
      if (inputs[1]) {
        inputs[1].value =
          "Tập 2: Nối tiếp biến cố sập điện, cả hai đối đầu kẻ phản bội giấu mặt và mở phong ấn tầng tháp chính.";
      }
      showToast("Đã điền mẫu Phim Bộ Nhiều Tập!");
    });

    $("#btn-toggle-new-film").addEventListener("click", () => {
      $("#film-name").focus();
    });
    $("#btn-toggle-new-series").addEventListener("click", () => {
      $("#series-name").focus();
    });

    // Create Single Film
    $("#form-create-film").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const created = await api("/api/films", {
          method: "POST",
          body: {
            name: $("#film-name").value.trim(),
            idea: $("#film-idea").value.trim(),
            minutes: Number($("#film-minutes").value || 1),
            aspect_ratio: $("#film-ratio").value,
            visual_style: $("#film-style").value.trim(),
            accent: $("#film-accent").value,
            bgm_mood: $("#film-bgm-mood").value,
            resolution: $("#film-resolution").value,
            drama_speed: Number($("#film-drama-speed").value || 1.05),
            cold_open: $("#film-cold-open").checked,
            burn_subtitles: $("#film-burn-subtitles").checked,
            tight_cut: $("#film-tight-cut").checked,
            speech_qc_enabled: $("#film-speech-qc") ? $("#film-speech-qc").checked : true,
            parallel_workers: $("#film-parallel-workers") ? Number($("#film-parallel-workers").value || 2) : 2,
          },
        });
        state.films.unshift(created);
        state.activeFilmId = created.id;
        state.activeFilm = created;
        renderFilmsList();
        renderActiveFilm();
        showToast(`Đã tạo dự án phim "${created.name}"!`);
      } catch (err) {
        showToast(`Lỗi tạo phim: ${err.message}`, "error");
      }
    });

    // Bulk Ideas & Overnight StudioQueue
    $("#btn-bulk-enqueue").addEventListener("click", async () => {
      const ideasText = ($("#bulk-ideas-input").value || "").trim();
      if (!ideasText) {
        showToast("Hãy nhập ít nhất 1 dòng ý tưởng phim vào lô!", "error");
        return;
      }
      try {
        const res = await api("/api/films/bulk", {
          method: "POST",
          body: {
            ideas: ideasText,
            settings: {
              minutes: Number($("#film-minutes").value || 1),
              aspect_ratio: $("#film-ratio").value,
              visual_style: $("#film-style").value.trim(),
              accent: $("#film-accent").value,
              bgm_mood: $("#film-bgm-mood").value,
              resolution: $("#film-resolution").value,
              drama_speed: Number($("#film-drama-speed").value || 1.05),
              cold_open: $("#film-cold-open").checked,
              burn_subtitles: $("#film-burn-subtitles").checked,
              tight_cut: $("#film-tight-cut").checked,
              speech_qc_enabled: $("#film-speech-qc") ? $("#film-speech-qc").checked : true,
              parallel_workers: $("#film-parallel-workers") ? Number($("#film-parallel-workers").value || 2) : 2,
            },
            auto_start: false,
          },
        });
        $("#bulk-ideas-input").value = "";
        if (res.queue) {
          state.queue = res.queue;
          renderQueuePanel();
        }
        const films = await api("/api/films");
        state.films = Array.isArray(films) ? films : [];
        renderFilmsList();
        showToast(`Đã tạo & nạp ${res.created_count || 0} phim vào hàng đợi qua đêm!`);
      } catch (err) {
        showToast(`Lỗi nạp lô ý tưởng: ${err.message}`, "error");
      }
    });

    $("#btn-queue-start").addEventListener("click", async () => {
      try {
        const res = await api("/api/queue/start", { method: "POST" });
        state.queue = res;
        renderQueuePanel();
        showToast("▶ Đã khởi chạy hàng đợi sản xuất tự động!", "gold");
      } catch (err) {
        showToast(`Lỗi chạy hàng đợi: ${err.message}`, "error");
      }
    });

    $("#btn-queue-pause").addEventListener("click", async () => {
      try {
        const res = await api("/api/queue/pause", { method: "POST" });
        state.queue = res;
        renderQueuePanel();
        showToast("⏸ Đã tạm dừng hàng đợi.");
      } catch (err) {
        showToast(`Lỗi tạm dừng hàng đợi: ${err.message}`, "error");
      }
    });

    $("#btn-queue-clear").addEventListener("click", async () => {
      try {
        const res = await api("/api/queue/clear", { method: "POST" });
        if (res.queue) {
          state.queue = res.queue;
          renderQueuePanel();
        }
        showToast(`Đã dọn ${res.removed || 0} mục đã xong/lỗi khỏi hàng đợi.`);
      } catch (err) {
        showToast(`Lỗi xóa hàng đợi: ${err.message}`, "error");
      }
    });

    $("#btn-film-enqueue").addEventListener("click", async () => {
      if (!state.activeFilmId) return;
      try {
        const res = await api("/api/queue/enqueue", {
          method: "POST",
          body: { project_type: "film", project_id: state.activeFilmId, step: "all" },
        });
        if (res.queue) {
          state.queue = res.queue;
          renderQueuePanel();
        }
        const panel = $("#bulk-queue-panel");
        if (panel) panel.open = true;
        showToast("📥 Đã đưa phim vào hàng đợi tự động!");
      } catch (err) {
        showToast(`Lỗi đưa vào hàng đợi: ${err.message}`, "error");
      }
    });

    // Storyboard Batch Selection & Regeneration
    $("#batch-select-all-shots").addEventListener("change", (e) => {
      const f = state.activeFilm;
      const shots = (f && f.shots) || [];
      if (e.target.checked) {
        shots.forEach((s) => state.selectedShotIds.add(Number(s.id)));
      } else {
        state.selectedShotIds.clear();
      }
      if (f) renderStoryboard(f, shots);
    });

    $("#btn-batch-select-bad").addEventListener("click", () => {
      const f = state.activeFilm;
      const shots = (f && f.shots) || [];
      state.selectedShotIds.clear();
      shots.forEach((s) => {
        const qcBad = s.qc && s.qc.passed === false;
        const missing = !s.frame_path || !s.clip_path || s.status === "error";
        if (qcBad || missing) {
          state.selectedShotIds.add(Number(s.id));
        }
      });
      if (f) renderStoryboard(f, shots);
      showToast(`Đã chọn ${state.selectedShotIds.size} cảnh lỗi hoặc thiếu media.`);
    });

    const runBatchRegen = async (aiRewrite) => {
      if (!state.activeFilmId) return;
      const ids = Array.from(state.selectedShotIds);
      if (!ids.length) {
        showToast("Hãy chọn ít nhất 1 cảnh trên Storyboard!", "error");
        return;
      }
      try {
        state.mediaCacheToken += 1;
        await api(`/api/films/${state.activeFilmId}/shots/batch-regen`, {
          method: "POST",
          body: { shot_ids: ids, stage: "clips", ai_rewrite: aiRewrite },
        });
        showToast(
          aiRewrite
            ? `✨ Đang để AI viết né lỗi chính sách & quay lại ${ids.length} cảnh...`
            : `🔄 Đang quay lại ${ids.length} cảnh đã chọn...`,
          "gold"
        );
        scheduleDetailRefresh("film");
      } catch (err) {
        showToast(`Lỗi quay lại hàng loạt: ${err.message}`, "error");
      }
    };

    $("#btn-batch-ai-rewrite").addEventListener("click", () => runBatchRegen(true));
    $("#btn-batch-regen").addEventListener("click", () => runBatchRegen(false));

    // Storyboard Shot Filter Bar
    $$("#film-shot-filters .pill-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.shotFilter = btn.dataset.shotFilter || "all";
        if (state.activeFilm) {
          renderStoryboard(state.activeFilm, state.activeFilm.shots || []);
        } else {
          $$("#film-shot-filters .pill-btn").forEach((b) =>
            b.classList.toggle("active", b.dataset.shotFilter === state.shotFilter)
          );
        }
      });
    });

    // Custom Film BGM & Open Folder
    $("#btn-film-upload-bgm").addEventListener("click", () => {
      if (!state.activeFilmId) return;
      $("#film-bgm-file-input").click();
    });

    $("#film-bgm-file-input").addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file || !state.activeFilmId) return;
      try {
        const dataUrl = await readFileAsDataUrl(file);
        const updated = await api(`/api/films/${state.activeFilmId}/upload-bgm`, {
          method: "POST",
          body: { filename: file.name, data_base64: dataUrl },
        });
        state.mediaCacheToken += 1;
        state.activeFilm = updated;
        renderActiveFilm();
        showToast(`Đã gắn nhạc nền riêng: ${file.name}!`);
      } catch (err) {
        showToast(`Lỗi tải nhạc nền: ${err.message}`, "error");
      } finally {
        e.target.value = "";
      }
    });

    $("#btn-film-open-folder").addEventListener("click", async () => {
      const f = state.activeFilm;
      const targetPath = (f && (f.output_dir || f.final_video_path)) || "";
      if (!targetPath) {
        showToast("Dự án chưa có thư mục đầu ra trên đĩa.", "error");
        return;
      }
      try {
        await api("/api/open", { method: "POST", body: { path: targetPath } });
      } catch (err) {
        showToast(`Không mở được thư mục: ${err.message}`, "error");
      }
    });

    // Film Run / Stop / Settings / Delete
    $("#btn-film-run-all").addEventListener("click", async () => {
      if (!state.activeFilmId) return;
      try {
        await api(`/api/films/${state.activeFilmId}/run`, {
          method: "POST",
          body: { step: "all" },
        });
        showToast("⚡ Đã khởi chạy quy trình làm phim trọn gói A–Z!", "gold");
        scheduleDetailRefresh("film");
      } catch (err) {
        showToast(`Không thể chạy phim: ${err.message}`, "error");
      }
    });

    $$("#film-pipeline-stepper .stage-step").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!state.activeFilmId) return;
        const step = btn.dataset.step;
        try {
          await api(`/api/films/${state.activeFilmId}/run`, {
            method: "POST",
            body: { step, force: true },
          });
          showToast(`Đang thực thi giai đoạn: ${step.toUpperCase()}...`, "gold");
          scheduleDetailRefresh("film");
        } catch (err) {
          showToast(`Lỗi chạy bước ${step}: ${err.message}`, "error");
        }
      });
    });

    $("#btn-film-stop").addEventListener("click", async () => {
      if (!state.activeFilmId) return;
      try {
        await api(`/api/films/${state.activeFilmId}/stop`, { method: "POST" });
        showToast("Đã gửi tín hiệu dừng tiến trình phim.");
        scheduleDetailRefresh("film");
      } catch (err) {
        showToast(`Lỗi dừng phim: ${err.message}`, "error");
      }
    });

    $("#btn-film-toggle-edit").addEventListener("click", () => {
      $("#film-edit-settings-drawer").classList.toggle("hidden");
    });

    $("#btn-save-film-settings").addEventListener("click", async () => {
      if (!state.activeFilmId) return;
      try {
        const updated = await api(`/api/films/${state.activeFilmId}/settings`, {
          method: "PUT",
          body: {
            minutes: Number($("#edit-film-minutes").value || 1),
            aspect_ratio: $("#edit-film-ratio").value,
            accent: $("#edit-film-accent").value,
            bgm_mood: $("#edit-film-bgm").value,
            resolution: $("#edit-film-resolution").value,
            visual_style: $("#edit-film-style").value.trim(),
            drama_speed: Number($("#edit-film-speed").value || 1.05),
            cold_open: $("#edit-film-cold-open").checked,
            burn_subtitles: $("#edit-film-burn-subtitles").checked,
            tight_cut: $("#edit-film-tight-cut").checked,
            speech_qc_enabled: $("#edit-film-speech-qc") ? $("#edit-film-speech-qc").checked : true,
            parallel_workers: $("#edit-film-parallel-workers")
              ? Number($("#edit-film-parallel-workers").value || 2)
              : 2,
          },
        });
        state.activeFilm = updated;
        renderActiveFilm();
        showToast("Đã lưu thiết lập phim!");
      } catch (err) {
        showToast(`Lỗi lưu thiết lập: ${err.message}`, "error");
      }
    });

    $("#btn-film-delete").addEventListener("click", async () => {
      if (!state.activeFilmId) return;
      if (!window.confirm("Bạn có chắc muốn xóa dự án phim này?")) return;
      try {
        const delId = state.activeFilmId;
        await api(`/api/films/${delId}`, { method: "DELETE" });
        state.films = state.films.filter((f) => Number(f.id) !== Number(delId));
        state.activeFilmId = state.films[0] ? state.films[0].id : null;
        state.activeFilm = null;
        renderFilmsList();
        if (state.activeFilmId) {
          await selectFilm(state.activeFilmId, false);
        } else {
          renderActiveFilm();
        }
        showToast("Đã xóa dự án phim.");
      } catch (err) {
        showToast(`Lỗi xóa phim: ${err.message}`, "error");
      }
    });

    // Bible Subtabs (Film)
    $$("#film-bible-tabs .pill-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tab = btn.dataset.bibleTab;
        $$("#film-bible-tabs .pill-btn").forEach((b) =>
          b.classList.toggle("active", b.dataset.bibleTab === tab)
        );
        $("#bible-tab-cast").classList.toggle("hidden", tab !== "cast");
        $("#bible-tab-pronouns").classList.toggle("hidden", tab !== "pronouns");
        $("#bible-tab-overview").classList.toggle("hidden", tab !== "overview");
      });
    });

    // Series Vault Subtabs
    $$("#series-vault-tabs .pill-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tab = btn.dataset.vaultTab;
        $$("#series-vault-tabs .pill-btn").forEach((b) =>
          b.classList.toggle("active", b.dataset.vaultTab === tab)
        );
        $("#series-vault-cast").classList.toggle("hidden", tab !== "cast");
        $("#series-vault-pronouns").classList.toggle("hidden", tab !== "pronouns");
      });
    });

    // Series Episode Count & Create Series
    $("#series-ep-count").addEventListener("change", syncSeriesSynopsisInputs);
    syncSeriesSynopsisInputs();

    $("#form-create-series").addEventListener("submit", async (e) => {
      e.preventDefault();
      const synopses = $$("#series-custom-synopses .series-syn-input").map((inp, idx) => ({
        episode_num: idx + 1,
        synopsis: inp.value.trim(),
      }));
      try {
        const created = await api("/api/series", {
          method: "POST",
          body: {
            name: $("#series-name").value.trim(),
            idea: $("#series-idea").value.trim(),
            episode_count: Number($("#series-ep-count").value || 2),
            episode_minutes: Number($("#series-ep-minutes").value || 1),
            aspect_ratio: $("#series-ratio").value,
            accent: $("#series-accent").value,
            visual_style: $("#series-style").value.trim(),
            bgm_mood: $("#series-bgm-mood").value,
            resolution: $("#series-resolution").value,
            drama_speed: Number($("#series-drama-speed").value || 1.05),
            burn_subtitles: $("#series-burn-subtitles").checked,
            tight_cut: $("#series-tight-cut").checked,
            custom_episodes: synopses.filter((x) => x.synopsis.length > 0),
          },
        });
        state.series.unshift(created);
        state.activeSeriesId = created.id;
        state.activeSeries = created;
        renderSeriesList();
        renderActiveSeries();
        showToast(`Đã tạo Phim Bộ "${created.name}"!`);
      } catch (err) {
        showToast(`Lỗi tạo Phim Bộ: ${err.message}`, "error");
      }
    });

    // Custom Series BGM & Open Folder
    $("#btn-series-upload-bgm").addEventListener("click", () => {
      if (!state.activeSeriesId) return;
      $("#series-bgm-file-input").click();
    });

    $("#series-bgm-file-input").addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file || !state.activeSeriesId) return;
      try {
        const dataUrl = await readFileAsDataUrl(file);
        const updated = await api(`/api/series/${state.activeSeriesId}/upload-bgm`, {
          method: "POST",
          body: { filename: file.name, data_base64: dataUrl },
        });
        state.mediaCacheToken += 1;
        state.activeSeries = updated;
        renderActiveSeries();
        showToast(`Đã gắn nhạc chủ đề chung: ${file.name}!`);
      } catch (err) {
        showToast(`Lỗi tải nhạc chủ đề: ${err.message}`, "error");
      } finally {
        e.target.value = "";
      }
    });

    $("#btn-series-open-folder").addEventListener("click", async () => {
      const s = state.activeSeries;
      const targetPath = (s && (s.output_dir || s.shared_vault_dir)) || "";
      if (!targetPath) {
        showToast("Phim bộ chưa có thư mục đầu ra trên đĩa.", "error");
        return;
      }
      try {
        await api("/api/open", { method: "POST", body: { path: targetPath } });
      } catch (err) {
        showToast(`Không mở được thư mục: ${err.message}`, "error");
      }
    });

    $("#btn-series-run-all").addEventListener("click", async () => {
      if (!state.activeSeriesId) return;
      try {
        await api(`/api/series/${state.activeSeriesId}/run`, {
          method: "POST",
          body: { step: "all" },
        });
        showToast("🏮 Đã bắt đầu Làm Cả Bộ Tự Động (Bible → Kho nhân vật → Các tập)!", "gold");
        scheduleDetailRefresh("series");
      } catch (err) {
        showToast(`Lỗi chạy Phim Bộ: ${err.message}`, "error");
      }
    });

    $$("[data-series-step]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!state.activeSeriesId) return;
        const step = btn.dataset.seriesStep;
        try {
          await api(`/api/series/${state.activeSeriesId}/run`, {
            method: "POST",
            body: { step, force: true },
          });
          showToast(`Đang chạy bước Phim Bộ: ${step.toUpperCase()}...`, "gold");
          scheduleDetailRefresh("series");
        } catch (err) {
          showToast(`Lỗi chạy bước ${step}: ${err.message}`, "error");
        }
      });
    });

    $("#btn-series-stop").addEventListener("click", async () => {
      if (!state.activeSeriesId) return;
      try {
        await api(`/api/series/${state.activeSeriesId}/stop`, { method: "POST" });
        showToast("Đã gửi tín hiệu dừng Phim Bộ.");
        scheduleDetailRefresh("series");
      } catch (err) {
        showToast(`Lỗi dừng Phim Bộ: ${err.message}`, "error");
      }
    });

    $("#btn-series-delete").addEventListener("click", async () => {
      if (!state.activeSeriesId) return;
      if (!window.confirm("Xóa dự án Phim Bộ này?")) return;
      try {
        const delId = state.activeSeriesId;
        await api(`/api/series/${delId}`, { method: "DELETE" });
        state.series = state.series.filter((s) => Number(s.id) !== Number(delId));
        state.activeSeriesId = state.series[0] ? state.series[0].id : null;
        state.activeSeries = null;
        renderSeriesList();
        if (state.activeSeriesId) {
          await selectSeries(state.activeSeriesId, false);
        } else {
          renderActiveSeries();
        }
        showToast("Đã xóa Phim Bộ.");
      } catch (err) {
        showToast(`Lỗi xóa Phim Bộ: ${err.message}`, "error");
      }
    });

    // Google Flow · Chrome DevTools MCP Actions
    $("#btn-refresh-flow-status").addEventListener("click", async () => {
      try {
        state.flow = await api("/api/flow/status");
        syncFlowStatusUI();
        showToast("Đã cập nhật trạng thái Chrome & MCP!");
      } catch (err) {
        showToast(`Lỗi kiểm tra Flow: ${err.message}`, "error");
      }
    });

    $("#btn-flow-launch-chrome").addEventListener("click", async () => {
      try {
        showToast("Đang mở Chrome với cổng Remote Debugging...");
        const st = await api("/api/flow/launch-chrome", {
          method: "POST",
          body: { visible: true },
        });
        state.flow = st;
        syncFlowStatusUI();
        showToast("Đã mở Chrome! Hãy đăng nhập Google Flow trên cửa sổ trình duyệt nếu cần.", "gold");
      } catch (err) {
        if (err.payload && err.payload.auth_required) {
          state.flow.auth_required = true;
          state.flow.last_error = err.message;
          syncFlowStatusUI();
        }
        showToast(`Mở Chrome gặp lỗi: ${err.message}`, "error");
      }
    });

    $("#btn-flow-connect-mcp").addEventListener("click", async () => {
      try {
        showToast("Đang khởi chạy & kết nối Chrome DevTools MCP...");
        const st = await api("/api/flow/connect", { method: "POST" });
        state.flow = st;
        syncFlowStatusUI();
        showToast("Đã kết nối Chrome DevTools MCP thành công!", "gold");
      } catch (err) {
        if (err.payload && err.payload.auth_required) {
          state.flow.auth_required = true;
          state.flow.last_error = err.message;
          syncFlowStatusUI();
        }
        showToast(`Kết nối MCP thất bại: ${err.message}`, "error");
      }
    });

    $("#btn-flow-inspect").addEventListener("click", async () => {
      try {
        showToast("Đang quét Accessibility Snapshot trang Google Flow...");
        const info = await api("/api/flow/inspect", { method: "POST" });
        renderInspectorResults(info);
        showToast(`Đã quét ${info.element_count || 0} phần tử trên trang Flow!`, "gold");
      } catch (err) {
        if (err.payload && err.payload.auth_required) {
          state.flow.auth_required = true;
          state.flow.last_error = err.message;
          syncFlowStatusUI();
        }
        showToast(`Không quét được trang Flow: ${err.message}`, "error");
      }
    });

    $$("#engine-mode-cards .mode-card").forEach((card) => {
      card.addEventListener("click", async () => {
        const mode = card.dataset.modeCard;
        try {
          const updated = await api("/api/settings", {
            method: "PUT",
            body: { mode },
          });
          state.settings = updated;
          state.flow.mode = updated.mode;
          syncSettingsUI();
          showToast(`Đã chọn chế độ: ${mode.toUpperCase()}`);
        } catch (err) {
          showToast(`Lỗi lưu chế độ: ${err.message}`, "error");
        }
      });
    });

    $("#uid-search-input").addEventListener("input", filterAndRenderUidTable);

    $("#form-add-account").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/accounts", {
          method: "POST",
          body: {
            name: $("#acc-name-input").value.trim(),
            proxy_server: $("#acc-proxy-input").value.trim(),
            daily_limit: Number($("#acc-limit-input").value || 150),
            offscreen: $("#acc-offscreen-input").checked,
          },
        });
        $("#acc-name-input").value = "";
        $("#acc-proxy-input").value = "";
        state.accounts = await api("/api/accounts");
        renderAccountsPanel();
        showToast("Đã thêm hồ sơ Chrome mới vào pool song song!");
      } catch (err) {
        showToast(`Lỗi thêm hồ sơ Chrome: ${err.message}`, "error");
      }
    });

    $("#btn-save-flow-selectors").addEventListener("click", async () => {
      try {
        const parsed = JSON.parse($("#flow-selectors-json").value);
        const updated = await api("/api/settings", {
          method: "PUT",
          body: { flow_selectors: parsed },
        });
        state.settings = updated;
        syncSettingsUI();
        showToast("Đã lưu bộ chọn DOM Google Flow!");
      } catch (err) {
        showToast(`JSON bộ chọn không hợp lệ: ${err.message}`, "error");
      }
    });

    $("#btn-reset-flow-selectors").addEventListener("click", async () => {
      try {
        const updated = await api("/api/settings", {
          method: "PUT",
          body: { flow_selectors: state.defaultFlowSelectors },
        });
        state.settings = updated;
        syncSettingsUI();
        showToast("Đã khôi phục bộ chọn Google Flow mặc định!");
      } catch (err) {
        showToast(`Lỗi khôi phục: ${err.message}`, "error");
      }
    });

    // View 4 Global Settings & Logs
    $("#form-global-settings").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const rawKey = $("#set-gemini-key").value.trim();
        const patch = {
          mode: $("#set-mode").value,
          chrome_debug_port: Number($("#set-chrome-port").value || 9222),
          npx_command: $("#set-npx-cmd").value.trim() || "npx",
          mcp_package: $("#set-mcp-pkg").value.trim() || "chrome-devtools-mcp@latest",
          default_ratio: $("#set-default-ratio").value,
          default_accent: $("#set-default-accent").value,
          resolution: $("#set-default-resolution").value,
          drama_speed: Number($("#set-drama-speed").value || 1.05),
          music_mode: $("#set-music-mode").value,
          burn_subtitles: $("#set-burn-subtitles").checked,
          tight_cut: $("#set-tight-cut").checked,
          speech_qc_enabled: $("#set-speech-qc") ? $("#set-speech-qc").checked : true,
          parallel_workers: $("#set-parallel-workers") ? Number($("#set-parallel-workers").value || 2) : 2,
        };
        if (rawKey && !rawKey.startsWith("••••")) {
          patch.gemini_api_key = rawKey;
        } else if (!rawKey && state.settings && state.settings.has_gemini_api_key) {
          patch.gemini_api_key = "";
        }
        const updated = await api("/api/settings", { method: "PUT", body: patch });
        state.settings = updated;
        state.flow = await api("/api/flow/status");
        syncSettingsUI();
        $("#settings-saved-indicator").textContent = "Vừa lưu xong ✓";
        showToast("Đã lưu toàn bộ cài đặt hệ thống!");
      } catch (err) {
        showToast(`Lỗi lưu cài đặt: ${err.message}`, "error");
      }
    });

    $("#log-level-filter").addEventListener("change", renderLogsConsole);
    $("#btn-clear-logs").addEventListener("click", async () => {
      try {
        await api("/api/logs/clear", { method: "POST" });
        state.logs = [];
        renderLogsConsole();
        showToast("Đã xóa nhật ký máy chủ!");
      } catch (err) {
        showToast(`Lỗi xóa nhật ký: ${err.message}`, "error");
      }
    });
  }

  // Boot
  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    loadInitialState();
    connectSSE();
    state.healthTimer = setInterval(async () => {
      try {
        state.health = await api("/api/system/health");
        renderSystemHealth();
      } catch (_e) {
        // Ignore background ping error
      }
    }, 30000);
  });
})();
