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
    v3: {
      heading: "Studio 3.0 (10 Giai Đoạn)",
      subtitle:
        "Quy trình 10 giai đoạn: Concept Lock · Story QC · 19-Field Shots · World Bible · Storyboard · Idempotent Gen · Multimodal QC · Post-Prod LUFS · 16-Check Master Gate · Recovery",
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
    v3ActiveWs: "dashboard",
    v3FilmId: null,
    v3Overview: null,
    v3SeriesOverview: null,
    v3Models: [],
    v3LoudnessPresets: {},
    v3ApiStages: [],
    v3Storyboard: [],
    v3QcData: null,
    v3CharStates: [],
    v3Backups: [],
    v3LastMasterValidation: null,
    v3LastBackupResult: null,
    v3RefreshTimer: null,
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
    if (viewName === "v3") {
      syncV3FilmSelector();
      if (!state.v3Models.length) loadV3Models();
      if (state.v3FilmId) loadV3Overview();
      else renderV3All();
    }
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

      if (!state.v3FilmId && state.activeFilmId) {
        state.v3FilmId = Number(state.activeFilmId);
      }
      syncV3FilmSelector();
      await Promise.allSettled([loadV3Models(), loadV3Backups()]);
      if (state.v3FilmId) {
        await loadV3Overview();
      } else {
        renderV3All();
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
        syncV3FilmSelector();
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
      renderV3OvernightQueue();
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
      if (state.activeView === "v3" || (state.v3FilmId && fid === Number(state.v3FilmId))) {
        scheduleV3Refresh();
      }
      return;
    }

    if (type === "recovery_completed") {
      loadV3Backups();
      scheduleDetailRefresh("both");
      scheduleV3Refresh();
      return;
    }

    if (
      type.startsWith("v3_") ||
      type.startsWith("stage_") ||
      type.startsWith("qc_") ||
      type.startsWith("render_")
    ) {
      scheduleV3Refresh();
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
      if (state.activeView === "v3") {
        scheduleV3Refresh();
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
        state.v3FilmId = created.id;
        renderFilmsList();
        renderActiveFilm();
        syncV3FilmSelector();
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
        if (Number(state.v3FilmId) === Number(delId)) {
          state.v3FilmId = state.activeFilmId;
          state.v3Overview = null;
        }
        renderFilmsList();
        syncV3FilmSelector();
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

    bindV3Events();
  }

  // ------------------------------------------------------------------------
  // VIEW 5: STUDIO 3.0 (10 GIAI ĐOẠN — 10 WORKSPACES)
  // ------------------------------------------------------------------------

  const V3_STAGE_META = [
    { key: "stage_01_concept", num: "01", title: "Concept & Story Design", ws: "story" },
    { key: "stage_02_script", num: "02", title: "Script & Story QC", ws: "story" },
    { key: "stage_03_breakdown", num: "03", title: "Script Breakdown", ws: "planner" },
    { key: "stage_04_world_bible", num: "04", title: "Character & World Bible", ws: "bible" },
    { key: "stage_05_storyboard", num: "05", title: "Storyboard & Shot Design", ws: "storyboard" },
    { key: "stage_06_refs_frames", num: "06", title: "Refs & Frame Registry", ws: "storyboard" },
    { key: "stage_07_video_gen", num: "07", title: "Video & Dialogue Gen", ws: "queue" },
    { key: "stage_08_multimodal_qc", num: "08", title: "Multimodal QC", ws: "qc" },
    { key: "stage_09_postprod", num: "09", title: "Post-Production LUFS", ws: "render" },
    { key: "stage_10_final_master", num: "10", title: "Final Master Gate", ws: "master" },
  ];

  const V3_CONCEPT_FIELDS = [
    "title",
    "logline",
    "theme",
    "genre",
    "tone",
    "audience",
    "setting",
    "main_conflict",
    "stakes",
    "story_type_combination",
    "b_story",
    "ending_strategy",
  ];

  const V3_CHARACTER_FIELDS = [
    "character_id",
    "name",
    "role",
    "archetype",
    "physical_appearance",
    "personality",
    "ghost",
    "lie",
    "want",
    "need",
    "character_arc",
    "relationships",
    "voice_profile",
  ];

  const V3_SHOT_FIELDS = [
    "shot_id",
    "scene_id",
    "shot_order",
    "intended_duration",
    "shot_type",
    "camera_level",
    "camera_angle",
    "lens",
    "camera_movement",
    "character_ids",
    "prop_ids",
    "location_id",
    "action",
    "dialogue",
    "emotional_beat",
    "lighting",
    "color_palette",
    "sound_requirements",
    "continuity_requirements",
  ];

  const V3_LOUDNESS_DEFAULTS = {
    youtube: -14.0,
    broadcast_ebu: -23.0,
    cinema: -24.0,
    podcast_legacy: -16.0,
  };

  const V3_STAGE10_CHECK_LABELS = {
    file_exists: "1. File master tồn tại",
    file_size: "2. Kích thước hợp lệ (>10KB)",
    ffprobe_streams: "3. FFprobe Stream Probe",
    video_codec: "4. Video Codec chuẩn",
    resolution: "5. Resolution khớp kế hoạch",
    fps: "6. FPS chuẩn",
    aspect_ratio: "7. Aspect Ratio (16:9 / 9:16)",
    duration_positive: "8. Thời lượng dương hợp lệ",
    audio_stream: "9. Audio Stream hợp lệ",
    subtitle: "10. Phụ đề (.SRT/.ASS) khớp thoại",
    scene_order: "11. Thứ tự phân cảnh (Scene Order)",
    shot_coverage: "12. Độ phủ toàn bộ Shot",
    duration_vs_plan: "13. Chênh lệch thời lượng vs kế hoạch",
    black_and_silence_defects: "14. Black Frames & Silent Gaps",
    loudness_and_clipping: "15. Loudness & Audio Clipping",
    full_decode: "16. Full Stream Decode Verification",
  };

  const V3_MODE_DESCRIPTIONS = {
    short_film:
      "SHORT FILM MODE: Cấu trúc gọn, ít nhân vật, thời lượng ngắn, lập shot nhanh, ưu tiên hook · conflict · payoff.",
    feature_film:
      "FEATURE FILM MODE: Act / Sequence Planning, Character Arc Tracking, Long-Form Continuity, Scene Dependency, Narrative Pacing & Production Batching.",
    series:
      "SERIES MODE: Series Bible, Episode Bible, Persistent Character Identity, Relationship Progression, Cross-Episode Continuity & Cliffhanger Tracking.",
  };

  function v3Actor() {
    const inp = $("#v3-human-actor");
    return (inp && inp.value.trim()) || "director";
  }

  function v3NormStatus(raw) {
    const s = String(raw || "NOT_STARTED").trim().toUpperCase();
    const valid = new Set([
      "NOT_STARTED",
      "IN_PROGRESS",
      "BLOCKED",
      "NEEDS_REVIEW",
      "APPROVED",
      "COMPLETED",
      "FAILED",
    ]);
    if (valid.has(s)) return s;
    const legacyMap = {
      IDLE: "NOT_STARTED",
      PENDING: "NOT_STARTED",
      QUEUED: "NOT_STARTED",
      RUNNING: "IN_PROGRESS",
      STOPPED: "BLOCKED",
      PAUSED: "BLOCKED",
      ERROR: "FAILED",
      DONE: "COMPLETED",
    };
    return legacyMap[s] || "NOT_STARTED";
  }

  function v3StatusBadgeHtml(rawStatus) {
    const st = v3NormStatus(rawStatus);
    return `<span class="v3-status-badge status-${esc(st)}">${esc(st)}</span>`;
  }

  function syncV3FilmSelector() {
    const sel = $("#v3-film-select");
    if (!sel) return;
    const films = Array.isArray(state.films) ? state.films : [];
    const currentId = state.v3FilmId ? String(state.v3FilmId) : "";
    const opts = [`<option value="">-- Chọn phim để quản lý 10 giai đoạn --</option>`];
    films.forEach((f) => {
      const mode = f.pipeline_mode || (f.settings && f.settings.pipeline_mode) || "short_film";
      const epTag = f.series_id ? ` [Tập ${f.episode_num || 1}]` : "";
      opts.push(
        `<option value="${f.id}">${esc(f.name)}${esc(epTag)} (#${f.id} · ${esc(mode)})</option>`
      );
    });
    sel.innerHTML = opts.join("");
    if (currentId && films.some((f) => String(f.id) === currentId)) {
      sel.value = currentId;
    } else if (films.length > 0 && !currentId) {
      state.v3FilmId = Number(films[0].id);
      sel.value = String(state.v3FilmId);
    } else {
      sel.value = "";
    }
  }

  function switchV3Workspace(wsName) {
    state.v3ActiveWs = wsName;
    $$("#v3-ws-tabs .v3-ws-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.v3Ws === wsName);
    });
    $$("#view-v3 .v3-ws-pane").forEach((pane) => {
      const match = pane.dataset.v3Pane === wsName;
      pane.classList.toggle("active", match);
      pane.classList.toggle("hidden", !match);
    });
    $$("#v3-stage-rail .v3-stage-node").forEach((node) => {
      node.classList.toggle("active-ws", node.dataset.wsTarget === wsName);
    });
  }

  function scheduleV3Refresh() {
    if (state.v3RefreshTimer) return;
    state.v3RefreshTimer = setTimeout(async () => {
      state.v3RefreshTimer = null;
      if (state.v3FilmId) {
        await loadV3Overview({ fromBackground: true });
      }
    }, 450);
  }

  async function loadV3Models() {
    try {
      const data = await api("/api/v3/models");
      let list = [];
      if (Array.isArray(data)) {
        list = data;
      } else if (data && Array.isArray(data.models)) {
        list = data.models;
      } else if (data && data.models && typeof data.models === "object") {
        list = Object.values(data.models);
      } else if (data && typeof data === "object") {
        list = Object.values(data).filter((x) => x && typeof x === "object" && x.model_id);
      }
      state.v3Models = list;
      if (data && data.loudness_presets && typeof data.loudness_presets === "object") {
        state.v3LoudnessPresets = data.loudness_presets;
      }
      if (data && Array.isArray(data.stages)) {
        state.v3ApiStages = data.stages;
      }
      renderV3ModelSelector();
    } catch (_err) {
      // V3 models endpoint may be unavailable during initial startup
    }
  }

  async function loadV3Backups() {
    try {
      const data = await api("/api/v3/backups");
      state.v3Backups = Array.isArray(data && data.backups) ? data.backups : [];
      renderV3Recovery(state.v3Overview);
    } catch (_err) {
      // Ignore transient backup list errors
    }
  }

  async function loadV3Overview(options = {}) {
    const fid = Number(state.v3FilmId || 0);
    if (!fid) {
      state.v3Overview = null;
      state.v3SeriesOverview = null;
      state.v3Storyboard = [];
      state.v3QcData = null;
      state.v3CharStates = [];
      renderV3All();
      return;
    }

    try {
      const [ovRes, sbRes, qcRes, csRes] = await Promise.allSettled([
        api(`/api/v3/films/${fid}/overview`),
        api(`/api/v3/films/${fid}/storyboard`),
        api(`/api/v3/films/${fid}/qc`),
        api(`/api/v3/films/${fid}/character-states`),
      ]);

      if (ovRes.status === "fulfilled" && ovRes.value) {
        state.v3Overview = ovRes.value;
        const sid =
          (ovRes.value.film && ovRes.value.film.series_id) || ovRes.value.series_id || null;
        if (sid) {
          try {
            state.v3SeriesOverview = await api(`/api/v3/series/${Number(sid)}/overview`);
          } catch (_e) {
            state.v3SeriesOverview = null;
          }
        } else {
          state.v3SeriesOverview = null;
        }
      }
      if (sbRes.status === "fulfilled" && sbRes.value) {
        const sb = sbRes.value;
        state.v3Storyboard = Array.isArray(sb)
          ? sb
          : Array.isArray(sb.storyboard_assets)
          ? sb.storyboard_assets
          : Array.isArray(sb.storyboard)
          ? sb.storyboard
          : Array.isArray(sb.items)
          ? sb.items
          : Array.isArray(sb.shots)
          ? sb.shots
          : [];
      }
      if (qcRes.status === "fulfilled" && qcRes.value) {
        state.v3QcData = qcRes.value;
      }
      if (csRes.status === "fulfilled" && csRes.value) {
        const cs = csRes.value;
        state.v3CharStates = Array.isArray(cs)
          ? cs
          : Array.isArray(cs.character_states)
          ? cs.character_states
          : Array.isArray(cs.items)
          ? cs.items
          : [];
      }

      renderV3All(options);
    } catch (err) {
      if (!options.fromBackground) {
        showToast(`Không tải được dữ liệu Studio 3.0: ${err.message}`, "error");
      }
    }
  }

  function renderV3All(options = {}) {
    const ov = state.v3Overview;
    const hasFilm = Boolean(state.v3FilmId && ov);
    const emptyHint = $("#v3-empty-hint");
    if (emptyHint) emptyHint.classList.toggle("hidden", hasFilm);

    renderV3StageRail(ov);
    renderV3Dashboard(ov);
    renderV3OvernightQueue();
    renderV3ModelSelector();

    if (options.fromBackground && isEditingInside("#view-v3")) {
      renderV3Recovery(ov);
      return;
    }

    renderV3Story(ov);
    renderV3WorldBible(ov);
    renderV3Planner(ov);
    renderV3Storyboard(ov);
    renderV3Queue(ov);
    renderV3QcDashboard(ov);
    renderV3RenderStatus(ov);
    renderV3MasterApproval(ov);
    renderV3Recovery(ov);
  }

  function getV3StageMap(ov) {
    const map = {};
    if (!ov) return map;
    const raw = ov.stage_states || ov.stages || {};
    if (Array.isArray(raw)) {
      raw.forEach((st) => {
        if (st && (st.stage_name || st.code)) {
          map[st.stage_name || st.code] = st;
        }
      });
    } else if (raw && typeof raw === "object") {
      Object.entries(raw).forEach(([k, v]) => {
        map[k] = typeof v === "string" ? { stage_name: k, status: v } : v || {};
      });
    }
    return map;
  }

  function renderV3StageRail(ov) {
    const rail = $("#v3-stage-rail");
    if (!rail) return;
    const film = (ov && (ov.film || ov)) || {};
    const stageMap = getV3StageMap(ov);
    const overallStatus = v3NormStatus(
      (ov && (ov.overall_status || ov.v3_status)) || film.status || "NOT_STARTED"
    );
    const badge = $("#v3-active-film-badge");
    if (badge) {
      badge.className = `v3-status-badge status-${overallStatus}`;
      badge.textContent = overallStatus;
    }

    const mode =
      (ov && (ov.pipeline_mode || film.pipeline_mode || (film.settings && film.settings.pipeline_mode))) ||
      "short_film";
    const modeSel = $("#v3-pipeline-mode-select");
    if (modeSel && !isEditingInside("#v3-pipeline-mode-select")) {
      modeSel.value = mode;
    }

    const seriesBanner = $("#v3-series-context-banner");
    if (seriesBanner) {
      const seriesCtx = (ov && ov.series_continuity) || null;
      const isSeries = mode === "series" || Boolean(film.series_id) || Boolean(seriesCtx);
      seriesBanner.classList.toggle("hidden", !isSeries || !ov);
      if (isSeries && ov) {
        const epNum = film.episode_num || (seriesCtx && seriesCtx.episode_num) || 1;
        const sId = film.series_id || (seriesCtx && seriesCtx.series_id) || "--";
        $("#v3-series-context-text").textContent =
          `Series #${sId} · Tập ${epNum} — Persistent Character Identity, Relationship Progression & Cliffhanger Tracking`;
      }
    }

    rail.innerHTML = V3_STAGE_META.map((meta) => {
      const stObj = stageMap[meta.key] || {};
      const status = v3NormStatus(stObj.status || "NOT_STARTED");
      const dirty = Boolean(stObj.dirty);
      const activeCls = state.v3ActiveWs === meta.ws ? "active-ws" : "";
      const dirtyCls = dirty ? "is-dirty" : "";
      return `
        <button type="button" class="v3-stage-node ${activeCls} ${dirtyCls}" data-stage-key="${esc(
          meta.key
        )}" data-ws-target="${esc(meta.ws)}">
          <div class="v3-stage-top">
            <span class="v3-stage-num">Stage ${meta.num}</span>
            ${v3StatusBadgeHtml(status)}
          </div>
          <div class="v3-stage-title">${esc(meta.title)}</div>
          ${dirty ? `<span class="badge badge-gold">⚠ Dirty</span>` : ""}
        </button>
      `;
    }).join("");

    rail.querySelectorAll(".v3-stage-node").forEach((btn) => {
      btn.addEventListener("click", () => {
        switchV3Workspace(btn.dataset.wsTarget || "dashboard");
      });
    });
  }

  function renderV3Dashboard(ov) {
    const modeBox = $("#v3-mode-summary");
    const metricsEl = $("#v3-dash-metrics");
    const seriesBox = $("#v3-series-continuity-box");
    const dirtyEl = $("#v3-dash-dirty-list");
    if (!ov) {
      if (metricsEl) metricsEl.innerHTML = "";
      if (dirtyEl) dirtyEl.innerHTML = `<div class="empty-hint">Chưa chọn dự án phim.</div>`;
      return;
    }

    const film = ov.film || ov;
    const mode = ov.pipeline_mode || film.pipeline_mode || "short_film";
    if (modeBox) {
      modeBox.innerHTML = `<strong>${esc(mode)}</strong> — ${esc(V3_MODE_DESCRIPTIONS[mode] || "")}`;
    }

    const stageMap = getV3StageMap(ov);
    const stagesArr = Object.values(stageMap);
    const doneStages = stagesArr.filter((s) =>
      ["COMPLETED", "APPROVED"].includes(v3NormStatus(s.status))
    ).length;
    const shots = Array.isArray(ov.shots) ? ov.shots : [];
    const jobs = Array.isArray(ov.generation_jobs) ? ov.generation_jobs : [];
    const dirtyItems = [];
    (ov.artifact_manifests || ov.artifact_manifest || []).forEach((m) => {
      if (m && m.dirty) dirtyItems.push({ ...m, entity_type: m.artifact_type || "artifact_manifest" });
    });
    (ov.reference_assets || []).forEach((r) => {
      if (r && r.dirty) dirtyItems.push({ ...r, entity_type: r.entity_type || "reference_asset" });
    });
    (ov.storyboard_assets || []).forEach((sb) => {
      if (sb && sb.dirty) dirtyItems.push({ ...sb, entity_type: "storyboard_asset" });
    });
    (ov.scenes || []).forEach((sc) => {
      if (sc && sc.dirty) dirtyItems.push({ ...sc, entity_type: "scene" });
    });
    (ov.character_states || []).forEach((cs) => {
      if (cs && cs.dirty) dirtyItems.push({ ...cs, entity_type: "character_state" });
    });
    const durTotals = ov.duration_totals || {};
    const plannedSec = Number(
      durTotals.total_planned_duration ||
        shots.reduce((acc, s) => acc + Number(s.intended_duration || s.duration_sec || 0), 0)
    );

    if (metricsEl) {
      metricsEl.innerHTML = `
        <div class="v3-kpi-box"><span>Giai đoạn hoàn tất</span><strong>${doneStages}/10 (${esc(
        ov.progress_v3 ?? 0
      )}%)</strong></div>
        <div class="v3-kpi-box"><span>Tổng số Shots</span><strong>${shots.length}</strong></div>
        <div class="v3-kpi-box"><span>Thời lượng dự kiến</span><strong>${plannedSec.toFixed(1)}s</strong></div>
        <div class="v3-kpi-box"><span>Generation Jobs</span><strong>${jobs.length}</strong></div>
        <div class="v3-kpi-box"><span>Tài nguyên Dirty</span><strong>${dirtyItems.length}</strong></div>
        <div class="v3-kpi-box"><span>Concept Lock</span><strong>${
          ov.concept_locked || (ov.active_version && ov.active_version.locked) ? "LOCKED" : "OPEN"
        }</strong></div>
      `;
    }

    if (seriesBox) {
      const sv = state.v3SeriesOverview;
      if (sv && sv.series) {
        const pChars = Array.isArray(sv.persistent_characters) ? sv.persistent_characters.length : 0;
        const rels = Array.isArray(sv.relationship_progression) ? sv.relationship_progression.length : 0;
        const hooks = Array.isArray(sv.cliffhangers) ? sv.cliffhangers : [];
        const audit = sv.continuity_audit || null;
        seriesBox.innerHTML = `
          <div><strong>Series Bible: ${esc(sv.series.name || `#${sv.series.id}`)}</strong></div>
          <div>Nhân vật xuyên suốt: <strong>${pChars}</strong> · Mốc quan hệ: <strong>${rels}</strong> · Cliffhangers: <strong>${
          hooks.length
        }</strong></div>
          ${
            audit
              ? `<div style="margin-top:4px;">Continuity Audit: <strong>${
                  audit.passed ? "PASS" : `${audit.issue_count || 0} issues`
                }</strong> (${audit.warning_count || 0} warnings) — ${esc(audit.summary || "")}</div>`
              : ""
          }
        `;
      } else if (film.series_id) {
        seriesBox.textContent = `Liên kết Series #${film.series_id} · Tập ${film.episode_num || 1}`;
      } else {
        seriesBox.textContent = "Phim độc lập (không gắn Series). Chuyển sang mode 'series' khi cần quản lý nhiều tập.";
      }
    }

    if (dirtyEl) {
      if (!dirtyItems.length) {
        dirtyEl.innerHTML = `<div class="empty-hint">Không có tài nguyên nào bị đánh dấu dirty.</div>`;
      } else {
        dirtyEl.innerHTML = dirtyItems
          .map(
            (d) => `
            <div class="v3-item-card is-dirty" style="margin-bottom:8px;">
              <div class="cast-head">
                <strong>${esc(d.artifact_type || d.entity_type || d.table || "Artifact")} #${esc(
              d.unique_id || d.id || ""
            )}</strong>
                <span class="badge badge-gold">DIRTY</span>
              </div>
              <small>${esc(d.dirty_reason || d.reason || "Upstream changed")}</small>
            </div>
          `
          )
          .join("");
      }
    }
  }

  function renderV3Story(ov) {
    const badge = $("#v3-concept-lock-badge");
    const beatsWrap = $("#v3-story-beats-wrap");
    const qcWrap = $("#v3-story-qc-wrap");
    if (!ov) {
      V3_CONCEPT_FIELDS.forEach((f) => {
        const el = $(`#v3-c-${f}`);
        if (el) el.value = "";
      });
      if (badge) {
        badge.className = "badge badge-outline";
        badge.textContent = "Chưa chọn phim";
      }
      if (beatsWrap) beatsWrap.innerHTML = `<div class="empty-hint">Chưa có dữ liệu Stage 02.</div>`;
      if (qcWrap) qcWrap.innerHTML = `<div class="empty-hint">Chưa có báo cáo Story QC.</div>`;
      return;
    }

    const version = ov.active_version || ov.film_version || {};
    const concept = ov.concept || version.concept || {};
    const locked = Boolean(ov.concept_locked ?? version.locked);
    const film = ov.film || ov;

    V3_CONCEPT_FIELDS.forEach((field) => {
      const el = $(`#v3-c-${field}`);
      if (!el) return;
      let val = concept[field];
      if (!val && field === "title") val = film.name || "";
      if (!val && field === "logline") val = film.idea || "";
      el.value = val || "";
    });

    if (badge) {
      badge.className = locked ? "badge badge-emerald" : "badge badge-gold";
      badge.textContent = locked
        ? `🔒 Đã khóa (v${version.version_num || 1})`
        : `🔓 Chưa khóa (v${version.version_num || 1})`;
    }

    const treatment = ov.treatment || version.treatment || {};
    const beats = treatment.beats || treatment.story_beats || ov.story_beats || {};
    if (beatsWrap) {
      const keys = Object.keys(beats);
      if (!keys.length) {
        beatsWrap.innerHTML = `<div class="empty-hint">Chưa phát triển kịch bản Stage 02. Bấm "▶ Chạy Stage 02" sau khi khóa Concept.</div>`;
      } else {
        beatsWrap.innerHTML = keys
          .map(
            (k) => `
            <div class="v3-kv-item">
              <small>${esc(k)}</small>
              <div>${esc(typeof beats[k] === "object" ? JSON.stringify(beats[k]) : beats[k])}</div>
            </div>
          `
          )
          .join("");
      }
    }

    const storyQc = ov.story_qc || version.story_qc || {};
    if (qcWrap) {
      const checks =
        storyQc.criteria ||
        (storyQc.checks && storyQc.checks.criteria) ||
        storyQc.checks ||
        storyQc.objective_checks ||
        {};
      const techFails = Array.isArray(storyQc.objective_failures) ? storyQc.objective_failures : [];
      const artNotes = Array.isArray(storyQc.subjective_observations)
        ? storyQc.subjective_observations
        : Array.isArray(storyQc.subjective_notes)
        ? storyQc.subjective_notes
        : Array.isArray(storyQc.artistic_observations)
        ? storyQc.artistic_observations
        : storyQc.checks && Array.isArray(storyQc.checks.subjective_observations)
        ? storyQc.checks.subjective_observations
        : [];
      const fmtStoryItem = (it) => {
        if (typeof it === "string") return it;
        if (it && typeof it === "object") {
          const head = it.criterion ? `[${it.criterion}] ` : "";
          const body = it.reason || (Array.isArray(it.notes) ? it.notes.join("; ") : "") || JSON.stringify(it);
          return `${head}${body}`;
        }
        return String(it || "");
      };
      const keys = Object.keys(checks);
      if (!keys.length && !storyQc.summary) {
        qcWrap.innerHTML = `<div class="empty-hint">Chưa có báo cáo Story QC 10 tiêu chí.</div>`;
      } else {
        const rows = keys
          .map((k) => {
            const c = checks[k] || {};
            const ok = c.passed !== false && c.status !== "FAIL";
            const reasonTxt =
              c.detail ||
              c.reason ||
              (Array.isArray(c.reasons) ? c.reasons.join("; ") : "") ||
              (Array.isArray(c.findings) && c.findings.length ? c.findings.join("; ") : "") ||
              c.status ||
              "";
            return `
              <div class="v3-check-row ${ok ? "pass" : "fail"}">
                <span><strong>${esc(k)}</strong> — ${esc(reasonTxt)}</span>
                <span class="badge ${ok ? "badge-emerald" : "badge-danger"}">${ok ? "PASS" : "FAIL"}</span>
              </div>
            `;
          })
          .join("");
        qcWrap.innerHTML = `
          <div class="v3-box-muted">
            <strong>Tổng quan Story QC:</strong> ${esc(storyQc.summary || storyQc.verdict || "")}
            · <em>needs_user_approval=${String(storyQc.needs_user_approval !== false)}</em>
          </div>
          ${rows}
          ${
            techFails.length
              ? `<div class="v3-dirty-banner"><strong>Lỗi kỹ thuật khách quan:</strong> ${esc(
                  techFails.map(fmtStoryItem).join(" | ")
                )}</div>`
              : ""
          }
          ${
            artNotes.length
              ? `<div class="hook-callout"><strong>Gợi ý nghệ thuật chủ quan (con người tự quyết):</strong> ${esc(
                  artNotes.map(fmtStoryItem).join(" | ")
                )}</div>`
              : ""
          }
        `;
      }
    }
  }

  function renderV3WorldBible(ov) {
    const dirtyBadge = $("#v3-bible-dirty-badge");
    const dirtyDetails = $("#v3-bible-dirty-details");
    const charsEl = $("#v3-characters-list");
    const locsEl = $("#v3-locations-list");
    const propsEl = $("#v3-props-list");
    const csTableEl = $("#v3-char-states-table");

    if (!ov) {
      if (charsEl) charsEl.innerHTML = `<div class="empty-hint">Chưa chọn phim.</div>`;
      if (locsEl) locsEl.innerHTML = "";
      if (propsEl) propsEl.innerHTML = "";
      if (csTableEl) csTableEl.innerHTML = "";
      return;
    }

    const characters = Array.isArray(ov.characters) ? ov.characters : [];
    const locations = Array.isArray(ov.locations) ? ov.locations : [];
    const props = Array.isArray(ov.props) ? ov.props : [];
    const scenes = Array.isArray(ov.scenes) ? ov.scenes : [];
    const shots = Array.isArray(ov.shots) ? ov.shots : [];
    const charStates = state.v3CharStates.length
      ? state.v3CharStates
      : Array.isArray(ov.character_states)
      ? ov.character_states
      : [];

    const dirtyStates = charStates.filter((cs) => cs.dirty);
    const dirtyScenes = scenes.filter((sc) => sc.dirty);
    const dirtyRefs = (ov.reference_assets || []).filter((r) => r.dirty);
    const dirtyCount = dirtyStates.length + dirtyScenes.length + dirtyRefs.length;

    if (dirtyBadge) {
      dirtyBadge.className = dirtyCount > 0 ? "badge badge-gold" : "badge badge-emerald";
      dirtyBadge.textContent = dirtyCount > 0 ? `⚠ ${dirtyCount} dirty` : "✓ Đồng bộ";
    }
    if (dirtyDetails) {
      dirtyDetails.classList.toggle("hidden", dirtyCount === 0);
      if (dirtyCount > 0) {
        dirtyDetails.textContent = `Phát hiện ${dirtyCount} bản ghi cần kiểm tra lại do thay đổi dữ liệu nguồn (Scenes dirty: ${dirtyScenes.length}, Character States dirty: ${dirtyStates.length}, References dirty: ${dirtyRefs.length}).`;
      }
    }

    if (charsEl) {
      if (!characters.length) {
        charsEl.innerHTML = `<div class="empty-hint">Chưa có hồ sơ nhân vật Stage 04.</div>`;
      } else {
        charsEl.innerHTML = characters
          .map((ch) => {
            const cid = ch.id || ch.character_id || ch.char_key || ch.name;
            const meta = ch.metadata && typeof ch.metadata === "object" ? ch.metadata : {};
            const fieldsHtml = V3_CHARACTER_FIELDS.map((fk) => {
              let val = ch[fk];
              if (val === undefined && fk === "character_id") val = ch.char_key || ch.id;
              if (val === undefined && fk === "physical_appearance") val = ch.appearance || meta.physical_appearance;
              if (val === undefined) val = meta[fk];
              if (typeof val === "object" && val !== null) val = JSON.stringify(val);
              return `<div class="v3-kv-item"><small>${esc(fk)}</small><div>${esc(val || "—")}</div></div>`;
            }).join("");
            return `
              <div class="v3-item-card">
                <div class="cast-head">
                  <strong>${esc(ch.name || cid)}</strong>
                  <span class="badge ${ch.identity_locked ? "badge-emerald" : "badge-gold"}">
                    ${ch.identity_locked ? "🔒 Identity Locked" : "🔓 Unlocked"}
                  </span>
                </div>
                <div class="v3-kv-grid">${fieldsHtml}</div>
                <div class="form-row-2" style="margin-top:6px;">
                  <input type="text" class="v3-char-app-input" value="${esc(
                    ch.physical_appearance || ch.appearance || ""
                  )}" placeholder="Chỉnh ngoại hình..." />
                  <input type="text" class="v3-char-cos-input" value="${esc(
                    ch.costume_default || ch.wardrobe || ""
                  )}" placeholder="Trang phục mặc định..." />
                </div>
                <button type="button" class="btn btn-emerald-outline btn-xs v3-btn-save-char" data-char-id="${esc(
                  cid
                )}">
                  💾 Cập nhật Nhân Vật (Đánh dấu Dirty phụ thuộc)
                </button>
              </div>
            `;
          })
          .join("");

        charsEl.querySelectorAll(".v3-btn-save-char").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const card = btn.closest(".v3-item-card");
            const appVal = card.querySelector(".v3-char-app-input").value.trim();
            const cosVal = card.querySelector(".v3-char-cos-input").value.trim();
            try {
              await api(`/api/films/${state.v3FilmId}/characters/${encodeURIComponent(btn.dataset.charId)}`, {
                method: "PUT",
                body: { appearance: appVal, physical_appearance: appVal, wardrobe: cosVal, costume_default: cosVal },
              });
              showToast("Đã cập nhật nhân vật & đánh dấu phụ thuộc!");
              await loadV3Overview();
            } catch (err) {
              showToast(`Lỗi cập nhật nhân vật: ${err.message}`, "error");
            }
          });
        });
      }
    }

    if (locsEl) {
      locsEl.innerHTML = locations.length
        ? locations
            .map((loc) => {
              const variants = Array.isArray(loc.lighting_variants)
                ? loc.lighting_variants.map((v) => (typeof v === "string" ? v : v.label || v.lighting || JSON.stringify(v))).join(", ")
                : "";
              return `
                <div class="v3-item-card">
                  <div class="cast-head">
                    <strong>${esc(loc.name || loc.location_key)}</strong>
                    <span class="badge badge-jade">${esc(loc.time_of_day_default || "day")}</span>
                  </div>
                  <small>${esc(loc.description || "")}</small>
                  <small>Kiến trúc: ${esc(loc.architecture_style || "—")} · Bảng màu: ${esc(
                loc.color_palette || "—"
              )}</small>
                  ${variants ? `<small>Biến thể ánh sáng: ${esc(variants)}</small>` : ""}
                </div>
              `;
            })
            .join("")
        : `<div class="empty-hint">Chưa có bối cảnh nào.</div>`;
    }

    if (propsEl) {
      propsEl.innerHTML = props.length
        ? props
            .map(
              (pr) => `
              <div class="v3-item-card">
                <div class="cast-head">
                  <strong>${esc(pr.name || pr.prop_key)}</strong>
                  <span class="badge badge-outline">Prop</span>
                </div>
                <small>${esc(pr.description || "")}</small>
                <small>Chất liệu: ${esc(pr.material_details || "—")} · Quy tắc: ${esc(
                pr.continuity_rules || "—"
              )}</small>
              </div>
            `
            )
            .join("")
        : `<div class="empty-hint">Chưa có đạo cụ nào.</div>`;
    }

    // Populate character_states dropdowns
    const csCharSel = $("#v3-cs-character");
    const csSceneSel = $("#v3-cs-scene");
    const csShotSel = $("#v3-cs-shot");
    if (csCharSel) {
      csCharSel.innerHTML = characters.length
        ? characters
            .map((c) => `<option value="${esc(c.id)}">${esc(c.name)} (#${esc(c.id)})</option>`)
            .join("")
        : `<option value="">-- Chưa có nhân vật --</option>`;
    }
    if (csSceneSel) {
      csSceneSel.innerHTML = scenes.length
        ? scenes
            .map(
              (s) =>
                `<option value="${esc(s.id || s.scene_num)}">Cảnh ${esc(s.scene_num || s.id)}: ${esc(
                  s.title || ""
                )}</option>`
            )
            .join("")
        : `<option value="">-- Chưa có cảnh --</option>`;
    }
    if (csShotSel) {
      const opts = [`<option value="">(Áp dụng toàn cảnh)</option>`];
      shots.forEach((sh) => {
        opts.push(`<option value="${esc(sh.id)}">Shot #${esc(sh.shot_order || sh.shot_num || sh.id)}</option>`);
      });
      csShotSel.innerHTML = opts.join("");
    }

    if (csTableEl) {
      if (!charStates.length) {
        csTableEl.innerHTML = `<div class="empty-hint">Chưa có bản ghi character_states theo từng cảnh/shot.</div>`;
      } else {
        const rows = charStates
          .map(
            (cs) => `
            <tr>
              <td><strong>${esc(cs.character_name || cs.character_id)}</strong></td>
              <td>Cảnh ${esc(cs.scene_id || "—")} ${cs.shot_id ? `/ Shot #${esc(cs.shot_id)}` : ""}</td>
              <td>${esc(cs.costume || "—")}</td>
              <td>${esc(cs.physical_state || "—")}</td>
              <td>${esc(cs.emotional_state || "—")}</td>
              <td>${
                cs.dirty
                  ? `<span class="badge badge-gold">DIRTY: ${esc(cs.dirty_reason || "")}</span>`
                  : `<span class="badge badge-emerald">CLEAN</span>`
              }</td>
            </tr>
          `
          )
          .join("");
        csTableEl.innerHTML = `
          <div class="v3-table-scroll">
            <table class="studio-table">
              <thead>
                <tr>
                  <th>Nhân vật</th>
                  <th>Cảnh / Shot</th>
                  <th>Trang phục</th>
                  <th>Thể trạng</th>
                  <th>Cảm xúc</th>
                  <th>Trạng thái</th>
                </tr>
              </thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
        `;
      }
    }
  }

  function renderV3Planner(ov) {
    const totalsEl = $("#v3-duration-totals");
    const treeEl = $("#v3-breakdown-tree");
    const tableEl = $("#v3-shots-planner-table");
    if (!ov) {
      if (totalsEl) totalsEl.innerHTML = "";
      if (treeEl) treeEl.innerHTML = `<div class="empty-hint">Chưa chọn phim.</div>`;
      if (tableEl) tableEl.innerHTML = "";
      return;
    }

    const acts = Array.isArray(ov.acts) ? ov.acts : [];
    const sequences = Array.isArray(ov.sequences) ? ov.sequences : [];
    const scenes = Array.isArray(ov.scenes) ? ov.scenes : [];
    const shots = Array.isArray(ov.shots) ? ov.shots : [];
    const totals = ov.duration_totals || {};

    const totalDur = Number(
      totals.total_planned_duration ||
        shots.reduce((acc, s) => acc + Number(s.intended_duration || s.duration_sec || 0), 0)
    );
    const dlgDur = Number(totals.dialogue_duration || 0);
    const actDur = Number(totals.action_duration || 0);
    const trDur = Number(totals.transition_duration || 0);
    const postBuf = Number(totals.postprod_buffer || 0);

    if (totalsEl) {
      totalsEl.innerHTML = `
        <div class="v3-kpi-box"><span>total_planned_duration</span><strong>${totalDur.toFixed(1)}s</strong></div>
        <div class="v3-kpi-box"><span>dialogue_duration</span><strong>${dlgDur.toFixed(1)}s</strong></div>
        <div class="v3-kpi-box"><span>action_duration</span><strong>${actDur.toFixed(1)}s</strong></div>
        <div class="v3-kpi-box"><span>transition_duration</span><strong>${trDur.toFixed(1)}s</strong></div>
        <div class="v3-kpi-box"><span>postprod_buffer</span><strong>${postBuf.toFixed(1)}s</strong></div>
      `;
    }

    if (treeEl) {
      if (!acts.length && !sequences.length && !scenes.length) {
        treeEl.innerHTML = `<div class="empty-hint">Chưa phân rã Acts / Sequences / Scenes. Bấm "▶ Chạy Stage 03 Breakdown".</div>`;
      } else if (!acts.length && scenes.length) {
        treeEl.innerHTML = `
          <div class="v3-box-muted">
            <strong>Cấu trúc rút gọn (Short Film):</strong> ${scenes.length} Scenes · ${shots.length} Shots
          </div>
          ${scenes
            .map(
              (sc) => `
              <div class="v3-item-card">
                <div class="cast-head">
                  <strong>Scene ${esc(sc.scene_num || sc.id)}: ${esc(sc.title || "")}</strong>
                  <span class="badge badge-jade">${esc(sc.target_duration_sec || 0)}s</span>
                </div>
                <small>${esc(sc.summary || "")} · Địa điểm: ${esc(sc.location_name || "—")} (${esc(
                sc.time_of_day || "day"
              )})</small>
              </div>
            `
            )
            .join("")}
        `;
      } else {
        treeEl.innerHTML = `
          <div class="v3-box-muted">
            <strong>Cấu trúc phân tầng:</strong> ${acts.length} Acts · ${sequences.length} Sequences · ${
          scenes.length
        } Scenes · ${shots.length} Shots
          </div>
          ${acts
            .map((a) => {
              const actSeqs = sequences.filter((sq) => Number(sq.act_id) === Number(a.id));
              return `
                <div class="v3-item-card">
                  <div class="cast-head">
                    <strong>Act ${esc(a.act_num || a.id)}: ${esc(a.title || "")}</strong>
                    <span class="badge badge-jade">${esc(a.target_duration_sec || 0)}s</span>
                  </div>
                  <small>${esc(a.summary || a.dramatic_goal || "")}</small>
                  ${actSeqs
                    .map((sq) => {
                      const sqScenes = scenes.filter((sc) => Number(sc.sequence_id) === Number(sq.id));
                      return `
                        <div class="v3-subbox" style="margin-top:6px;">
                          <div><strong>Sequence ${esc(sq.sequence_num || sq.id)}:</strong> ${esc(
                        sq.title || ""
                      )} (${sqScenes.length} scenes)</div>
                          <small>${sqScenes
                            .map((sc) => `Scene ${sc.scene_num || sc.id}: ${sc.title || ""}`)
                            .join(" · ")}</small>
                        </div>
                      `;
                    })
                    .join("")}
                </div>
              `;
            })
            .join("")}
        `;
      }
    }

    if (tableEl) {
      if (!shots.length) {
        tableEl.innerHTML = `<div class="empty-hint">Chưa có danh sách shot V3.</div>`;
      } else {
        const headers = V3_SHOT_FIELDS.map((f) => `<th>${esc(f)}</th>`).join("");
        const rows = shots
          .map((sh) => {
            const cells = V3_SHOT_FIELDS.map((f) => {
              let v = sh[f];
              if (v === undefined && f === "shot_id") v = sh.id;
              if (v === undefined && f === "shot_order") v = sh.shot_num;
              if (v === undefined && f === "intended_duration") v = sh.duration_sec;
              if (v === undefined && f === "dialogue") v = sh.dialogue_text;
              if (Array.isArray(v)) v = v.join(", ");
              else if (typeof v === "object" && v !== null) v = JSON.stringify(v);
              return `<td>${esc(v ?? "—")}</td>`;
            }).join("");
            return `<tr>${cells}</tr>`;
          })
          .join("");
        tableEl.innerHTML = `
          <table class="studio-table">
            <thead><tr>${headers}</tr></thead>
            <tbody>${rows}</tbody>
          </table>
        `;
      }
    }
  }

  function renderV3Storyboard(ov) {
    const grid = $("#v3-storyboard-grid");
    if (!grid) return;
    if (!ov) {
      grid.innerHTML = `<div class="empty-hint">Chưa chọn phim.</div>`;
      return;
    }

    const filter = ($("#v3-sb-filter") && $("#v3-sb-filter").value) || "all";
    const rawItems = state.v3Storyboard.length
      ? state.v3Storyboard
      : Array.isArray(ov.storyboard_assets)
      ? ov.storyboard_assets
      : Array.isArray(ov.shots)
      ? ov.shots
      : [];

    const filtered = rawItems.filter((it) => {
      if (filter === "needs_approval") return !it.approved;
      if (filter === "dirty") return Boolean(it.dirty);
      if (filter === "failed_qc") return ["FAIL", "WARN"].includes(String(it.qc_status || "").toUpperCase());
      return true;
    });

    if (!filtered.length) {
      grid.innerHTML = `<div class="empty-hint">Không có khung hình Storyboard nào khớp bộ lọc.</div>`;
      return;
    }

    const cacheKey = `${state.mediaCacheToken}`;
    grid.innerHTML = filtered
      .map((sb) => {
        const sid = sb.shot_id || sb.id;
        const order = sb.shot_order || sb.shot_num || sid;
        const startImg = sb.start_frame_path || sb.frame_path || "";
        const endImg = sb.end_frame_path || "";
        const qcStatus = String(sb.qc_status || "PENDING").toUpperCase();
        return `
          <article class="shot-card ${sb.dirty ? "is-dirty" : ""}" data-v3-sb-shot="${esc(sid)}">
            <div class="shot-badges">
              <span class="badge badge-emerald">Shot #${esc(order)} · Scene ${esc(sb.scene_id || sb.scene_num || 1)}</span>
              <span class="badge ${sb.approved ? "badge-gold" : "badge-outline"}">${
          sb.approved ? "👑 APPROVED" : "⏳ Chờ duyệt"
        }</span>
              <span class="badge ${
                qcStatus === "PASS" ? "badge-emerald" : qcStatus === "FAIL" ? "badge-danger" : "badge-jade"
              }">QC: ${esc(qcStatus)}</span>
              ${sb.dirty ? `<span class="badge badge-gold">⚠ Dirty</span>` : ""}
            </div>

            <div class="shot-media-grid">
              <div class="shot-media-slot">
                ${
                  startImg
                    ? `<img src="${esc(mediaUrl(startImg, cacheKey))}" alt="Start Frame" loading="lazy" />`
                    : `<div class="media-placeholder">🖼 Start Frame<br/><small>Chưa tạo</small></div>`
                }
              </div>
              <div class="shot-media-slot">
                ${
                  endImg
                    ? `<img src="${esc(mediaUrl(endImg, cacheKey))}" alt="End Frame" loading="lazy" />`
                    : `<div class="media-placeholder">🎞 End Frame<br/><small>Chưa tạo</small></div>`
                }
              </div>
            </div>

            <div class="form-row-2">
              <div class="form-group" style="margin-bottom:4px;">
                <label>Shot Type / Level / Composition</label>
                <input type="text" class="v3-sb-shot-type" value="${esc(sb.shot_type || "")}" placeholder="medium / eye_level / rule_of_thirds" />
              </div>
              <div class="form-group" style="margin-bottom:4px;">
                <label>Lighting / Color Tone</label>
                <input type="text" class="v3-sb-lighting" value="${esc(sb.lighting || "")}" placeholder="jade rim light / cool emerald" />
              </div>
            </div>

            <div class="form-row-2">
              <div class="form-group" style="margin-bottom:4px;">
                <label>Camera Angle</label>
                <input type="text" class="v3-sb-angle" value="${esc(sb.camera_angle || "")}" />
              </div>
              <div class="form-group" style="margin-bottom:4px;">
                <label>Movement Direction</label>
                <input type="text" class="v3-sb-move" value="${esc(sb.movement_direction || "")}" />
              </div>
            </div>

            <div class="form-group" style="margin-bottom:4px;">
              <label>Shot Description &amp; Composition</label>
              <textarea rows="2" class="v3-sb-desc">${esc(sb.shot_description || sb.action || "")}</textarea>
            </div>

            <div class="form-row-2">
              <div class="form-group" style="margin-bottom:4px;">
                <label>Start Frame Description</label>
                <textarea rows="2" class="v3-sb-start">${esc(sb.start_frame_desc || sb.start_frame_description || "")}</textarea>
              </div>
              <div class="form-group" style="margin-bottom:4px;">
                <label>End Frame Description</label>
                <textarea rows="2" class="v3-sb-end">${esc(sb.end_frame_desc || sb.end_frame_description || "")}</textarea>
              </div>
            </div>

            <div class="v3-box-muted" style="font-size:11px;">
              Subject Pos: <strong>${esc(sb.subject_position || "—")}</strong> · Color: <strong>${esc(
          sb.color_tone || "—"
        )}</strong> · Sound: <strong>${esc(
          Array.isArray(sb.sound_cues) ? sb.sound_cues.join(", ") : sb.sound_cues || "—"
        )}</strong>
            </div>

            ${sb.qc_notes ? `<small style="color:#FDE68A;">QC: ${esc(sb.qc_notes)}</small>` : ""}

            <div class="shot-actions">
              <button type="button" class="btn btn-ghost btn-xs v3-btn-sb-save" data-shot-id="${esc(sid)}">
                💾 Lưu Single Shot
              </button>
              <button type="button" class="btn btn-gold-primary btn-xs v3-btn-sb-approve" data-shot-id="${esc(
                sid
              )}" data-sb-id="${esc(sb.shot_id ? sb.id : "")}">
                ✓ Approve Shot
              </button>
            </div>
          </article>
        `;
      })
      .join("");

    grid.querySelectorAll(".v3-btn-sb-save").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const card = btn.closest(".shot-card");
        const sid = btn.dataset.shotId;
        try {
          await api(`/api/v3/films/${state.v3FilmId}/storyboard/${sid}`, {
            method: "PUT",
            body: {
              shot_type: card.querySelector(".v3-sb-shot-type").value.trim(),
              lighting: card.querySelector(".v3-sb-lighting").value.trim(),
              camera_angle: card.querySelector(".v3-sb-angle").value.trim(),
              movement_direction: card.querySelector(".v3-sb-move").value.trim(),
              shot_description: card.querySelector(".v3-sb-desc").value.trim(),
              start_frame_desc: card.querySelector(".v3-sb-start").value.trim(),
              end_frame_desc: card.querySelector(".v3-sb-end").value.trim(),
            },
          });
          showToast(`Đã lưu chỉnh sửa độc lập Shot #${sid}!`);
          await loadV3Overview();
        } catch (err) {
          showToast(`Lỗi lưu Storyboard Shot #${sid}: ${err.message}`, "error");
        }
      });
    });

    grid.querySelectorAll(".v3-btn-sb-approve").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sid = Number(btn.dataset.shotId);
        const sbId = btn.dataset.sbId ? Number(btn.dataset.sbId) : null;
        try {
          await api(`/api/v3/films/${state.v3FilmId}/approvals`, {
            method: "POST",
            body: {
              stage_name: "stage_05_storyboard",
              decision: "APPROVED",
              shot_id: sid,
              ...(sbId ? { storyboard_id: sbId } : {}),
              actor: v3Actor(),
              reason: `Human approved storyboard shot #${sid}`,
            },
          });
          showToast(`Đã phê duyệt Storyboard Shot #${sid}!`, "gold");
          await loadV3Overview();
        } catch (err) {
          showToast(`Lỗi phê duyệt Shot #${sid}: ${err.message}`, "error");
        }
      });
    });
  }

  function renderV3ModelSelector() {
    const sel = $("#v3-model-select");
    const box = $("#v3-model-caps-box");
    if (!sel || !box) return;

    const models = state.v3Models || [];
    if (!models.length) {
      sel.innerHTML = `<option value="veo_3_1">veo_3_1 (Google Veo 3.1)</option>
        <option value="omni_1_2_flash">omni_1_2_flash (Gemini Omni 1.2 Flash)</option>
        <option value="mock_veo">mock_veo (Mock Offline)</option>`;
      box.textContent = "Đang dùng danh sách model mặc định (chưa tải capability từ /api/v3/models).";
      return;
    }

    const prev = sel.value;
    sel.innerHTML = models
      .map((m) => `<option value="${esc(m.model_id)}">${esc(m.display_name || m.model_id)} (${esc(m.media_kind)})</option>`)
      .join("");
    if (prev && models.some((m) => m.model_id === prev)) {
      sel.value = prev;
    }

    const chosen = models.find((m) => m.model_id === sel.value) || models[0];
    if (chosen) {
      const durs = Array.isArray(chosen.supported_durations_sec)
        ? chosen.supported_durations_sec.join(", ")
        : `${chosen.min_duration_sec || 0}..${chosen.max_duration_sec || 0}s`;
      box.innerHTML = `
        <div><strong>${esc(chosen.display_name || chosen.model_id)}</strong> (${esc(chosen.media_kind)})</div>
        <div>Thời lượng hỗ trợ: <code>${esc(durs || "N/A")}</code> · Max refs: <strong>${esc(
        chosen.max_refs ?? 3
      )}</strong></div>
        <div>Native Audio: <strong>${chosen.supports_native_audio ? "Có" : "Không"}</strong> · First/Last Frame: <strong>${
        chosen.supports_first_last_frame ? "Có" : "Không"
      }</strong> · Ingredients: <strong>${chosen.supports_ingredients ? "Có" : "Không"}</strong></div>
      `;
    }
  }

  function renderV3OvernightQueue() {
    const badge = $("#v3-oq-badge");
    const listEl = $("#v3-oq-items");
    if (!badge || !listEl) return;
    const q = state.queue || { items: [], counts: {}, state: "idle" };
    const items = Array.isArray(q.items) ? q.items : [];
    const counts = q.counts || {};
    badge.textContent = `${q.state || "idle"} · ${Number(counts.queued || 0)} chờ`;
    if (!items.length) {
      listEl.innerHTML = `<div class="empty-hint">Chưa có mục hàng đợi nào.</div>`;
      return;
    }
    listEl.innerHTML = items
      .slice(0, 20)
      .map(
        (it) => `
        <div class="queue-item">
          <div class="queue-item-meta">
            <strong>${esc(it.project_name || `${it.project_type} #${it.project_id}`)}</strong>
            <small>${esc(it.step || "all")} ${it.error ? "· " + esc(it.error) : ""}</small>
          </div>
          <div class="queue-item-right">
            ${v3StatusBadgeHtml(it.status)}
            <button type="button" class="btn btn-danger-ghost btn-xs v3-btn-oq-cancel" data-qid="${esc(it.id)}" title="Hủy tác vụ">✕</button>
            <button type="button" class="btn btn-emerald-outline btn-xs v3-btn-oq-resume" data-qid="${esc(it.id)}" title="Tiếp tục tác vụ">▶</button>
          </div>
        </div>
      `
      )
      .join("");

    listEl.querySelectorAll(".v3-btn-oq-cancel").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/v3/queue/${btn.dataset.qid}/cancel`, {
            method: "POST",
            body: { reason: "Cancelled by Studio 3.0 user" },
          });
          showToast(`Đã hủy tác vụ hàng đợi #${btn.dataset.qid}.`);
          scheduleDetailRefresh("both");
        } catch (err) {
          showToast(`Lỗi hủy tác vụ: ${err.message}`, "error");
        }
      });
    });

    listEl.querySelectorAll(".v3-btn-oq-resume").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/v3/queue/${btn.dataset.qid}/resume`, {
            method: "POST",
            body: { auto_start: true },
          });
          showToast(`Đã khôi phục tác vụ hàng đợi #${btn.dataset.qid}!`, "gold");
          scheduleDetailRefresh("both");
        } catch (err) {
          showToast(`Lỗi resume tác vụ: ${err.message}`, "error");
        }
      });
    });
  }

  function renderV3Queue(ov) {
    const listEl = $("#v3-gen-jobs-list");
    if (!listEl) return;
    if (!ov) {
      listEl.innerHTML = `<div class="empty-hint">Chưa chọn phim.</div>`;
      return;
    }
    const jobs = Array.isArray(ov.generation_jobs) ? ov.generation_jobs : [];
    const attempts = Array.isArray(ov.generation_attempts) ? ov.generation_attempts : [];
    if (!jobs.length) {
      listEl.innerHTML = `<div class="empty-hint">Chưa có Generation Job Stage 07 nào.</div>`;
      return;
    }

    listEl.innerHTML = jobs
      .map((jb) => {
        const jbAttempts = attempts.filter((a) => Number(a.job_id) === Number(jb.id));
        const attHtml = jbAttempts.length
          ? jbAttempts
              .map(
                (a) => `
              <div class="v3-take-row">
                <span>Attempt #${esc(a.attempt_num)} · ${esc(a.model_name || "")}</span>
                ${v3StatusBadgeHtml(a.status)}
                <small>Verified: ${a.download_verified ? "OK" : "No"} ${
                  a.error_message ? "· " + esc(a.error_message) : ""
                }</small>
              </div>
            `
              )
              .join("")
          : `<small class="subtext">Chưa có attempt chi tiết.</small>`;
        return `
          <div class="v3-item-card ${v3NormStatus(jb.status) === "FAILED" ? "is-failed" : ""}">
            <div class="cast-head">
              <strong>Shot #${esc(jb.shot_id || jb.target_id || "?")} · ${esc(jb.model_name || "")}</strong>
              ${v3StatusBadgeHtml(jb.status)}
            </div>
            <small>Idempotency: <code>${esc(jb.idempotency_key || "—")}</code> · Attempts: ${esc(
          jb.attempt_count || 0
        )}/${esc(jb.max_attempts || 3)}</small>
            ${jb.error_message ? `<div style="color:#F87171;font-size:12px;">${esc(jb.error_message)}</div>` : ""}
            <div class="v3-stack-list" style="margin-top:4px;">${attHtml}</div>
          </div>
        `;
      })
      .join("");
  }

  function renderV3QcDashboard(ov) {
    const pillsEl = $("#v3-qc-summary-pills");
    const wrapEl = $("#v3-qc-reports-wrap");
    if (!wrapEl) return;
    if (!ov) {
      if (pillsEl) pillsEl.innerHTML = "";
      wrapEl.innerHTML = `<div class="empty-hint">Chưa chọn phim.</div>`;
      return;
    }

    const qcObj = state.v3QcData || {};
    const reports = Array.isArray(qcObj)
      ? qcObj
      : Array.isArray(qcObj.reports)
      ? qcObj.reports
      : Array.isArray(qcObj.qc_reports)
      ? qcObj.qc_reports
      : Array.isArray(ov.qc_reports)
      ? ov.qc_reports
      : [];
    const eligibilityMap = {};
    (Array.isArray(qcObj.shot_eligibility) ? qcObj.shot_eligibility : []).forEach((el) => {
      if (el && el.shot_id != null) eligibilityMap[Number(el.shot_id)] = el;
    });
    const attempts = Array.isArray(ov.generation_attempts) ? ov.generation_attempts : [];
    const shots = Array.isArray(ov.shots) ? ov.shots : [];

    const counts = { PASS: 0, WARN: 0, FAIL: 0, NEEDS_REVIEW: 0 };
    let unverifiedTotal = 0;
    reports.forEach((r) => {
      const v = String(r.verdict || "NEEDS_REVIEW").toUpperCase();
      if (counts[v] !== undefined) counts[v] += 1;
      if (Array.isArray(r.unverified_checks)) unverifiedTotal += r.unverified_checks.length;
    });

    if (pillsEl) {
      pillsEl.innerHTML = `
        <span class="badge badge-emerald">PASS: ${counts.PASS}</span>
        <span class="badge badge-gold">WARN: ${counts.WARN}</span>
        <span class="badge badge-danger">FAIL: ${counts.FAIL}</span>
        <span class="badge badge-jade">NEEDS_REVIEW: ${counts.NEEDS_REVIEW}</span>
        <span class="v3-unverified-pill">Unverified Checks: ${unverifiedTotal}</span>
      `;
    }

    if (!reports.length && !shots.length) {
      wrapEl.innerHTML = `<div class="empty-hint">Chưa có báo cáo QC đa phương thức Stage 08.</div>`;
      return;
    }

    // Group reports by shot_id
    const byShot = new Map();
    shots.forEach((sh) => {
      byShot.set(Number(sh.id), { shot: sh, items: [] });
    });
    reports.forEach((r) => {
      const sid = Number(r.shot_id || 0);
      if (!byShot.has(sid)) byShot.set(sid, { shot: { id: sid, shot_num: sid }, items: [] });
      byShot.get(sid).items.push(r);
    });

    const cacheKey = `${state.mediaCacheToken}`;
    wrapEl.innerHTML = Array.from(byShot.entries())
      .map(([sid, group]) => {
        const sh = group.shot || {};
        const items = group.items || [];
        const shotAttempts = [
          ...(Array.isArray(sh.attempts) ? sh.attempts : []),
          ...attempts.filter(
            (a) => Number(a.shot_id || 0) === sid || items.some((r) => r.attempt_id === a.id)
          ),
        ].filter((att, idx, arr) => arr.findIndex((x) => x.id === att.id) === idx);
        const eligInfo = eligibilityMap[sid] || {
          eligible: sh.master_eligible !== false,
          reason: sh.master_gate_reason || "",
        };
        const anyFail =
          items.some((r) => String(r.verdict || "").toUpperCase() === "FAIL") ||
          eligInfo.eligible === false;
        const reportRows = items
          .map((r) => {
            const verdict = String(r.verdict || "NEEDS_REVIEW").toUpperCase();
            const unverified = Array.isArray(r.unverified_checks) ? r.unverified_checks : [];
            const reasons = Array.isArray(r.failure_reasons) ? r.failure_reasons : [];
            const checksObj = r.checks && typeof r.checks === "object" ? r.checks : {};
            const unverifiedDetails =
              (checksObj.unverified_details && typeof checksObj.unverified_details === "object"
                ? checksObj.unverified_details
                : r.unverified_details) || {};
            const flatChecks = [];
            if (checksObj.visual && typeof checksObj.visual === "object") {
              Object.entries(checksObj.visual).forEach(([k, v]) => flatChecks.push([`visual:${k}`, v]));
            }
            if (checksObj.dialogue && typeof checksObj.dialogue === "object") {
              Object.entries(checksObj.dialogue).forEach(([k, v]) => flatChecks.push([`dlg:${k}`, v]));
            }
            if (!flatChecks.length) {
              Object.entries(checksObj).forEach(([k, v]) => {
                if (
                  ![
                    "objective_failures",
                    "subjective_notes",
                    "warnings",
                    "unverified_details",
                    "retries_exhausted",
                  ].includes(k)
                ) {
                  flatChecks.push([k, v]);
                }
              });
            }
            const criteriaChips = flatChecks
              .map(([ck, cv]) => {
                const cObj = typeof cv === "object" && cv !== null ? cv : { status: String(cv) };
                const cSt = String(cObj.status || (cObj.passed ? "PASS" : "FAIL")).toUpperCase();
                const badgeCls =
                  cSt === "PASS"
                    ? "badge-emerald"
                    : cSt === "UNVERIFIED"
                    ? "badge-gold"
                    : cSt === "FAIL"
                    ? "badge-danger"
                    : "badge-outline";
                return `<span class="badge ${badgeCls}" title="${esc(cObj.detail || cObj.reason || "")}">${esc(
                  ck
                )}: ${esc(cSt)}</span>`;
              })
              .join("");
            return `
              <div class="v3-check-row ${r.technical_passed ? "pass" : "fail"}">
                <div style="flex:1;">
                  <strong>[${esc(r.qc_domain || r.stage_name || "multimodal")}] ${esc(verdict)}</strong>
                  <div>${esc(r.summary || "")}</div>
                  ${
                    criteriaChips
                      ? `<div style="margin-top:5px;display:flex;gap:4px;flex-wrap:wrap;">${criteriaChips}</div>`
                      : ""
                  }
                  ${
                    reasons.length
                      ? `<div style="color:#F87171;margin-top:4px;">Lý do fail: ${esc(reasons.join(" | "))}</div>`
                      : ""
                  }
                  ${
                    unverified.length
                      ? `<div style="margin-top:4px;display:flex;gap:5px;flex-wrap:wrap;">
                          ${unverified
                            .map((u) => {
                              const uName = typeof u === "string" ? u : u.criterion || u.name || JSON.stringify(u);
                              const uWhy = unverifiedDetails[uName] ? ` (${unverifiedDetails[uName]})` : "";
                              return `<span class="v3-unverified-pill" title="${esc(uWhy)}">⚠ Unverified: ${esc(
                                uName
                              )}${esc(uWhy ? " — " + unverifiedDetails[uName] : "")}</span>`;
                            })
                            .join("")}
                        </div>`
                      : ""
                  }
                </div>
                <span class="badge ${
                  verdict === "PASS" ? "badge-emerald" : verdict === "FAIL" ? "badge-danger" : "badge-gold"
                }">${esc(verdict)}</span>
              </div>
            `;
          })
          .join("");

        const takesHtml = shotAttempts.length
          ? shotAttempts
              .map(
                (att) => `
                <div class="v3-take-row ${att.output_path && att.output_path === sh.clip_path ? "selected" : ""}">
                  <span>Take #${esc(att.attempt_num || att.id)} · ${esc(att.model_name || "")} · <code>${esc(
                  (att.content_hash || "").slice(0, 10)
                )}</code></span>
                  <button type="button" class="btn btn-emerald-outline btn-xs v3-btn-select-take" data-shot-id="${sid}" data-attempt-id="${esc(
                  att.id
                )}">
                    ✓ Chọn Take Này (select-take)
                  </button>
                </div>
              `
              )
              .join("")
          : `<small class="subtext">Chưa có take thay thế nào cho Shot #${sid}.</small>`;

        const clipPreview = sh.clip_path
          ? `<div style="margin-bottom:6px;"><video src="${esc(
              mediaUrl(sh.clip_path, cacheKey)
            )}" controls preload="metadata" style="max-height:150px;width:100%;background:#000;border-radius:6px;"></video></div>`
          : "";

        return `
          <div class="v3-item-card ${anyFail ? "is-failed" : ""}" data-qc-shot="${sid}">
            <div class="cast-head">
              <strong>Shot #${esc(sh.shot_order || sh.shot_num || sid)} — ${esc(sh.action || "")}</strong>
              <div class="command-buttons">
                <span class="badge ${eligInfo.eligible ? "badge-emerald" : "badge-danger"}" title="${esc(
          eligInfo.reason || ""
        )}">${eligInfo.eligible ? "✓ Master Eligible" : "⛔ Blocked from Master"}</span>
                ${
                  anyFail
                    ? `<button type="button" class="btn btn-gold-outline btn-xs v3-btn-qc-override" data-shot-id="${sid}">
                        🛡 Phê duyệt ngoại lệ (Human Override)
                      </button>`
                    : ""
                }
              </div>
            </div>
            ${clipPreview}
            ${reportRows || `<small class="subtext">Chưa có kết quả QC cho shot này.</small>`}
            <div class="v3-stack-list" style="margin-top:6px;">${takesHtml}</div>
          </div>
        `;
      })
      .join("");

    wrapEl.querySelectorAll(".v3-btn-select-take").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sid = Number(btn.dataset.shotId);
        const attemptId = Number(btn.dataset.attemptId);
        try {
          await api(`/api/v3/films/${state.v3FilmId}/shots/${sid}/select-take`, {
            method: "POST",
            body: { attempt_id: attemptId, actor: v3Actor(), reason: `Selected take #${attemptId}` },
          });
          state.mediaCacheToken += 1;
          showToast(`Đã chọn lại Take #${attemptId} cho Shot #${sid}!`, "gold");
          await loadV3Overview();
        } catch (err) {
          showToast(`Lỗi chọn take: ${err.message}`, "error");
        }
      });
    });

    wrapEl.querySelectorAll(".v3-btn-qc-override").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sid = Number(btn.dataset.shotId);
        const reason = window.prompt(
          `Nhập lý do phê duyệt ngoại lệ (Override) cho Shot #${sid}:`,
          "Đạo diễn chấp nhận bản quay hiện tại"
        );
        if (!reason) return;
        try {
          await api(`/api/v3/films/${state.v3FilmId}/approvals`, {
            method: "POST",
            body: {
              stage_name: "stage_08_multimodal_qc",
              decision: "EXCEPTION_OVERRIDE",
              shot_id: sid,
              allow_override: true,
              actor: v3Actor(),
              reason,
            },
          });
          showToast(`Đã cấp phê duyệt ngoại lệ QC cho Shot #${sid}!`, "gold");
          await loadV3Overview();
        } catch (err) {
          showToast(`Lỗi phê duyệt ngoại lệ: ${err.message}`, "error");
        }
      });
    });
  }

  function renderV3RenderStatus(ov) {
    const wrap = $("#v3-render-status-wrap");
    if (!wrap) return;
    if (!ov) {
      wrap.innerHTML = `<div class="empty-hint">Chưa chọn phim.</div>`;
      return;
    }

    const film = ov.film || ov;
    const cfg = film.settings || {};
    const jobs = Array.isArray(ov.render_jobs) ? ov.render_jobs : [];
    const latest = jobs[0] || null;

    if (!isEditingInside("#form-v3-render-config")) {
      const plat = (latest && latest.loudness_platform) || cfg.loudness_platform || "youtube";
      const lufs =
        (latest && latest.loudness_target_lufs) ??
        cfg.loudness_target_lufs ??
        V3_LOUDNESS_DEFAULTS[plat] ??
        -14.0;
      $("#v3-render-platform").value = plat;
      $("#v3-render-lufs").value = Number(lufs);
      $("#v3-render-resolution").value = (latest && latest.resolution) || cfg.resolution || "720p";
      $("#v3-include-title-card").checked =
        latest && latest.include_title_card !== undefined
          ? Boolean(latest.include_title_card)
          : cfg.include_title_card !== false;
      $("#v3-include-narrative-cards").checked =
        latest && latest.include_narrative_cards !== undefined
          ? Boolean(latest.include_narrative_cards)
          : Boolean(cfg.include_narrative_cards);
    }

    if (!jobs.length) {
      wrap.innerHTML = `<div class="empty-hint">Chưa có tiến trình Render Stage 09 nào.</div>`;
      return;
    }

    wrap.innerHTML = jobs
      .map((rj) => {
        const manifest = rj.manifest || rj.settings || {};
        return `
          <div class="v3-item-card">
            <div class="cast-head">
              <strong>Render ${esc(rj.render_uid || `#${rj.id}`)}</strong>
              ${v3StatusBadgeHtml(rj.status)}
            </div>
            <div class="v3-kv-grid">
              <div class="v3-kv-item"><small>Platform / Target LUFS</small><div>${esc(
                rj.loudness_platform || "youtube"
              )} (${esc(rj.loudness_target_lufs ?? -14)} LUFS)</div></div>
              <div class="v3-kv-item"><small>Measured LUFS</small><div>${esc(
                rj.measured_lufs ?? "—"
              )}</div></div>
              <div class="v3-kv-item"><small>include_title_card</small><div>${
                rj.include_title_card ? "true" : "false"
              }</div></div>
              <div class="v3-kv-item"><small>include_narrative_cards</small><div>${
                rj.include_narrative_cards ? "true" : "false"
              }</div></div>
            </div>
            ${
              manifest && Object.keys(manifest).length
                ? `<details style="margin-top:6px;"><summary style="cursor:pointer;color:#2DD4BF;">Xem Timeline Manifest JSON</summary><pre style="font-size:11px;overflow:auto;max-height:220px;">${esc(
                    JSON.stringify(manifest, null, 2)
                  )}</pre></details>`
                : ""
            }
          </div>
        `;
      })
      .join("");
  }

  function renderV3MasterApproval(ov) {
    const techEl = $("#v3-master-tech-status");
    const artEl = $("#v3-master-art-status");
    const checksEl = $("#v3-master-16checks-list");
    const histEl = $("#v3-approvals-history");
    const videoWrap = $("#v3-master-video-wrap");
    const videoEl = $("#v3-master-video-player");
    const mp4El = $("#v3-master-dl-mp4");
    const srtEl = $("#v3-master-dl-srt");

    if (!ov) {
      if (checksEl) checksEl.innerHTML = `<div class="empty-hint">Chưa chọn phim.</div>`;
      if (histEl) histEl.innerHTML = "";
      return;
    }

    const film = ov.film || ov;
    const stageMap = getV3StageMap(ov);
    const st10 = stageMap.stage_10_final_master || {};
    const approvals = Array.isArray(ov.approval_records) ? ov.approval_records : [];
    const masterReportRaw =
      state.v3LastMasterValidation ||
      ov.master_validation ||
      (ov.render_jobs && ov.render_jobs[0] && ov.render_jobs[0].metrics && ov.render_jobs[0].metrics.validation) ||
      (ov.render_jobs && ov.render_jobs[0] && ov.render_jobs[0].master_qc) ||
      {};
    const masterReport =
      masterReportRaw && masterReportRaw.report && !masterReportRaw.checks
        ? { ...masterReportRaw, ...masterReportRaw.report }
        : masterReportRaw;

    const techGateStatus = v3NormStatus(
      masterReport.hard_gate_status ||
        (masterReport.passed === true
          ? "COMPLETED"
          : masterReport.passed === false
          ? "FAILED"
          : st10.status === "APPROVED"
          ? "COMPLETED"
          : st10.status || "NOT_STARTED")
    );
    const masterHumanApproved =
      v3NormStatus(st10.status) === "APPROVED" ||
      approvals.some(
        (a) =>
          a.stage_name === "stage_10_final_master" &&
          String(a.decision || "").toUpperCase() === "APPROVED"
      );

    if (techEl) {
      techEl.innerHTML = `${v3StatusBadgeHtml(techGateStatus)} <small>${
        techGateStatus === "COMPLETED"
          ? "Vượt qua tất cả cổng kiểm định kỹ thuật FFprobe/FFmpeg (chưa phải APPROVED nghệ thuật)."
          : techGateStatus === "FAILED"
          ? "Không đạt cổng kiểm định kỹ thuật — bị chặn trước phê duyệt."
          : "Chưa hoàn tất kiểm định kỹ thuật."
      }</small>`;
    }

    if (artEl) {
      const artStatus = masterHumanApproved ? "APPROVED" : "NEEDS_REVIEW";
      artEl.innerHTML = `${v3StatusBadgeHtml(artStatus)} <small>${
        masterHumanApproved
          ? "Đã được con người phê duyệt phát hành."
          : "Chờ con người xem video và bấm Phê Duyệt Master riêng biệt."
      }</small>`;
    }

    const fid = film.id || state.v3FilmId;
    if (film.has_video || film.final_video_path) {
      const vUrl = `/api/films/${fid}/video?t=${encodeURIComponent(state.mediaCacheToken)}`;
      if (mp4El) {
        mp4El.href = `/api/films/${fid}/video`;
        mp4El.classList.remove("disabled");
      }
      if (videoWrap && videoEl) {
        videoWrap.classList.remove("hidden");
        if (videoEl.dataset.loadedSrc !== vUrl) {
          videoEl.src = vUrl;
          videoEl.dataset.loadedSrc = vUrl;
        }
      }
    } else {
      if (mp4El) {
        mp4El.href = "#";
        mp4El.classList.add("disabled");
      }
      if (videoWrap) videoWrap.classList.add("hidden");
    }

    if (srtEl) {
      if (film.has_srt) {
        srtEl.href = `/api/films/${fid}/srt`;
        srtEl.classList.remove("disabled");
      } else {
        srtEl.href = "#";
        srtEl.classList.add("disabled");
      }
    }

    if (checksEl) {
      const checks = masterReport.checks || {};
      const keys = Object.keys(V3_STAGE10_CHECK_LABELS);
      if (!Object.keys(checks).length) {
        checksEl.innerHTML = `<div class="empty-hint">Bấm "🔍 Chạy Kiểm Định 16 Checks" để xem báo cáo FFprobe/FFmpeg.</div>`;
      } else {
        checksEl.innerHTML = keys
          .map((k) => {
            const c = checks[k] || {};
            const ok = c.passed === true || c.ok === true || c.status === "PASS";
            return `
              <div class="v3-check-row ${ok ? "pass" : "fail"}">
                <span><strong>${esc(V3_STAGE10_CHECK_LABELS[k])}</strong><br/><small>${esc(
              c.detail || c.message || c.error || ""
            )}</small></span>
                <span class="badge ${ok ? "badge-emerald" : "badge-danger"}">${ok ? "PASS" : "FAIL"}</span>
              </div>
            `;
          })
          .join("");
      }
    }

    if (histEl) {
      if (!approvals.length) {
        histEl.innerHTML = `<div class="empty-hint">Chưa có bản ghi phê duyệt nào.</div>`;
      } else {
        histEl.innerHTML = approvals
          .map(
            (a) => `
            <div class="v3-item-card">
              <div class="cast-head">
                <strong>${esc(a.stage_name)} · ${esc(a.target_type || "stage")}</strong>
                ${v3StatusBadgeHtml(a.decision)}
              </div>
              <small>Actor: <strong>${esc(a.actor || a.approved_by || "director")}</strong> · ${esc(
              a.created_at || ""
            )}</small>
              <small>${esc(a.reason || a.notes || "")}</small>
            </div>
          `
          )
          .join("");
      }
    }
  }

  function renderV3Recovery(ov) {
    const summaryEl = $("#v3-recovery-status-summary");
    const errListEl = $("#v3-error-history-list");
    const backupsEl = $("#v3-backups-list");

    if (summaryEl) {
      const h = state.health || {};
      const freeTxt = typeof h.free_gb === "number" ? `${h.free_gb.toFixed(2)} GB` : "-- GB";
      const netTxt = h.network_online === false ? "Mất mạng" : "Online";
      summaryEl.innerHTML = `Ổ đĩa trống: <strong>${esc(freeTxt)}</strong> · Mạng: <strong>${esc(
        netTxt
      )}</strong> · Phim đang chọn: <strong>#${esc(state.v3FilmId || "--")}</strong>`;
    }

    if (errListEl) {
      const errors = [];
      if (ov) {
        const film = ov.film || ov;
        if (film.error) errors.push({ src: "Film", msg: film.error, ts: film.updated_at || "" });
        const stageMap = getV3StageMap(ov);
        Object.entries(stageMap).forEach(([k, s]) => {
          if (v3NormStatus(s.status) === "FAILED" || v3NormStatus(s.status) === "BLOCKED") {
            errors.push({ src: k, msg: s.last_error || s.status, ts: s.updated_at || "" });
          }
        });
        (ov.generation_jobs || []).forEach((j) => {
          if (j.error_message) {
            errors.push({ src: `GenJob #${j.id}`, msg: j.error_message, ts: j.finished_at || j.updated_at || "" });
          }
        });
        (ov.render_jobs || []).forEach((r) => {
          if (r.error_message) {
            errors.push({ src: `RenderJob #${r.id}`, msg: r.error_message, ts: r.finished_at || "" });
          }
        });
      }
      (state.logs || [])
        .filter((l) => String(l.level || "").toLowerCase() === "error")
        .slice(-20)
        .forEach((l) => errors.push({ src: "ServerLog", msg: l.message, ts: l.ts || "" }));

      if (!errors.length) {
        errListEl.innerHTML = `<div class="empty-hint">Không có lỗi nào được ghi nhận.</div>`;
      } else {
        errListEl.innerHTML = errors
          .map(
            (e) => `
            <div class="v3-item-card is-failed">
              <div class="cast-head">
                <strong>${esc(e.src)}</strong>
                <small>${esc(e.ts || "")}</small>
              </div>
              <div style="color:#FCA5A5;font-size:12px;">${esc(e.msg)}</div>
            </div>
          `
          )
          .join("");
      }
    }

    if (backupsEl) {
      if (!state.v3Backups.length) {
        backupsEl.innerHTML = `<div class="empty-hint">Chưa có tệp backup nào trong thư mục backups/.</div>`;
      } else {
        backupsEl.innerHTML = state.v3Backups
          .map(
            (b) => `
            <div class="v3-take-row">
              <span><code>${esc(b.name || b.backup_path || b.path)}</code> ${
              b.size_bytes ? `(${Math.round(b.size_bytes / 1024)} KB)` : ""
            }${b.sha256 ? ` · SHA: <code>${esc(b.sha256.slice(0, 12))}</code>` : ""}</span>
              <button type="button" class="btn btn-ghost btn-xs v3-btn-pick-backup" data-path="${esc(
                b.backup_path || b.path || b.name
              )}">Chọn</button>
            </div>
          `
          )
          .join("");
        backupsEl.querySelectorAll(".v3-btn-pick-backup").forEach((btn) => {
          btn.addEventListener("click", () => {
            $("#v3-restore-path").value = btn.dataset.path || "";
          });
        });
      }
    }
  }

  function bindV3Events() {
    $$("#v3-ws-tabs .v3-ws-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        switchV3Workspace(btn.dataset.v3Ws || "dashboard");
      });
    });

    $("#v3-film-select").addEventListener("change", async (e) => {
      state.v3FilmId = e.target.value ? Number(e.target.value) : null;
      state.v3LastMasterValidation = null;
      await loadV3Overview();
    });

    $("#btn-v3-refresh-overview").addEventListener("click", async () => {
      await Promise.allSettled([loadV3Models(), loadV3Backups()]);
      await loadV3Overview();
      showToast("Đã đồng bộ dữ liệu Studio 3.0!");
    });

    $("#btn-v3-set-mode").addEventListener("click", async () => {
      if (!state.v3FilmId) return;
      const mode = $("#v3-pipeline-mode-select").value;
      try {
        await api(`/api/v3/films/${state.v3FilmId}/pipeline-mode`, {
          method: "POST",
          body: { mode },
        });
        await loadV3Overview();
        showToast(`Đã chuyển chế độ Pipeline 3.0 sang: ${mode}`);
      } catch (err) {
        showToast(`Lỗi đổi Pipeline Mode: ${err.message}`, "error");
      }
    });

    $("#btn-v3-series-continuity").addEventListener("click", async () => {
      const ov = state.v3Overview;
      const film = (ov && (ov.film || ov)) || {};
      const sid = film.series_id || (state.v3SeriesOverview && state.v3SeriesOverview.series && state.v3SeriesOverview.series.id);
      if (!sid) {
        showToast("Phim hiện tại chưa liên kết Phim Bộ (Series).", "gold");
        return;
      }
      try {
        const res = await api(`/api/v3/series/${sid}/validate-continuity`, { method: "POST" });
        showToast(
          res.passed
            ? `Cross-Episode Continuity PASS (${res.warning_count || 0} cảnh báo).`
            : `Phát hiện ${res.issue_count || 0} lỗi Continuity xuyên tập!`,
          res.passed ? "gold" : "error"
        );
        await loadV3Overview();
      } catch (err) {
        showToast(`Lỗi kiểm tra Continuity Series: ${err.message}`, "error");
      }
    });

    $("#btn-v3-run-pipeline").addEventListener("click", async () => {
      if (!state.v3FilmId) return;
      try {
        await api(`/api/v3/films/${state.v3FilmId}/pipeline/run`, {
          method: "POST",
          body: {
            background: true,
            pipeline_mode: $("#v3-pipeline-mode-select").value,
            video_model: $("#v3-model-select").value || "veo_3_1",
            loudness_platform: $("#v3-render-platform").value,
            loudness_target_lufs: Number($("#v3-render-lufs").value || -14.0),
            include_title_card: $("#v3-include-title-card").checked,
            include_narrative_cards: $("#v3-include-narrative-cards").checked,
          },
        });
        showToast("⚡ Đã khởi chạy Pipeline Studio 3.0!", "gold");
        await loadV3Overview();
      } catch (err) {
        showToast(`Không chạy được Pipeline 3.0: ${err.message}`, "error");
      }
    });

    $("#btn-v3-stop-film").addEventListener("click", async () => {
      if (!state.v3FilmId) return;
      try {
        await api(`/api/v3/films/${state.v3FilmId}/stop`, { method: "POST" });
        showToast("Đã gửi tín hiệu dừng tiến trình.");
        await loadV3Overview();
      } catch (err) {
        showToast(`Lỗi dừng phim: ${err.message}`, "error");
      }
    });

    const handleResume = async () => {
      if (!state.v3FilmId) return;
      try {
        await api(`/api/v3/films/${state.v3FilmId}/resume`, {
          method: "POST",
          body: { actor: v3Actor() },
        });
        showToast("▶ Đã khôi phục & tiếp tục tiến trình phim!", "gold");
        await loadV3Overview();
      } catch (err) {
        showToast(`Lỗi Resume phim: ${err.message}`, "error");
      }
    };
    $("#btn-v3-resume-film").addEventListener("click", handleResume);
    $("#btn-v3-recovery-resume").addEventListener("click", handleResume);

    $("#btn-v3-recover-orphans").addEventListener("click", async () => {
      try {
        const res = await api("/api/v3/recovery/recover-orphans", { method: "POST" });
        showToast(
          `Đã phục hồi orphan runs (${res.stale_runs_reset || 0} stale, ${res.generation_jobs_reset || 0} gen jobs).`,
          "gold"
        );
        await loadV3Overview();
      } catch (err) {
        showToast(`Lỗi dọn orphan jobs: ${err.message}`, "error");
      }
    });

    const runSingleStage = async (stageKey, extraBody = {}) => {
      if (!state.v3FilmId) return;
      try {
        await api(`/api/v3/films/${state.v3FilmId}/stage/${encodeURIComponent(stageKey)}/run`, {
          method: "POST",
          body: {
            pipeline_mode: $("#v3-pipeline-mode-select").value,
            ...extraBody,
          },
        });
        showToast(`Đã thực thi xong ${stageKey}!`, "gold");
        await loadV3Overview();
      } catch (err) {
        if (err.status === 422 && err.payload && stageKey === "stage_10_final_master") {
          state.v3LastMasterValidation = err.payload;
          await loadV3Overview();
        }
        showToast(`Lỗi chạy ${stageKey}: ${err.message}`, "error");
      }
    };

    $("#btn-v3-run-stage").addEventListener("click", () => {
      runSingleStage($("#v3-run-stage-select").value);
    });
    $("#btn-v3-run-stage02").addEventListener("click", () => runSingleStage("stage_02_script"));
    $("#btn-v3-run-stage03").addEventListener("click", () => runSingleStage("stage_03_breakdown"));
    $("#btn-v3-run-stage04").addEventListener("click", () => runSingleStage("stage_04_world_bible"));
    $("#btn-v3-run-stage05").addEventListener("click", () => runSingleStage("stage_05_storyboard"));
    $("#btn-v3-run-stage06").addEventListener("click", () => runSingleStage("stage_06_refs_frames"));
    $("#btn-v3-run-stage07").addEventListener("click", () =>
      runSingleStage("stage_07_video_gen", {
        video_model: $("#v3-model-select").value || "veo_3_1",
        allow_quota_rotation: false,
      })
    );
    $("#btn-v3-run-stage08").addEventListener("click", () => runSingleStage("stage_08_multimodal_qc"));
    $("#btn-v3-run-stage09").addEventListener("click", () =>
      runSingleStage("stage_09_postprod", {
        loudness_platform: $("#v3-render-platform").value,
        loudness_target_lufs: Number($("#v3-render-lufs").value || -14.0),
        resolution: $("#v3-render-resolution").value,
        include_title_card: $("#v3-include-title-card").checked,
        include_narrative_cards: $("#v3-include-narrative-cards").checked,
        allow_failed_qc_clips: $("#v3-allow-failed-qc").checked,
      })
    );

    // Stage 01 Concept Save & Lock
    const collectConcept = () => {
      const out = {};
      V3_CONCEPT_FIELDS.forEach((f) => {
        const el = $(`#v3-c-${f}`);
        out[f] = el ? el.value.trim() : "";
      });
      return out;
    };

    $("#btn-v3-save-concept").addEventListener("click", async () => {
      if (!state.v3FilmId) return;
      const hasVer = Boolean(state.v3Overview && state.v3Overview.active_version);
      const conceptFields = collectConcept();
      try {
        await api(`/api/v3/films/${state.v3FilmId}/concept`, {
          method: "POST",
          body: {
            ...conceptFields,
            idea: conceptFields.logline || conceptFields.title || "Concept draft",
            pipeline_mode: $("#v3-pipeline-mode-select").value,
            edit_only: hasVer,
            lock: false,
            actor: v3Actor(),
          },
        });
        showToast("Đã lưu bản nháp Concept Stage 01!");
        await loadV3Overview();
      } catch (err) {
        showToast(`Lỗi lưu Concept: ${err.message}`, "error");
      }
    });

    $("#btn-v3-lock-concept").addEventListener("click", async () => {
      if (!state.v3FilmId) return;
      const hasVer = Boolean(state.v3Overview && state.v3Overview.active_version);
      const conceptFields = collectConcept();
      try {
        await api(`/api/v3/films/${state.v3FilmId}/concept`, {
          method: "POST",
          body: {
            ...conceptFields,
            idea: conceptFields.logline || conceptFields.title || "Concept draft",
            pipeline_mode: $("#v3-pipeline-mode-select").value,
            edit_only: hasVer,
            lock: false,
            actor: v3Actor(),
          },
        });
        await api(`/api/v3/films/${state.v3FilmId}/concept/lock`, {
          method: "POST",
          body: {
            actor: v3Actor(),
            reason: "Director approved and locked story concept",
          },
        });
        showToast("🔒 Đã khóa Concept Stage 01 (cho phép chạy Stage 02+)!", "gold");
        await loadV3Overview();
      } catch (err) {
        showToast(`Không khóa được Concept: ${err.message}`, "error");
      }
    });

    // Human Approvals across stages
    const submitApproval = async (stageName, decision, reason) => {
      if (!state.v3FilmId) return;
      try {
        await api(`/api/v3/films/${state.v3FilmId}/approvals`, {
          method: "POST",
          body: {
            stage_name: stageName,
            decision,
            actor: v3Actor(),
            reason: reason || `${decision} by ${v3Actor()}`,
          },
        });
        showToast(`Đã ghi nhận ${decision} cho ${stageName}!`, decision === "APPROVED" ? "gold" : "normal");
        await loadV3Overview();
      } catch (err) {
        showToast(`Lỗi phê duyệt ${stageName}: ${err.message}`, "error");
      }
    };

    $("#btn-v3-approve-story").addEventListener("click", () =>
      submitApproval("stage_02_script", "APPROVED", $("#v3-story-approval-notes").value.trim())
    );
    $("#btn-v3-reject-story").addEventListener("click", () => {
      const logline = $("#v3-c-logline");
      if (logline) logline.focus();
      showToast("Hãy chỉnh lại Concept bên trái rồi Lưu/Khóa hoặc chạy lại Stage 02.", "gold");
    });
    $("#btn-v3-approve-breakdown").addEventListener("click", () =>
      submitApproval("stage_03_breakdown", "APPROVED", "Breakdown approved")
    );
    $("#btn-v3-approve-world").addEventListener("click", () =>
      submitApproval("stage_04_world_bible", "APPROVED", "World Bible approved")
    );
    $("#btn-v3-approve-storyboard-stage").addEventListener("click", () =>
      submitApproval("stage_05_storyboard", "APPROVED", "Storyboard stage approved")
    );
    $("#btn-v3-approve-refs-stage").addEventListener("click", () =>
      submitApproval("stage_06_refs_frames", "APPROVED", "Refs & frames approved")
    );

    // Character States Editor
    $("#form-v3-char-state").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.v3FilmId) return;
      const charIdVal = Number($("#v3-cs-character").value || 0);
      if (!charIdVal) {
        showToast("Hãy chạy Stage 02/04 để có nhân vật trước khi lưu Character State.", "error");
        return;
      }
      const propsRaw = $("#v3-cs-props").value.trim();
      const propsArr = propsRaw ? propsRaw.split(",").map((x) => x.trim()).filter(Boolean) : [];
      try {
        await api(`/api/v3/films/${state.v3FilmId}/character-states`, {
          method: "POST",
          body: {
            character_id: charIdVal,
            scene_id: $("#v3-cs-scene").value ? Number($("#v3-cs-scene").value) : null,
            shot_id: $("#v3-cs-shot").value ? Number($("#v3-cs-shot").value) : null,
            costume: $("#v3-cs-costume").value.trim(),
            hairstyle: $("#v3-cs-hairstyle").value.trim(),
            physical_state: $("#v3-cs-physical").value.trim(),
            emotional_state: $("#v3-cs-emotional").value.trim(),
            injury_state: $("#v3-cs-injury").value.trim(),
            expression: $("#v3-cs-expression").value.trim(),
            lighting_condition: $("#v3-cs-lighting").value.trim(),
            props_carried: propsArr,
            continuity_notes: $("#v3-cs-notes").value.trim(),
            mark_downstream_dirty: true,
          },
        });
        showToast("Đã lưu character_state & đánh dấu tài nguyên phụ thuộc!", "gold");
        await loadV3Overview();
      } catch (err) {
        showToast(`Lỗi lưu character_state: ${err.message}`, "error");
      }
    });

    $("#v3-sb-filter").addEventListener("change", () => {
      renderV3Storyboard(state.v3Overview);
    });

    $("#v3-model-select").addEventListener("change", renderV3ModelSelector);

    $("#v3-render-platform").addEventListener("change", (e) => {
      const def =
        (state.v3LoudnessPresets && state.v3LoudnessPresets[e.target.value]) ??
        V3_LOUDNESS_DEFAULTS[e.target.value];
      if (def !== undefined) {
        $("#v3-render-lufs").value = def;
      }
    });

    // Overnight queue buttons inside V3 Queue workspace
    $("#btn-v3-enqueue-film").addEventListener("click", async () => {
      if (!state.v3FilmId) return;
      try {
        const res = await api("/api/queue/enqueue", {
          method: "POST",
          body: { project_type: "film", project_id: state.v3FilmId, step: "all" },
        });
        if (res.queue) {
          state.queue = res.queue;
          renderQueuePanel();
          renderV3OvernightQueue();
        }
        showToast("Đã đưa phim vào hàng đợi qua đêm!");
      } catch (err) {
        showToast(`Lỗi đưa vào hàng đợi: ${err.message}`, "error");
      }
    });
    $("#btn-v3-oq-start").addEventListener("click", async () => {
      try {
        state.queue = await api("/api/queue/start", { method: "POST" });
        renderQueuePanel();
        renderV3OvernightQueue();
      } catch (err) {
        showToast(`Lỗi chạy hàng đợi: ${err.message}`, "error");
      }
    });
    $("#btn-v3-oq-pause").addEventListener("click", async () => {
      try {
        state.queue = await api("/api/queue/pause", { method: "POST" });
        renderQueuePanel();
        renderV3OvernightQueue();
      } catch (err) {
        showToast(`Lỗi tạm dừng hàng đợi: ${err.message}`, "error");
      }
    });
    $("#btn-v3-oq-clear").addEventListener("click", async () => {
      try {
        const res = await api("/api/queue/clear", { method: "POST" });
        if (res.queue) state.queue = res.queue;
        renderQueuePanel();
        renderV3OvernightQueue();
      } catch (err) {
        showToast(`Lỗi xóa hàng đợi: ${err.message}`, "error");
      }
    });

    // Stage 10 Final Master Validation & Approval
    $("#btn-v3-validate-master").addEventListener("click", async () => {
      if (!state.v3FilmId) return;
      try {
        const report = await api(`/api/v3/films/${state.v3FilmId}/validate-master`, {
          method: "POST",
          body: {
            loudness_platform: $("#v3-render-platform").value,
            loudness_target_lufs: Number($("#v3-render-lufs").value || -14.0),
          },
        });
        state.v3LastMasterValidation = report;
        showToast(
          report.passed
            ? "Stage 10 Technical Gate: COMPLETED (16/16 checks PASS). Chờ Human Approval!"
            : "Stage 10 Technical Gate: FAILED — kiểm tra danh sách 16 checks.",
          report.passed ? "gold" : "error"
        );
        await loadV3Overview();
      } catch (err) {
        if (err.status === 422 && err.payload) {
          state.v3LastMasterValidation = err.payload;
          showToast("Stage 10 Technical Gate: FAILED — kiểm tra danh sách 16 checks.", "error");
          await loadV3Overview();
          return;
        }
        showToast(`Lỗi kiểm định Master Stage 10: ${err.message}`, "error");
      }
    });

    $("#btn-v3-approve-master").addEventListener("click", () =>
      submitApproval(
        "stage_10_final_master",
        "APPROVED",
        $("#v3-master-approval-reason").value.trim() || "Director approved final master"
      )
    );
    $("#btn-v3-reject-master").addEventListener("click", () => {
      switchV3Workspace("render");
      showToast("Đã chuyển về Stage 09 để điều chỉnh hậu kỳ trước khi kiểm định lại Master.", "gold");
    });

    // Backup & Restore SQLite
    $("#btn-v3-create-backup").addEventListener("click", async () => {
      try {
        const rawLabel = $("#v3-backup-label").value.trim() || "manual_v3_snapshot";
        const fname = /\.(db|sqlite|sqlite3)$/i.test(rawLabel) ? rawLabel : `${rawLabel}.db`;
        const res = await api("/api/v3/backup", {
          method: "POST",
          body: { filename: fname },
        });
        state.v3LastBackupResult = res;
        if (res.backup_path || res.path) {
          $("#v3-restore-path").value = res.backup_path || res.path;
        }
        $("#v3-backup-result").innerHTML = `
          <div><strong>Backup thành công:</strong> <code>${esc(res.backup_path || res.path || "")}</code></div>
          <div>SHA-256: <code>${esc(res.sha256 || "—")}</code> · Integrity: <strong>${esc(
          res.integrity_check || "ok"
        )}</strong></div>
        `;
        await loadV3Backups();
        showToast("Đã tạo SQLite backup an toàn!", "gold");
      } catch (err) {
        showToast(`Lỗi tạo backup SQLite: ${err.message}`, "error");
      }
    });

    $("#btn-v3-restore-backup").addEventListener("click", async () => {
      const bpath = $("#v3-restore-path").value.trim();
      if (!bpath) {
        showToast("Hãy nhập đường dẫn backup trong backups/ hoặc data/backups/!", "error");
        return;
      }
      if (!window.confirm(`Khôi phục SQLite từ "${bpath}"? Dữ liệu hiện tại sẽ được thay thế an toàn.`)) {
        return;
      }
      try {
        const res = await api("/api/v3/recovery/restore", {
          method: "POST",
          body: { backup_path: bpath },
        });
        showToast(`Đã khôi phục SQLite (integrity=${res.integrity_check || "ok"})!`, "gold");
        await loadInitialState();
      } catch (err) {
        showToast(`Lỗi khôi phục SQLite: ${err.message}`, "error");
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
