/**
 * Speediance Gym Display Card for Home Assistant Lovelace
 *
 * Wall-display / tablet card with touch-friendly User Selection, General Stats,
 * Muscle Fatigue readiness, and an interactive Monthly Training Calendar.
 *
 * Install:
 *   1. Copy to /config/www/speediance-gym-display-card.js
 *   2. Add Lovelace resource: /local/speediance-gym-display-card.js (module)
 *   3. Add `type: custom:speediance-gym-display-card` to your dashboard.
 */

class SpeedianceGymDisplayCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = null;
    this._hass = null;
    this._selectedIdx = 0;
    this._month = new Date().toISOString().slice(0, 7);
    this._eventsCache = {};
    this._loadingCalendar = false;
  }

  static getStubConfig() {
    return {
      title: "Speediance Gym Monster 3",
      users: [
        {
          name: "Alex",
          color: "#0284c7",
          prefix: "speediance_gym_monster_3_ultra",
        },
      ],
    };
  }

  setConfig(config) {
    if (!config || !Array.isArray(config.users) || config.users.length === 0) {
      throw new Error("Please define at least one user under `users:`");
    }
    this._config = {
      title: config.title || "Speediance Gym Display",
      users: config.users.map((u, idx) => ({
        name: u.name || `User ${idx + 1}`,
        color: u.color || ["#0284c7", "#7c3aed", "#059669", "#d97706"][idx % 4],
        prefix: u.prefix || "",
        entities: u.entities || {},
      })),
    };
    const saved = Number(localStorage.getItem("speediance_card_user_idx") || "0");
    this._selectedIdx = saved < this._config.users.length ? saved : 0;
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    this._render();
    if (first) {
      this._fetchCalendarEvents();
    }
  }

  getCardSize() {
    return 8;
  }

  _entityId(user, domain, suffix, overrideKey) {
    if (user.entities && user.entities[overrideKey]) {
      return user.entities[overrideKey];
    }
    if (!user.prefix) return "";
    return `${domain}.${user.prefix}_${suffix}`;
  }

  _stateObj(entityId) {
    if (!entityId || !this._hass) return null;
    return this._hass.states[entityId] || null;
  }

  _stateVal(entityId, fallback = "—") {
    const st = this._stateObj(entityId);
    if (!st || st.state === "unknown" || st.state === "unavailable") return fallback;
    return st.state;
  }

  _unit(entityId, fallback = "") {
    const st = this._stateObj(entityId);
    return st?.attributes?.unit_of_measurement || fallback;
  }

  _esc(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  _initials(name) {
    return (
      String(name || "U")
        .trim()
        .split(/\s+/)
        .slice(0, 2)
        .map((p) => p[0]?.toUpperCase() || "")
        .join("") || "U"
    );
  }

  async _fetchCalendarEvents(force = false) {
    if (!this._hass || !this._config) return;
    const user = this._config.users[this._selectedIdx];
    const calEntity = this._entityId(user, "calendar", "workouts", "calendar");
    if (!calEntity) return;

    const cacheKey = `${calEntity}:${this._month}`;
    if (!force && this._eventsCache[cacheKey]) {
      this._render();
      return;
    }

    const [year, month] = this._month.split("-").map(Number);
    const start = new Date(year, month - 1, 1).toISOString();
    const end = new Date(year, month, 1).toISOString();
    this._loadingCalendar = true;
    this._render();

    try {
      const events = await this._hass.callApi(
        "GET",
        `calendars/${encodeURIComponent(calEntity)}?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`
      );
      this._eventsCache[cacheKey] = Array.isArray(events) ? events : [];
    } catch {
      this._eventsCache[cacheKey] = [];
    } finally {
      this._loadingCalendar = false;
      this._render();
    }
  }

  _selectUser(idx) {
    if (idx === this._selectedIdx) return;
    this._selectedIdx = idx;
    localStorage.setItem("speediance_card_user_idx", String(idx));
    this._render();
    this._fetchCalendarEvents();
  }

  _shiftMonth(delta) {
    const [y, m] = this._month.split("-").map(Number);
    const d = new Date(y, m - 1 + delta, 1);
    this._month = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
    this._fetchCalendarEvents();
  }

  _triggerSync() {
    if (!this._hass || !this._config) return;
    const user = this._config.users[this._selectedIdx];
    const btnEntity = this._entityId(user, "button", "sync_now", "sync_button");
    if (btnEntity) {
      this._hass.callService("button", "press", { entity_id: btnEntity });
      setTimeout(() => this._fetchCalendarEvents(true), 2500);
    }
  }

  _buildCalendarHtml(calEntity) {
    const [year, month] = this._month.split("-").map(Number);
    const first = new Date(year, month - 1, 1);
    const startOffset = (first.getDay() + 6) % 7;
    const daysInMonth = new Date(year, month, 0).getDate();
    const todayStr = new Date().toISOString().slice(0, 10);

    const events = this._eventsCache[`${calEntity}:${this._month}`] || [];
    const byDay = {};
    for (const ev of events) {
      const ds = String(ev.start?.date || ev.start?.dateTime || "").slice(0, 10);
      if (!ds) continue;
      byDay[ds] = byDay[ds] || [];
      const summary = String(ev.summary || "Workout");
      const isDone = summary.startsWith("✓");
      byDay[ds].push({ summary, isDone });
    }

    let cells = "";
    for (let i = 0; i < startOffset; i++) {
      cells += '<div class="cal-cell is-empty"></div>';
    }
    for (let d = 1; d <= daysInMonth; d++) {
      const iso = `${year}-${String(month).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
      const list = byDay[iso] || [];
      const chips = list
        .slice(0, 2)
        .map(
          (item) =>
            `<span class="chip ${item.isDone ? "chip-done" : "chip-plan"}" title="${this._esc(item.summary)}">${this._esc(item.summary)}</span>`
        )
        .join("");
      cells += `<div class="cal-cell${iso === todayStr ? " is-today" : ""}">
        <span class="cal-num">${d}</span>
        ${chips}
      </div>`;
    }
    return cells;
  }

  _render() {
    if (!this._config) return;
    const user = this._config.users[this._selectedIdx];

    const streakId = this._entityId(user, "sensor", "workout_streak", "streak");
    const weekVolId = this._entityId(user, "sensor", "weekly_volume", "weekly_volume");
    const weekSessId = this._entityId(user, "sensor", "weekly_sessions", "weekly_sessions");
    const weekCalId = this._entityId(user, "sensor", "weekly_calories", "weekly_calories");
    const monthVolId = this._entityId(user, "sensor", "monthly_volume", "monthly_volume");
    const lastId = this._entityId(user, "sensor", "last_workout", "last_workout");
    const nextId = this._entityId(user, "sensor", "next_scheduled_workout", "next_scheduled");
    const fatigueId = this._entityId(user, "sensor", "peak_muscle_fatigue", "muscle_fatigue");
    const recId = this._entityId(user, "sensor", "recovery_score", "recovery_score");
    const sleepId = this._entityId(user, "sensor", "sleep_score", "sleep_score");
    const trainedId = this._entityId(user, "binary_sensor", "trained_today", "trained_today");
    const calId = this._entityId(user, "calendar", "workouts", "calendar");

    const trainedToday = this._stateVal(trainedId, "off") === "on";
    const lastObj = this._stateObj(lastId);
    const nextObj = this._stateObj(nextId);
    const fatigueObj = this._stateObj(fatigueId);
    const weightUnit = this._unit(weekVolId, "kg");

    const fatigueByPart = fatigueObj?.attributes?.by_part || {};
    const fatigueEntries = Object.entries(fatigueByPart)
      .sort((a, b) => Number(b[1]) - Number(a[1]))
      .slice(0, 5);

    const userPills = this._config.users
      .map(
        (u, idx) => `<button type="button" class="user-btn${idx === this._selectedIdx ? " is-active" : ""}" data-idx="${idx}">
          <span class="avatar" style="background:${this._esc(u.color)}">${this._esc(this._initials(u.name))}</span>
          <span>${this._esc(u.name)}</span>
        </button>`
      )
      .join("");

    const fatigueHtml = fatigueEntries.length
      ? fatigueEntries
          .map(([part, val]) => {
            const pct = Math.min(100, Math.round(Number(val) || 0));
            return `<div class="bar-row">
              <span>${this._esc(part)}</span>
              <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
              <strong>${Math.round(Number(val) || 0)}</strong>
            </div>`;
          })
          .join("")
      : '<div class="muted">No fatigue data reported</div>';

    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
          --bg: var(--ha-card-background, var(--card-background-color, #151d29));
          --surface-alt: var(--secondary-background-color, rgba(127, 140, 160, 0.12));
          --border: var(--divider-color, rgba(148, 163, 184, 0.25));
          --text: var(--primary-text-color, #f1f5f9);
          --muted: var(--secondary-text-color, #94a3b8);
          --accent: var(--primary-color, #03a9f4);
          --ok: #22c55e;
        }
        ha-card {
          padding: 16px;
          color: var(--text);
          background: var(--bg);
        }
        .header {
          display: flex;
          flex-wrap: wrap;
          align-items: center;
          justify-content: space-between;
          gap: 10px;
          margin-bottom: 14px;
        }
        .title {
          font-size: 1.1rem;
          font-weight: 800;
        }
        .users {
          display: flex;
          flex-wrap: wrap;
          gap: 8px;
          align-items: center;
        }
        .user-btn {
          display: inline-flex;
          align-items: center;
          gap: 8px;
          padding: 5px 12px 5px 6px;
          border-radius: 999px;
          border: 2px solid var(--border);
          background: var(--surface-alt);
          color: var(--text);
          font: inherit;
          font-weight: 700;
          cursor: pointer;
        }
        .user-btn.is-active {
          border-color: var(--accent);
          box-shadow: 0 0 0 1px var(--accent);
        }
        .avatar {
          width: 28px;
          height: 28px;
          border-radius: 50%;
          display: grid;
          place-items: center;
          color: #fff;
          font-size: 0.78rem;
          font-weight: 800;
        }
        .btn-sm {
          border: 1px solid var(--border);
          background: var(--surface-alt);
          color: var(--text);
          border-radius: 8px;
          padding: 5px 10px;
          font: inherit;
          font-size: 0.82rem;
          font-weight: 600;
          cursor: pointer;
        }
        .layout {
          display: grid;
          grid-template-columns: minmax(260px, 1fr) minmax(300px, 1.25fr);
          gap: 14px;
        }
        @media (max-width: 780px) {
          .layout { grid-template-columns: 1fr; }
        }
        .panel {
          background: var(--surface-alt);
          border: 1px solid var(--border);
          border-radius: 12px;
          padding: 12px;
        }
        .col {
          display: flex;
          flex-direction: column;
          gap: 12px;
        }
        .spotlight {
          border-left: 4px solid var(--accent);
        }
        .row-between {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
        }
        .label {
          font-size: 0.72rem;
          font-weight: 700;
          text-transform: uppercase;
          letter-spacing: 0.05em;
          color: var(--muted);
        }
        .big {
          font-size: 1.4rem;
          font-weight: 800;
          margin-top: 2px;
        }
        .muted {
          color: var(--muted);
          font-size: 0.8rem;
        }
        .badge {
          font-size: 0.72rem;
          font-weight: 700;
          padding: 2px 8px;
          border-radius: 999px;
          border: 1px solid var(--border);
        }
        .badge.done {
          color: var(--ok);
          border-color: var(--ok);
        }
        .kpis {
          display: grid;
          grid-template-columns: repeat(2, minmax(0, 1fr));
          gap: 10px;
        }
        .bar-row {
          display: grid;
          grid-template-columns: 90px 1fr 36px;
          align-items: center;
          gap: 8px;
          font-size: 0.8rem;
          margin-top: 6px;
        }
        .bar-track {
          height: 8px;
          border-radius: 999px;
          background: var(--border);
          overflow: hidden;
        }
        .bar-fill {
          height: 100%;
          background: var(--accent);
          border-radius: 999px;
        }
        .weekdays, .cal-grid {
          display: grid;
          grid-template-columns: repeat(7, minmax(0, 1fr));
          gap: 4px;
        }
        .weekdays {
          text-align: center;
          font-size: 0.72rem;
          font-weight: 700;
          color: var(--muted);
          margin: 8px 0 4px;
        }
        .cal-cell {
          min-height: 64px;
          padding: 4px;
          border-radius: 7px;
          border: 1px solid var(--border);
          background: var(--bg);
          display: flex;
          flex-direction: column;
          gap: 2px;
          overflow: hidden;
        }
        .cal-cell.is-empty { opacity: 0.25; }
        .cal-cell.is-today { border-color: var(--accent); box-shadow: inset 0 0 0 1px var(--accent); }
        .cal-num { font-size: 0.72rem; font-weight: 700; color: var(--muted); }
        .chip {
          font-size: 0.66rem;
          padding: 1px 4px;
          border-radius: 4px;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .chip-plan { background: color-mix(in srgb, var(--accent) 26%, transparent); }
        .chip-done { background: color-mix(in srgb, var(--ok) 26%, transparent); }
      </style>
      <ha-card>
        <div class="header">
          <div>
            <div class="title">${this._esc(this._config.title)}</div>
            <div class="muted">Active athlete: ${this._esc(user.name)}</div>
          </div>
          <div class="users">
            ${userPills}
            <button type="button" class="btn-sm" id="sync-btn">Sync</button>
          </div>
        </div>

        <div class="layout">
          <div class="col">
            <div class="panel spotlight">
              <div class="row-between">
                <span class="label">Next Scheduled Workout</span>
                <span class="badge ${trainedToday ? "done" : ""}">${trainedToday ? "Trained Today ✓" : "Ready"}</span>
              </div>
              <div class="big">${this._esc(this._stateVal(nextId, "None"))}</div>
              <div class="muted">${nextObj?.attributes?.date ? `Scheduled: ${this._esc(nextObj.attributes.date)}` : "No upcoming session scheduled"}</div>
            </div>

            <div class="kpis">
              <div class="panel">
                <div class="label">Streak</div>
                <div class="big">${this._esc(this._stateVal(streakId, "0"))} d</div>
                <div class="muted">Consecutive days</div>
              </div>
              <div class="panel">
                <div class="label">Weekly Volume</div>
                <div class="big">${this._esc(this._stateVal(weekVolId, "0"))} ${this._esc(weightUnit)}</div>
                <div class="muted">${this._esc(this._stateVal(weekSessId, "0"))} sessions</div>
              </div>
              <div class="panel">
                <div class="label">Weekly Calories</div>
                <div class="big">${this._esc(this._stateVal(weekCalId, "0"))} kcal</div>
                <div class="muted">Active burn</div>
              </div>
              <div class="panel">
                <div class="label">Monthly Volume</div>
                <div class="big">${this._esc(this._stateVal(monthVolId, "0"))} ${this._esc(weightUnit)}</div>
                <div class="muted">Current month</div>
              </div>
            </div>

            <div class="panel">
              <div class="label">Last Completed Workout</div>
              <div style="font-weight:700;margin-top:3px">${this._esc(this._stateVal(lastId, "None"))}</div>
              <div class="muted">
                ${lastObj?.attributes?.date ? `${this._esc(lastObj.attributes.date)} · ` : ""}
                ${lastObj?.attributes?.volume != null ? `${this._esc(lastObj.attributes.volume)} ${this._esc(weightUnit)} · ` : ""}
                ${lastObj?.attributes?.duration_min != null ? `${this._esc(lastObj.attributes.duration_min)} min` : ""}
              </div>
            </div>

            <div class="panel">
              <div class="row-between">
                <span class="label">Muscle Fatigue &amp; Recovery</span>
                <span class="muted">Rec ${this._esc(this._stateVal(recId, "—"))} · Sleep ${this._esc(this._stateVal(sleepId, "—"))}</span>
              </div>
              ${fatigueHtml}
            </div>
          </div>

          <div class="panel">
            <div class="row-between">
              <div>
                <div class="label">Training Calendar</div>
                <strong>${this._esc(this._month)}${this._loadingCalendar ? " · Loading…" : ""}</strong>
              </div>
              <div class="users">
                <button type="button" class="btn-sm" id="cal-prev">&larr;</button>
                <button type="button" class="btn-sm" id="cal-today">Today</button>
                <button type="button" class="btn-sm" id="cal-next">&rarr;</button>
              </div>
            </div>
            <div class="weekdays">
              <span>Mon</span><span>Tue</span><span>Wed</span><span>Thu</span><span>Fri</span><span>Sat</span><span>Sun</span>
            </div>
            <div class="cal-grid">${this._buildCalendarHtml(calId)}</div>
          </div>
        </div>
      </ha-card>
    `;

    for (const btn of this.shadowRoot.querySelectorAll(".user-btn")) {
      btn.addEventListener("click", () => this._selectUser(Number(btn.dataset.idx)));
    }
    this.shadowRoot.querySelector("#sync-btn")?.addEventListener("click", () => this._triggerSync());
    this.shadowRoot.querySelector("#cal-prev")?.addEventListener("click", () => this._shiftMonth(-1));
    this.shadowRoot.querySelector("#cal-next")?.addEventListener("click", () => this._shiftMonth(1));
    this.shadowRoot.querySelector("#cal-today")?.addEventListener("click", () => {
      this._month = new Date().toISOString().slice(0, 7);
      this._fetchCalendarEvents();
    });
  }
}

if (!customElements.get("speediance-gym-display-card")) {
  customElements.define("speediance-gym-display-card", SpeedianceGymDisplayCard);
}

window.customCards = window.customCards || [];
window.customCards.push({
  type: "speediance-gym-display-card",
  name: "Speediance Gym Display Card",
  description: "Multi-user Speediance Gym Monster wall display with user switcher, stats, and calendar.",
});
