/* Speediance Gym Manager — Multi-User Gym Display & GM Manager Web App */
(() => {
  const params = new URLSearchParams(window.location.search);

  const state = {
    activeUserId: params.get("user") || localStorage.getItem("speediance_active_user") || "",
    users: [],
    status: null,
    snapshot: null,
    workouts: [],
    exercises: [],
    categories: [],
    history: [],
    calendarMonth: new Date().toISOString().slice(0, 7),
    calendarDays: [],
    builder: {
      templateId: null,
      name: "",
      exercises: [],
    },
    pendingScheduleDate: null,
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  const esc = (str) =>
    String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  function initials(name) {
    return (
      String(name || "U")
        .trim()
        .split(/\s+/)
        .slice(0, 2)
        .map((p) => p[0]?.toUpperCase() || "")
        .join("") || "U"
    );
  }

  function toast(msg) {
    const region = $("#toast-region");
    const el = document.createElement("div");
    el.className = "toast";
    el.textContent = msg;
    region.appendChild(el);
    setTimeout(() => el.remove(), 4000);
  }

  function userQuery(extra = {}) {
    const q = new URLSearchParams();
    if (state.activeUserId) q.set("user", state.activeUserId);
    for (const [k, v] of Object.entries(extra)) {
      if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
    }
    const qs = q.toString();
    return qs ? `?${qs}` : "";
  }

  async function api(path, opts = {}) {
    const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
    if (state.activeUserId) headers["X-Speediance-User"] = state.activeUserId;
    const res = await fetch(`./${path.replace(/^\/+/, "")}`, { ...opts, headers });
    const text = await res.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { raw: text };
    }
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  // Fallback light-dismiss for browsers without native <dialog closedby="any">
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dialog of $$('dialog[closedby="any"]')) {
      let downOutside = false;
      dialog.addEventListener("pointerdown", (e) => {
        downOutside = outside(e, dialog);
      });
      dialog.addEventListener("pointerup", (e) => {
        if (downOutside && outside(e, dialog)) dialog.close();
      });
    }
  }

  function unitLabel() {
    return state.status?.unit || "kg";
  }

  function updateClock() {
    const now = new Date();
    const clockEl = $("#display-clock");
    const dateEl = $("#display-date");
    if (clockEl) {
      clockEl.textContent = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    }
    if (dateEl) {
      dateEl.textContent = now.toLocaleDateString([], {
        weekday: "long",
        day: "numeric",
        month: "short",
      });
    }
  }

  function setKioskMode(enabled) {
    $("#app-shell").classList.toggle("is-kiosk", enabled);
    if (enabled) switchView("display");
  }

  function switchView(viewName) {
    for (const btn of $$(".nav-btn")) {
      const active = btn.dataset.view === viewName;
      btn.classList.toggle("is-active", active);
      if (active) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    }
    for (const sec of $$(".view")) {
      const active = sec.id === `view-${viewName}`;
      sec.hidden = !active;
      sec.classList.toggle("is-active", active);
    }
    if (viewName === "history" && state.status?.authenticated) loadHistory();
    if ((viewName === "library" || viewName === "builder") && state.exercises.length === 0) {
      loadExercises();
    }
  }

  function renderUserSwitcher() {
    const container = $("#user-switcher");
    if (!container) return;
    container.innerHTML = state.users
      .map((u) => {
        const active = u.id === state.activeUserId;
        return `<button type="button" class="user-pill" data-user-id="${esc(u.id)}" aria-pressed="${active}">
          <span class="user-avatar" style="background:${esc(u.avatar_color || "#0284c7")}">${esc(initials(u.name))}</span>
          <span>${esc(u.name)}</span>
          <span class="user-pill-dot ${u.authenticated ? "is-ok" : ""}" title="${u.authenticated ? "Connected" : "Signed out"}"></span>
        </button>`;
      })
      .join("");

    for (const btn of container.querySelectorAll("[data-user-id]")) {
      btn.addEventListener("click", () => selectUser(btn.dataset.userId));
    }

    // Settings user list
    const listEl = $("#settings-users-list");
    if (listEl) {
      listEl.innerHTML = state.users
        .map(
          (u) => `<div class="list-item">
            <div class="list-item-main">
              <span class="list-item-title">${esc(u.name)} ${u.id === state.activeUserId ? "(Active)" : ""}</span>
              <span class="list-item-sub">ID: ${esc(u.id)} · ${u.authenticated ? "Signed in" : "Signed out"} · ${esc(u.unit)} · slot: ${esc(u.client_type)}</span>
            </div>
            <div class="inline-actions">
              <button type="button" class="btn btn-secondary btn-sm" data-switch-u="${esc(u.id)}">Select</button>
              ${state.users.length > 1 ? `<button type="button" class="btn btn-danger btn-sm" data-del-u="${esc(u.id)}">Remove</button>` : ""}
            </div>
          </div>`
        )
        .join("");

      for (const b of listEl.querySelectorAll("[data-switch-u]")) {
        b.addEventListener("click", () => selectUser(b.dataset.switchU));
      }
      for (const b of listEl.querySelectorAll("[data-del-u]")) {
        b.addEventListener("click", async () => {
          try {
            await api(`api/users/${encodeURIComponent(b.dataset.delU)}`, { method: "DELETE" });
            toast("User profile removed");
            state.activeUserId = "";
            await bootRefresh();
          } catch (err) {
            toast(`Remove failed: ${err.message}`);
          }
        });
      }
    }
  }

  async function selectUser(userId) {
    if (!userId || userId === state.activeUserId) return;
    state.activeUserId = userId;
    localStorage.setItem("speediance_active_user", userId);
    state.exercises = [];
    state.workouts = [];
    state.builder = { templateId: null, name: "", exercises: [] };
    renderBuilderWorkspace();
    await bootRefresh();
    const userObj = state.users.find((u) => u.id === userId);
    if (userObj) toast(`Switched display to ${userObj.name}`);
  }

  async function loadStatus() {
    const res = await api(`api/status${userQuery()}`);
    state.status = res;
    state.users = res.users || [];
    state.activeUserId = res.profile_id || state.activeUserId;
    if (state.activeUserId) localStorage.setItem("speediance_active_user", state.activeUserId);

    const pill = $("#auth-status-pill");
    pill.dataset.state = res.authenticated ? "connected" : "disconnected";
    $("#auth-status-text").textContent = res.authenticated
      ? `${res.profile_name} (${res.client_type})`
      : `${res.profile_name} · Signed out`;
    $("#device-badge").textContent = `${res.device_model.replace(/_/g, " ").toUpperCase()} · ${res.region} · ${res.unit}`;
    $("#signed-out-banner").hidden = res.authenticated;
    $("#banner-title").textContent = `Connect ${res.profile_name}'s Speediance Account`;
    $("#btn-open-login").textContent = res.authenticated ? "Account" : "Sign in";
    $("#builder-user-label").textContent = res.profile_name || "Active User";

    // Sync settings form & export links
    $("#set-name").value = res.profile_name || "";
    $("#set-region").value = res.region || "Global";
    $("#set-unit").value = res.unit || "kg";
    $("#set-model").value = res.device_model || "gym_monster_3";
    $("#set-device-type").value = res.device_type || 1;
    $("#set-client-type").value = res.client_type || "nano";
    $("#set-timezone").value = res.timezone || "Australia/Sydney";
    $("#debug-output").textContent = JSON.stringify(res.last_debug || {}, null, 2);

    const uq = userQuery();
    $("#link-export-csv").href = `./api/export/history.csv${uq}`;
    $("#history-csv-link").href = `./api/export/history.csv${uq}`;
    $("#link-export-ics").href = `./api/calendar.ics${uq}`;

    const origin = window.location.origin;
    $("#kiosk-url-display").textContent = `${origin}/?mode=display`;
    $("#mcp-url-display").textContent = `${origin}/mcp`;

    renderUserSwitcher();
  }

  async function loadDisplayOverview() {
    $("#cal-month-label").textContent = state.calendarMonth;
    if (!state.status?.authenticated) {
      state.snapshot = null;
      state.calendarDays = [];
      renderUnauthenticatedDisplay();
      return;
    }
    try {
      const res = await api(`api/display/overview${userQuery({ month: state.calendarMonth })}`);
      state.users = res.users || state.users;
      renderUserSwitcher();
      const snap = res.snapshot;
      state.snapshot = snap;
      if (!snap) {
        renderUnauthenticatedDisplay();
        return;
      }

      const u = snap.unit || unitLabel();

      // Today's Spotlight
      const statusBadge = $("#spotlight-status");
      statusBadge.classList.remove("is-done", "is-planned");
      if (snap.trained_today) {
        statusBadge.textContent = "Trained Today ✓";
        statusBadge.classList.add("is-done");
      } else if (snap.workout_scheduled_today) {
        statusBadge.textContent = "Scheduled Today";
        statusBadge.classList.add("is-planned");
      } else {
        statusBadge.textContent = "Rest Day";
      }

      const todayScheduled = (snap.scheduled_today || [])[0];
      const next = snap.next_scheduled_workout;
      if (todayScheduled) {
        $("#spotlight-kicker").textContent = `${snap.profile_name} · Scheduled Today`;
        $("#spotlight-title").textContent = todayScheduled.title;
        $("#spotlight-sub").textContent = snap.trained_today
          ? `Already completed a session today! Streak: ${snap.streak_days} days.`
          : `Ready on your Gym Monster 3 · Template code: ${todayScheduled.template_code || "custom"}`;
      } else if (next) {
        $("#spotlight-kicker").textContent = `${snap.profile_name} · Up Next (${next.date})`;
        $("#spotlight-title").textContent = next.title;
        $("#spotlight-sub").textContent = `Next scheduled workout on ${next.date}. Tap any calendar day to reschedule.`;
      } else {
        $("#spotlight-kicker").textContent = `${snap.profile_name} · General Overview`;
        $("#spotlight-title").textContent = snap.trained_today
          ? `Great work today!`
          : "No upcoming workout scheduled";
        $("#spotlight-sub").textContent = "Tap any day on the calendar to schedule a custom workout.";
      }

      // General Stat Tiles
      $("#kpi-streak").textContent = `${snap.streak_days || 0} days`;
      $("#kpi-trained-today").textContent = snap.trained_today ? "Active streak today ✓" : "Rest day so far";
      $("#kpi-week-vol").textContent = `${Number(snap.weekly_volume || 0).toLocaleString()} ${u}`;
      $("#kpi-week-sessions").textContent = `${snap.weekly_sessions || 0} sessions · ${snap.weekly_duration_min || 0} min`;
      $("#kpi-week-cal").textContent = `${Math.round(snap.weekly_calories || 0).toLocaleString()} kcal`;
      $("#kpi-month-sessions").textContent = `${snap.monthly_sessions || 0} sessions this month`;
      $("#kpi-month-vol").textContent = `${Number(snap.monthly_volume || 0).toLocaleString()} ${u}`;
      $("#kpi-90d-sessions").textContent = `${snap.total_sessions_90d || 0} sessions in last 90d`;

      const last = snap.last_workout;
      $("#kpi-last-title").textContent = last ? last.title : "No sessions yet";
      $("#kpi-last-meta").textContent = last
        ? `${last.date} · ${Number(last.volume || 0).toLocaleString()} ${u} · ${Math.round(last.calories || 0)} kcal · ${last.duration_min || 0} min`
        : "Complete a workout on your Gym Monster to see telemetry";

      renderHeatmap(snap.daily_volume || {}, snap.total_sessions_90d || 0);
      renderFatigue(snap.muscle_fatigue_by_part || {}, snap.recovery_score, snap.sleep_score);
      renderDashWorkouts(snap.custom_workouts || []);
      renderPRs(snap.personal_bests || []);

      state.calendarDays = snap.calendar_days || [];
      renderCalendarGrid();
      await loadWorkouts();
    } catch (err) {
      toast(`Display sync failed: ${err.message}`);
    }
  }

  function renderUnauthenticatedDisplay() {
    $("#spotlight-title").textContent = "Sign in to load training stats & calendar";
    $("#spotlight-sub").textContent = "Click 'Sign in to Speediance' above to connect this athlete profile.";
    $("#kpi-streak").textContent = "—";
    $("#kpi-week-vol").textContent = "—";
    $("#kpi-week-cal").textContent = "—";
    $("#kpi-month-vol").textContent = "—";
    $("#kpi-last-title").textContent = "—";
    $("#fatigue-bars").innerHTML = '<p class="muted">Sign in to view muscle fatigue &amp; recovery data.</p>';
    $("#dash-workouts-list").innerHTML = '<p class="muted">Sign in to view custom workouts.</p>';
    $("#pr-list").innerHTML = '<p class="muted">Sign in to view personal bests.</p>';
    renderCalendarGrid();
  }

  function renderHeatmap(dailyVolume, totalSessions) {
    $("#heatmap-summary").textContent = `${totalSessions} sessions (90d)`;
    const grid = $("#activity-heatmap");
    grid.innerHTML = "";
    const vols = Object.values(dailyVolume);
    const maxV = Math.max(...vols, 1);
    const today = new Date();
    for (let i = 89; i >= 0; i--) {
      const d = new Date(today);
      d.setDate(today.getDate() - i);
      const iso = d.toISOString().slice(0, 10);
      const v = dailyVolume[iso] || 0;
      let level = 0;
      if (v > 0) {
        const ratio = v / maxV;
        level = ratio > 0.75 ? 4 : ratio > 0.45 ? 3 : ratio > 0.2 ? 2 : 1;
      }
      const cell = document.createElement("div");
      cell.className = "heat-cell";
      cell.dataset.level = String(level);
      cell.title = `${iso}: ${v} ${unitLabel()}`;
      grid.appendChild(cell);
    }
  }

  function renderFatigue(byPart, recoveryScore, sleepScore) {
    const badges = [];
    if (recoveryScore != null) badges.push(`Recovery ${recoveryScore}`);
    if (sleepScore != null) badges.push(`Sleep ${sleepScore}`);
    $("#recovery-badges").textContent = badges.length ? badges.join(" · ") : "Wearable metrics N/A";

    const container = $("#fatigue-bars");
    const entries = Object.entries(byPart).sort((a, b) => b[1] - a[1]);
    if (!entries.length) {
      container.innerHTML = '<p class="muted">All muscle groups fresh / no fatigue reported.</p>';
      return;
    }
    const maxVal = Math.max(...entries.map(([, v]) => v), 100);
    container.innerHTML = entries
      .slice(0, 6)
      .map(([part, val]) => {
        const pct = Math.min(100, Math.round((val / maxVal) * 100));
        return `<div class="bar-row">
          <span>${esc(part)}</span>
          <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
          <strong>${Math.round(val)}</strong>
        </div>`;
      })
      .join("");
  }

  function renderDashWorkouts(list) {
    $("#dash-workouts-count").textContent = String(list.length);
    const el = $("#dash-workouts-list");
    if (!list.length) {
      el.innerHTML = '<p class="muted">No custom workouts yet.</p>';
      return;
    }
    el.innerHTML = list
      .slice(0, 6)
      .map(
        (w) => `<div class="list-item">
          <div class="list-item-main">
            <span class="list-item-title">${esc(w.name)}</span>
            <span class="list-item-sub">${w.action_count || 0} exercises</span>
          </div>
          <button type="button" class="btn btn-secondary btn-sm" data-edit-code="${esc(w.code || "")}">Edit</button>
        </div>`
      )
      .join("");

    for (const btn of el.querySelectorAll("[data-edit-code]")) {
      btn.addEventListener("click", () => {
        setKioskMode(false);
        switchView("builder");
        loadWorkoutIntoBuilder(btn.dataset.editCode);
      });
    }
  }

  function renderPRs(prs) {
    const el = $("#pr-list");
    if (!prs.length) {
      el.innerHTML = '<p class="muted">Inspect sessions in History to populate PRs.</p>';
      return;
    }
    const u = unitLabel();
    el.innerHTML = prs
      .slice(0, 6)
      .map(
        (p) => `<div class="list-item">
          <div class="list-item-main">
            <span class="list-item-title">${esc(p.exercise_name)}</span>
            <span class="list-item-sub">${esc(p.best_date)}</span>
          </div>
          <strong>${p.best_weight} ${u}</strong>
        </div>`
      )
      .join("");
  }

  async function loadWorkouts() {
    if (!state.status?.authenticated) return;
    const res = await api(`api/workouts${userQuery()}`);
    state.workouts = res.workouts || [];
    const sel = $("#builder-load-select");
    sel.innerHTML =
      '<option value="">Load existing workout...</option>' +
      state.workouts.map((w) => `<option value="${esc(w.code)}">${esc(w.name)}</option>`).join("");
  }

  // ── Calendar ───────────────────────────────────────────────────────────────

  async function loadCalendarOnly() {
    $("#cal-month-label").textContent = state.calendarMonth;
    if (!state.status?.authenticated) {
      state.calendarDays = [];
      renderCalendarGrid();
      return;
    }
    try {
      const res = await api(`api/calendar${userQuery({ month: state.calendarMonth })}`);
      state.calendarDays = res.days || [];
      renderCalendarGrid();
    } catch (err) {
      toast(`Calendar error: ${err.message}`);
    }
  }

  function renderCalendarGrid() {
    const [year, month] = state.calendarMonth.split("-").map(Number);
    const first = new Date(year, month - 1, 1);
    const startOffset = (first.getDay() + 6) % 7;
    const daysInMonth = new Date(year, month, 0).getDate();
    const todayStr = new Date().toISOString().slice(0, 10);

    const byDate = {};
    for (const d of state.calendarDays) {
      const ds = String(d.date || d.day || d.thatDay || "").slice(0, 10);
      if (!ds) continue;
      byDate[ds] = byDate[ds] || [];
      for (const key of ["templateReservationList", "reservationList", "planList", "trainingPlanList"]) {
        for (const item of d[key] || []) {
          byDate[ds].push({
            title: item.templateName || item.name || item.title || "Workout",
            code: item.templateCode || item.code || "",
            kind: item.isFinish || item.status === 2 ? "completed" : "scheduled",
          });
        }
      }
      for (const item of d.trainingList || []) {
        byDate[ds].push({
          title: item.title || item.name || "Completed",
          code: item.templateCode || "",
          kind: "completed",
        });
      }
    }

    // Also overlay completed sessions from snapshot daily history for the active month
    for (const ev of state.snapshot?.calendar_events || []) {
      if (ev.kind !== "completed" || !ev.date?.startsWith(state.calendarMonth)) continue;
      byDate[ev.date] = byDate[ev.date] || [];
      const cleanTitle = String(ev.title || "").replace(/^✓\s*/, "");
      if (!byDate[ev.date].some((x) => x.kind === "completed" && x.title === cleanTitle)) {
        byDate[ev.date].push({ title: cleanTitle, code: ev.template_code || "", kind: "completed" });
      }
    }

    const grid = $("#calendar-grid");
    grid.innerHTML = "";
    for (let i = 0; i < startOffset; i++) {
      const empty = document.createElement("div");
      empty.className = "cal-day is-empty";
      grid.appendChild(empty);
    }

    for (let day = 1; day <= daysInMonth; day++) {
      const iso = `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
      const items = byDate[iso] || [];
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `cal-day${iso === todayStr ? " is-today" : ""}`;
      btn.innerHTML =
        `<span class="cal-day-num">${day}</span>` +
        items
          .slice(0, 3)
          .map(
            (it) =>
              `<span class="cal-chip ${it.kind === "completed" ? "cal-chip-completed" : "cal-chip-scheduled"}">${it.kind === "completed" ? "✓ " : "🏋️ "}${esc(it.title)}</span>`
          )
          .join("");
      btn.addEventListener("click", () => {
        if (!state.status?.authenticated) return $("#btn-open-login").click();
        openScheduleModal(iso, items);
      });
      grid.appendChild(btn);
    }
  }

  function openScheduleModal(isoDate, existingItems) {
    state.pendingScheduleDate = isoDate;
    $("#schedule-date-label").textContent = `${isoDate} (${state.status?.profile_name || "User"})`;
    const sel = $("#schedule-workout-select");
    sel.innerHTML = state.workouts.length
      ? state.workouts.map((w) => `<option value="${esc(w.code)}">${esc(w.name)}</option>`).join("")
      : '<option value="">No custom workouts available</option>';

    const existingEl = $("#schedule-existing-list");
    const scheduledOnly = existingItems.filter((i) => i.kind === "scheduled" && i.code);
    existingEl.innerHTML = scheduledOnly.length
      ? scheduledOnly
          .map(
            (it) => `<div class="list-item">
              <span>🏋️ ${esc(it.title)}</span>
              <button type="button" class="btn btn-danger btn-sm" data-unsched="${esc(it.code)}">Remove</button>
            </div>`
          )
          .join("")
      : "";
    for (const btn of existingEl.querySelectorAll("[data-unsched]")) {
      btn.addEventListener("click", async () => {
        try {
          await api(`api/calendar/schedule${userQuery()}`, {
            method: "POST",
            body: JSON.stringify({
              date: isoDate,
              template_code: btn.dataset.unsched,
              schedule: false,
            }),
          });
          toast("Workout unscheduled");
          $("#schedule-dialog").close();
          await loadDisplayOverview();
        } catch (err) {
          toast(`Unschedule failed: ${err.message}`);
        }
      });
    }
    $("#schedule-dialog").showModal();
  }

  // ── Exercise Library & Builder ─────────────────────────────────────────────

  async function loadExercises() {
    try {
      const res = await api(`api/exercises${userQuery({ limit: 250 })}`);
      state.exercises = res.exercises || [];
      state.categories = res.categories || [];
      populateCategoryDropdowns();
      renderBuilderCatalog();
      renderLibraryGrid();
      $("#library-meta").textContent = `${res.total_cached || 0} exercises cached locally for device_type=${state.status?.device_type || 1}`;
    } catch (err) {
      toast(`Could not load exercises: ${err.message}`);
    }
  }

  function populateCategoryDropdowns() {
    const opts =
      '<option value="">All Categories</option>' +
      state.categories.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
    $("#builder-cat-filter").innerHTML = opts;
    $("#lib-cat-filter").innerHTML = opts;
  }

  function renderBuilderCatalog() {
    const q = ($("#builder-search").value || "").trim().toLowerCase();
    const cat = ($("#builder-cat-filter").value || "").trim().toLowerCase();
    const container = $("#builder-catalog-list");
    const filtered = state.exercises.filter((ex) => {
      if (cat && (ex.category || "").toLowerCase() !== cat) return false;
      if (q && !`${ex.title} ${ex.category} ${ex.muscle_group}`.toLowerCase().includes(q)) return false;
      return true;
    });
    if (!filtered.length) {
      container.innerHTML = '<p class="muted">No matching exercises. Try syncing the library.</p>';
      return;
    }
    container.innerHTML = filtered
      .slice(0, 80)
      .map(
        (ex) => `<div class="list-item">
          <div class="list-item-main">
            <span class="list-item-title">${ex.favorite ? "★ " : ""}${esc(ex.title)}</span>
            <span class="list-item-sub">${esc(ex.category || ex.muscle_group || "Movement")}${ex.is_unilateral ? " · Unilateral" : ""}${ex.data_stat_type === 6 ? " · Vita Level" : ""}${ex.avoided ? " · ⊘ Avoided" : ""}</span>
          </div>
          <button type="button" class="btn btn-secondary btn-sm" data-add-ex="${ex.id}">+ Add</button>
        </div>`
      )
      .join("");
    for (const btn of container.querySelectorAll("[data-add-ex]")) {
      btn.addEventListener("click", () => {
        const ex = state.exercises.find((e) => String(e.id) === btn.dataset.addEx);
        if (ex) addExerciseToBuilder(ex);
      });
    }
  }

  function addExerciseToBuilder(ex) {
    const defaultWeight =
      ex.data_stat_type === 6
        ? ex.recommended_level || 5
        : ex.recommended_weight_kg
        ? Math.round(unitLabel() === "lbs" ? ex.recommended_weight_kg * 2.2046 : ex.recommended_weight_kg)
        : 15;
    state.builder.exercises.push({
      group_id: ex.id,
      title: ex.title,
      is_unilateral: Boolean(ex.is_unilateral),
      data_stat_type: Number(ex.data_stat_type || 0),
      avoided: Boolean(ex.avoided),
      avoid_reason: ex.avoid_reason || "",
      preset_id: -1,
      sets: [
        { reps: 10, weight: defaultWeight, mode: 1, rest: 60, unit: "reps" },
        { reps: 10, weight: defaultWeight, mode: 1, rest: 60, unit: "reps" },
        { reps: 10, weight: defaultWeight, mode: 1, rest: 60, unit: "reps" },
      ],
    });
    renderBuilderWorkspace();
  }

  async function loadWorkoutIntoBuilder(code) {
    if (!code) return;
    try {
      const res = await api(`api/workouts/${encodeURIComponent(code)}${userQuery()}`);
      const w = res.workout;
      if (!w) return;
      state.builder.templateId = w.id || null;
      state.builder.name = w.name || "";
      $("#builder-name").value = state.builder.name;
      $("#btn-builder-delete").hidden = !state.builder.templateId;

      state.builder.exercises = (w.actionLibraryList || []).map((a) => {
        const repsArr = String(a.setsAndReps || "10").split(",");
        const weightsArr = String(a.weights || "10").split(",");
        const levelArr = String(a.level || "0").split(",");
        const modeArr = String(a.sportMode || "1").split(",");
        const restArr = String(a.breakTime || "60").split(",");
        const cmArr = String(a.completionMethod || "1").split(",");
        const isVita = Number(a.dataStatType || 0) === 6;
        const sets = repsArr.map((r, idx) => ({
          reps: Number(r) || 10,
          weight: isVita ? Number(levelArr[idx]) || 5 : Number(weightsArr[idx]) || 10,
          mode: Number(modeArr[idx]) || 1,
          rest: Number(restArr[idx]) || 60,
          unit: cmArr[idx] === "2" || cmArr[idx] === "5" ? "sec" : "reps",
        }));
        return {
          group_id: Number(a.groupId),
          variant_id: a.actionLibraryId ? Number(a.actionLibraryId) : undefined,
          title: a.title || a.actionName || `Exercise #${a.groupId}`,
          is_unilateral: String(a.leftRight || "").includes("1"),
          is_unilateral_expanded: String(a.leftRight || "").includes("1"),
          data_stat_type: Number(a.dataStatType || 0),
          preset_id: a.templatePresetId != null ? Number(a.templatePresetId) : -1,
          sets,
        };
      });
      renderBuilderWorkspace();
      toast(`Loaded "${state.builder.name}" into Builder`);
    } catch (err) {
      toast(`Failed to load workout: ${err.message}`);
    }
  }

  function renderBuilderWorkspace() {
    const container = $("#builder-exercises");
    const u = unitLabel();
    const list = state.builder.exercises;

    let totalSets = 0;
    let estVol = 0;
    let estSec = 0;
    for (const ex of list) {
      for (const s of ex.sets) {
        totalSets += 1;
        if (ex.data_stat_type !== 6) estVol += (Number(s.reps) || 0) * (Number(s.weight) || 0);
        estSec += (s.unit === "sec" ? Number(s.reps) || 30 : (Number(s.reps) || 10) * 3) + (Number(s.rest) || 60);
      }
    }
    $("#stat-ex-count").textContent = String(list.length);
    $("#stat-set-count").textContent = String(totalSets);
    $("#stat-est-vol").textContent = `${Math.round(estVol).toLocaleString()} ${u}`;
    $("#stat-est-time").textContent = `${Math.max(1, Math.round(estSec / 60))} min`;

    if (!list.length) {
      container.innerHTML = '<div class="empty-state">Pick exercises from the left panel to start building your workout.</div>';
      return;
    }

    container.innerHTML = list
      .map((ex, exIdx) => {
        const isVita = ex.data_stat_type === 6;
        const setRows = ex.sets
          .map(
            (s, sIdx) => `<div class="set-row" data-ex="${exIdx}" data-set="${sIdx}">
              <span class="muted">#${sIdx + 1}</span>
              <input type="number" data-field="reps" value="${s.reps}" min="1" aria-label="Reps or seconds">
              <input type="number" step="0.5" data-field="weight" value="${s.weight}" min="0" aria-label="${isVita ? "Vita Level" : `Weight (${u})`}">
              <select data-field="mode" aria-label="Resistance mode">
                <option value="1" ${s.mode === 1 ? "selected" : ""}>Standard</option>
                <option value="2" ${s.mode === 2 ? "selected" : ""}>Chain</option>
                <option value="3" ${s.mode === 3 ? "selected" : ""}>Eccentric</option>
                <option value="4" ${s.mode === 4 ? "selected" : ""}>Const. Spd</option>
              </select>
              <input type="number" data-field="rest" value="${s.rest}" min="0" step="5" aria-label="Rest seconds">
              <button type="button" class="btn btn-ghost btn-sm" data-rm-set="${exIdx}:${sIdx}" aria-label="Remove set">✕</button>
            </div>`
          )
          .join("");

        return `<div class="exercise-card">
          <div class="exercise-card-head">
            <div>
              <strong>${esc(ex.title)}</strong>
              ${ex.is_unilateral ? '<span class="badge">Unilateral</span>' : ""}
              ${isVita ? '<span class="badge">Vita Level</span>' : ""}
              ${ex.avoided ? `<span class="badge badge-warn">⊘ Avoided</span>` : ""}
            </div>
            <div class="inline-actions">
              <button type="button" class="btn btn-secondary btn-sm" data-add-set="${exIdx}">+ Set</button>
              <button type="button" class="btn btn-secondary btn-sm" data-move="${exIdx}:-1" ${exIdx === 0 ? "disabled" : ""}>↑</button>
              <button type="button" class="btn btn-secondary btn-sm" data-move="${exIdx}:1" ${exIdx === list.length - 1 ? "disabled" : ""}>↓</button>
              <button type="button" class="btn btn-ghost btn-sm" data-rm-ex="${exIdx}">Remove</button>
            </div>
          </div>
          <div class="set-row muted" aria-hidden="true">
            <span>Set</span><span>Reps</span><span>${isVita ? "Level" : `Load (${u})`}</span><span>Mode</span><span>Rest (s)</span><span></span>
          </div>
          ${setRows}
        </div>`;
      })
      .join("");

    for (const inp of container.querySelectorAll("[data-field]")) {
      inp.addEventListener("change", () => {
        const row = inp.closest(".set-row");
        const ex = state.builder.exercises[Number(row.dataset.ex)];
        const s = ex.sets[Number(row.dataset.set)];
        const field = inp.dataset.field;
        s[field] = field === "weight" ? parseFloat(inp.value) || 0 : parseInt(inp.value, 10) || 0;
        renderBuilderWorkspace();
      });
    }
    for (const btn of container.querySelectorAll("[data-add-set]")) {
      btn.addEventListener("click", () => {
        const ex = state.builder.exercises[Number(btn.dataset.addSet)];
        const last = ex.sets[ex.sets.length - 1] || { reps: 10, weight: 15, mode: 1, rest: 60, unit: "reps" };
        ex.sets.push({ ...last });
        renderBuilderWorkspace();
      });
    }
    for (const btn of container.querySelectorAll("[data-rm-set]")) {
      btn.addEventListener("click", () => {
        const [eIdx, sIdx] = btn.dataset.rmSet.split(":").map(Number);
        if (state.builder.exercises[eIdx].sets.length > 1) {
          state.builder.exercises[eIdx].sets.splice(sIdx, 1);
          renderBuilderWorkspace();
        }
      });
    }
    for (const btn of container.querySelectorAll("[data-move]")) {
      btn.addEventListener("click", () => {
        const [eIdx, delta] = btn.dataset.move.split(":").map(Number);
        const target = eIdx + delta;
        if (target < 0 || target >= state.builder.exercises.length) return;
        const [moved] = state.builder.exercises.splice(eIdx, 1);
        state.builder.exercises.splice(target, 0, moved);
        renderBuilderWorkspace();
      });
    }
    for (const btn of container.querySelectorAll("[data-rm-ex]")) {
      btn.addEventListener("click", () => {
        state.builder.exercises.splice(Number(btn.dataset.rmEx), 1);
        renderBuilderWorkspace();
      });
    }
  }

  // ── History & Telemetry ────────────────────────────────────────────────────

  async function loadHistory() {
    const days = $("#history-range").value || "90";
    try {
      const res = await api(`api/history${userQuery({ days })}`);
      state.history = res.sessions || [];
      renderVolumeChart(state.history);
      renderHistoryTable(state.history);
    } catch (err) {
      toast(`History error: ${err.message}`);
    }
  }

  function renderVolumeChart(sessions) {
    const u = unitLabel();
    $("#chart-unit-label").textContent = `Volume (${u}) · Most recent 24 sessions`;
    const container = $("#volume-chart");
    const recent = [...sessions].slice(0, 24).reverse();
    if (!recent.length) {
      container.innerHTML = '<p class="muted">No sessions in this window.</p>';
      return;
    }
    const vals = recent.map((s) => Number(s.totalCapacity || s.capacity || s.volume || 0));
    const maxV = Math.max(...vals, 1);
    const barW = 28;
    const gap = 8;
    const width = recent.length * (barW + gap) + 20;
    const height = 170;

    const bars = recent
      .map((s, idx) => {
        const v = vals[idx];
        const h = Math.max(4, Math.round((v / maxV) * 130));
        const x = 10 + idx * (barW + gap);
        const y = 145 - h;
        const dStr = String(s.date || s.trainingDate || s.dayStr || "").slice(5, 10);
        return `<g>
          <rect x="${x}" y="${y}" width="${barW}" height="${h}" rx="4" fill="var(--accent)">
            <title>${esc(s.title || s.name || "Session")}: ${v} ${u}</title>
          </rect>
          <text x="${x + barW / 2}" y="163" text-anchor="middle" font-size="9" fill="var(--muted)">${esc(dStr)}</text>
        </g>`;
      })
      .join("");

    container.innerHTML = `<svg viewBox="0 0 ${width} ${height}" width="100%" height="180" role="img" aria-label="Session volume bar chart">${bars}</svg>`;
  }

  function renderHistoryTable(sessions) {
    const u = unitLabel();
    const tbody = $("#history-tbody");
    if (!sessions.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="muted">No completed sessions found.</td></tr>';
      return;
    }
    tbody.innerHTML = sessions
      .map((s) => {
        const tid = s.id || s.trainingId || "";
        const dStr = String(s.date || s.trainingDate || s.dayStr || "").slice(0, 10);
        const title = s.title || s.name || s.templateName || "Speediance Session";
        const vol = Number(s.totalCapacity || s.capacity || 0);
        const cal = Math.round(Number(s.calorie || s.calories || 0));
        const durMin = Math.round(Number(s.duration || s.trainingTime || 0) / 60);
        const rawT = String(s.trainingType || s.type || "");
        const ttype = { "10": "manual", "1": "course", "3": "free", "4": "ai" }[rawT] || "custom";
        return `<tr>
          <th>${esc(dStr)}</th>
          <td>${esc(title)}</td>
          <td>${vol.toLocaleString()} ${u}</td>
          <td>${cal} kcal</td>
          <td>${durMin} min</td>
          <td><button type="button" class="btn btn-secondary btn-sm" data-inspect="${esc(tid)}" data-ttype="${ttype}" data-date="${esc(dStr)}" data-title="${esc(title)}">Inspect</button></td>
        </tr>`;
      })
      .join("");

    for (const btn of tbody.querySelectorAll("[data-inspect]")) {
      btn.addEventListener("click", () =>
        openSessionDetail(btn.dataset.inspect, btn.dataset.ttype, btn.dataset.date, btn.dataset.title)
      );
    }
  }

  async function openSessionDetail(tid, ttype, dateStr, title) {
    $("#session-dialog-title").textContent = `${title} (${dateStr})`;
    const body = $("#session-detail-body");
    body.innerHTML = '<p class="muted">Loading per-set telemetry...</p>';
    $("#session-dialog").showModal();
    try {
      const res = await api(
        `api/history/${encodeURIComponent(tid)}${userQuery({ training_type: ttype, date: dateStr })}`
      );
      const exs = res.exercises || [];
      const u = unitLabel();
      if (!exs.length) {
        body.innerHTML = '<p class="muted">No per-set telemetry recorded for this session.</p>';
        return;
      }
      body.innerHTML = exs
        .map((ex) => {
          const prs = [];
          if (ex.pr_flags?.max_weight) prs.push("Max Weight PR");
          if (ex.pr_flags?.one_rep_max) prs.push("1RM PR");
          if (ex.pr_flags?.total_capacity) prs.push("Volume PR");
          const setHtml = (ex.sets || [])
            .map(
              (s) => `<div class="list-item">
                <span>Set ${s.set_index}${s.skipped ? " (skipped)" : ""}</span>
                <span>${s.finished_reps}/${s.target} ${s.target_unit} @ <strong>${s.weight} ${u}</strong></span>
                <span class="muted">${s.avg_watts != null ? `${s.avg_watts}W` : "—"} · ${s.avg_speed_ms != null ? `${s.avg_speed_ms} m/s` : "—"} · ${s.avg_rom_m != null ? `${s.avg_rom_m}m ROM` : "—"}</span>
              </div>`
            )
            .join("");
          return `<div class="exercise-card">
            <div class="exercise-card-head">
              <strong>${esc(ex.name)}</strong>
              <div class="inline-actions">
                <span class="badge">Peak ${ex.max_weight} ${u}</span>
                <span class="badge">Vol ${ex.total_volume} ${u}</span>
                ${prs.map((p) => `<span class="badge">${p}</span>`).join("")}
              </div>
            </div>
            <div class="stack-list">${setHtml}</div>
          </div>`;
        })
        .join("");
    } catch (err) {
      body.innerHTML = `<p class="error-text">${esc(err.message)}</p>`;
    }
  }

  // ── Library Grid ───────────────────────────────────────────────────────────

  function renderLibraryGrid() {
    const q = ($("#lib-search").value || "").trim().toLowerCase();
    const cat = ($("#lib-cat-filter").value || "").trim().toLowerCase();
    const favOnly = $("#lib-fav-only").checked;
    const grid = $("#library-grid");

    const filtered = state.exercises.filter((ex) => {
      if (favOnly && !ex.favorite) return false;
      if (cat && (ex.category || "").toLowerCase() !== cat) return false;
      if (q && !`${ex.title} ${ex.category} ${ex.muscle_group}`.toLowerCase().includes(q)) return false;
      return true;
    });

    if (!filtered.length) {
      grid.innerHTML = '<p class="muted">No exercises match your filters.</p>';
      return;
    }

    grid.innerHTML = filtered
      .slice(0, 90)
      .map(
        (ex) => `<article class="exercise-card">
          <div class="exercise-card-head">
            <strong>${esc(ex.title)}</strong>
            <div class="inline-actions">
              <button type="button" class="btn btn-ghost btn-sm" data-fav="${ex.id}" aria-label="Toggle favorite">${ex.favorite ? "★" : "☆"}</button>
              <button type="button" class="btn btn-ghost btn-sm" data-avoid="${ex.id}" aria-label="Toggle avoided">${ex.avoided ? "⊘" : "✓"}</button>
            </div>
          </div>
          <p class="muted">${esc(ex.category || "General")} · ${esc(ex.muscle_group || "Full Body")}</p>
        </article>`
      )
      .join("");

    for (const btn of grid.querySelectorAll("[data-fav]")) {
      btn.addEventListener("click", async () => {
        const ex = state.exercises.find((e) => String(e.id) === btn.dataset.fav);
        if (!ex) return;
        await api(`api/exercises/${ex.id}/mark${userQuery()}`, {
          method: "POST",
          body: JSON.stringify({ favorite: !ex.favorite }),
        });
        ex.favorite = !ex.favorite;
        renderLibraryGrid();
        renderBuilderCatalog();
      });
    }
    for (const btn of grid.querySelectorAll("[data-avoid]")) {
      btn.addEventListener("click", async () => {
        const ex = state.exercises.find((e) => String(e.id) === btn.dataset.avoid);
        if (!ex) return;
        await api(`api/exercises/${ex.id}/mark${userQuery()}`, {
          method: "POST",
          body: JSON.stringify({ avoided: !ex.avoided }),
        });
        ex.avoided = !ex.avoided;
        renderLibraryGrid();
        renderBuilderCatalog();
      });
    }
  }

  // ── Event Wiring ───────────────────────────────────────────────────────────

  for (const btn of $$(".nav-btn")) {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  }

  $("#btn-kiosk-toggle").addEventListener("click", () => setKioskMode(true));
  $("#btn-exit-kiosk").addEventListener("click", () => setKioskMode(false));

  $("#btn-open-login").addEventListener("click", () => {
    $("#login-name").value = state.status?.profile_name || "";
    $("#login-email").value = state.status?.email || "";
    $("#login-region").value = state.status?.region || "Global";
    $("#login-client-type").value = state.status?.client_type || "nano";
    $("#login-error").hidden = true;
    $("#login-dialog").showModal();
  });
  $("#btn-banner-login").addEventListener("click", () => $("#btn-open-login").click());
  $("#btn-login-cancel").addEventListener("click", () => $("#login-dialog").close());

  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#login-error").hidden = true;
    const btn = $("#btn-login-submit");
    btn.disabled = true;
    try {
      await api(`api/login${userQuery()}`, {
        method: "POST",
        body: JSON.stringify({
          name: $("#login-name").value,
          email: $("#login-email").value,
          password: $("#login-password").value,
          region: $("#login-region").value,
          client_type: $("#login-client-type").value,
          remember: $("#login-remember").checked,
        }),
      });
      $("#login-password").value = "";
      $("#login-dialog").close();
      toast("Signed in to Speediance!");
      await bootRefresh();
    } catch (err) {
      $("#login-error").textContent = err.message;
      $("#login-error").hidden = false;
    } finally {
      btn.disabled = false;
    }
  });

  $("#btn-add-user").addEventListener("click", () => {
    $("#add-user-error").hidden = true;
    $("#add-user-form").reset();
    $("#add-user-dialog").showModal();
  });
  $("#btn-add-user-cancel").addEventListener("click", () => $("#add-user-dialog").close());
  $("#add-user-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("#add-user-error").hidden = true;
    const btn = $("#btn-add-user-submit");
    btn.disabled = true;
    try {
      const res = await api("api/users", {
        method: "POST",
        body: JSON.stringify({
          name: $("#new-user-name").value,
          email: $("#new-user-email").value,
          password: $("#new-user-password").value,
          unit: $("#new-user-unit").value,
          client_type: $("#new-user-slot").value,
          remember: true,
        }),
      });
      $("#add-user-dialog").close();
      state.activeUserId = res.profile.id;
      localStorage.setItem("speediance_active_user", state.activeUserId);
      toast(`Added ${res.profile.name}!`);
      await bootRefresh();
    } catch (err) {
      $("#add-user-error").textContent = err.message;
      $("#add-user-error").hidden = false;
    } finally {
      btn.disabled = false;
    }
  });

  $("#btn-sync").addEventListener("click", async () => {
    await bootRefresh();
    toast("Synced with Speediance");
  });

  $("#btn-new-workout-dash").addEventListener("click", () => {
    setKioskMode(false);
    state.builder = { templateId: null, name: "", exercises: [] };
    $("#builder-name").value = "";
    $("#btn-builder-delete").hidden = true;
    renderBuilderWorkspace();
    switchView("builder");
  });

  $("#btn-builder-reset").addEventListener("click", () => {
    state.builder = { templateId: null, name: "", exercises: [] };
    $("#builder-name").value = "";
    $("#builder-load-select").value = "";
    $("#btn-builder-delete").hidden = true;
    renderBuilderWorkspace();
  });

  $("#builder-load-select").addEventListener("change", (e) => {
    if (e.target.value) loadWorkoutIntoBuilder(e.target.value);
  });

  $("#builder-search").addEventListener("input", renderBuilderCatalog);
  $("#builder-cat-filter").addEventListener("change", renderBuilderCatalog);
  $("#lib-search").addEventListener("input", renderLibraryGrid);
  $("#lib-cat-filter").addEventListener("change", renderLibraryGrid);
  $("#lib-fav-only").addEventListener("change", renderLibraryGrid);

  async function refreshLibrary() {
    toast("Syncing exercise catalog from Speediance...");
    try {
      const res = await api(`api/exercises/refresh${userQuery()}`, { method: "POST" });
      toast(`Synced ${res.count} exercises!`);
      await loadExercises();
    } catch (err) {
      toast(`Library sync failed: ${err.message}`);
    }
  }
  $("#btn-refresh-library").addEventListener("click", refreshLibrary);
  $("#btn-sync-lib-builder").addEventListener("click", refreshLibrary);

  $("#btn-builder-save").addEventListener("click", async () => {
    const name = $("#builder-name").value.trim();
    if (!name) return toast("Please enter a workout name.");
    if (!state.builder.exercises.length) return toast("Add at least one exercise first.");
    try {
      if (state.builder.templateId) {
        await api(`api/workouts/${state.builder.templateId}${userQuery()}`, {
          method: "PUT",
          body: JSON.stringify({ name, exercises: state.builder.exercises }),
        });
        toast(`Updated "${name}" on Speediance!`);
      } else {
        await api(`api/workouts${userQuery()}`, {
          method: "POST",
          body: JSON.stringify({ name, exercises: state.builder.exercises }),
        });
        toast(`Created "${name}" on Speediance!`);
      }
      await loadDisplayOverview();
    } catch (err) {
      toast(`Save failed: ${err.message}`);
    }
  });

  const confirmDialog = $("#confirm-dialog");
  $("#btn-builder-delete").addEventListener("click", () => {
    if (!state.builder.templateId) return;
    $("#confirm-dialog-msg").textContent = `Delete "${$("#builder-name").value || "this workout"}" from your Speediance account?`;
    confirmDialog.showModal();
  });
  confirmDialog.addEventListener("close", async () => {
    const val = confirmDialog.returnValue;
    confirmDialog.returnValue = "";
    if (val !== "confirm" || !state.builder.templateId) return;
    try {
      await api(`api/workouts/${state.builder.templateId}${userQuery()}`, { method: "DELETE" });
      toast("Workout deleted");
      $("#btn-builder-reset").click();
      await loadDisplayOverview();
    } catch (err) {
      toast(`Delete failed: ${err.message}`);
    }
  });

  $("#btn-cal-prev").addEventListener("click", () => {
    const [y, m] = state.calendarMonth.split("-").map(Number);
    const d = new Date(y, m - 2, 1);
    state.calendarMonth = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
    loadCalendarOnly();
  });
  $("#btn-cal-next").addEventListener("click", () => {
    const [y, m] = state.calendarMonth.split("-").map(Number);
    const d = new Date(y, m, 1);
    state.calendarMonth = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
    loadCalendarOnly();
  });
  $("#btn-cal-today").addEventListener("click", () => {
    state.calendarMonth = new Date().toISOString().slice(0, 7);
    loadCalendarOnly();
  });
  $("#btn-schedule-cancel").addEventListener("click", () => $("#schedule-dialog").close());
  $("#schedule-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const code = $("#schedule-workout-select").value;
    if (!code || !state.pendingScheduleDate) return;
    try {
      await api(`api/calendar/schedule${userQuery()}`, {
        method: "POST",
        body: JSON.stringify({
          date: state.pendingScheduleDate,
          template_code: code,
          schedule: true,
        }),
      });
      $("#schedule-dialog").close();
      toast(`Scheduled workout on ${state.pendingScheduleDate}`);
      await loadDisplayOverview();
    } catch (err) {
      toast(`Schedule failed: ${err.message}`);
    }
  });

  $("#btn-session-close").addEventListener("click", () => $("#session-dialog").close());
  $("#history-range").addEventListener("change", loadHistory);

  $("#settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api(`api/settings${userQuery()}`, {
        method: "POST",
        body: JSON.stringify({
          name: $("#set-name").value,
          region: $("#set-region").value,
          unit: $("#set-unit").value,
          device_model: $("#set-model").value,
          device_type: parseInt($("#set-device-type").value, 10) || 1,
          client_type: $("#set-client-type").value,
          timezone: $("#set-timezone").value,
        }),
      });
      toast("Settings saved");
      await bootRefresh();
    } catch (err) {
      toast(`Settings error: ${err.message}`);
    }
  });

  $("#btn-probe-devices").addEventListener("click", async () => {
    const out = $("#probe-output");
    out.hidden = false;
    out.textContent = "Probing Speediance deviceType IDs 1..5...";
    try {
      const res = await api(`api/probe-devices${userQuery()}`);
      out.textContent = JSON.stringify(res.probes, null, 2);
    } catch (err) {
      out.textContent = `Probe failed: ${err.message}`;
    }
  });

  $("#btn-logout").addEventListener("click", async () => {
    await api(`api/logout${userQuery()}`, { method: "POST" });
    toast("Signed out");
    await bootRefresh();
  });

  async function bootRefresh() {
    await loadStatus();
    await loadDisplayOverview();
  }

  // Boot + wall-display clock + 5-minute auto refresh
  updateClock();
  setInterval(updateClock, 15000);
  if (params.get("mode") === "display") setKioskMode(true);
  setInterval(() => {
    if (state.status?.authenticated) loadDisplayOverview();
  }, 300000);

  bootRefresh().catch((err) => toast(`Startup error: ${err.message}`));
})();
