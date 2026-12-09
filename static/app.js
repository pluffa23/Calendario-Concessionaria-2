(() => {
  "use strict";

  const PALETTE_COLORS = [
    "#fec600",
    "#3b82f6",
    "#10b981",
    "#f97316",
    "#ec4899",
    "#a855f7",
    "#06b6d4",
    "#ef4444",
    "#84cc16",
    "#6366f1",
  ];

  const RECURRENCE_LABELS = {
    none: "",
    daily: "Giornaliera",
    weekly: "Settimanale",
    monthly: "Mensile",
  };

  const REMINDER_PRESETS = [
    { minutes: 20160, label: "14 giorni prima" },
    { minutes: 10080, label: "7 giorni prima" },
    { minutes: 7200, label: "5 giorni prima" },
    { minutes: 4320, label: "3 giorni prima" },
    { minutes: 2880, label: "2 giorni prima" },
    { minutes: 1440, label: "1 giorno prima" },
  ];

  const MONTH_NAMES = [
    "Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno",
    "Luglio", "Agosto", "Settembre", "Ottobre", "Novembre", "Dicembre",
  ];

  const state = {
    categories: [],
    deadlines: [],
    logs: [],
    settings: {},
    view: "calendar",
    currentMonth: new Date(new Date().getFullYear(), new Date().getMonth(), 1),
    filters: {
      categoryId: null,
      quick: null, // today | week | overdue | completed
    },
    editingDeadlineCategoryIds: [],
    editingReminderOffsets: [],
    selectedDeadlineColor: "#3b82f6",
    selectedCategoryColor: "#6366f1",
    editingCategoryDeadlineIds: [],
  };

  // ---- Helpers ----

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function hexToRgba(hex, alpha) {
    const clean = String(hex || "#3b82f6").replace("#", "");
    if (clean.length !== 6) return `rgba(59, 130, 246, ${alpha})`;
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    if (Number.isNaN(r) || Number.isNaN(g) || Number.isNaN(b)) {
      return `rgba(59, 130, 246, ${alpha})`;
    }
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }

  function pad2(n) {
    return String(n).padStart(2, "0");
  }

  function toDateKey(dateObj) {
    return `${dateObj.getFullYear()}-${pad2(dateObj.getMonth() + 1)}-${pad2(dateObj.getDate())}`;
  }

  function formatItalianDateTime(dueAt) {
    if (!dueAt) return "";
    const datePart = dueAt.split("T")[0];
    const parts = datePart.split("-");
    if (parts.length !== 3) return dueAt;
    const [y, m, d] = parts;
    return `${d}/${m}/${y}`;
  }

  function parseDateDDMMYYYY(value) {
    const parts = String(value || "").trim().split("/");
    if (parts.length === 3) {
      const [d, m, y] = parts;
      if (d.length === 2 && m.length === 2 && y.length === 4) {
        return `${y}-${m}-${d}`;
      }
    }
    return value;
  }

  function formatDateTimeDDMMYYYY(isoDateTime) {
    if (!isoDateTime) return "";
    const [datePart, timePart] = String(isoDateTime).split("T");
    const parts = datePart.split("-");
    if (parts.length !== 3) return isoDateTime;
    const [y, m, d] = parts;
    const time = timePart ? " " + timePart.slice(0, 5) : "";
    return `${d}/${m}/${y}${time}`;
  }

  function formatItalianDateLong(dateKey) {
    const [y, m, d] = dateKey.split("-").map(Number);
    const dt = new Date(y, m - 1, d);
    return dt.toLocaleDateString("it-IT", {
      weekday: "long",
      day: "numeric",
      month: "long",
      year: "numeric",
    });
  }

  function formatOffsetShort(mins) {
    if (mins >= 1440 && mins % 1440 === 0) return `${mins / 1440}g`;
    if (mins >= 1440) {
      const d = Math.floor(mins / 1440);
      const h = Math.floor((mins % 1440) / 60);
      return h ? `${d}g ${h}h` : `${d}g`;
    }
    if (mins >= 60 && mins % 60 === 0) return `${mins / 60}h`;
    return `${mins}m`;
  }

  function formatOffsetLong(mins) {
    if (mins >= 1440 && mins % 1440 === 0) {
      const d = mins / 1440;
      return d === 1 ? "1 giorno prima" : `${d} giorni prima`;
    }
    if (mins >= 60 && mins % 60 === 0) {
      const h = mins / 60;
      return h === 1 ? "1 ora prima" : `${h} ore prima`;
    }
    return mins === 1 ? "1 min prima" : `${mins} min prima`;
  }

  function isOverdue(dl) {
    return dl.status === "pending" && dl.due_at.slice(0, 10) < toDateKey(new Date());
  }

  function showToast(msg, type = "info") {
    const container = document.getElementById("toastContainer");
    const el = document.createElement("div");
    el.className = `toast ${type === "error" ? "toast-error" : type === "success" ? "toast-success" : ""}`;
    el.textContent = msg;
    container.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 3600);
  }

  async function api(url, options = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Errore HTTP ${res.status}`);
    }
    return data;
  }

  // ---- Modals ----

  function openModal(id) {
    document.getElementById(id).classList.remove("hidden");
  }

  function closeModal(id) {
    document.getElementById(id).classList.add("hidden");
  }

  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
  });

  document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) {
        backdrop.classList.add("hidden");
      }
    });
  });

  // ---- Color Swatches ----

  function renderSwatches(containerId, currentColor, onSelect) {
    const box = document.getElementById(containerId);
    box.innerHTML = "";
    PALETTE_COLORS.forEach((col) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `color-swatch ${col.toLowerCase() === currentColor.toLowerCase() ? "selected" : ""}`;
      btn.style.backgroundColor = col;
      btn.title = col;
      btn.addEventListener("click", () => onSelect(col));
      box.appendChild(btn);
    });
  }

  // ---- Data Sync ----

  async function fetchState(silent = false) {
    try {
      const data = await api("/api/state");
      state.categories = data.categories || [];
      state.deadlines = data.deadlines || [];
      state.logs = data.logs || [];
      state.settings = data.settings || {};

      renderAll();
      const syncEl = document.getElementById("syncIndicator");
      syncEl.textContent = "● Live";
      syncEl.style.color = "var(--success)";
    } catch (err) {
      if (!silent) showToast(err.message, "error");
      const syncEl = document.getElementById("syncIndicator");
      syncEl.textContent = "● Offline";
      syncEl.style.color = "var(--danger)";
    }
  }

  // ---- Filtering ----

  function getFilteredDeadlines() {
    const todayKey = toDateKey(new Date());
    const weekEnd = new Date();
    weekEnd.setDate(weekEnd.getDate() + 7);
    const weekEndKey = toDateKey(weekEnd);

    return state.deadlines.filter((dl) => {
      if (state.filters.categoryId !== null) {
        if (!(dl.category_ids || []).includes(state.filters.categoryId)) {
          return false;
        }
      }

      const dKey = dl.due_at.slice(0, 10);
      if (state.filters.quick === "today") {
        if (dl.status !== "pending" || dKey !== todayKey) return false;
      } else if (state.filters.quick === "week") {
        if (dl.status !== "pending" || dKey < todayKey || dKey > weekEndKey) return false;
      } else if (state.filters.quick === "overdue") {
        if (!(dl.status === "pending" && dKey < todayKey)) return false;
      } else if (state.filters.quick === "completed") {
        if (dl.status !== "completed") return false;
      }

      return true;
    });
  }

  // ---- Render Topbar & Sidebar ----

  function renderTopbar() {
    const title = state.settings.calendar_title || "Calendario Scadenze Condiviso";
    document.getElementById("calendarTitleHeading").textContent = title;
    document.title = title;

    const tgBadge = document.getElementById("telegramStatusBadge");
    if (state.settings.telegram_configured) {
      const grp = state.settings.telegram_chat_title || state.settings.telegram_chat_id;
      tgBadge.textContent = `Telegram attivo (${grp})`;
      tgBadge.className = "tg-badge tg-badge-ok";
    } else {
      tgBadge.textContent = "Telegram da configurare";
      tgBadge.className = "tg-badge tg-badge-warn";
    }
  }

  function renderStats() {
    const todayKey = toDateKey(new Date());
    const weekEnd = new Date();
    weekEnd.setDate(weekEnd.getDate() + 7);
    const weekEndKey = toDateKey(weekEnd);

    let todayCount = 0;
    let weekCount = 0;
    let overdueCount = 0;
    let completedCount = 0;

    state.deadlines.forEach((dl) => {
      if (dl.status === "completed") {
        completedCount += 1;
        return;
      }
      const dKey = dl.due_at.slice(0, 10);
      if (dKey === todayKey) todayCount += 1;
      if (dKey >= todayKey && dKey <= weekEndKey) weekCount += 1;
      if (dKey < todayKey) overdueCount += 1;
    });

    document.getElementById("statToday").textContent = String(todayCount);
    document.getElementById("statWeek").textContent = String(weekCount);
    document.getElementById("statOverdue").textContent = String(overdueCount);
    document.getElementById("statCompleted").textContent = String(completedCount);
  }

  function renderSidebarCategories() {
    const list = document.getElementById("sidebarCategoryList");
    list.innerHTML = "";

    const allRow = document.createElement("div");
    allRow.className = `cat-item ${state.filters.categoryId === null ? "active" : ""}`;
    allRow.innerHTML = `
      <div class="cat-item-left">
        <span class="color-dot" style="background:#fec600;color:#fec600"></span>
        <span class="cat-name">Tutte le categorie</span>
      </div>
      <span class="count-pill">${state.deadlines.filter((d) => d.status === "pending").length}</span>
    `;
    allRow.addEventListener("click", () => {
      state.filters.categoryId = null;
      renderAll();
    });
    list.appendChild(allRow);

    state.categories.forEach((cat) => {
      const row = document.createElement("div");
      row.className = `cat-item ${state.filters.categoryId === cat.id ? "active" : ""}`;

      const left = document.createElement("div");
      left.className = "cat-item-left";
      left.innerHTML = `
        <span class="color-dot" style="background:${escapeHtml(cat.color)};color:${escapeHtml(cat.color)}"></span>
        <span class="cat-name">${escapeHtml(cat.name)}</span>
      `;
      left.addEventListener("click", () => {
        state.filters.categoryId = state.filters.categoryId === cat.id ? null : cat.id;
        renderAll();
      });

      const right = document.createElement("div");
      right.className = "cat-item-right";

      const countPill = document.createElement("span");
      countPill.className = "count-pill";
      countPill.title = `${cat.pending_count} da fare / ${cat.deadline_count} totali`;
      countPill.textContent = String(cat.pending_count);

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "cat-edit-btn";
      editBtn.title = "Modifica categoria e scadenze";
      editBtn.textContent = "✏️";
      editBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openCategoryModal(cat);
      });

      right.append(countPill, editBtn);
      row.append(left, right);
      list.appendChild(row);
    });

    if (state.categories.length === 0) {
      const emptyHint = document.createElement("p");
      emptyHint.className = "muted";
      emptyHint.style.padding = "4px 6px";
      emptyHint.textContent = "Nessuna categoria creata. Clicca + Nuova per crearne una.";
      list.appendChild(emptyHint);
    }
  }

  function renderFilterBanner() {
    const banner = document.getElementById("activeFilterBanner");
    const parts = [];
    if (state.filters.categoryId !== null) {
      const cat = state.categories.find((c) => c.id === state.filters.categoryId);
      if (cat) parts.push(`Categoria: ${cat.name}`);
    }
    if (state.filters.quick) {
      const map = {
        today: "Solo oggi",
        week: "Prossimi 7 giorni",
        overdue: "Solo scadute",
        completed: "Completate",
      };
      parts.push(map[state.filters.quick] || state.filters.quick);
    }

    if (parts.length === 0) {
      banner.classList.add("hidden");
      return;
    }
    banner.classList.remove("hidden");
    banner.innerHTML = `
      <span>Filtri attivi: <strong>${escapeHtml(parts.join(" • "))}</strong></span>
      <button type="button" class="btn-link" id="bannerResetBtn">Mostra tutto</button>
    `;
    document.getElementById("bannerResetBtn").addEventListener("click", resetFilters);
  }

  // ---- Calendar View ----

  function renderCalendar(filtered) {
    const year = state.currentMonth.getFullYear();
    const month = state.currentMonth.getMonth();
    document.getElementById("currentMonthLabel").textContent = `${MONTH_NAMES[month]} ${year}`;

    const grid = document.getElementById("calendarGrid");
    grid.innerHTML = "";

    const firstDay = new Date(year, month, 1);
    const startOffset = (firstDay.getDay() + 6) % 7; // Monday = 0
    const startDate = new Date(year, month, 1 - startOffset);
    const todayKey = toDateKey(new Date());

    // Group deadlines by YYYY-MM-DD
    const byDate = {};
    filtered.forEach((dl) => {
      const key = dl.due_at.slice(0, 10);
      if (!byDate[key]) byDate[key] = [];
      byDate[key].push(dl);
    });

    for (let i = 0; i < 42; i++) {
      const cellDate = new Date(startDate.getFullYear(), startDate.getMonth(), startDate.getDate() + i);
      const dateKey = toDateKey(cellDate);
      const isCurrentMonth = cellDate.getMonth() === month;
      const isToday = dateKey === todayKey;

      const cell = document.createElement("div");
      cell.className = `day-cell ${isCurrentMonth ? "" : "other-month"} ${isToday ? "is-today" : ""}`;

      const header = document.createElement("div");
      header.className = "day-header";

      const dayNum = document.createElement("span");
      dayNum.className = "day-number";
      dayNum.textContent = String(cellDate.getDate());
      dayNum.title = "Vedi dettagli del giorno";
      dayNum.addEventListener("click", () => openDayModal(dateKey));

      const addBtn = document.createElement("button");
      addBtn.type = "button";
      addBtn.className = "day-add-btn";
      addBtn.textContent = "+";
      addBtn.title = `Nuova scadenza il ${dateKey}`;
      addBtn.addEventListener("click", () => openDeadlineModal(null, dateKey));

      header.append(dayNum, addBtn);
      cell.appendChild(header);

      const eventsBox = document.createElement("div");
      eventsBox.className = "day-events";

      const dayItems = byDate[dateKey] || [];
      const maxVisible = 3;
      dayItems.slice(0, maxVisible).forEach((dl) => {
        const pill = document.createElement("div");
        const overdue = isOverdue(dl);
        pill.className = `cal-pill ${dl.status === "completed" ? "completed" : ""} ${overdue ? "overdue" : ""}`;
        pill.style.setProperty("--pill-color", dl.color || "#3b82f6");
        pill.title = `${formatItalianDateTime(dl.due_at)} — ${dl.title}`;

        const titleSpan = document.createElement("span");
        titleSpan.className = "cal-pill-title";
        titleSpan.textContent = dl.title;

        pill.append(titleSpan);

        if ((dl.categories || []).length > 0) {
          const dots = document.createElement("span");
          dots.className = "cal-pill-cats";
          dl.categories.slice(0, 3).forEach((cat) => {
            const dot = document.createElement("span");
            dot.className = "mini-cat-dot";
            dot.style.backgroundColor = cat.color;
            dot.title = cat.name;
            dots.appendChild(dot);
          });
          pill.appendChild(dots);
        }

        pill.addEventListener("click", () => openDeadlineModal(dl));
        eventsBox.appendChild(pill);
      });

      if (dayItems.length > maxVisible) {
        const moreBtn = document.createElement("button");
        moreBtn.type = "button";
        moreBtn.className = "day-more-btn";
        moreBtn.textContent = `+ altre ${dayItems.length - maxVisible}`;
        moreBtn.addEventListener("click", () => openDayModal(dateKey));
        eventsBox.appendChild(moreBtn);
      }

      cell.appendChild(eventsBox);
      grid.appendChild(cell);
    }
  }

  // ---- List / Agenda View ----

  function createDeadlineCard(dl) {
    const overdue = isOverdue(dl);
    const card = document.createElement("div");
    card.className = `deadline-card ${dl.status === "completed" ? "completed" : ""}`;
    card.style.setProperty("--dl-color", dl.color || "#3b82f6");

    const left = document.createElement("div");
    left.className = "dl-card-left";

    const check = document.createElement("input");
    check.type = "checkbox";
    check.className = "dl-check";
    check.checked = dl.status === "completed";
    check.title = dl.status === "completed" ? "Riapri scadenza" : "Segna come completata";
    check.addEventListener("change", () => toggleComplete(dl));

    const body = document.createElement("div");
    body.className = "dl-card-body";

    const titleRow = document.createElement("div");
    titleRow.className = "dl-card-title-row";

    const titleEl = document.createElement("span");
    titleEl.className = "dl-card-title";
    titleEl.textContent = dl.title;
    titleEl.addEventListener("click", () => openDeadlineModal(dl));
    titleRow.appendChild(titleEl);

    if (overdue) {
      const ov = document.createElement("span");
      ov.className = "overdue-badge";
      ov.textContent = "Scaduta";
      titleRow.appendChild(ov);
    }

    body.appendChild(titleRow);

    const meta = document.createElement("div");
    meta.className = "dl-meta-row";
    const metaParts = [
      `🗓 ${formatItalianDateTime(dl.due_at)}`,
    ];
    if (dl.notify_on_due) metaParts.push("🤖 Telegram");
    const offsets = (dl.reminder_offsets && dl.reminder_offsets.length)
      ? dl.reminder_offsets
      : (dl.remind_before_minutes > 0 ? [dl.remind_before_minutes] : []);
    if (offsets.length > 0) {
      metaParts.push(`🔔 ${offsets.map(formatOffsetShort).join(", ")} prima`);
    }
    if (dl.recurrence && dl.recurrence !== "none") {
      metaParts.push(`🔁 ${RECURRENCE_LABELS[dl.recurrence] || dl.recurrence}`);
    }
    meta.textContent = metaParts.join("  •  ");
    body.appendChild(meta);

    if (dl.description) {
      const desc = document.createElement("p");
      desc.className = "muted";
      desc.textContent = dl.description;
      body.appendChild(desc);
    }

    if ((dl.categories || []).length > 0) {
      const catsRow = document.createElement("div");
      catsRow.className = "dl-cats-row";
      dl.categories.forEach((cat) => {
        const chip = document.createElement("span");
        chip.className = "cat-chip";
        chip.style.backgroundColor = hexToRgba(cat.color, 0.18);
        chip.style.borderColor = hexToRgba(cat.color, 0.45);
        chip.innerHTML = `<span class="color-dot" style="background:${escapeHtml(cat.color)};color:${escapeHtml(cat.color)}"></span>${escapeHtml(cat.name)}`;
        catsRow.appendChild(chip);
      });
      body.appendChild(catsRow);
    }

    left.append(check, body);

    const actions = document.createElement("div");
    actions.className = "dl-card-actions";

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-secondary btn-sm";
    editBtn.textContent = "Modifica";
    editBtn.addEventListener("click", () => openDeadlineModal(dl));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger btn-sm";
    delBtn.textContent = "Elimina";
    delBtn.addEventListener("click", () => deleteDeadline(dl.id));

    actions.append(editBtn, delBtn);
    card.append(left, actions);
    return card;
  }

  function renderAgenda(filtered) {
    const container = document.getElementById("agendaContainer");
    container.innerHTML = "";

    if (filtered.length === 0) {
      container.innerHTML = `<div class="empty-state">Nessuna scadenza trovata con i filtri attuali.</div>`;
      return;
    }

    const todayKey = toDateKey(new Date());
    const weekEnd = new Date();
    weekEnd.setDate(weekEnd.getDate() + 7);
    const weekEndKey = toDateKey(weekEnd);

    const groups = [
      { key: "overdue", title: "🔴 Scadute", items: [] },
      { key: "today", title: "⚡ Oggi", items: [] },
      { key: "week", title: "📆 Prossimi 7 giorni", items: [] },
      { key: "later", title: "🗓 Successive", items: [] },
      { key: "completed", title: "✅ Completate", items: [] },
    ];

    filtered.forEach((dl) => {
      const dKey = dl.due_at.slice(0, 10);
      if (dl.status === "completed") {
        groups[4].items.push(dl);
      } else if (dKey < todayKey) {
        groups[0].items.push(dl);
      } else if (dKey === todayKey) {
        groups[1].items.push(dl);
      } else if (dKey <= weekEndKey) {
        groups[2].items.push(dl);
      } else {
        groups[3].items.push(dl);
      }
    });

    groups.forEach((grp) => {
      if (grp.items.length === 0) return;
      const section = document.createElement("div");
      const h = document.createElement("h3");
      h.className = "agenda-group-title";
      h.textContent = `${grp.title} (${grp.items.length})`;
      const list = document.createElement("div");
      list.className = "agenda-list";
      grp.items.forEach((dl) => list.appendChild(createDeadlineCard(dl)));
      section.append(h, list);
      container.appendChild(section);
    });
  }

  // ---- Categories Board View ----

  function renderCategoriesBoard(filtered) {
    const board = document.getElementById("categoriesBoard");
    board.innerHTML = "";

    if (state.categories.length === 0) {
      board.innerHTML = `<div class="empty-state">Nessuna categoria creata. Clicca "+ Crea categoria" per iniziare.</div>`;
      return;
    }

    state.categories.forEach((cat) => {
      const catDeadlines = filtered.filter((dl) => (dl.category_ids || []).includes(cat.id));

      const card = document.createElement("div");
      card.className = "category-card";
      card.style.setProperty("--cat-color", cat.color);

      const head = document.createElement("div");
      head.className = "category-card-head";
      head.innerHTML = `
        <div class="category-card-title">
          <span class="color-dot" style="background:${escapeHtml(cat.color)};color:${escapeHtml(cat.color)}"></span>
          <span>${escapeHtml(cat.name)}</span>
        </div>
        <span class="count-pill">${catDeadlines.length}</span>
      `;

      const list = document.createElement("div");
      list.className = "category-card-list";

      if (catDeadlines.length === 0) {
        list.innerHTML = `<p class="muted">Nessuna scadenza in questa categoria.</p>`;
      } else {
        catDeadlines.forEach((dl) => {
          const item = document.createElement("div");
          item.className = `cat-mini-dl ${dl.status === "completed" ? "completed" : ""}`;
          item.style.setProperty("--dl-color", dl.color || cat.color);
          item.innerHTML = `
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:600">${escapeHtml(dl.title)}</span>
            <span class="muted" style="flex-shrink:0">${escapeHtml(formatItalianDateTime(dl.due_at))}</span>
          `;
          item.addEventListener("click", () => openDeadlineModal(dl));
          list.appendChild(item);
        });
      }

      const foot = document.createElement("div");
      foot.className = "category-card-foot";

      const addDlBtn = document.createElement("button");
      addDlBtn.type = "button";
      addDlBtn.className = "btn btn-secondary btn-sm";
      addDlBtn.textContent = "+ Scadenza";
      addDlBtn.addEventListener("click", () => {
        openDeadlineModal(null, null, [cat.id], cat.color);
      });

      const manageBtn = document.createElement("button");
      manageBtn.type = "button";
      manageBtn.className = "btn btn-secondary btn-sm";
      manageBtn.textContent = "Gestisci / Assegna";
      manageBtn.addEventListener("click", () => openCategoryModal(cat));

      foot.append(addDlBtn, manageBtn);
      card.append(head, list, foot);
      board.appendChild(card);
    });
  }

  function renderAll() {
    renderTopbar();
    renderStats();
    renderSidebarCategories();
    renderFilterBanner();

    const filtered = getFilteredDeadlines();
    renderCalendar(filtered);
    renderAgenda(filtered);
    renderCategoriesBoard(filtered);
  }

  // ---- Deadline Modal ----

  function renderDeadlineCategoryPicker() {
    const box = document.getElementById("dlCategoriesPicker");
    box.innerHTML = "";
    if (state.categories.length === 0) {
      box.innerHTML = `<span class="muted">Nessuna categoria disponibile. Creane una sopra!</span>`;
      return;
    }
    state.categories.forEach((cat) => {
      const selected = state.editingDeadlineCategoryIds.includes(cat.id);
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = `picker-chip ${selected ? "selected" : ""}`;
      chip.style.setProperty("--chip-color", cat.color);
      chip.innerHTML = `
        <span class="color-dot" style="background:${escapeHtml(cat.color)};color:${escapeHtml(cat.color)}"></span>
        <span>${escapeHtml(cat.name)}</span>
      `;
      chip.addEventListener("click", () => {
        if (state.editingDeadlineCategoryIds.includes(cat.id)) {
          state.editingDeadlineCategoryIds = state.editingDeadlineCategoryIds.filter((id) => id !== cat.id);
        } else {
          state.editingDeadlineCategoryIds.push(cat.id);
        }
        renderDeadlineCategoryPicker();
      });
      box.appendChild(chip);
    });
  }

  function setDeadlineColor(col) {
    state.selectedDeadlineColor = col;
    document.getElementById("dlColorCustom").value = col;
    renderSwatches("dlColorSwatches", col, setDeadlineColor);
  }

  function renderReminderOffsetsPicker() {
    const box = document.getElementById("dlRemindersPicker");
    box.innerHTML = "";
    const presetMins = new Set(REMINDER_PRESETS.map((p) => p.minutes));
    const allItems = [...REMINDER_PRESETS];

    state.editingReminderOffsets.forEach((mins) => {
      if (!presetMins.has(mins)) {
        allItems.push({ minutes: mins, label: formatOffsetLong(mins), custom: true });
      }
    });

    allItems.sort((a, b) => b.minutes - a.minutes);

    allItems.forEach((item) => {
      const selected = state.editingReminderOffsets.includes(item.minutes);
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = `picker-chip ${selected ? "selected" : ""}`;
      chip.style.setProperty("--chip-color", "#38bdf8");
      chip.textContent = item.custom && selected ? `${item.label} ✕` : item.label;
      chip.addEventListener("click", () => {
        if (state.editingReminderOffsets.includes(item.minutes)) {
          state.editingReminderOffsets = state.editingReminderOffsets.filter((m) => m !== item.minutes);
        } else {
          state.editingReminderOffsets.push(item.minutes);
        }
        renderReminderOffsetsPicker();
      });
      box.appendChild(chip);
    });
  }

  function openDeadlineModal(dl = null, defaultDueAt = null, presetCategoryIds = null, presetColor = null) {
    const isEdit = Boolean(dl);
    document.getElementById("deadlineModalTitle").textContent = isEdit
      ? "Modifica scadenza"
      : "Nuova scadenza";
    document.getElementById("dlId").value = isEdit ? String(dl.id) : "";
    document.getElementById("dlTitle").value = isEdit ? dl.title : "";
    document.getElementById("dlDescription").value = isEdit ? dl.description : "";

    const fallbackDue = defaultDueAt || toDateKey(new Date());
    document.getElementById("dlDueAt").value = isEdit
      ? formatItalianDateTime(dl.due_at.slice(0, 10))
      : formatItalianDateTime(fallbackDue.slice(0, 10));

    document.getElementById("dlRecurrence").value = isEdit ? dl.recurrence : "none";
    document.getElementById("dlNotifyOnDue").checked = isEdit ? Boolean(dl.notify_on_due) : true;

    const existingOffsets = isEdit
      ? (dl.reminder_offsets && dl.reminder_offsets.length
          ? dl.reminder_offsets
          : (dl.remind_before_minutes > 0 ? [dl.remind_before_minutes] : []))
      : [];
    state.editingReminderOffsets = [...existingOffsets];
    renderReminderOffsetsPicker();

    state.editingDeadlineCategoryIds = isEdit
      ? [...(dl.category_ids || [])]
      : [...(presetCategoryIds || [])];
    renderDeadlineCategoryPicker();

    const initialColor = isEdit ? dl.color : (presetColor || "#3b82f6");
    setDeadlineColor(initialColor);

    document.getElementById("inlineCategoryForm").classList.add("hidden");
    const extras = document.getElementById("dlEditExtras");
    if (isEdit) {
      extras.classList.remove("hidden");
      document.getElementById("btnToggleCompleteModal").textContent =
        dl.status === "completed" ? "↺ Riapri scadenza" : "✓ Segna completata";
    } else {
      extras.classList.add("hidden");
    }

    openModal("deadlineModal");
    setTimeout(() => document.getElementById("dlTitle").focus(), 40);
  }

  document.getElementById("dlColorCustom").addEventListener("input", (e) => {
    setDeadlineColor(e.target.value);
  });

  document.getElementById("btnAddCustomReminder").addEventListener("click", () => {
    const val = parseInt(document.getElementById("customRemValue").value, 10);
    const unit = parseInt(document.getElementById("customRemUnit").value, 10);
    if (!val || val < 1 || !unit) {
      showToast("Inserisci un valore valido per il preavviso.", "error");
      return;
    }
    const totalMins = val * unit;
    if (!state.editingReminderOffsets.includes(totalMins)) {
      state.editingReminderOffsets.push(totalMins);
    }
    renderReminderOffsetsPicker();
  });

  document.getElementById("btnInlineAddCat").addEventListener("click", () => {
    document.getElementById("inlineCategoryForm").classList.toggle("hidden");
    document.getElementById("inlineCatName").focus();
  });

  document.getElementById("btnInlineSaveCat").addEventListener("click", async () => {
    const nameEl = document.getElementById("inlineCatName");
    const colorEl = document.getElementById("inlineCatColor");
    const name = nameEl.value.trim();
    if (!name) return;
    try {
      const res = await api("/api/categories", {
        method: "POST",
        body: JSON.stringify({ name, color: colorEl.value }),
      });
      nameEl.value = "";
      document.getElementById("inlineCategoryForm").classList.add("hidden");
      state.editingDeadlineCategoryIds.push(res.category.id);
      await fetchState(true);
      renderDeadlineCategoryPicker();
      showToast(`Categoria "${res.category.name}" creata!`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("deadlineForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const idVal = document.getElementById("dlId").value;
    const payload = {
      title: document.getElementById("dlTitle").value.trim(),
      description: document.getElementById("dlDescription").value.trim(),
      due_at: parseDateDDMMYYYY(document.getElementById("dlDueAt").value),
      recurrence: document.getElementById("dlRecurrence").value,
      color: state.selectedDeadlineColor,
      category_ids: state.editingDeadlineCategoryIds,
      notify_on_due: document.getElementById("dlNotifyOnDue").checked,
      reminder_offsets: [...state.editingReminderOffsets].sort((a, b) => b - a),
    };

    try {
      if (idVal) {
        await api(`/api/deadlines/${idVal}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        showToast("Scadenza aggiornata!", "success");
      } else {
        await api("/api/deadlines", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        showToast("Scadenza creata!", "success");
      }
      closeModal("deadlineModal");
      await fetchState(true);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  async function toggleComplete(dl) {
    const nextStatus = dl.status === "completed" ? "pending" : "completed";
    try {
      const res = await api(`/api/deadlines/${dl.id}`, {
        method: "PATCH",
        body: JSON.stringify({ status: nextStatus }),
      });
      if (res.next_instance) {
        showToast("Completata! Creata la prossima scadenza ricorrente.", "success");
      } else {
        showToast(nextStatus === "completed" ? "Scadenza completata!" : "Scadenza riaperta.", "success");
      }
      await fetchState(true);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function deleteDeadline(id) {
    if (!confirm("Vuoi eliminare definitivamente questa scadenza?")) return;
    try {
      await api(`/api/deadlines/${id}`, { method: "DELETE" });
      showToast("Scadenza eliminata.", "success");
      closeModal("deadlineModal");
      await fetchState(true);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  document.getElementById("btnToggleCompleteModal").addEventListener("click", async () => {
    const idVal = Number(document.getElementById("dlId").value);
    const dl = state.deadlines.find((d) => d.id === idVal);
    if (!dl) return;
    closeModal("deadlineModal");
    await toggleComplete(dl);
  });

  document.getElementById("btnSnoozeDayModal").addEventListener("click", async () => {
    const idVal = Number(document.getElementById("dlId").value);
    const current = document.getElementById("dlDueAt").value;
    if (!idVal || !current) return;
    const dt = new Date(`${current.slice(0, 10)}T12:00:00`);
    dt.setDate(dt.getDate() + 1);
    const nextDue = toDateKey(dt);
    try {
      await api(`/api/deadlines/${idVal}`, {
        method: "PATCH",
        body: JSON.stringify({ due_at: nextDue }),
      });
      closeModal("deadlineModal");
      await fetchState(true);
      showToast("Scadenza posticipata di 1 giorno.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("btnDeleteDeadlineModal").addEventListener("click", async () => {
    const idVal = Number(document.getElementById("dlId").value);
    if (idVal) await deleteDeadline(idVal);
  });

  // ---- Category Modal (with multi-deadline assignment) ----

  function setCategoryColor(col) {
    state.selectedCategoryColor = col;
    document.getElementById("catColorCustom").value = col;
    renderSwatches("catColorSwatches", col, setCategoryColor);
  }

  function renderCategoryDeadlineChecklist() {
    const box = document.getElementById("catDeadlinesPicker");
    const q = document.getElementById("catDeadlineSearch").value.trim().toLowerCase();
    box.innerHTML = "";

    const items = state.deadlines.filter((dl) => {
      if (!q) return true;
      return dl.title.toLowerCase().includes(q) || dl.assignee.toLowerCase().includes(q);
    });

    if (items.length === 0) {
      box.innerHTML = `<p class="muted" style="padding:8px">Nessuna scadenza trovata.</p>`;
      return;
    }

    items.forEach((dl) => {
      const checked = state.editingCategoryDeadlineIds.includes(dl.id);
      const row = document.createElement("label");
      row.className = "checklist-row";

      const left = document.createElement("span");
      left.className = "checklist-row-left";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = checked;
      cb.addEventListener("change", () => {
        if (cb.checked) {
          if (!state.editingCategoryDeadlineIds.includes(dl.id)) {
            state.editingCategoryDeadlineIds.push(dl.id);
          }
        } else {
          state.editingCategoryDeadlineIds = state.editingCategoryDeadlineIds.filter((id) => id !== dl.id);
        }
      });

      const dot = document.createElement("span");
      dot.className = "color-dot";
      dot.style.backgroundColor = dl.color;
      dot.style.color = dl.color;

      const title = document.createElement("span");
      title.textContent = dl.title;

      left.append(cb, dot, title);

      const dateSpan = document.createElement("span");
      dateSpan.className = "muted";
      dateSpan.textContent = formatItalianDateTime(dl.due_at);

      row.append(left, dateSpan);
      box.appendChild(row);
    });
  }

  function openCategoryModal(cat = null) {
    const isEdit = Boolean(cat);
    document.getElementById("categoryModalTitle").textContent = isEdit
      ? `Modifica categoria "${cat.name}"`
      : "Nuova categoria";
    document.getElementById("catId").value = isEdit ? String(cat.id) : "";
    document.getElementById("catName").value = isEdit ? cat.name : "";
    document.getElementById("catDeadlineSearch").value = "";

    state.editingCategoryDeadlineIds = isEdit
      ? state.deadlines
          .filter((dl) => (dl.category_ids || []).includes(cat.id))
          .map((dl) => dl.id)
      : [];

    setCategoryColor(isEdit ? cat.color : "#6366f1");
    renderCategoryDeadlineChecklist();

    const delBtn = document.getElementById("btnDeleteCategoryModal");
    if (isEdit) delBtn.classList.remove("hidden");
    else delBtn.classList.add("hidden");

    openModal("categoryModal");
    setTimeout(() => document.getElementById("catName").focus(), 40);
  }

  document.getElementById("catColorCustom").addEventListener("input", (e) => {
    setCategoryColor(e.target.value);
  });

  document.getElementById("catDeadlineSearch").addEventListener("input", renderCategoryDeadlineChecklist);

  document.getElementById("categoryForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const idVal = document.getElementById("catId").value;
    const payload = {
      name: document.getElementById("catName").value.trim(),
      color: state.selectedCategoryColor,
      deadline_ids: state.editingCategoryDeadlineIds,
    };

    try {
      if (idVal) {
        await api(`/api/categories/${idVal}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        showToast("Categoria aggiornata!", "success");
      } else {
        await api("/api/categories", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        showToast("Categoria creata!", "success");
      }
      closeModal("categoryModal");
      await fetchState(true);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("btnDeleteCategoryModal").addEventListener("click", async () => {
    const idVal = document.getElementById("catId").value;
    if (!idVal) return;
    if (!confirm("Eliminare questa categoria? Le scadenze resteranno nel calendario.")) return;
    try {
      await api(`/api/categories/${idVal}`, { method: "DELETE" });
      if (state.filters.categoryId === Number(idVal)) state.filters.categoryId = null;
      closeModal("categoryModal");
      await fetchState(true);
      showToast("Categoria eliminata.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // ---- Day Detail Modal ----

  function openDayModal(dateKey) {
    document.getElementById("dayModalTitle").textContent = formatItalianDateLong(dateKey);
    const list = document.getElementById("dayModalList");
    list.innerHTML = "";

    const items = getFilteredDeadlines().filter((dl) => dl.due_at.startsWith(dateKey));
    if (items.length === 0) {
      list.innerHTML = `<div class="empty-state">Nessuna scadenza in questo giorno.</div>`;
    } else {
      items.forEach((dl) => list.appendChild(createDeadlineCard(dl)));
    }

    const addBtn = document.getElementById("btnAddOnDay");
    addBtn.onclick = () => {
      closeModal("dayModal");
      openDeadlineModal(null, dateKey);
    };

    openModal("dayModal");
  }

  // ---- Settings & Telegram Modal ----

  function renderSettingsModalData() {
    const s = state.settings;
    document.getElementById("setCalendarTitle").value = s.calendar_title || "";
    const tokenInput = document.getElementById("setTgToken");
    tokenInput.value = "";
    tokenInput.placeholder = s.has_telegram_token
      ? `Salvato (${s.telegram_bot_token_masked}) — lascia vuoto per mantenerlo`
      : "123456789:ABCdefGHIjklMNO...";
    document.getElementById("setTokenHint").textContent = s.has_telegram_token
      ? `Token attuale configurato: ${s.telegram_bot_token_masked}`
      : "Nessun token configurato.";

    document.getElementById("setTgChatId").value = s.telegram_chat_id || "";
    document.getElementById("setTgChatTitle").value = s.telegram_chat_title || "";
    document.getElementById("setNotifyCreate").checked = Boolean(s.notify_on_create);
    document.getElementById("setNotifyComplete").checked = Boolean(s.notify_on_complete);
    document.getElementById("detectedChatsBox").classList.add("hidden");

    // Logs
    const logsList = document.getElementById("logsList");
    logsList.innerHTML = "";
    if (state.logs.length === 0) {
      logsList.innerHTML = `<p class="muted">Nessuna notifica inviata finora.</p>`;
    } else {
      state.logs.forEach((log) => {
        const row = document.createElement("div");
        row.className = `log-row ${log.success ? "" : "log-err"}`;
        const statusIcon = log.success ? "✅" : "❌";
        const kindMap = {
          due: "Scadenza",
          reminder: "Promemoria",
          created: "Creazione",
          completed: "Completamento",
          test: "Test",
        };
        const label = kindMap[log.kind] || log.kind;
        row.innerHTML = `
          <div>
            <strong>${statusIcon} ${escapeHtml(label)}</strong>
            ${log.error ? `<div class="muted" style="color:var(--danger)">${escapeHtml(log.error)}</div>` : ""}
          </div>
          <span class="muted">${escapeHtml(formatDateTimeDDMMYYYY(log.sent_at))}</span>
        `;
        logsList.appendChild(row);
      });
    }
  }

  function openSettingsModal() {
    renderSettingsModalData();
    openModal("settingsModal");
  }

  function collectTelegramSettingsPayload() {
    const rawToken = document.getElementById("setTgToken").value.trim();
    return {
      calendar_title: document.getElementById("setCalendarTitle").value.trim() || "Calendario Scadenze Condiviso",
      telegram_bot_token: rawToken ? rawToken : "__UNCHANGED__",
      telegram_chat_id: document.getElementById("setTgChatId").value.trim(),
      telegram_chat_title: document.getElementById("setTgChatTitle").value.trim(),
      notify_on_create: document.getElementById("setNotifyCreate").checked,
      notify_on_complete: document.getElementById("setNotifyComplete").checked,
    };
  }

  document.getElementById("btnDetectChats").addEventListener("click", async () => {
    const rawToken = document.getElementById("setTgToken").value.trim();
    const box = document.getElementById("detectedChatsBox");
    box.classList.remove("hidden");
    box.innerHTML = `<span class="muted">Ricerca gruppi Telegram in corso...</span>`;
    try {
      const data = await api("/api/telegram/detect-chats", {
        method: "POST",
        body: JSON.stringify({
          telegram_bot_token: rawToken || "__UNCHANGED__",
        }),
      });
      const chats = data.chats || [];
      box.innerHTML = "";
      if (data.bot && data.bot.username) {
        const info = document.createElement("div");
        info.className = "muted";
        info.innerHTML = `Bot connesso: <strong>@${escapeHtml(data.bot.username)}</strong>. Clicca una chat per selezionarla:`;
        box.appendChild(info);
      }
      if (chats.length === 0) {
        box.innerHTML += `<div class="muted">Nessun messaggio recente trovato. Aggiungi il bot al gruppo e scrivi un messaggio nel gruppo, poi riprova.</div>`;
        return;
      }
      chats.forEach((c) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "detected-chat-btn";
        btn.innerHTML = `
          <span><strong>${escapeHtml(c.title)}</strong> <span class="muted">(${escapeHtml(c.type)})</span></span>
          <code>${escapeHtml(c.id)}</code>
        `;
        btn.addEventListener("click", () => {
          document.getElementById("setTgChatId").value = c.id;
          document.getElementById("setTgChatTitle").value = c.title;
          showToast(`Selezionato "${c.title}" (${c.id})`, "success");
        });
        box.appendChild(btn);
      });
    } catch (err) {
      box.innerHTML = `<span class="muted" style="color:var(--danger)">${escapeHtml(err.message)}</span>`;
    }
  });

  document.getElementById("btnSaveSettings").addEventListener("click", async () => {
    try {
      await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify(collectTelegramSettingsPayload()),
      });
      await fetchState(true);
      renderSettingsModalData();
      showToast("Impostazioni salvate!", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("btnTestTelegram").addEventListener("click", async () => {
    const payload = collectTelegramSettingsPayload();
    try {
      await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
      const res = await api("/api/telegram/test", {
        method: "POST",
        body: JSON.stringify({
          telegram_bot_token: payload.telegram_bot_token,
          telegram_chat_id: payload.telegram_chat_id,
        }),
      });
      await fetchState(true);
      renderSettingsModalData();
      showToast(res.message || "Messaggio di test inviato!", "success");
    } catch (err) {
      await fetchState(true);
      renderSettingsModalData();
      showToast(err.message, "error");
    }
  });

  document.getElementById("btnRunCheckNow").addEventListener("click", async () => {
    try {
      const res = await api("/api/telegram/run-check", { method: "POST", body: "{}" });
      await fetchState(true);
      renderSettingsModalData();
      showToast(`Controllo completato: ${res.dispatched} notifiche inviate.`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // ---- Navigation & Event Listeners ----

  function switchView(viewName) {
    state.view = viewName;
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewName);
    });
    document.getElementById("viewCalendar").classList.toggle("hidden", viewName !== "calendar");
    document.getElementById("viewList").classList.toggle("hidden", viewName !== "list");
    document.getElementById("viewCategories").classList.toggle("hidden", viewName !== "categories");
    document.getElementById("calendarNav").classList.toggle("hidden", viewName !== "calendar");
  }

  function resetFilters() {
    state.filters = {
      categoryId: null,
      quick: null,
    };
    renderAll();
  }

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  document.getElementById("btnPrevMonth").addEventListener("click", () => {
    state.currentMonth = new Date(state.currentMonth.getFullYear(), state.currentMonth.getMonth() - 1, 1);
    renderCalendar(getFilteredDeadlines());
  });

  document.getElementById("btnNextMonth").addEventListener("click", () => {
    state.currentMonth = new Date(state.currentMonth.getFullYear(), state.currentMonth.getMonth() + 1, 1);
    renderCalendar(getFilteredDeadlines());
  });

  document.getElementById("btnToday").addEventListener("click", () => {
    const now = new Date();
    state.currentMonth = new Date(now.getFullYear(), now.getMonth(), 1);
    renderCalendar(getFilteredDeadlines());
  });

  document.getElementById("btnNewDeadline").addEventListener("click", () => openDeadlineModal());
  document.getElementById("btnNewCategory").addEventListener("click", () => openCategoryModal());
  document.getElementById("btnNewCategoryMain").addEventListener("click", () => openCategoryModal());
  document.getElementById("telegramStatusBadge").addEventListener("click", openSettingsModal);

  document.getElementById("btnToggleSidebar").addEventListener("click", () => {
    document.getElementById("sidebar").classList.toggle("open");
  });

  document.getElementById("btnResetFilters").addEventListener("click", resetFilters);

  document.querySelectorAll("[data-quick-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = btn.dataset.quickFilter;
      state.filters.quick = state.filters.quick === q ? null : q;
      if (state.filters.quick && state.view === "calendar") {
        switchView("list");
      }
      renderAll();
    });
  });

  // ---- Init & Live Polling ----

  fetchState();
  setInterval(() => {
    if (!document.hidden) {
      fetchState(true);
    }
  }, 5000);
})();
