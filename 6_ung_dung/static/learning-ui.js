"use strict";

// Module Thống kê học tập (#/thong-ke) & Lịch sử học tập (#/lich-su).
// Đọc/ghi trực tiếp qua Flask API & SQLite theo phiên đăng nhập tài khoản.
(() => {
  let currentStats = null;
  let currentHistory = null;

  const number = (value, digits = 0) => value == null ? "–" : Number(value).toLocaleString("vi-VN", {
    minimumFractionDigits: digits, maximumFractionDigits: digits
  });
  const percent = value => value == null ? "–" : number(value, 1) + "%";
  const parseUtc = value => {
    if (!value) return null;
    const normalized = /(?:Z|[+-]\d\d:\d\d)$/i.test(value) ? value : String(value).replace(" ", "T") + "Z";
    const parsed = new Date(normalized);
    return Number.isNaN(+parsed) ? null : parsed;
  };
  const date = value => {
    const parsed = parseUtc(value);
    return !parsed ? "–" : parsed.toLocaleString("vi-VN", {
      timeZone: "Asia/Ho_Chi_Minh", day: "2-digit", month: "2-digit", year: "numeric",
      hour: "2-digit", minute: "2-digit"
    });
  };
  const duration = value => {
    if (value == null) return "–";
    const seconds = Math.max(0, Math.round(value));
    const hrs = Math.floor(seconds / 3600);
    const mins = Math.floor((seconds % 3600) / 60);
    const secs = seconds % 60;
    if (hrs > 0) return `${String(hrs).padStart(2, "0")}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
    return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  };
  const examModeBadge = (item, extraClass = "") => {
    const isFull = item?.exam_mode === "full_test";
    return `<span class="bt-mode-badge ${isFull ? "full-test" : "practice"}${extraClass ? ` ${extraClass}` : ""}">${isFull ? "Full Test" : "Luyện tập"}</span>`;
  };
  const durationVerbose = value => {
    if (value == null) return "0 giây";
    const seconds = Math.max(0, Math.round(Number(value) || 0));
    const hrs = Math.floor(seconds / 3600);
    const mins = Math.floor((seconds % 3600) / 60);
    const secs = seconds % 60;
    if (hrs > 0) return mins > 0 ? `${hrs} giờ ${mins} phút` : `${hrs} giờ`;
    if (mins === 0) return `${secs} giây`;
    if (secs === 0) return `${mins} phút`;
    return `${mins} phút ${secs} giây`;
  };
  const groupCode = code => {
    if (!code || typeof code !== "string") return "other";
    return code.startsWith("DP") ? "p" : code[0]?.toLowerCase() || "other";
  };
  const GROUP_NAMES = {
    p: "Biển báo cấm",
    w: "Biển báo nguy hiểm",
    r: "Biển hiệu lệnh",
    i: "Biển chỉ dẫn",
    s: "Biển phụ",
    other: "Nhóm biển khác"
  };
  const GROUP_ORDER = ["p", "w", "r", "i", "s", "other"];

  const quizTypes = {
    "tong-hop": "Luyện tập tổng hợp",
    nhom: "Theo nhóm biển",
    hang: "Theo hạng GPLX",
    "bien-don": "Một biển báo",
    "on-sai": "Ôn câu hay sai",
    "lam-lai-sai": "Làm lại câu sai"
  };

  function safeImage(url) {
    if (typeof url !== "string" || !/^\/(?!\/)/.test(url)) return null;
    try {
      const parsed = new URL(url, location.origin);
      return parsed.origin === location.origin ? parsed.pathname + parsed.search : null;
    } catch { return null; }
  }

  function renderSignImg(signOrUrl, altText, esc) {
    const rawUrl = typeof signOrUrl === "string" ? signOrUrl : signOrUrl?.anh;
    const url = safeImage(rawUrl);
    const fallbackLabel = typeof signOrUrl === "object" && signOrUrl?.ma ? signOrUrl.ma : "Hình biển báo";
    return url
      ? `<img src="${esc(url)}" alt="${esc(altText || fallbackLabel)}" loading="lazy">`
      : `<span class="nhan-ma">${esc(fallbackLabel)}</span>`;
  }

  function reviewPriority(sign) {
    const n = sign.question_count, p = sign.incorrect_count / n, z2 = 1.96 ** 2;
    return (p + z2 / (2 * n) - 1.96 * Math.sqrt((p * (1 - p) + z2 / (4 * n)) / n)) / (1 + z2 / n);
  }

  // =========================================================================
  // COMPONENT DÙNG CHUNG: PHÂN TÍCH CHI TIẾT KẾT QUẢ + ĐÁP ÁN BÀI LÀM 2 CỘT
  // Dùng chung giữa #/lich-su/:id và #/bai-tap/ket-qua
  // =========================================================================

  function buildCategoryBreakdownShared(answers) {
    const map = new Map();
    for (const code of GROUP_ORDER) {
      map.set(code, {
        code,
        name: GROUP_NAMES[code],
        total: 0,
        correct: 0,
        incorrect: 0,
        skipped: 0,
        items: []
      });
    }
    for (const ans of answers) {
      const gCode = ans.group_code || groupCode(ans.sign_code || ans.question_snapshot?.dap_an?.ma);
      const bucket = map.get(gCode) || map.get("other");
      bucket.total++;
      if (ans.status === "correct") bucket.correct++;
      else if (ans.status === "incorrect") bucket.incorrect++;
      else bucket.skipped++;
      bucket.items.push(ans);
    }
    return [...map.values()].filter(b => b.total > 0);
  }

  function renderAccordionDetailContentShared(ans, { ic, esc, S }) {
    const snap = ans.question_snapshot || {};
    const kieu = snap.kieu || "nhin-anh";
    const targetSign = snap.dap_an || {};
    const selectedIdx = ans.selected_answer;
    const correctIdx = ans.correct_answer;
    const selectedLetter = selectedIdx != null ? ("ABCD"[selectedIdx] || String(selectedIdx + 1)) : null;
    const correctLetter = correctIdx != null ? ("ABCD"[correctIdx] || String(correctIdx + 1)) : "?";
    const selectedOpt = selectedIdx != null ? ans.options_snapshot?.[selectedIdx] : null;
    const correctOpt = correctIdx != null ? ans.options_snapshot?.[correctIdx] : targetSign;

    const qImgHtml = kieu === "nhin-anh" && targetSign?.anh
      ? `<div class="ls-acc-q-img">${renderSignImg(targetSign, targetSign.ten || targetSign.ma, esc)}</div>`
      : "";

    const optionsMarkup = (ans.options_snapshot || []).map((opt, idx) => {
      const letter = "ABCD"[idx] || String(idx + 1);
      const isUserChoice = idx === selectedIdx;
      const isSystemCorrect = idx === correctIdx;

      let itemClass = "";
      if (isSystemCorrect && isUserChoice) {
        itemClass = "ls-opt-correct";
      } else if (isSystemCorrect) {
        itemClass = "ls-opt-correct";
      } else if (isUserChoice) {
        itemClass = "ls-opt-wrong";
      }

      return `
        <li class="ls-opt-item compact ${kieu === "doc-ten" ? "is-image" : ""} ${itemClass}">
          <span class="ls-opt-letter">${letter}</span>
          ${kieu === "doc-ten"
            ? `<div class="ls-opt-img-col">
                 <div class="ls-opt-img">${renderSignImg(opt, opt.ten || "", esc)}</div>
                 ${opt.ten ? `<small class="ls-opt-img-caption">${esc(opt.ten)}</small>` : ""}
               </div>`
            : `<span class="ls-opt-text">${esc(opt.ten || "")}</span>`}
        </li>`;
    }).join("");

    const liveSign = S?.theoMa?.[targetSign.ma] || targetSign;
    const explanationText = targetSign.y_nghia || liveSign?.y_nghia || "";
    const noteText = targetSign.ghi_chu || liveSign?.ghi_chu || "";

    return `
      <div class="ls-acc-detail-panel">
        <div class="ls-acc-q-top">
          ${qImgHtml}
          <div class="ls-acc-q-title-wrap">
            ${ans.status === "skipped" ? `<span class="ls-q-status-pill skipped">Đã bỏ qua</span>` : ""}
            <h4 class="ls-acc-prompt">${esc(snap.noi_dung || `Câu hỏi số ${ans.question_order}`)}</h4>
          </div>
        </div>
        <ul class="ls-opt-list ${kieu === "doc-ten" ? "grid-img" : ""}">
          ${optionsMarkup}
        </ul>
        <div class="ls-answer-verdict">
          <div class="ls-verdict-item">
            <span>Đáp án đúng:</span>
            <strong class="c-ok">${correctLetter}. ${esc(correctOpt?.ten || targetSign.ten || "")}</strong>
          </div>
        </div>
        ${explanationText ? `
          <div class="ls-explanation-box">
            <div class="ls-exp-title">${ic("bulb")} <b>Giải thích biển báo ${esc(targetSign.ma || "")}</b></div>
            <p>${esc(explanationText)}</p>
            ${noteText ? `<p class="ls-exp-note"><b>Lưu ý:</b> ${esc(noteText)}</p>` : ""}
            ${targetSign.ma && S?.theoMa?.[targetSign.ma]
              ? `<a class="lien-ket ls-exp-link" href="#/hoc/${encodeURIComponent(targetSign.ma)}">${ic("book")} Tra cứu biển ${esc(targetSign.ma)} trong thư viện</a>`
              : ""}
          </div>` : ""}
      </div>`;
  }

  function mountCompactAnswerSectionShared(container, { attempt, answers, allowDetail, ic, esc, S }) {
    if (!container) return { scrollToQuestion() {} };
    let currentFilter = "all";
    const expandedSet = new Set();

    container.innerHTML = `
      <section class="the ls-compact-section" id="ls-compact-section">
        <div class="ls-compact-header">
          <div>
            <h2>${allowDetail ? "Đáp án bài làm" : "Kết quả từng câu trong lượt làm lại"}</h2>
            <p>${allowDetail
              ? "Danh sách câu trả lời rút gọn. Nhấn chữ [Chi tiết] ở từng câu để xem hình ảnh biển báo, các phương án và giải thích."
              : "Chỉ hiển thị trạng thái Đúng / Sai / Bỏ qua của lượt làm lại. Đáp án chính xác và giải thích không tự động hiển thị để bạn tiếp tục tự ôn tập."}</p>
          </div>
          <div class="chip-loc ls-status-filters" role="group" aria-label="Lọc câu hỏi theo trạng thái">
            <button type="button" data-cmp-filter="all" aria-pressed="true">Tất cả (${number(attempt.question_count)})</button>
            <button type="button" data-cmp-filter="correct" aria-pressed="false">Đúng (${number(attempt.correct_count)})</button>
            <button type="button" data-cmp-filter="incorrect" aria-pressed="false">Sai (${number(attempt.incorrect_count)})</button>
            <button type="button" data-cmp-filter="skipped" aria-pressed="false">Bỏ qua (${number(attempt.skipped_count)})</button>
          </div>
        </div>
        <div id="ls-compact-list-body"></div>
      </section>`;

    const listBody = container.querySelector("#ls-compact-list-body");

    function renderRow(ans) {
      const order = ans.question_order;
      const isOpen = allowDetail && expandedSet.has(order);
      const selIdx = ans.selected_answer;
      const selLetter = selIdx != null ? ("ABCD"[selIdx] || String(selIdx + 1)) : null;

      let answerSummaryHtml = "";
      if (ans.status === "correct") {
        answerSummaryHtml = `
          <span class="ls-cmp-choice ok"><b>${selLetter}</b></span>
          <span class="ls-cmp-mark ok" title="Trả lời đúng" aria-label="Trả lời đúng">✓</span>`;
      } else if (ans.status === "incorrect") {
        answerSummaryHtml = `
          <span class="ls-cmp-choice err"><s>${selLetter}</s></span>
          <span class="ls-cmp-mark err" title="Trả lời sai" aria-label="Trả lời sai">✕</span>`;
      } else {
        answerSummaryHtml = `
          <em class="ls-cmp-choice skip">Chưa trả lời</em>
          <span class="ls-cmp-mark skip" title="Bỏ qua" aria-label="Bỏ qua">—</span>`;
      }

      return `
        <div class="ls-cmp-item status-${ans.status} ${isOpen ? "is-expanded" : ""}" id="ls-cmp-q-${order}" data-q-order="${order}" data-q-status="${ans.status}">
          <div class="ls-cmp-row">
            <span class="ls-cmp-num ${ans.status}">${order}</span>
            <span class="ls-cmp-label">Câu ${order}:</span>
            <div class="ls-cmp-result">${answerSummaryHtml}</div>
            ${allowDetail
              ? `<button type="button" class="ls-cmp-toggle" data-toggle-detail="${order}" aria-expanded="${isOpen}" aria-controls="ls-cmp-detail-${order}">
                   ${isOpen ? "Thu gọn" : "Chi tiết"}
                 </button>`
              : `<span class="ls-cmp-status-text ${ans.status}">${ans.status === "correct" ? "Đúng" : ans.status === "incorrect" ? "Sai" : "Bỏ qua"}</span>`}
          </div>
          ${isOpen ? `<div class="ls-cmp-detail-wrap" id="ls-cmp-detail-${order}">${renderAccordionDetailContentShared(ans, { ic, esc, S })}</div>` : ""}
        </div>`;
    }

    function renderColumns() {
      const filtered = currentFilter === "all"
        ? answers
        : answers.filter(a => a.status === currentFilter);

      if (!filtered.length) {
        const emptyMsg = {
          correct: "Không có câu trả lời đúng trong bài làm này.",
          incorrect: "Không có câu trả lời sai trong bài làm này.",
          skipped: "Không có câu hỏi bỏ qua trong bài làm này."
        }[currentFilter] || "Không có câu hỏi nào.";
        listBody.innerHTML = `<div class="ls-cmp-empty">${esc(emptyMsg)}</div>`;
        return;
      }

      const mid = Math.ceil(filtered.length / 2);
      const leftCol = filtered.slice(0, mid);
      const rightCol = filtered.slice(mid);

      listBody.innerHTML = `
        <div class="ls-cmp-columns ${rightCol.length === 0 ? "single-col" : ""}">
          <div class="ls-cmp-col">${leftCol.map(renderRow).join("")}</div>
          ${rightCol.length ? `<div class="ls-cmp-col">${rightCol.map(renderRow).join("")}</div>` : ""}
        </div>`;

      listBody.querySelectorAll("[data-toggle-detail]").forEach(btn => {
        btn.onclick = () => {
          const qOrder = Number(btn.dataset.toggleDetail);
          if (expandedSet.has(qOrder)) expandedSet.delete(qOrder);
          else expandedSet.add(qOrder);
          renderColumns();
        };
      });
    }

    container.querySelectorAll("[data-cmp-filter]").forEach(btn => {
      btn.onclick = () => {
        currentFilter = btn.dataset.cmpFilter;
        container.querySelectorAll("[data-cmp-filter]").forEach(b => b.setAttribute("aria-pressed", String(b === btn)));
        renderColumns();
      };
    });

    renderColumns();

    return {
      scrollToQuestion(orderNum) {
        if (currentFilter !== "all") {
          currentFilter = "all";
          container.querySelectorAll("[data-cmp-filter]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.cmpFilter === "all")));
          renderColumns();
        }
        const rowEl = document.getElementById(`ls-cmp-q-${orderNum}`);
        if (rowEl) {
          rowEl.scrollIntoView({ behavior: "smooth", block: "center" });
          rowEl.classList.remove("ls-pulse-focus");
          void rowEl.offsetWidth;
          rowEl.classList.add("ls-pulse-focus");
        }
      }
    };
  }

  function mountAnalysisAndAnswersShared(container, { attempt, answers, allowDetail = true, ic, esc, S, actionsHtml = "" }) {
    if (!container) return { scrollToQuestion() {} };
    const categories = buildCategoryBreakdownShared(answers);

    container.innerHTML = `
      <div class="ls-shared-blocks">
        <section class="the ls-analysis-section" id="ls-analysis-section">
          <div class="ls-section-head">
            <div>
              <h2>${ic("grid")} Phân tích chi tiết kết quả</h2>
            </div>
            <div class="ls-legend-inline">
              <span><i class="ls-dot ok"></i> Đúng (${number(attempt.correct_count)})</span>
              <span><i class="ls-dot err"></i> Sai (${number(attempt.incorrect_count)})</span>
              <span><i class="ls-dot skip"></i> Bỏ qua (${number(attempt.skipped_count)})</span>
            </div>
          </div>

          <div class="ls-table-wrap">
            <table class="bang ls-breakdown-table">
              <thead>
                <tr>
                  <th scope="col">Phân loại câu hỏi</th>
                  <th scope="col" class="num">Số câu đúng</th>
                  <th scope="col" class="num">Số câu sai</th>
                  <th scope="col" class="num">Số câu bỏ qua</th>
                  <th scope="col" class="num">Độ chính xác</th>
                  <th scope="col">Danh sách câu hỏi</th>
                </tr>
              </thead>
              <tbody>
                ${categories.map(cat => {
                  const catAns = cat.correct + cat.incorrect;
                  const catAcc = catAns > 0 ? (100 * cat.correct / catAns) : 0;
                  return `
                    <tr>
                      <td data-label="Phân loại">
                        <b>${esc(cat.name)}</b>
                        <small>${number(cat.total)} câu hỏi</small>
                      </td>
                      <td data-label="Câu đúng" class="num"><span class="ls-num-ok">${number(cat.correct)}</span></td>
                      <td data-label="Câu sai" class="num"><span class="ls-num-err">${number(cat.incorrect)}</span></td>
                      <td data-label="Bỏ qua" class="num"><span class="ls-num-skip">${number(cat.skipped)}</span></td>
                      <td data-label="Độ chính xác" class="num">
                        <b>${catAns > 0 ? percent(catAcc) : "0,0%"}</b>
                      </td>
                      <td data-label="Danh sách câu hỏi">
                        <div class="ls-pill-group">
                          ${cat.items.map(q => {
                            const stLabel = q.status === "correct" ? "Trả lời đúng" : q.status === "incorrect" ? "Trả lời sai" : "Đã bỏ qua";
                            return `<button type="button" class="ls-q-circle ${q.status}" data-scroll-q="${q.question_order}" title="Câu ${q.question_order}: ${stLabel}">${q.question_order}</button>`;
                          }).join("")}
                        </div>
                      </td>
                    </tr>`;
                }).join("")}
              </tbody>
              <tfoot>
                <tr class="ls-total-row">
                  <td><b>Tổng toàn bài</b> <small>(${number(attempt.question_count)} câu)</small></td>
                  <td class="num"><b class="ls-num-ok">${number(attempt.correct_count)}</b></td>
                  <td class="num"><b class="ls-num-err">${number(attempt.incorrect_count)}</b></td>
                  <td class="num"><b class="ls-num-skip">${number(attempt.skipped_count)}</b></td>
                  <td class="num"><b>${percent(attempt.accuracy_percent)}</b></td>
                  <td>
                    <div class="ls-pill-group">
                      ${answers.map(q => {
                        const stLabel = q.status === "correct" ? "Trả lời đúng" : q.status === "incorrect" ? "Trả lời sai" : "Đã bỏ qua";
                        return `<button type="button" class="ls-q-circle ${q.status}" data-scroll-q="${q.question_order}" title="Câu ${q.question_order}: ${stLabel}">${q.question_order}</button>`;
                      }).join("")}
                    </div>
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>
          ${actionsHtml ? `<div class="ls-primary-actions">${actionsHtml}</div>` : ""}
        </section>
        <div id="ls-overview-compact-mount"></div>
      </div>`;

    const compactCtrl = mountCompactAnswerSectionShared(
      container.querySelector("#ls-overview-compact-mount"),
      { attempt, answers, allowDetail, ic, esc, S }
    );

    container.querySelectorAll("[data-scroll-q]").forEach(btn => {
      btn.onclick = () => compactCtrl.scrollToQuestion(Number(btn.dataset.scrollQ));
    });

    return compactCtrl;
  }

  window.mountKetQuaPhanTichVaDapAn = mountAnalysisAndAnswersShared;

  // =========================================================================
  // PHẦN A: TRANG THỐNG KÊ HỌC TẬP (#/thong-ke)
  // =========================================================================

  window.dongThongKe = () => {
    if (currentStats) {
      currentStats.controller.abort();
      currentStats.observer?.disconnect();
    }
    currentStats = null;
  };

  const durationHuman = value => {
    if (value == null || !Number.isFinite(value)) return "0 phút";
    const seconds = Math.max(0, Math.round(value));
    if (seconds === 0) return "0 phút";
    const hrs = Math.floor(seconds / 3600);
    const mins = Math.floor((seconds % 3600) / 60);
    const secs = seconds % 60;
    if (hrs > 0) return mins > 0 ? `${hrs} giờ ${mins} phút` : `${hrs} giờ`;
    if (mins > 0) return `${mins} phút`;
    return `${secs} giây`;
  };

  window.hienThiThongKe = ({ main, ic, esc, S }) => {
    window.dongThongKe();
    const state = {
      controller: new AbortController(),
      period: "30d",
      quizType: "",
      examMode: "",
      breakdownTab: "group", // "group" | "kind"
      data: null,
      requestSeq: 0,
    };
    currentStats = state;
    const alive = () => currentStats === state && !state.controller.signal.aborted;
    const signImage = sign => renderSignImg(sign, sign?.ten || sign?.ma, esc);

    const heading = `<header class="dau-trang tk-heading"><div><h1>${ic("chart")}Thống kê học tập</h1>
      <p>Theo dõi kết quả luyện tập, mục tiêu cá nhân và sự tiến bộ của bạn theo từng dạng bài.</p></div>
      <div class="hang-nut">
        <a class="nut" href="#/lich-su">${ic("clock")}Lịch sử học tập</a>
        <a class="nut chinh" href="#/bai-tap">${ic("target")}Luyện tập ngay</a>
      </div></header>`;

    main.innerHTML = `<div class="tk-page">${heading}<div id="tk-body" aria-live="polite"></div>
      <dialog id="tk-goal-modal" class="tk-modal" aria-labelledby="tk-goal-title"></dialog>
      <dialog id="tk-all-attempts-modal" class="tk-modal tk-modal-wide" aria-labelledby="tk-all-title"></dialog>
    </div>`;

    const root = main.querySelector(".tk-page");
    const find = selector => root.querySelector(selector);
    const empty = (icon, title, message, action = "") => `<div class="tk-empty">${ic(icon)}
      <b>${esc(title)}</b><p>${esc(message)}</p>${action}</div>`;
    const exerciseBtn = `<a class="nut chinh" href="#/bai-tap">${ic("target")}Luyện tập ngay</a>`;
    const loading = () => `<div class="tk-loading" role="status"><span class="tk-spinner" aria-hidden="true"></span>Đang tải dữ liệu thống kê…</div>`;
    const retry = (message) => `<div class="tk-error" role="alert">${ic("alert")}<div><b>Chưa tải được dữ liệu</b>
      <p>${esc(message)}</p><button class="nut" type="button" data-tk-action="reload">${ic("refresh")}Thử lại</button></div></div>`;

    const renderLoginPrompt = () => {
      if (!alive()) return;
      state.controller.abort();
      state.observer?.disconnect();
      find("#tk-body").innerHTML = `<section class="the tk-login">${empty("user", "Kết quả học tập của bạn",
        "Đăng nhập tài khoản để lưu trữ mục tiêu và theo dõi thống kê học tập cá nhân.",
        '<a class="nut chinh" href="/login?next=/app%23/thong-ke">Đăng nhập / Đăng ký</a>')}</section>`;
    };

    async function requestApi(url, options = {}) {
      const controller = new AbortController();
      const abort = () => controller.abort();
      state.controller.signal.addEventListener("abort", abort, { once: true });
      const timeout = setTimeout(abort, 15000);
      try {
        const response = await fetch(url, {
          credentials: "same-origin",
          cache: "no-store",
          ...options,
          signal: controller.signal
        });
        const data = await response.json().catch(() => null);
        if (!alive()) throw new DOMException("Đã rời trang thống kê", "AbortError");
        if (response.status === 401) { renderLoginPrompt(); throw new DOMException("Cần đăng nhập", "AbortError"); }
        if (!response.ok) {
          throw new Error(data?.loi || `Máy chủ trả lỗi (HTTP ${response.status}).`);
        }
        if (!data || typeof data !== "object") throw new Error("Phản hồi từ máy chủ không hợp lệ.");
        return data;
      } catch (error) {
        if (!alive()) throw error;
        if (error.name === "AbortError") throw error;
        if (error instanceof TypeError) throw new Error("Không kết nối được máy chủ. Hãy kiểm tra kết nối và thử lại.");
        throw error;
      } finally {
        clearTimeout(timeout);
        state.controller.signal.removeEventListener("abort", abort);
      }
    }

    function renderGoalCard(overview, goal) {
      if (!goal) {
        return `<article class="the tk-ov-card tk-goal-card is-empty" id="tk-goal-card">
          <div class="tk-ov-top"><span class="tk-ov-label">Mục tiêu học tập</span><span class="tk-icon">${ic("target")}</span></div>
          <div class="tk-goal-empty-body">
            <p class="tk-goal-empty-text">Đặt mục tiêu độ chính xác hoặc điểm số để theo dõi tiến độ mỗi ngày.</p>
            <button type="button" class="nut chinh tk-goal-btn" id="tk-open-goal-modal" data-tk-action="open-goal">${ic("target")}Thiết lập mục tiêu</button>
          </div>
        </article>`;
      }
      const isAcc = goal.goal_type === "accuracy";
      const targetVal = isAcc ? Number(goal.target_accuracy) : Number(goal.target_score);
      const actualVal = isAcc
        ? (overview.overall_accuracy_percent != null ? Number(overview.overall_accuracy_percent) : null)
        : (overview.average_score_10 != null ? Number(overview.average_score_10) : null);

      const targetText = isAcc ? `${number(targetVal, 1)}%` : `${number(targetVal, 1)}/10`;
      let statusHtml = `<span class="tk-goal-status neutral">Chưa có bài làm trong kỳ để so sánh</span>`;
      if (actualVal != null && Number.isFinite(actualVal)) {
        const diff = targetVal - actualVal;
        if (diff <= 0) {
          statusHtml = `<span class="tk-goal-status achieved">${ic("check-circle")}Đã đạt mục tiêu! (Thực tế: ${isAcc ? percent(actualVal) : `${number(actualVal, 1)}/10`})</span>`;
        } else {
          const gapText = isAcc ? `${number(diff, 1)}%` : `${number(diff, 1)} điểm`;
          statusHtml = `<span class="tk-goal-status pending">Còn thiếu <b>${gapText}</b> (Thực tế: ${isAcc ? percent(actualVal) : `${number(actualVal, 1)}/10`})</span>`;
        }
      }
      return `<article class="the tk-ov-card tk-goal-card" id="tk-goal-card">
        <div class="tk-ov-top">
          <span class="tk-ov-label">Mục tiêu học tập</span>
          <button type="button" class="tk-goal-edit-link" id="tk-open-goal-modal" data-tk-action="open-goal">Chỉnh sửa</button>
        </div>
        <strong class="tk-ov-val">Mục tiêu: ${esc(targetText)}</strong>
        <div class="tk-goal-status-wrap">${statusHtml}</div>
      </article>`;
    }

    function renderChart(attempts) {
      if (!attempts.length) {
        return empty("chart", "Chưa có dữ liệu trong khoảng thời gian này",
          "Hoàn thành một bài luyện tập hoặc đổi bộ lọc để xem biểu đồ xu hướng độ chính xác.", exerciseBtn);
      }
      const containerWidth = find("#tk-trend-data")?.clientWidth || 680;
      const W = Math.max(320, containerWidth, attempts.length * 56 + 70), H = 270, L = 48, R = 28, T = 32, B = 40;
      const x = i => attempts.length === 1 ? (W + L - R) / 2 : L + (W - L - R) * i / (attempts.length - 1);
      const y = value => T + (H - T - B) * (1 - Math.max(0, Math.min(100, value)) / 100);
      const path = attempts.map((item, i) => `${i ? "L" : "M"}${x(i).toFixed(2)},${y(item.accuracy_percent).toFixed(2)}`).join(" ");
      const labelStep = Math.max(1, Math.ceil((attempts.length - 1) / 6));
      const showPointValues = attempts.length <= 15;

      return `<div class="tk-chart-wrap"><div class="tk-chart-scroll"><svg class="tk-chart" style="width:${W}px" viewBox="0 0 ${W} ${H}" role="group" aria-label="Biểu đồ xu hướng độ chính xác từ 0 đến 100 phần trăm">
        <defs>
          <linearGradient id="tk-chart-grad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#2563EB" stop-opacity="0.25"/>
            <stop offset="100%" stop-color="#2563EB" stop-opacity="0.02"/>
          </linearGradient>
        </defs>
        ${[0, 25, 50, 75, 100].map(v => `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 10}" y="${y(v) + 4}" text-anchor="end">${v}%</text>`).join("")}
        ${attempts.length > 1 ? `<path d="${path} L${x(attempts.length - 1)},${y(0)} L${x(0)},${y(0)} Z" class="tk-chart-area" fill="url(#tk-chart-grad)"/>` : ""}
        <path d="${path}" class="tk-chart-line"/>
        ${attempts.map((item, i) => {
          const modeLabel = item.exam_mode === "full_test" ? "Full Test" : "Luyện tập";
          const tip = `${date(item.finished_at)} · ${item.quiz_title} (${modeLabel}) · ${item.correct_count}/${item.question_count} câu đúng · ${percent(item.accuracy_percent)}`;
          const cx = x(i), cy = y(item.accuracy_percent);
          const valY = cy < T + 18 ? cy + 18 : cy - 11;
          return `${attempts.length === 1 ? `<circle cx="${cx}" cy="${cy}" r="12" class="tk-chart-pulse"/>` : ""}
            <circle cx="${cx}" cy="${cy}" r="${attempts.length === 1 ? 6.5 : 5}" tabindex="0" role="button" data-tk-point="${i}" aria-label="${esc(tip)}"><title>${esc(tip)}</title></circle>
            ${showPointValues ? `<text x="${cx}" y="${valY}" text-anchor="middle" class="tk-chart-val">${Math.round(item.accuracy_percent)}%</text>` : ""}
            ${i % labelStep === 0 || i === attempts.length - 1 ? `<text x="${cx}" y="${H - 12}" text-anchor="middle">Bài ${i + 1}</text>` : ""}`;
        }).join("")}</svg></div><div class="tk-tooltip" role="status" hidden></div></div>
        <p class="tk-chart-caption">${attempts.length === 1 ? "1 bài làm trong bộ lọc hiện tại · Hoàn thành thêm bài để thấy đường xu hướng tiến bộ." : `${number(attempts.length)} bài làm · Di chuột hoặc chạm vào từng điểm để xem chi tiết ngày làm, tên bài và chế độ.`}</p>`;
    }

    function renderBreakdownTable(data) {
      const isKind = state.breakdownTab === "kind";
      const rows = isKind ? (data.question_kind_breakdown || []) : (data.group_breakdown || []);
      const nameCol = isKind ? "Dạng câu hỏi" : "Nhóm biển báo";
      const hasAny = rows.some(r => r.total_count > 0);

      if (!hasAny) {
        return empty("book", "Chưa có dữ liệu phân loại câu hỏi",
          "Làm ít nhất một bài tập trong khoảng thời gian đang chọn để xem bảng phân tích chi tiết.");
      }

      return `<div class="tk-table-wrap"><table class="bang tk-breakdown-table">
        <thead><tr>
          <th scope="col">${nameCol}</th>
          <th scope="col" class="num">Số câu đúng</th>
          <th scope="col" class="num">Số câu sai</th>
          <th scope="col" class="num">Bỏ qua</th>
          <th scope="col">Độ chính xác</th>
        </tr></thead>
        <tbody>
          ${rows.map(r => {
            const label = isKind ? r.kind_name : r.group_name;
            const acc = r.accuracy_percent;
            const cls = acc == null ? "neutral" : acc >= 80 ? "cao" : acc >= 50 ? "trung-binh" : "thap";
            return `<tr>
              <td data-label="${nameCol}"><b>${esc(label)}</b><small>${number(r.total_count)} câu</small></td>
              <td data-label="Số câu đúng" class="num"><span class="tk-cnt-ok">${number(r.correct_count)}</span></td>
              <td data-label="Số câu sai" class="num"><span class="tk-cnt-err">${number(r.incorrect_count)}</span></td>
              <td data-label="Bỏ qua" class="num"><span class="tk-cnt-skip">${number(r.skipped_count)}</span></td>
              <td data-label="Độ chính xác">
                <div class="tk-acc-bar-cell">
                  <div class="tk-progress ${cls}" role="meter" aria-valuemin="0" aria-valuemax="100" ${acc == null ? "" : `aria-valuenow="${acc}"`}><span style="width:${acc ?? 0}%"></span></div>
                  <strong class="tk-acc-num ${cls}">${acc == null ? "—" : percent(acc)}</strong>
                </div>
              </td>
            </tr>`;
          }).join("")}
        </tbody>
      </table></div>`;
    }

    function renderReviewSigns(signs) {
      const candidates = (signs || []).filter(item => item.incorrect_count > 0 && S.theoMa[item.sign_code]);
      if (!candidates.length) {
        return empty("check-circle", "Chưa ghi nhận biển báo trả lời sai",
          "Tuyệt vời! Trong bộ lọc hiện tại bạn chưa có biển báo nào cần ôn tập thêm.");
      }
      return `<div class="tk-review-list">${candidates.slice(0, 5).map(item => {
        const sign = S.theoMa[item.sign_code];
        return `<article class="tk-review-item">
          <div class="tk-sign-image">${signImage(sign)}</div>
          <div class="tk-review-info">
            <span class="tk-sign-code">${esc(sign.ma)}</span>
            <h3>${esc(sign.ten)}</h3>
            <p><span>${number(item.incorrect_count)} lần sai</span> · ${number(item.correct_count)} lần đúng</p>
            <small>${percent(item.incorrect_rate_percent)} sai / ${number(item.question_count)} lượt xuất hiện${item.skipped_count ? ` · ${number(item.skipped_count)} bỏ qua` : ""}</small>
          </div>
          <a class="nut" href="#/hoc/${encodeURIComponent(sign.ma)}">Xem biển báo${ic("arrow-right")}</a>
        </article>`;
      }).join("")}</div>`;
    }

    function renderAttemptRows(attempts) {
      return attempts.map(item => {
        const acc = item.score_percent != null ? item.score_percent : (item.question_count > 0 ? 100 * item.correct_count / item.question_count : 0);
        const scoreClass = acc >= 80 && item.correct_count > 0 ? "cao" : acc >= 50 ? "trung-binh" : "thap";
        return `<tr>
          <td data-label="Ngày làm"><time>${esc(date(item.finished_at))}</time></td>
          <td data-label="Bài luyện tập">
            <div class="tk-attempt-title-cell">
              <b>${esc(item.quiz_title)}</b>
              ${item.attempt_mode === "retry_wrong" ? `<span class="ls-type-badge retry">Làm lại</span>` : examModeBadge(item, "nho")}
            </div>
            <small>${esc(quizTypes[item.quiz_type] || item.quiz_type)}</small>
          </td>
          <td data-label="Kết quả">
            <div class="tk-res-main"><b>${number(item.correct_count)}/${number(item.question_count)}</b></div>
            <span class="ls-inline-counts"><em class="c-ok">${number(item.correct_count)} đúng</em> · <em class="c-err">${number(item.incorrect_count)} sai</em> · <em class="c-skip">${number(item.skipped_count)} bỏ qua</em></span>
          </td>
          <td data-label="Độ chính xác"><span class="tk-score ${scoreClass}">${percent(acc)}</span></td>
          <td data-label="Thời gian làm bài"><span class="tk-dur-cell">${ic("clock")}${duration(item.duration_seconds)}</span></td>
          <td data-label="Thao tác"><a class="nut tk-detail-button" href="#/lich-su/${encodeURIComponent(item.id)}" data-tk-close-modal="1">Xem chi tiết${ic("chevron-right")}</a></td>
        </tr>`;
      }).join("");
    }

    function renderAttemptsSection(attempts, total) {
      if (!attempts.length) {
        return empty("calendar", "Chưa có bài làm nào khớp bộ lọc",
          "Hãy làm một bài tập mới hoặc điều chỉnh bộ lọc thời gian / dạng bài ở phía trên.", exerciseBtn);
      }
      const preview = attempts.slice(0, 6);
      return `<div class="tk-table-wrap"><table class="bang tk-table">
        <thead><tr>
          <th scope="col">Ngày làm</th>
          <th scope="col">Bài luyện tập</th>
          <th scope="col">Kết quả</th>
          <th scope="col">Độ chính xác</th>
          <th scope="col">Thời gian làm bài</th>
          <th scope="col"><span class="tk-sr-only">Chi tiết</span></th>
        </tr></thead>
        <tbody>${renderAttemptRows(preview)}</tbody>
      </table></div>`;
    }

    function renderDashboard(data) {
      state.data = data;
      const ov = data.global_overview || {};
      const tab = data.tab_summary || {};
      const attempts = data.attempts || [];
      const totalAttempts = data.attempts_total || attempts.length;

      const periodLabels = {
        "7d": "7 ngày gần nhất",
        "30d": "30 ngày gần nhất",
        "90d": "90 ngày gần nhất",
        "all": "Tất cả thời gian"
      };
      const quizTypeTabs = [
        ["", "Tất cả"],
        ["hang", "Theo hạng GPLX"],
        ["nhom", "Theo nhóm biển"],
        ["tong-hop", "Tổng hợp"]
      ];
      const modeTabs = [
        ["", "Tất cả chế độ"],
        ["practice", "Luyện tập"],
        ["full_test", "Full Test"]
      ];

      find("#tk-body").innerHTML = `
        <!-- PHẦN 2.1: BỘ LỌC THỜI GIAN ĐỒNG BỘ TOÀN TRANG -->
        <section class="the tk-filter-bar" aria-label="Bộ lọc thời gian thống kê">
          <p class="tk-filter-note"><em>Chú ý: Mặc định trang thống kê hiển thị kết quả trong 30 ngày gần nhất. Bạn có thể chọn khoảng thời gian khác ở bộ lọc bên dưới.</em></p>
          <div class="tk-filter-controls">
            <label class="tk-filter-label" for="tk-period-select">${ic("calendar")}<span>Khoảng thời gian:</span></label>
            <select id="tk-period-select" class="tk-period-select" aria-label="Chọn khoảng thời gian thống kê">
              ${Object.entries(periodLabels).map(([k, lbl]) => `<option value="${k}" ${state.period === k ? "selected" : ""}>${lbl}</option>`).join("")}
            </select>
            <button type="button" class="nut chinh" id="tk-filter-apply" data-tk-action="apply-period">Lọc</button>
            <button type="button" class="nut" id="tk-filter-reset" data-tk-action="reset-filter">Đặt lại</button>
            <span class="tk-filter-sync-tag">${ic("check-circle")}Đang xem: <b>${esc(periodLabels[state.period])}</b></span>
          </div>
        </section>

        <!-- PHẦN 2.2: 3 THẺ TỔNG QUAN CẤP 1 -->
        <section class="tk-ov-grid" aria-label="Tổng quan theo khoảng thời gian">
          <article class="the tk-ov-card">
            <div class="tk-ov-top"><span class="tk-ov-label">Số bài đã làm</span><span class="tk-icon">${ic("target")}</span></div>
            <strong class="tk-ov-val" id="tk-ov-attempts">${number(ov.completed_attempts || 0)} <span>bài</span></strong>
            <small>${ov.last_attempt_at ? `Gần nhất: ${esc(date(ov.last_attempt_at))}` : "Chưa có bài hoàn thành trong kỳ"}</small>
          </article>
          <article class="the tk-ov-card">
            <div class="tk-ov-top"><span class="tk-ov-label">Tổng thời gian luyện tập</span><span class="tk-icon">${ic("clock")}</span></div>
            <strong class="tk-ov-val" id="tk-ov-duration">${esc(durationHuman(ov.total_duration_seconds || 0))}</strong>
            <small>${ov.total_questions ? `Đã làm ${number(ov.total_questions)} câu hỏi trong kỳ` : "Ghi nhận thời gian làm bài thực tế"}</small>
          </article>
          ${renderGoalCard(ov, data.goal)}
        </section>

        <!-- PHẦN 3: THANH TAB DẠNG BÀI + CHẾ ĐỘ -->
        <section class="tk-tabs-bar" aria-label="Lọc theo dạng bài và chế độ">
          <div class="tk-pill-group" role="tablist" aria-label="Phân loại theo dạng bài">
            ${quizTypeTabs.map(([k, lbl]) => `<button type="button" role="tab" class="tk-pill ${state.quizType === k ? "active" : ""}" data-tk-action="quiz-type" data-quiz-type="${k}" aria-selected="${state.quizType === k}">${lbl}</button>`).join("")}
          </div>
          <div class="tk-mode-filter" role="group" aria-label="Lọc theo chế độ làm bài">
            ${modeTabs.map(([k, lbl]) => `<button type="button" class="tk-mode-chip ${state.examMode === k ? "active" : ""}" data-tk-action="exam-mode" data-exam-mode="${k}" aria-pressed="${state.examMode === k}">${lbl}</button>`).join("")}
          </div>
        </section>

        <!-- PHẦN 3.1: 5 THẺ CHỈ SỐ CHI TIẾT -->
        <section class="tk-detail-5grid" aria-label="Chỉ số chi tiết theo tab đang chọn">
          <article class="the tk-mini-card">
            <span class="tk-mini-label">Số bài đã làm</span>
            <strong class="tk-mini-val" id="tk-tab-attempts">${number(tab.completed_attempts || 0)}</strong>
            <small>${number(tab.total_questions || 0)} câu hỏi</small>
          </article>
          <article class="the tk-mini-card">
            <span class="tk-mini-label">Độ chính xác</span>
            <strong class="tk-mini-val" id="tk-tab-accuracy">${tab.accuracy_percent == null ? "—" : percent(tab.accuracy_percent)}</strong>
            <small>${number(tab.correct_answers || 0)} đúng / ${number(tab.total_questions || 0)} tổng</small>
          </article>
          <article class="the tk-mini-card">
            <span class="tk-mini-label">Thời gian trung bình</span>
            <strong class="tk-mini-val" id="tk-tab-avg-time">${tab.avg_duration_seconds == null ? "—" : duration(tab.avg_duration_seconds)}</strong>
            <small>Trung bình mỗi bài</small>
          </article>
          <article class="the tk-mini-card">
            <span class="tk-mini-label">Điểm trung bình</span>
            <strong class="tk-mini-val" id="tk-tab-avg-score">${tab.average_score_10 == null ? "—" : `${number(tab.average_score_10, 1)}<span>/10</span>`}</strong>
            <small>Thang điểm 10</small>
          </article>
          <article class="the tk-mini-card">
            <span class="tk-mini-label">Điểm cao nhất</span>
            <strong class="tk-mini-val" id="tk-tab-best-score">${tab.best_score_10 == null ? "—" : `${number(tab.best_score_10, 1)}<span>/10</span>`}</strong>
            <small>${tab.best_score_10 == null ? "Chưa có dữ liệu" : tab.best_is_full_test ? `<span class="bt-mode-badge full-test nho">Full Test</span>` : "Thành tích tốt nhất"}</small>
          </article>
        </section>

        <!-- PHẦN 3.2: BIỂU ĐỒ XU HƯỚNG ĐỘ CHÍNH XÁC -->
        <section class="the tk-trend">
          <div class="tk-section-head">
            <div>
              <h2>Biểu đồ xu hướng độ chính xác</h2>
              <p>Tỷ lệ đúng (%) qua từng bài làm trong khoảng thời gian và tab đang chọn (0% – 100%).</p>
            </div>
          </div>
          <div id="tk-trend-data">${renderChart(data.trend || [])}</div>
        </section>

        <!-- PHẦN 4.1: BẢNG PHÂN LOẠI NHÓM BIỂN BÁO / DẠNG CÂU HỎI -->
        <section class="the tk-breakdown-section">
          <div class="tk-section-head">
            <div>
              <h2>Phân loại câu hỏi chi tiết</h2>
              <p>Số câu đúng, sai, bỏ qua và độ chính xác theo từng nhóm biển báo hoặc dạng câu hỏi.</p>
            </div>
            <div class="tk-subtabs" role="tablist" aria-label="Chuyển kiểu phân tích">
              <button type="button" role="tab" class="tk-subtab ${state.breakdownTab === "group" ? "active" : ""}" data-tk-action="breakdown-tab" data-tab="group" aria-selected="${state.breakdownTab === "group"}">Theo nhóm biển báo</button>
              <button type="button" role="tab" class="tk-subtab ${state.breakdownTab === "kind" ? "active" : ""}" data-tk-action="breakdown-tab" data-tab="kind" aria-selected="${state.breakdownTab === "kind"}">Theo dạng câu hỏi</button>
            </div>
          </div>
          <div id="tk-breakdown-data">${renderBreakdownTable(data)}</div>
        </section>

        <!-- PHẦN 4.2: BIỂN BÁO CẦN ÔN TẬP -->
        <section class="the tk-review-section">
          <div class="tk-section-head">
            <div>
              <h2>Biển báo cần ôn tập</h2>
              <p>Các biển báo bạn trả lời sai nhiều nhất trong bộ lọc hiện tại.</p>
            </div>
            <span class="tk-tag">Tối đa 5 biển</span>
          </div>
          <div id="tk-review-data">${renderReviewSigns(data.review_signs)}</div>
        </section>

        <!-- PHẦN 5: DANH SÁCH BÀI ĐÃ LÀM -->
        <section class="the tk-history-section">
          <div class="tk-section-head">
            <div>
              <h2>Danh sách bài đã làm</h2>
            </div>
            <div class="hang-nut">
              <a class="nut tk-detail-button" id="tk-view-all-history" href="#/lich-su">Xem tất cả${ic("arrow-right")}</a>
            </div>
          </div>
          <div id="tk-history-data">${renderAttemptsSection(attempts, totalAttempts)}</div>
        </section>`;

      state.observer?.disconnect();
      const trendEl = find("#tk-trend-data");
      if (trendEl) {
        let lastW = trendEl.clientWidth;
        state.observer = new ResizeObserver(() => {
          if (!alive() || !state.data) return;
          const w = trendEl.clientWidth;
          if (w && w !== lastW) {
            lastW = w;
            trendEl.innerHTML = renderChart(state.data.trend || []);
          }
        });
        state.observer.observe(trendEl);
      }
    }

    function openGoalModal() {
      const modal = find("#tk-goal-modal");
      if (!modal) return;
      const g = state.data?.goal || null;
      const initType = g?.goal_type || "accuracy";
      const initAcc = g?.target_accuracy ?? 85;
      const initScore = g?.target_score ?? 8.5;

      modal.innerHTML = `
        <div class="tk-modal-head">
          <div>
            <h3 id="tk-goal-title">${g ? "Chỉnh sửa mục tiêu học tập" : "Thiết lập mục tiêu học tập"}</h3>
            <p class="phu nho-chu">Mục tiêu được lưu trực tiếp theo tài khoản để đối chiếu tiến độ của bạn.</p>
          </div>
          <button type="button" class="tk-modal-close" id="tk-goal-close" aria-label="Đóng">${ic("x")}</button>
        </div>
        <form id="tk-goal-form" class="tk-goal-form">
          <div class="tk-goal-type-group" role="radiogroup" aria-label="Chọn loại mục tiêu">
            <label class="tk-goal-radio">
              <input type="radio" name="goal_type" value="accuracy" ${initType === "accuracy" ? "checked" : ""}>
              <span>Độ chính xác mục tiêu (%)</span>
            </label>
            <label class="tk-goal-radio">
              <input type="radio" name="goal_type" value="score" ${initType === "score" ? "checked" : ""}>
              <span>Điểm mục tiêu (thang 10)</span>
            </label>
          </div>
          <div class="tk-goal-field" id="tk-goal-acc-wrap" ${initType === "accuracy" ? "" : "hidden"}>
            <label for="tk-goal-acc-input">Độ chính xác mục tiêu (1% – 100%)</label>
            <input id="tk-goal-acc-input" type="number" min="1" max="100" step="0.5" value="${esc(String(initAcc))}" placeholder="Ví dụ: 90">
          </div>
          <div class="tk-goal-field" id="tk-goal-score-wrap" ${initType === "score" ? "" : "hidden"}>
            <label for="tk-goal-score-input">Điểm mục tiêu (0.5 – 10)</label>
            <input id="tk-goal-score-input" type="number" min="0.5" max="10" step="0.5" value="${esc(String(initScore))}" placeholder="Ví dụ: 8.5">
          </div>
          <p class="tk-goal-err" id="tk-goal-err" role="alert" hidden></p>
          <div class="tk-modal-actions">
            <button type="button" class="nut" id="tk-goal-cancel">Hủy</button>
            <button type="submit" class="nut chinh" id="tk-goal-save">${ic("check-circle")}Lưu mục tiêu</button>
          </div>
        </form>`;

      modal.showModal();
      const closeModal = () => { if (modal.open) modal.close(); };
      modal.querySelector("#tk-goal-close").onclick = closeModal;
      modal.querySelector("#tk-goal-cancel").onclick = closeModal;
      modal.onclick = e => { if (e.target === modal) closeModal(); };

      modal.querySelectorAll('input[name="goal_type"]').forEach(radio => {
        radio.onchange = () => {
          const isAcc = radio.value === "accuracy";
          modal.querySelector("#tk-goal-acc-wrap").hidden = !isAcc;
          modal.querySelector("#tk-goal-score-wrap").hidden = isAcc;
        };
      });

      modal.querySelector("#tk-goal-form").onsubmit = async (e) => {
        e.preventDefault();
        const errEl = modal.querySelector("#tk-goal-err");
        const saveBtn = modal.querySelector("#tk-goal-save");
        errEl.hidden = true;

        const goalType = modal.querySelector('input[name="goal_type"]:checked')?.value || "accuracy";
        const body = { goal_type: goalType };
        if (goalType === "accuracy") {
          body.target_accuracy = Number(modal.querySelector("#tk-goal-acc-input").value);
        } else {
          body.target_score = Number(modal.querySelector("#tk-goal-score-input").value);
        }

        saveBtn.disabled = true;
        saveBtn.textContent = "Đang lưu…";
        try {
          const phien = await window.layPhienGoogle?.();
          const csrf = phien?.csrf_token || "";
          await requestApi("/api/learning/goal", {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
            body: JSON.stringify(body),
          });
          closeModal();
          await loadDashboard();
        } catch (err) {
          if (err.name === "AbortError") return;
          errEl.textContent = err.message || "Chưa lưu được mục tiêu.";
          errEl.hidden = false;
          saveBtn.disabled = false;
          saveBtn.innerHTML = `${ic("check-circle")}Lưu mục tiêu`;
        }
      };
    }

    function openAllAttemptsModal() {
      const modal = find("#tk-all-attempts-modal");
      if (!modal || !state.data) return;
      const attempts = state.data.attempts || [];
      const total = state.data.attempts_total || attempts.length;

      modal.innerHTML = `
        <div class="tk-modal-head">
          <div>
            <h3 id="tk-all-title">Tất cả bài đã làm (${number(total)} bài)</h3>
            <p class="phu nho-chu">Danh sách đồng bộ theo bộ lọc thời gian và dạng bài đang chọn.</p>
          </div>
          <button type="button" class="tk-modal-close" id="tk-all-close" aria-label="Đóng">${ic("x")}</button>
        </div>
        <div class="tk-modal-scroll">
          ${attempts.length ? `<div class="tk-table-wrap"><table class="bang tk-table">
            <thead><tr>
              <th scope="col">Ngày làm</th>
              <th scope="col">Bài luyện tập</th>
              <th scope="col">Kết quả</th>
              <th scope="col">Độ chính xác</th>
              <th scope="col">Thời gian làm bài</th>
              <th scope="col"><span class="tk-sr-only">Chi tiết</span></th>
            </tr></thead>
            <tbody>${renderAttemptRows(attempts)}</tbody>
          </table></div>` : empty("calendar", "Không có bài làm nào", "Chưa có bài làm khớp với bộ lọc hiện tại.")}
        </div>
        <div class="tk-modal-foot">
          <a class="nut" href="#/lich-su" id="tk-all-go-history">${ic("clock")}Mở trang Lịch sử học tập đầy đủ</a>
          <button type="button" class="nut chinh" id="tk-all-done">Đóng</button>
        </div>`;

      modal.showModal();
      const closeModal = () => { if (modal.open) modal.close(); };
      modal.querySelector("#tk-all-close").onclick = closeModal;
      modal.querySelector("#tk-all-done").onclick = closeModal;
      modal.querySelector("#tk-all-go-history").onclick = closeModal;
      modal.querySelectorAll("[data-tk-close-modal]").forEach(a => a.addEventListener("click", closeModal));
      modal.onclick = e => { if (e.target === modal) closeModal(); };
    }

    async function loadDashboard() {
      const seq = ++state.requestSeq;
      if (!state.data) {
        find("#tk-body").innerHTML = `<section class="the">${loading()}</section>`;
      }
      const params = new URLSearchParams({ period: state.period });
      if (state.quizType) params.set("quiz_type", state.quizType);
      if (state.examMode) params.set("exam_mode", state.examMode);
      try {
        const data = await requestApi(`/api/learning/dashboard?${params.toString()}`);
        if (!alive() || seq !== state.requestSeq) return;
        renderDashboard(data);
      } catch (error) {
        if (!alive() || error.name === "AbortError" || seq !== state.requestSeq) return;
        find("#tk-body").innerHTML = `<section class="the">${retry(error.message)}</section>`;
      }
    }

    function tooltip(event) {
      const point = event.target.closest?.("[data-tk-point]");
      const box = find(".tk-tooltip");
      if (!point || !box) return;
      box.textContent = point.getAttribute("aria-label");
      box.hidden = false;
    }
    root.onpointerover = tooltip;
    root.addEventListener("focusin", tooltip);
    root.onpointerout = event => {
      if (event.target.matches?.("[data-tk-point]")) {
        const box = find(".tk-tooltip");
        if (box) box.hidden = true;
      }
    };
    root.addEventListener("focusout", root.onpointerout);

    root.onclick = event => {
      const button = event.target.closest("[data-tk-action]");
      if (!button) { tooltip(event); return; }
      const action = button.dataset.tkAction;
      if (!alive()) return;
      if (action === "reload") { loadDashboard(); return; }
      if (action === "apply-period") {
        const sel = find("#tk-period-select");
        if (sel) state.period = sel.value;
        loadDashboard();
        return;
      }
      if (action === "reset-filter") {
        state.period = "30d";
        state.quizType = "";
        state.examMode = "";
        loadDashboard();
        return;
      }
      if (action === "quiz-type") {
        const next = button.dataset.quizType || "";
        if (state.quizType !== next) {
          state.quizType = next;
          loadDashboard();
        }
        return;
      }
      if (action === "exam-mode") {
        const next = button.dataset.examMode || "";
        if (state.examMode !== next) {
          state.examMode = next;
          loadDashboard();
        }
        return;
      }
      if (action === "breakdown-tab") {
        const next = button.dataset.tab === "kind" ? "kind" : "group";
        if (state.breakdownTab !== next && state.data) {
          state.breakdownTab = next;
          root.querySelectorAll('[data-tk-action="breakdown-tab"]').forEach(b => {
            const active = b.dataset.tab === next;
            b.classList.toggle("active", active);
            b.setAttribute("aria-selected", String(active));
          });
          const box = find("#tk-breakdown-data");
          if (box) box.innerHTML = renderBreakdownTable(state.data);
        }
        return;
      }
      if (action === "open-goal") { openGoalModal(); return; }
      if (action === "open-all") { openAllAttemptsModal(); return; }
    };

    loadDashboard();
  };

  // =========================================================================
  // PHẦN B: LỊCH SỬ HỌC TẬP (#/lich-su, #/lich-su/:id, /dap-an, /lam-lai)
  // =========================================================================

  window.dongLichSu = () => {
    window.__LS_RETRY_ACTIVE = false;
    if (currentHistory) {
      currentHistory.controller.abort();
      if (currentHistory.timerId) clearInterval(currentHistory.timerId);
      if (currentHistory.keyHandler) document.removeEventListener("keydown", currentHistory.keyHandler);
    }
    currentHistory = null;
  };

  window.hienThiLichSu = ({ main, ic, esc, S, diToi, thongBao }, attemptParam, subRoute) => {
    window.dongLichSu();
    const state = {
      controller: new AbortController(),
      timerId: null,
      keyHandler: null,
      page: 1,
      perPage: 10,
      filterMode: "",
      filterType: "",
      filterExamMode: ""
    };
    currentHistory = state;
    const alive = () => currentHistory === state && !state.controller.signal.aborted;

    const loadingBlock = (msg = "Đang tải dữ liệu lịch sử học tập…") =>
      `<div class="ls-loading" role="status"><span class="tk-spinner" aria-hidden="true"></span><span>${esc(msg)}</span></div>`;

    async function fetchJson(url, options = {}) {
      const controller = new AbortController();
      const abort = () => controller.abort();
      state.controller.signal.addEventListener("abort", abort, { once: true });
      const timeout = setTimeout(abort, 15000);
      try {
        const res = await fetch(url, {
          credentials: "same-origin",
          cache: "no-store",
          ...options,
          signal: controller.signal
        });
        const data = await res.json().catch(() => null);
        if (!alive()) throw new DOMException("Đã chuyển trang", "AbortError");
        return { ok: res.ok, status: res.status, data };
      } finally {
        clearTimeout(timeout);
        state.controller.signal.removeEventListener("abort", abort);
      }
    }

    function renderUnauthenticated() {
      const nextHash = encodeURIComponent(location.hash ? `/app${location.hash}` : "/app#/lich-su");
      main.innerHTML = `
        <div class="ls-page">
          <header class="dau-trang ls-header">
            <div>
              <h1>${ic("clock")}Lịch sử học tập</h1>
              <p class="mo-ta">Theo dõi kết quả làm bài, phân tích câu đúng/sai và ôn luyện các câu trả lời sai.</p>
            </div>
          </header>
          <section class="the ls-auth-card">
            <div class="ls-auth-icon">${ic("user")}</div>
            <h2>Đăng nhập để xem lịch sử học tập cá nhân</h2>
            <p>Lịch sử các bài kiểm tra, kết quả chi tiết từng câu và chế độ làm lại các câu sai được lưu trữ riêng tư theo từng tài khoản học viên.</p>
            <div class="hang-nut ls-auth-actions">
              <a class="nut chinh" href="/login?next=${nextHash}">${ic("user")} Đăng nhập / Đăng ký</a>
              <a class="nut" href="#/bai-tap">${ic("target")} Tới mục Bài tập</a>
            </div>
          </section>
        </div>`;
    }

    function renderNotFound(msg = "Không tìm thấy bài làm này hoặc bạn không có quyền truy cập lịch sử của tài khoản khác.") {
      main.innerHTML = `
        <div class="ls-page">
          <section class="the ls-empty-card" role="alert">
            <div class="ls-empty-icon err">${ic("alert")}</div>
            <h2>Không thể truy cập bài làm</h2>
            <p>${esc(msg)}</p>
            <div class="hang-nut">
              <a class="nut chinh" href="#/lich-su">${ic("clock")} Về danh sách lịch sử</a>
              <a class="nut" href="#/bai-tap">${ic("target")} Làm bài tập mới</a>
            </div>
          </section>
        </div>`;
    }

    function formatDateParts(value) {
      const parsed = parseUtc(value);
      if (!parsed) return { day: "–", time: "" };
      return {
        day: new Intl.DateTimeFormat("vi-VN", {
          day: "2-digit", month: "2-digit", year: "numeric", timeZone: "Asia/Ho_Chi_Minh"
        }).format(parsed),
        time: new Intl.DateTimeFormat("vi-VN", {
          hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Ho_Chi_Minh"
        }).format(parsed),
      };
    }

    function parseDurationSec(val) {
      if (typeof val === "number" && Number.isFinite(val)) return Math.max(0, Math.round(val));
      if (typeof val === "string") {
        const s = val.trim();
        if (/^\d+$/.test(s)) return Number(s);
        const parts = s.split(":").map(Number);
        if (parts.every(Number.isFinite)) {
          if (parts.length === 2) return parts[0] * 60 + parts[1];
          if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
        }
      }
      return 0;
    }

    function computeSummaryFromAttempts(list) {
      const items = Array.isArray(list) ? list : [];
      if (!items.length) {
        return {
          total_attempts: 0, full_test_count: 0, practice_count: 0,
          total_correct: 0, total_questions: 0,
          avg_accuracy_percent: null, total_duration_seconds: 0,
          best_accuracy_percent: null, best_attempt_title: null,
          best_correct: null, best_total: null, best_score_10: null,
        };
      }
      let fullTest = 0, practice = 0, sumCorrect = 0, sumQuestions = 0, sumDuration = 0;
      let bestAcc = -1, bestItem = null;
      for (const item of items) {
        if (item.exam_mode === "full_test") fullTest++;
        else practice++;
        const c = Number(item.correct_count) || 0;
        const q = Number(item.question_count) || 0;
        sumCorrect += c;
        sumQuestions += q;
        sumDuration += parseDurationSec(item.duration_seconds);
        const acc = q > 0 ? (100 * c / q) : 0;
        if (acc > bestAcc) {
          bestAcc = acc;
          bestItem = item;
        }
      }
      return {
        total_attempts: items.length,
        full_test_count: fullTest,
        practice_count: practice,
        total_correct: sumCorrect,
        total_questions: sumQuestions,
        avg_accuracy_percent: sumQuestions > 0 ? Math.round(1000 * sumCorrect / sumQuestions) / 10 : null,
        total_duration_seconds: sumDuration,
        best_accuracy_percent: bestAcc >= 0 ? Math.round(bestAcc * 10) / 10 : null,
        best_attempt_title: bestItem?.quiz_title || null,
        best_correct: bestItem ? (Number(bestItem.correct_count) || 0) : null,
        best_total: bestItem ? (Number(bestItem.question_count) || 0) : null,
        best_score_10: bestItem && bestItem.score != null ? Math.round(Number(bestItem.score)) / 10 : null,
      };
    }

    function renderHistoryKpis(summary) {
      const host = main.querySelector("#ls-kpi-grid");
      if (!host) return;
      const s = summary || computeSummaryFromAttempts([]);
      const avgAcc = s.avg_accuracy_percent;
      const avgCls = avgAcc == null ? "" : avgAcc >= 80 ? "c-ok" : avgAcc >= 50 ? "c-warn" : "c-err";
      const bestAcc = s.best_accuracy_percent;
      const bestCls = bestAcc == null ? "" : bestAcc >= 80 ? "c-ok" : bestAcc >= 50 ? "c-warn" : "c-err";
      const bestSub = s.best_attempt_title
        ? `${esc(s.best_attempt_title)}${s.best_correct != null && s.best_total != null ? ` · ${number(s.best_correct)}/${number(s.best_total)} câu` : ""}`
        : "Chưa có dữ liệu";
      host.innerHTML = `
        <article class="the ls-kpi-card">
          <div class="ls-kpi-card-top">
            <span class="ls-kpi-card-label">Tổng số bài đã làm</span>
            <span class="ls-kpi-ic blue">${ic("target")}</span>
          </div>
          <strong class="ls-kpi-card-val" id="ls-kpi-total">${number(s.total_attempts)} <span>bài</span></strong>
          <small>${number(s.full_test_count)} Full Test · ${number(s.practice_count)} Luyện tập</small>
        </article>
        <article class="the ls-kpi-card">
          <div class="ls-kpi-card-top">
            <span class="ls-kpi-card-label">Độ chính xác trung bình</span>
            <span class="ls-kpi-ic purple">${ic("percent")}</span>
          </div>
          <strong class="ls-kpi-card-val ${avgCls}" id="ls-kpi-avg-acc">${avgAcc == null ? "—" : percent(avgAcc)}</strong>
          <small>${s.total_questions ? `${number(s.total_correct)}/${number(s.total_questions)} câu đúng` : "Chưa có dữ liệu"}</small>
        </article>
        <article class="the ls-kpi-card">
          <div class="ls-kpi-card-top">
            <span class="ls-kpi-card-label">Tổng thời gian luyện tập</span>
            <span class="ls-kpi-ic amber">${ic("clock")}</span>
          </div>
          <strong class="ls-kpi-card-val" id="ls-kpi-duration">${esc(durationVerbose(s.total_duration_seconds || 0))}</strong>
          <small>Thời gian làm bài thực tế</small>
        </article>
        <article class="the ls-kpi-card">
          <div class="ls-kpi-card-top">
            <span class="ls-kpi-card-label">Kết quả cao nhất</span>
            <span class="ls-kpi-ic green">${ic("check-circle")}</span>
          </div>
          <strong class="ls-kpi-card-val ${bestCls}" id="ls-kpi-best">${bestAcc == null ? "—" : percent(bestAcc)}</strong>
          <small title="${bestSub}">${bestSub}</small>
        </article>`;
    }

    // -----------------------------------------------------------------------
    // MÀN HÌNH 1: DANH SÁCH LỊCH SỬ HỌC TẬP (#/lich-su)
    // -----------------------------------------------------------------------
    async function renderHistoryList() {
      main.innerHTML = `
        <div class="ls-page">
          <header class="dau-trang ls-header ls-header-clean">
            <h1>${ic("clock")}Lịch sử học tập</h1>
            <div class="hang-nut">
              <a class="nut chinh" href="#/bai-tap">${ic("target")} Làm bài tập mới</a>
            </div>
          </header>

          <section class="ls-kpi-4grid" id="ls-kpi-grid" aria-label="Thống kê nhanh lịch sử học tập"></section>

          <section class="the ls-list-section ls-list-clean">
            <div class="ls-filter-bar">
              <div class="ls-filter-tabs" role="group" aria-label="Lọc theo loại lượt làm">
                <button type="button" data-ls-mode="" aria-pressed="${state.filterMode === ""}">Tất cả <span class="ls-tab-cnt" id="ls-cnt-all"></span></button>
                <button type="button" data-ls-mode="standard" aria-pressed="${state.filterMode === "standard"}">Bài gốc <span class="ls-tab-cnt" id="ls-cnt-std"></span></button>
                <button type="button" data-ls-mode="retry_wrong" aria-pressed="${state.filterMode === "retry_wrong"}">Làm lại câu sai <span class="ls-tab-cnt" id="ls-cnt-retry"></span></button>
              </div>
              <div class="ls-filter-right">
                <label class="ls-select-wrap">
                  <span class="tk-sr-only">Chế độ làm bài</span>
                  <select id="ls-filter-exam-mode" aria-label="Lọc theo chế độ làm bài">
                    <option value="" ${state.filterExamMode === "" ? "selected" : ""}>Tất cả chế độ</option>
                    <option value="practice" ${state.filterExamMode === "practice" ? "selected" : ""}>Luyện tập</option>
                    <option value="full_test" ${state.filterExamMode === "full_test" ? "selected" : ""}>Full Test</option>
                  </select>
                </label>
                <label class="ls-select-wrap">
                  <span class="tk-sr-only">Loại bài tập</span>
                  <select id="ls-filter-type" aria-label="Lọc theo loại bài tập">
                    <option value="">Tất cả hình thức</option>
                    <option value="hang" ${state.filterType === "hang" ? "selected" : ""}>Theo hạng GPLX</option>
                    <option value="nhom" ${state.filterType === "nhom" ? "selected" : ""}>Theo nhóm biển</option>
                    <option value="tong-hop" ${state.filterType === "tong-hop" ? "selected" : ""}>Tổng hợp</option>
                    <option value="lam-lai-sai" ${state.filterType === "lam-lai-sai" ? "selected" : ""}>Làm lại câu sai</option>
                  </select>
                </label>
              </div>
            </div>
            <div id="ls-list-container">${loadingBlock()}</div>
          </section>
        </div>`;

      main.querySelectorAll("[data-ls-mode]").forEach(btn => {
        btn.onclick = () => {
          state.filterMode = btn.dataset.lsMode;
          state.page = 1;
          main.querySelectorAll("[data-ls-mode]").forEach(x => x.setAttribute("aria-pressed", String(x === btn)));
          loadListPage();
        };
      });
      const selType = main.querySelector("#ls-filter-type");
      if (selType) {
        selType.onchange = () => {
          state.filterType = selType.value;
          state.page = 1;
          loadListPage();
        };
      }
      const selExam = main.querySelector("#ls-filter-exam-mode");
      if (selExam) {
        selExam.onchange = () => {
          state.filterExamMode = selExam.value;
          state.page = 1;
          loadListPage();
        };
      }

      await loadListPage();
    }

    async function loadListPage() {
      const box = main.querySelector("#ls-list-container");
      if (!box) return;
      box.innerHTML = loadingBlock();
      const offset = (state.page - 1) * state.perPage;
      const params = new URLSearchParams({ limit: String(state.perPage), offset: String(offset) });
      if (state.filterMode) params.set("attempt_mode", state.filterMode);
      if (state.filterType) params.set("quiz_type", state.filterType);
      if (state.filterExamMode) params.set("exam_mode", state.filterExamMode);

      let res;
      try {
        res = await fetchJson(`/api/quiz/history?${params.toString()}`);
      } catch (err) {
        if (err.name === "AbortError") return;
        if (alive()) {
          box.innerHTML = `<div class="tk-error" role="alert">${ic("alert")}<div><b>Không kết nối được máy chủ</b><p>${esc(err.message)}</p><button class="nut" type="button" id="ls-retry-load">${ic("refresh")} Thử lại</button></div></div>`;
          box.querySelector("#ls-retry-load")?.addEventListener("click", loadListPage);
        }
        return;
      }
      if (!alive()) return;
      if (res.status === 401) { renderUnauthenticated(); return; }
      if (!res.ok || !res.data) {
        box.innerHTML = `<div class="tk-error" role="alert">${ic("alert")}<div><b>Chưa tải được lịch sử</b><p>${esc(res.data?.loi || "Vui lòng thử lại sau.")}</p><button class="nut" type="button" id="ls-retry-load">${ic("refresh")} Thử lại</button></div></div>`;
        box.querySelector("#ls-retry-load")?.addEventListener("click", loadListPage);
        return;
      }

      const { attempts, total, summary: serverSummary, mode_counts: modeCounts } = res.data;
      let resolvedSummary = serverSummary;
      if (!resolvedSummary) {
        if (total > attempts.length) {
          const allParams = new URLSearchParams({ limit: "100", offset: "0" });
          if (state.filterMode) allParams.set("attempt_mode", state.filterMode);
          if (state.filterType) allParams.set("quiz_type", state.filterType);
          if (state.filterExamMode) allParams.set("exam_mode", state.filterExamMode);
          const allRes = await fetchJson(`/api/quiz/history?${allParams.toString()}`).catch(() => null);
          resolvedSummary = computeSummaryFromAttempts(allRes?.ok && allRes.data?.attempts ? allRes.data.attempts : attempts);
        } else {
          resolvedSummary = computeSummaryFromAttempts(attempts);
        }
      }
      renderHistoryKpis(resolvedSummary);
      if (modeCounts) {
        const cAll = main.querySelector("#ls-cnt-all");
        const cStd = main.querySelector("#ls-cnt-std");
        const cRetry = main.querySelector("#ls-cnt-retry");
        if (cAll) cAll.textContent = `(${number(modeCounts.all)})`;
        if (cStd) cStd.textContent = `(${number(modeCounts.standard)})`;
        if (cRetry) cRetry.textContent = `(${number(modeCounts.retry_wrong)})`;
      }

      if (!attempts.length) {
        const hasFilter = !!(state.filterMode || state.filterType || state.filterExamMode);
        box.innerHTML = `
          <div class="ls-empty-state">
            <div class="ls-empty-icon">${ic("calendar")}</div>
            <h3>${hasFilter ? "Không có lượt làm bài nào khớp bộ lọc" : "Bạn chưa có bài làm nào trong lịch sử"}</h3>
            <p>${hasFilter ? "Hãy thử đặt lại bộ lọc để xem toàn bộ lịch sử học tập." : "Hãy bắt đầu một bài luyện tập biển báo để lưu kết quả, phân tích điểm mạnh/yếu và ôn lại các câu sai."}</p>
            ${hasFilter
              ? `<button type="button" class="nut" id="ls-reset-filter">${ic("refresh")} Xóa bộ lọc</button>`
              : `<a class="nut chinh" href="#/bai-tap">${ic("target")} Làm bài tập mới</a>`}
          </div>`;
        box.querySelector("#ls-reset-filter")?.addEventListener("click", () => {
          state.filterMode = "";
          state.filterType = "";
          state.filterExamMode = "";
          state.page = 1;
          renderHistoryList();
        });
        return;
      }

      const totalPages = Math.max(1, Math.ceil(total / state.perPage));
      box.innerHTML = `
        <div class="ls-hist-table-wrap">
          <table class="ls-hist-table">
            <colgroup>
              <col style="width:14%">
              <col style="width:28%">
              <col style="width:22%">
              <col style="width:14%">
              <col style="width:10%">
              <col style="width:12%">
            </colgroup>
            <thead>
              <tr>
                <th scope="col">Ngày làm</th>
                <th scope="col">Bài luyện tập</th>
                <th scope="col">Kết quả</th>
                <th scope="col">Độ chính xác</th>
                <th scope="col">Thời gian</th>
                <th scope="col" class="col-action"><span class="tk-sr-only">Thao tác</span></th>
              </tr>
            </thead>
            <tbody>
              ${attempts.map(item => {
                const isRetry = item.attempt_mode === "retry_wrong";
                const acc = item.score_percent != null ? item.score_percent : (item.question_count > 0 ? 100 * item.correct_count / item.question_count : 0);
                const scoreClass = acc >= 80 && item.correct_count > 0 ? "cao" : acc >= 50 ? "trung-binh" : "thap";
                const dp = formatDateParts(item.finished_at);
                return `
                  <tr class="ls-history-row ls-attempt-card ${isRetry ? "is-retry" : ""}" data-attempt-id="${item.id}" data-row-href="#/lich-su/${encodeURIComponent(item.id)}">
                    <td data-label="Ngày làm" class="col-date">
                      <span class="ls-date-day">${esc(dp.day)}</span>
                      <span class="ls-date-time">${esc(dp.time)}</span>
                    </td>
                    <td data-label="Bài luyện tập" class="col-title">
                      <a class="ls-row-title-link" href="#/lich-su/${encodeURIComponent(item.id)}">${esc(item.quiz_title)}</a>
                      <div class="ls-row-meta">
                        ${isRetry ? `<span class="ls-type-badge retry">Làm lại</span>` : examModeBadge(item, "nho")}
                        <span class="ls-row-type">${esc(quizTypes[item.quiz_type] || item.quiz_type)}</span>
                        ${isRetry && item.source_attempt_id ? `<a class="ls-row-origin" href="#/lich-su/${encodeURIComponent(item.source_attempt_id)}">· Bài gốc #${item.source_attempt_id}</a>` : ""}
                      </div>
                    </td>
                    <td data-label="Kết quả" class="col-result">
                      <strong class="ls-res-ratio">${number(item.correct_count)} / ${number(item.question_count)} câu</strong>
                      <div class="ls-res-breakdown">
                        <span class="c-ok">${number(item.correct_count)} đúng</span>
                        <span class="ls-sep">·</span>
                        <span class="c-err">${number(item.incorrect_count)} sai</span>
                        <span class="ls-sep">·</span>
                        <span class="c-skip">${number(item.skipped_count)} bỏ qua</span>
                      </div>
                    </td>
                    <td data-label="Độ chính xác" class="col-acc">
                      <div class="ls-acc-cell">
                        <span class="tk-score ${scoreClass}">${percent(acc)}</span>
                        <div class="ls-mini-bar ${scoreClass}" aria-hidden="true"><span style="width:${Math.max(0, Math.min(100, acc))}%"></span></div>
                      </div>
                    </td>
                    <td data-label="Thời gian" class="col-time">
                      <span class="ls-time-val">${ic("clock")}${duration(item.duration_seconds)}</span>
                    </td>
                    <td data-label="Thao tác" class="col-action">
                      <a class="nut ls-row-detail-btn" href="#/lich-su/${encodeURIComponent(item.id)}">
                        Xem chi tiết ${ic("chevron-right")}
                      </a>
                    </td>
                  </tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>
        ${totalPages > 1 ? `
          <nav class="ls-pagination" aria-label="Phân trang lịch sử học tập">
            <button type="button" class="nut" data-ls-page="${state.page - 1}" ${state.page <= 1 ? "disabled" : ""}>
              ${ic("chevron-left")} Mới hơn
            </button>
            <div class="ls-page-nums">
              ${Array.from({ length: totalPages }, (_, i) => i + 1)
                .filter(p => p === 1 || p === totalPages || Math.abs(p - state.page) <= 2)
                .reduce((acc, p, idx, arr) => {
                  if (idx > 0 && p - arr[idx - 1] > 1) acc.push("...");
                  acc.push(p);
                  return acc;
                }, [])
                .map(p => p === "..."
                  ? `<span class="ls-page-dots">…</span>`
                  : `<button type="button" class="ls-page-btn ${p === state.page ? "active" : ""}" data-ls-page="${p}" aria-current="${p === state.page ? "page" : "false"}">${p}</button>`)
                .join("")}
            </div>
            <button type="button" class="nut" data-ls-page="${state.page + 1}" ${state.page >= totalPages ? "disabled" : ""}>
              Các lần trước ${ic("chevron-right")}
            </button>
          </nav>` : ""}`;

      box.querySelectorAll("[data-ls-page]").forEach(btn => {
        btn.onclick = () => {
          const targetPage = Number(btn.dataset.lsPage);
          if (targetPage >= 1 && targetPage <= totalPages && targetPage !== state.page) {
            state.page = targetPage;
            loadListPage();
            window.scrollTo({ top: 0, behavior: "smooth" });
          }
        };
      });
    }

    // -----------------------------------------------------------------------
    // HELPER: BẢNG PHÂN LOẠI & DANH SÁCH ĐÁP ÁN RÚT GỌN KIỂU STUDY4 (2 CỘT)
    // -----------------------------------------------------------------------
    function mountCompactAnswerSection(container, { attempt, answers, allowDetail }) {
      return mountCompactAnswerSectionShared(container, { attempt, answers, allowDetail, ic, esc, S });
    }

    // -----------------------------------------------------------------------
    // MÀN HÌNH 2: CHI TIẾT KẾT QUẢ BÀI LÀM (#/lich-su/:id)
    // -----------------------------------------------------------------------
    async function renderAttemptOverview(attemptId) {
      main.innerHTML = `<div class="ls-page">${loadingBlock("Đang tải chi tiết kết quả bài làm…")}</div>`;
      let res;
      try {
        res = await fetchJson(`/api/quiz/history/${attemptId}`);
      } catch (err) {
        if (err.name === "AbortError") return;
        if (alive()) renderNotFound("Không thể kết nối máy chủ để tải kết quả. Vui lòng thử lại.");
        return;
      }
      if (!alive()) return;
      if (res.status === 401) { renderUnauthenticated(); return; }
      if (res.status === 404 || !res.ok || !res.data?.attempt) {
        renderNotFound(res.data?.loi || "Không tìm thấy bài làm hoặc bạn không có quyền xem bài làm này.");
        return;
      }

      const { attempt, answers, answers_hidden: answersHidden } = res.data;
      const isRetry = attempt.attempt_mode === "retry_wrong";
      const hasWrong = attempt.incorrect_count > 0;
      const avgSecPerQ = attempt.question_count > 0 ? Math.round(attempt.duration_seconds / attempt.question_count) : 0;
      const rootAttemptId = attempt.root_attempt_id || attempt.source_attempt_id || attempt.id;

      main.innerHTML = `
        <div class="ls-page">
          <div class="ls-top-nav ls-top-nav-end">
            <div class="hang-nut">
              <a class="nut" href="#/lich-su">${ic("clock")} Danh sách lịch sử</a>
              <a class="nut" href="#/bai-tap">${ic("target")} Luyện bài tập mới</a>
            </div>
          </div>

          <!-- Header & 6 thẻ thống kê kết quả -->
          <section class="the ls-hero-result">
            <div class="ls-hero-top">
              <div>
                <div class="ls-attempt-badges">
                  ${isRetry ? "" : examModeBadge(attempt)}
                  <span class="ls-type-badge ${isRetry ? "retry" : "standard"}">
                    ${isRetry ? `${ic("refresh")} Lượt làm lại câu sai` : esc(quizTypes[attempt.quiz_type] || attempt.quiz_type)}
                  </span>
                  <span class="ls-time-stamp">${ic("calendar")} Nộp bài: ${esc(date(attempt.finished_at))}</span>
                  ${attempt.source_attempt
                    ? `<a class="ls-origin-link" href="#/lich-su/${encodeURIComponent(attempt.source_attempt.id)}">
                         ${ic("link")} Từ bài gốc: ${esc(attempt.source_attempt.quiz_title)} (#${attempt.source_attempt.id})
                       </a>`
                    : ""}
                </div>
                <h1 class="ls-hero-title">Kết quả: ${esc(attempt.quiz_title)}</h1>
              </div>
              <div class="ls-score-ring-box ${attempt.accuracy_percent >= 80 && attempt.answered_count > 0 ? "high" : attempt.accuracy_percent >= 50 ? "medium" : "low"}">
                <span class="ls-score-ring-num">${number(attempt.score_percent / 10, 1)}<small>/10</small></span>
                <span class="ls-score-ring-sub">Điểm bài làm</span>
              </div>
            </div>

            ${attempt.retry_attempts && attempt.retry_attempts.length > 0 ? `
              <div class="ls-linked-retries">
                ${ic("refresh")}
                <span>Bạn đã thực hiện <b>${number(attempt.retry_attempts.length)} lượt làm lại câu sai</b> từ bài này.</span>
                <a href="#/lich-su/${encodeURIComponent(attempt.retry_attempts[0].id)}">Xem lượt làm lại gần nhất (${percent(attempt.retry_attempts[0].accuracy_percent)} chính xác) ${ic("arrow-right")}</a>
              </div>` : ""}

            <div class="ls-overview-cards">
              <div class="ls-stat-card primary">
                <div class="ls-stat-icon">${ic("check")}</div>
                <div class="ls-stat-body">
                  <span class="ls-stat-label">Kết quả làm bài</span>
                  <strong class="ls-stat-val">${number(attempt.answered_count)}/${number(attempt.question_count)}</strong>
                  <small>Số câu đã trả lời (${percent(attempt.score_percent)} đúng toàn bài)</small>
                </div>
              </div>
              <div class="ls-stat-card indigo">
                <div class="ls-stat-icon">${ic("percent")}</div>
                <div class="ls-stat-body">
                  <span class="ls-stat-label">Độ chính xác</span>
                  <strong class="ls-stat-val">${percent(attempt.accuracy_percent)}</strong>
                  <small>${attempt.answered_count > 0 ? `${number(attempt.correct_count)}/${number(attempt.answered_count)} câu đã trả lời` : "Chưa trả lời câu nào"}</small>
                </div>
              </div>
              <div class="ls-stat-card amber">
                <div class="ls-stat-icon">${ic("clock")}</div>
                <div class="ls-stat-body">
                  <span class="ls-stat-label">Thời gian hoàn thành</span>
                  <strong class="ls-stat-val">${duration(attempt.duration_seconds)}</strong>
                  <small>${durationVerbose(attempt.duration_seconds)} (~${avgSecPerQ}s/câu)${attempt.time_limit_seconds ? ` · Giới hạn ${Math.round(attempt.time_limit_seconds / 60)}p` : ""}</small>
                </div>
              </div>
              <div class="ls-stat-card ok">
                <div class="ls-stat-icon">${ic("check-circle")}</div>
                <div class="ls-stat-body">
                  <span class="ls-stat-label">Trả lời đúng</span>
                  <strong class="ls-stat-val">${number(attempt.correct_count)} <small>câu</small></strong>
                  <small>${percent(100 * attempt.correct_count / attempt.question_count)} tổng số câu</small>
                </div>
              </div>
              <div class="ls-stat-card err">
                <div class="ls-stat-icon">${ic("x-circle")}</div>
                <div class="ls-stat-body">
                  <span class="ls-stat-label">Trả lời sai</span>
                  <strong class="ls-stat-val">${number(attempt.incorrect_count)} <small>câu</small></strong>
                  <small>${hasWrong ? "Có thể bấm làm lại bên dưới" : "Không có câu trả lời sai"}</small>
                </div>
              </div>
              <div class="ls-stat-card skip">
                <div class="ls-stat-icon">${ic("info")}</div>
                <div class="ls-stat-body">
                  <span class="ls-stat-label">Bỏ qua</span>
                  <strong class="ls-stat-val">${number(attempt.skipped_count)} <small>câu</small></strong>
                  <small>${attempt.skipped_count > 0 ? "Câu chưa chọn đáp án" : "Đã trả lời toàn bộ"}</small>
                </div>
              </div>
            </div>
          </section>

          <!-- Bảng phân tích theo nhóm biển báo & Đáp án bài làm 2 cột (component dùng chung) -->
          <div id="ls-overview-shared-mount"></div>
        </div>`;

      const actionsHtml = `
        ${!isRetry
          ? `<a class="nut chinh ls-action-btn" id="ls-btn-view-answers" href="#/lich-su/${encodeURIComponent(attempt.id)}/dap-an">
               ${ic("eye")} Xem đáp án
             </a>`
          : `<a class="nut ls-action-btn" id="ls-btn-view-answers" href="#/lich-su/${encodeURIComponent(rootAttemptId)}/dap-an">
               ${ic("eye")} Xem đáp án bài làm gốc
             </a>`}
        <a class="nut ls-action-btn retry" id="ls-btn-retry-wrong" href="#/lich-su/${encodeURIComponent(attempt.id)}/lam-lai">
          ${ic("refresh")} Làm lại câu sai
        </a>
        <span class="ls-retry-safe-note">Chú ý: Làm lại sẽ hiển thị đủ ${number(attempt.question_count)} câu kèm màu trạng thái lần trước và lưu thành lượt mới, không ảnh hưởng bài gốc.</span>`;

      mountAnalysisAndAnswersShared(
        main.querySelector("#ls-overview-shared-mount"),
        {
          attempt,
          answers,
          allowDetail: !isRetry && !answersHidden,
          ic,
          esc,
          S,
          actionsHtml
        }
      );
    }

    // -----------------------------------------------------------------------
    // MÀN HÌNH 3: XEM ĐÁP ÁN CHI TIẾT TOÀN BÀI (2 CỘT READ-ONLY KIỂU STUDY4)
    // Route: #/lich-su/:id/dap-an
    // -----------------------------------------------------------------------
    async function renderAnswerReview(attemptId) {
      main.innerHTML = `<div class="ls-page">${loadingBlock("Đang tải toàn bộ đáp án chi tiết…")}</div>`;
      let res;
      try {
        res = await fetchJson(`/api/quiz/history/${attemptId}`);
      } catch (err) {
        if (err.name === "AbortError") return;
        if (alive()) renderNotFound("Không thể kết nối máy chủ để tải đáp án.");
        return;
      }
      if (!alive()) return;
      if (res.status === 401) { renderUnauthenticated(); return; }
      if (res.status === 404 || !res.ok || !res.data?.attempt) {
        renderNotFound(res.data?.loi || "Không tìm thấy bài làm hoặc bạn không có quyền xem bài làm này.");
        return;
      }

      const { attempt, answers, answers_hidden: answersHidden } = res.data;
      if (attempt.attempt_mode === "retry_wrong" || answersHidden) {
        const rootId = attempt.root_attempt_id || attempt.source_attempt_id;
        if (rootId && rootId !== attempt.id) {
          diToi(`#/lich-su/${rootId}/dap-an`);
          return;
        }
      }

      const hasWrong = attempt.incorrect_count > 0;
      let currentFilter = "all";

      function renderFullQuestionCard(ans) {
        const order = ans.question_order;
        const snap = ans.question_snapshot || {};
        const kieu = snap.kieu || "nhin-anh";
        const targetSign = snap.dap_an || {};
        const signCode = ans.sign_code || targetSign.ma || "";
        const gCode = ans.group_code || groupCode(signCode);
        const gName = GROUP_NAMES[gCode] || GROUP_NAMES.other;
        const selectedIdx = ans.selected_answer;
        const correctIdx = ans.correct_answer;
        const correctLetter = correctIdx != null ? ("ABCD"[correctIdx] || String(correctIdx + 1)) : "?";
        const correctOpt = correctIdx != null ? ans.options_snapshot?.[correctIdx] : targetSign;

        const statusMeta = ans.status === "correct"
          ? { cls: "correct", label: "Đúng", icon: "check-circle" }
          : ans.status === "incorrect"
            ? { cls: "incorrect", label: "Sai", icon: "x-circle" }
            : { cls: "skipped", label: "Bỏ qua", icon: "info" };

        const qImgHtml = kieu === "nhin-anh" && targetSign?.anh
          ? `<div class="ls-ans-q-img">${renderSignImg(targetSign, targetSign.ten || signCode, esc)}</div>`
          : "";

        const optionsMarkup = (ans.options_snapshot || []).map((opt, idx) => {
          const letter = "ABCD"[idx] || String(idx + 1);
          const isUserChoice = idx === selectedIdx;
          const isSystemCorrect = idx === correctIdx;

          let itemClass = "";
          if (isSystemCorrect && isUserChoice) {
            itemClass = "ls-opt-correct is-chosen";
          } else if (isSystemCorrect) {
            itemClass = "ls-opt-correct";
          } else if (isUserChoice) {
            itemClass = "ls-opt-wrong is-chosen";
          }

          return `
            <li class="ls-opt-item ls-ans-opt ${kieu === "doc-ten" ? "is-image" : ""} ${itemClass}" aria-disabled="true">
              <span class="ls-ans-radio ${isUserChoice ? "checked" : ""}" aria-hidden="true"></span>
              <span class="ls-opt-letter">${letter}</span>
              ${kieu === "doc-ten"
                ? `<div class="ls-opt-img-col">
                     <div class="ls-opt-img">${renderSignImg(opt, opt.ten || "", esc)}</div>
                     ${opt.ten ? `<small class="ls-opt-img-caption">${esc(opt.ten)}</small>` : ""}
                   </div>`
                : `<span class="ls-opt-text">${esc(opt.ten || "")}</span>`}
            </li>`;
        }).join("");

        const showCorrectConclusion = ans.status === "incorrect" || ans.status === "skipped";

        return `
          <article class="the ls-ans-card status-${statusMeta.cls}" id="ls-rev-q-${order}" data-rev-order="${order}" data-rev-status="${ans.status}">
            <div class="ls-ans-card-head">
              <div class="ls-ans-head-left">
                <span class="ls-ans-order-badge ${statusMeta.cls}">Câu ${order}</span>
              </div>
            </div>

            <div class="ls-ans-question-body ${kieu === "nhin-anh" ? "has-img" : ""}">
              ${qImgHtml}
              <div class="ls-ans-prompt-wrap">
                <h3 class="ls-ans-prompt">${esc(snap.noi_dung || `Câu hỏi số ${order}`)}</h3>
                ${ans.status === "skipped" ? `<span class="ls-ans-unanswered-tag">Chưa trả lời</span>` : ""}
              </div>
            </div>

            <ul class="ls-opt-list ls-ans-opt-list ${kieu === "doc-ten" ? "grid-img" : ""}" aria-label="Các phương án câu ${order} (chỉ xem)">
              ${optionsMarkup}
            </ul>

            ${showCorrectConclusion ? `
              <div class="ls-ans-correct-line">
                ${ic("check-circle")}
                <span>Đáp án đúng: <b>${correctLetter}</b>${correctOpt?.ten || targetSign.ten ? ` – ${esc(correctOpt?.ten || targetSign.ten)}` : ""}</span>
              </div>` : ""}
          </article>`;
      }

      main.innerHTML = `
        <div class="ls-page ls-review-mode-page">
          <header class="the ls-review-banner">
            <div class="ls-review-banner-top">
              <div>
                <div class="ls-attempt-badges">
                  <span class="ls-readonly-pill">${ic("eye")} Xem đáp án chi tiết</span>
                  ${examModeBadge(attempt)}
                </div>
                <h1>${esc(attempt.quiz_title)}</h1>
                <p class="phu nho-chu">
                  Hoàn thành: ${esc(date(attempt.finished_at))} ·
                  Đúng <b class="c-ok">${number(attempt.correct_count)}</b> ·
                  Sai <b class="c-err">${number(attempt.incorrect_count)}</b> ·
                  Bỏ qua <b class="c-skip">${number(attempt.skipped_count)}</b> ·
                  Độ chính xác <b>${percent(attempt.accuracy_percent)}</b>
                </p>
              </div>
              <div class="chip-loc ls-status-filters" role="group" aria-label="Lọc câu hỏi theo trạng thái">
                <button type="button" data-rev-filter="all" aria-pressed="true">Tất cả (${number(attempt.question_count)})</button>
                <button type="button" data-rev-filter="correct" aria-pressed="false">Đúng (${number(attempt.correct_count)})</button>
                <button type="button" data-rev-filter="incorrect" aria-pressed="false">Sai (${number(attempt.incorrect_count)})</button>
                <button type="button" data-rev-filter="skipped" aria-pressed="false">Bỏ qua (${number(attempt.skipped_count)})</button>
              </div>
            </div>
          </header>

          <div class="ls-ans-review-layout">
            <div class="ls-ans-review-list" id="ls-ans-review-list"></div>
            <aside class="the ls-ans-review-sidebar" aria-label="Thanh điều hướng danh sách câu hỏi">
              <div class="ls-ans-nav-head">
                <h2>Danh sách câu hỏi</h2>
                <span class="phu nho-chu">${number(answers.length)} câu</span>
              </div>
              <div class="ls-ans-nav-legend">
                <span><i class="ls-dot ok"></i> Đúng (${number(attempt.correct_count)})</span>
                <span><i class="ls-dot err"></i> Sai (${number(attempt.incorrect_count)})</span>
                <span><i class="ls-dot skip"></i> Bỏ qua (${number(attempt.skipped_count)})</span>
              </div>
              <div class="ls-ans-nav-grid" id="ls-ans-nav-grid">
                ${answers.map(q => {
                  const stLabel = q.status === "correct" ? "Đúng" : q.status === "incorrect" ? "Sai" : "Bỏ qua";
                  return `<button type="button" class="ls-ans-nav-btn is-${q.status}" data-rev-scroll="${q.question_order}" title="Câu ${q.question_order}: ${stLabel}">${q.question_order}</button>`;
                }).join("")}
              </div>
            </aside>
          </div>
        </div>`;

      const listContainer = main.querySelector("#ls-ans-review-list");

      function renderFilteredList() {
        const filtered = currentFilter === "all"
          ? answers
          : answers.filter(a => a.status === currentFilter);
        if (!filtered.length) {
          const msg = {
            correct: "Không có câu trả lời đúng trong bài làm này.",
            incorrect: "Không có câu trả lời sai trong bài làm này.",
            skipped: "Không có câu hỏi bỏ qua trong bài làm này."
          }[currentFilter] || "Không có câu hỏi nào.";
          listContainer.innerHTML = `<div class="the ls-cmp-empty">${esc(msg)}</div>`;
          return;
        }
        listContainer.innerHTML = filtered.map(renderFullQuestionCard).join("");
      }

      function setFilter(nextFilter) {
        currentFilter = nextFilter;
        main.querySelectorAll("[data-rev-filter]").forEach(btn => {
          btn.setAttribute("aria-pressed", String(btn.dataset.revFilter === nextFilter));
        });
        renderFilteredList();
      }

      main.querySelectorAll("[data-rev-filter]").forEach(btn => {
        btn.onclick = () => setFilter(btn.dataset.revFilter);
      });

      main.querySelectorAll("[data-rev-scroll]").forEach(btn => {
        btn.onclick = () => {
          const orderNum = Number(btn.dataset.revScroll);
          let card = document.getElementById(`ls-rev-q-${orderNum}`);
          if (!card && currentFilter !== "all") {
            setFilter("all");
            card = document.getElementById(`ls-rev-q-${orderNum}`);
          }
          if (card) {
            card.scrollIntoView({ behavior: "smooth", block: "center" });
            card.classList.remove("ls-pulse-focus");
            void card.offsetWidth;
            card.classList.add("ls-pulse-focus");
          }
        };
      });

      renderFilteredList();
    }

    // -----------------------------------------------------------------------
    // MÀN HÌNH 4: CHẾ ĐỘ LÀM LẠI TOÀN BỘ BÀI (#/lich-su/:id/lam-lai)
    // Hiển thị đủ toàn bộ câu hỏi của bài gốc kèm màu trạng thái lần trước (Study4-style)
    // -----------------------------------------------------------------------
    async function renderRetryWrongMode(attemptId) {
      main.innerHTML = `<div class="ls-page">${loadingBlock("Đang tải toàn bộ câu hỏi của bài làm gốc…")}</div>`;
      let res;
      try {
        res = await fetchJson(`/api/quiz/history/${attemptId}/retry-wrong`);
      } catch (err) {
        if (err.name === "AbortError") return;
        if (alive()) renderNotFound("Không thể kết nối máy chủ để tạo bài làm lại.");
        return;
      }
      if (!alive()) return;
      if (res.status === 401) { renderUnauthenticated(); return; }
      if (res.status === 404 || res.status === 400 || !res.data?.questions?.length) {
        renderNotFound(res.data?.loi || "Không tìm thấy bài làm gốc hoặc bài làm không có câu hỏi.");
        return;
      }

      const { source_attempt: sourceAttempt, questions, bank_version: bankVersion } = res.data;
      const cleanBaseTitle = sourceAttempt.quiz_title.replace(/^Làm lại(?:\s+câu\s+sai)?:\s*/i, "");
      const retrySession = {
        submissionId: crypto.randomUUID(),
        sourceAttemptId: sourceAttempt.id,
        quizTitle: `Làm lại: ${cleanBaseTitle}`.slice(0, 200),
        bankVersion,
        startedAt: Date.now(),
        submitting: false,
        items: questions.map(q => ({
          ...q,
          selected: null,
          marked: false
        }))
      };

      const total = retrySession.items.length;
      const prevCorrectCount = retrySession.items.filter(x => x.previous_status === "correct").length;
      const prevIncorrectCount = retrySession.items.filter(x => x.previous_status === "incorrect").length;
      const prevSkippedCount = retrySession.items.filter(x => x.previous_status === "skipped").length;

      const prevMetaMap = {
        correct: { cls: "prev-correct", label: "Đã trả lời đúng lần trước", icon: "check-circle" },
        incorrect: { cls: "prev-incorrect", label: "Đã trả lời sai lần trước", icon: "x-circle" },
        skipped: { cls: "prev-skipped", label: "Đã bỏ qua lần trước", icon: "info" }
      };

      function updateTimer() {
        const timerEl = main.querySelector("#ls-retry-timer span");
        if (timerEl && !retrySession.submitting) {
          timerEl.textContent = duration(Math.round((Date.now() - retrySession.startedAt) / 1000));
        }
      }

      function updateProgressUI() {
        const answeredCount = retrySession.items.filter(x => x.selected !== null).length;
        const progText = main.querySelector("#ls-retry-prog-text");
        const progBar = main.querySelector("#ls-retry-prog-bar");
        const sideAns = main.querySelector("#ls-retry-side-answered");
        if (progText) progText.innerHTML = `Đã chọn đáp án mới: <b>${answeredCount}/${total} câu</b>`;
        if (progBar) progBar.style.width = `${(answeredCount / total) * 100}%`;
        if (sideAns) sideAns.textContent = `${answeredCount}/${total}`;
      }

      function renderQuestionCardHtml(q, index) {
        const isNhinAnh = q.kieu === "nhin-anh";
        const pm = prevMetaMap[q.previous_status] || prevMetaMap.skipped;
        return `
          <article class="the ls-retry-q-card ${pm.cls}" id="ls-retry-q-${q.retry_order}" data-retry-card="${index}">
            <div class="ls-retry-card-head">
              <div class="ls-retry-card-head-left">
                <span class="ls-retry-order-badge ${pm.cls}">Câu ${q.retry_order}</span>
              </div>
              <button type="button" class="nut-danh-dau ls-retry-mark-btn" data-retry-mark="${index}" aria-pressed="${q.marked}">
                ${ic("bookmark")}<span>${q.marked ? "Đã đánh dấu" : "Đánh dấu"}</span>
              </button>
            </div>
            <div class="bt-cau ${isNhinAnh ? "" : "doc"}">
              ${isNhinAnh ? `
                <div class="bt-anh">
                  <div class="bt-anh-wrap">${renderSignImg(q.anh_cau_hoi, "Biển báo câu " + q.retry_order, esc)}</div>
                </div>` : ""}
              <div class="bt-phai">
                <div class="bt-hoi">
                  <h2>${esc(q.noi_dung)}</h2>
                </div>
                <div class="phuong-an ${isNhinAnh ? "" : "luoi-anh"}" role="group" aria-label="Các phương án câu ${q.retry_order}">
                  ${q.options.map((opt, j) => {
                    const letter = "ABCD"[j] || String(j + 1);
                    const isChosen = q.selected === j;
                    return `
                      <button type="button" data-retry-q="${index}" data-retry-opt="${j}" class="${isChosen ? "da-chon" : ""}" aria-pressed="${isChosen}">
                        <span class="o-radio"><span class="chu-pa">${letter}</span></span>
                        ${isNhinAnh
                          ? `<span class="pa-ten">${esc(opt.ten || "")}</span>`
                          : `<div class="pa-anh-wrap">${renderSignImg(opt.anh, "Phương án " + letter, esc)}</div>`}
                      </button>`;
                  }).join("")}
                </div>
              </div>
            </div>
          </article>`;
      }

      window.__LS_RETRY_ACTIVE = true;
      main.innerHTML = `
        <div class="ls-page ls-retry-all-page">
          <header class="the ls-retry-top-banner">
            <div class="ls-retry-banner-info">
              <h1>${esc(retrySession.quizTitle)}</h1>
            </div>
            <div class="ls-retry-prog-wrap">
              <div class="bt-tien-trinh-chu">
                <span class="phu nho-chu" id="ls-retry-prog-text">Đã chọn đáp án mới: <b>0/${total} câu</b></span>
              </div>
              <div class="thanh-tien-do"><span id="ls-retry-prog-bar" style="width:0%"></span></div>
            </div>
          </header>

          <div class="ls-two-col-layout">
            <div class="ls-questions-stack" id="ls-retry-questions-list">
              ${retrySession.items.map((q, idx) => renderQuestionCardHtml(q, idx)).join("")}
            </div>

            <aside class="the ls-sticky-palette ls-retry-sidebar" aria-label="Thanh điều hướng câu hỏi">
              <div class="ls-palette-head">
                <h3>${ic("clock")} Thời gian làm bài</h3>
                <span class="dong-ho" id="ls-retry-timer">${ic("clock")}<span>00:00</span></span>
              </div>

              <div class="ls-palette-stats">
                <span class="ok"><b>${prevCorrectCount}</b> Đúng cũ</span>
                <span class="err"><b>${prevIncorrectCount}</b> Sai cũ</span>
                <span class="skip"><b>${prevSkippedCount}</b> Bỏ qua cũ</span>
              </div>

              <div class="ls-retry-side-sub">
                <span>Danh sách câu hỏi</span>
                <b id="ls-retry-side-answered">0/${total}</b>
              </div>

              <div class="ls-palette-grid" id="ls-retry-nav-grid">
                ${retrySession.items.map((item, k) => {
                  const pm = prevMetaMap[item.previous_status] || prevMetaMap.skipped;
                  return `
                    <button type="button" class="ls-retry-nav-btn ${pm.cls}" data-retry-jump="${item.retry_order}" data-nav-idx="${k}"
                      title="Câu ${item.retry_order}: ${pm.label}" aria-label="Đi tới câu ${item.retry_order} (${pm.label})">
                      <span>${item.retry_order}</span>
                      <i class="ls-nav-answered-dot" aria-hidden="true"></i>
                    </button>`;
                }).join("")}
              </div>

              <div class="ls-palette-footer">
                <button type="button" class="nut chinh ls-full-btn" id="ls-retry-submit">
                  ${ic("check-circle")} Nộp bài làm lại
                </button>
              </div>
            </aside>
          </div>
          <dialog class="hop-nop" id="ls-retry-dialog"></dialog>
        </div>`;

      updateTimer();

      // Chọn đáp án (chỉ cập nhật DOM của đúng câu đó + ô điều hướng, không mất vị trí cuộn)
      const listEl = main.querySelector("#ls-retry-questions-list");
      listEl.addEventListener("click", event => {
        if (retrySession.submitting) return;
        const optBtn = event.target.closest("[data-retry-opt]");
        if (optBtn) {
          const qIdx = Number(optBtn.dataset.retryQ);
          const optIdx = Number(optBtn.dataset.retryOpt);
          const item = retrySession.items[qIdx];
          item.selected = item.selected === optIdx ? null : optIdx;

          const card = listEl.querySelector(`[data-retry-card="${qIdx}"]`);
          card?.querySelectorAll("[data-retry-opt]").forEach(btn => {
            const chosen = Number(btn.dataset.retryOpt) === item.selected;
            btn.classList.toggle("da-chon", chosen);
            btn.setAttribute("aria-pressed", String(chosen));
          });
          const navBtn = main.querySelector(`[data-nav-idx="${qIdx}"]`);
          navBtn?.classList.toggle("has-new-answer", item.selected !== null);
          updateProgressUI();
          return;
        }
        const markBtn = event.target.closest("[data-retry-mark]");
        if (markBtn) {
          const qIdx = Number(markBtn.dataset.retryMark);
          const item = retrySession.items[qIdx];
          item.marked = !item.marked;
          markBtn.setAttribute("aria-pressed", String(item.marked));
          markBtn.querySelector("span").textContent = item.marked ? "Đã đánh dấu" : "Đánh dấu";
          const navBtn = main.querySelector(`[data-nav-idx="${qIdx}"]`);
          navBtn?.classList.toggle("is-marked", item.marked);
        }
      });

      // Cuộn mượt tới câu tương ứng khi nhấn số câu trên thanh điều hướng
      main.querySelectorAll("[data-retry-jump]").forEach(btn => {
        btn.onclick = () => {
          const orderNum = btn.dataset.retryJump;
          main.querySelectorAll("[data-retry-jump]").forEach(x => x.classList.toggle("is-active", x === btn));
          const card = document.getElementById(`ls-retry-q-${orderNum}`);
          if (card) {
            card.scrollIntoView({ behavior: "smooth", block: "center" });
            card.classList.remove("ls-pulse-focus");
            void card.offsetWidth;
            card.classList.add("ls-pulse-focus");
          }
        };
      });

      main.querySelector("#ls-retry-exit")?.addEventListener("click", () => {
        const answeredCount = retrySession.items.filter(x => x.selected !== null).length;
        if (answeredCount > 0 && !confirm("Bạn đang làm dở bài làm lại. Bạn có chắc muốn thoát về trang kết quả?")) return;
        diToi(`#/lich-su/${sourceAttempt.id}`);
      });

      async function submitRetryAttempt() {
        if (retrySession.submitting) return;
        retrySession.submitting = true;
        window.__LS_RETRY_ACTIVE = false;
        const submitBtn = main.querySelector("#ls-retry-submit");
        if (submitBtn) {
          submitBtn.disabled = true;
          submitBtn.innerHTML = `${ic("check-circle")} Đang chấm điểm và lưu kết quả…`;
        }
        main.querySelectorAll("[data-retry-opt], [data-retry-mark]").forEach(b => { b.disabled = true; });

        try {
          const phien = await window.layPhienGoogle();
          if (!phien?.da_dang_nhap) {
            retrySession.submitting = false;
            renderUnauthenticated();
            return;
          }
          const submittedAt = Math.max(retrySession.startedAt, Date.now());
          const payload = {
            submission_id: retrySession.submissionId,
            quiz_type: "lam-lai-sai",
            quiz_title: retrySession.quizTitle,
            bank_version: retrySession.bankVersion || S.quizBankVersion,
            started_at: retrySession.startedAt,
            submitted_at: submittedAt,
            source_attempt_id: retrySession.sourceAttemptId,
            attempt_mode: "retry_wrong",
            questions: retrySession.items.map(item => ({
              source_question_order: item.source_question_order,
              selected_answer: item.selected,
              marked_for_review: item.marked
            }))
          };

          const submitRes = await fetchJson("/api/quiz/submit", {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-CSRF-Token": phien.csrf_token || ""
            },
            body: JSON.stringify(payload)
          });
          if (!alive()) return;
          if (!submitRes.ok || !submitRes.data?.attempt) {
            throw new Error(submitRes.data?.loi || `Máy chủ trả lỗi HTTP ${submitRes.status}. Vui lòng thử nộp lại.`);
          }
          thongBao?.("Đã chấm điểm và lưu lượt làm lại mới vào lịch sử!", true);
          diToi(`#/lich-su/${submitRes.data.attempt.id}`);
        } catch (err) {
          if (!alive()) return;
          retrySession.submitting = false;
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.innerHTML = `${ic("check-circle")} Nộp bài làm lại`;
          }
          main.querySelectorAll("[data-retry-opt], [data-retry-mark]").forEach(b => { b.disabled = false; });
          thongBao?.(err.message || "Chưa lưu được bài làm lại. Hãy thử nộp lại.", true);
        }
      }

      main.querySelector("#ls-retry-submit")?.addEventListener("click", () => {
        const answeredCount = retrySession.items.filter(x => x.selected !== null).length;
        const unanswered = total - answeredCount;
        const marked = retrySession.items.filter(x => x.marked).length;
        if (unanswered === 0 && marked === 0) {
          submitRetryAttempt();
          return;
        }
        const dlg = main.querySelector("#ls-retry-dialog");
        if (!dlg) { submitRetryAttempt(); return; }
        dlg.innerHTML = `
          <div class="hop-nop-dau">
            <div class="hop-nop-icon">${ic("alert")}</div>
            <div>
              <h3>Xác nhận nộp bài làm lại</h3>
              <p class="phu nho-chu">Kết quả mới sẽ được lưu độc lập, không ảnh hưởng bài làm gốc</p>
            </div>
          </div>
          <div class="hop-nop-stats">
            <div class="hop-nop-stat da-lam"><span class="hop-nop-so">${answeredCount}/${total}</span><span>Đã chọn</span></div>
            <div class="hop-nop-stat chua-lam ${unanswered ? "co-canh-bao" : ""}"><span class="hop-nop-so">${unanswered}</span><span>Bỏ qua</span></div>
            <div class="hop-nop-stat danh-dau ${marked ? "co-danh-dau" : ""}"><span class="hop-nop-so">${marked}</span><span>Đánh dấu</span></div>
          </div>
          <p class="hop-nop-mo-ta">
            ${unanswered ? `Bạn còn <b>${unanswered} câu chưa chọn đáp án</b>.` : "Bạn đã chọn đáp án cho tất cả các câu hỏi."}
            Bạn có chắc chắn muốn nộp bài ngay?
          </p>
          <div class="hang-nut hop-nop-nut">
            <button type="button" class="nut" id="ls-dlg-cancel">${ic("arrow-left")} Tiếp tục làm bài</button>
            <button type="button" class="nut chinh" id="ls-dlg-confirm">${ic("check-circle")} Nộp bài</button>
          </div>`;
        dlg.showModal();
        dlg.querySelector("#ls-dlg-cancel").onclick = () => dlg.close();
        dlg.querySelector("#ls-dlg-confirm").onclick = () => { dlg.close(); submitRetryAttempt(); };
      });

      state.timerId = setInterval(updateTimer, 1000);
    }

    if (!attemptParam) {
      renderHistoryList();
      return;
    }
    if (!/^\d+$/.test(String(attemptParam))) {
      renderNotFound("Đường dẫn mã bài làm không hợp lệ.");
      return;
    }
    const numericId = Number(attemptParam);
    if (!Number.isSafeInteger(numericId) || numericId <= 0) {
      renderNotFound("Mã bài làm không hợp lệ.");
      return;
    }
    if (!subRoute) {
      renderAttemptOverview(numericId);
    } else if (subRoute === "dap-an") {
      renderAnswerReview(numericId);
    } else if (subRoute === "lam-lai") {
      renderRetryWrongMode(numericId);
    } else {
      renderAttemptOverview(numericId);
    }
  };

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    if (currentStats && location.hash === "#/thong-ke") {
      window.dongThongKe();
      if (typeof veThongKe === "function") veThongKe();
    } else if (currentHistory && location.hash.startsWith("#/lich-su") && !location.hash.endsWith("/lam-lai")) {
      window.dongLichSu();
      if (typeof dieuHuong === "function") dieuHuong();
    }
  });
  window.addEventListener("pageshow", event => {
    if (!event.persisted) return;
    if (location.hash === "#/thong-ke" && typeof veThongKe === "function") veThongKe();
    else if (location.hash.startsWith("#/lich-su") && typeof dieuHuong === "function") dieuHuong();
  });
})();
