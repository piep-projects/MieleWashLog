/* Miele Wash Log card (FDS §9). Data via WebSocket service calls (FDS WP-70). */
const DOMAIN = "miele_wash_log";
const SECTIONS = ["running", "summary", "recent", "programs"];

const I18N = {
  en: {
    running: "Running", since: "since", left: "left", so_far: "so far", cycle_no: "cycle no.", rpm: "rpm", today_word: "today",
    summary: "Consumption", today: "Today", month: "Month", year: "Year", previous_year: "Last year",
    cycles: "Cycles", energy: "Energy", water: "Water", runtime: "Runtime",
    recent: "Recent cycles", programs: "Per program · this year",
    program: "Program", count: "Count", avg_kwh: "Ø kWh", avg_l: "Ø L", avg_dur: "Ø time",
    incomplete: "incomplete", not_counted: "not counted", failure: "fault",
    none: "No cycles logged yet.", error: "Could not load data", last: "last cycle",
    not_configured: "No washing machine configured in Miele Wash Log.",
    choose_entry: "Several washing machines: set entry_id in the card configuration.",
  },
  de: {
    running: "Läuft", since: "seit", left: "noch", so_far: "bisher", cycle_no: "Waschgang Nr.", rpm: "U/min", today_word: "heute",
    summary: "Verbrauch", today: "Heute", month: "Monat", year: "Jahr", previous_year: "Vorjahr",
    cycles: "Waschgänge", energy: "Energie", water: "Wasser", runtime: "Laufzeit",
    recent: "Letzte Waschgänge", programs: "Je Programm · dieses Jahr",
    program: "Programm", count: "Anzahl", avg_kwh: "Ø kWh", avg_l: "Ø L", avg_dur: "Ø Dauer",
    incomplete: "unvollständig", not_counted: "zählt nicht mit", failure: "Störung",
    none: "Noch keine Waschgänge protokolliert.", error: "Daten konnten nicht geladen werden", last: "letzter Waschgang",
    not_configured: "In Miele Wash Log ist keine Waschmaschine eingerichtet.",
    choose_entry: "Mehrere Waschmaschinen: entry_id in der Kartenkonfiguration angeben.",
  },
};

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

class MieleWashLogCard extends HTMLElement {
  setConfig(config) {
    this._config = {
      sections: SECTIONS,
      recent_limit: 5,
      ...config,
    };
    this._data = null;
    this._error = null;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
  }

  static getStubConfig() {
    return { sections: SECTIONS, recent_limit: 5 };
  }

  getCardSize() {
    return 8;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    const statusId = this._data?.entities?.status;
    const st = statusId ? hass.states[statusId] : null;
    const key = st ? `${st.state}|${st.last_changed}` : null;
    if (first || (key && key !== this._statusKey)) {
      this._statusKey = key;
      this._load();
    } else {
      this._render();
    }
  }

  connectedCallback() {
    this._timer = setInterval(() => this._load(), 5 * 60 * 1000);
  }

  disconnectedCallback() {
    clearInterval(this._timer);
  }

  _t(key) {
    const lang = (this._hass?.locale?.language || this._hass?.language || "en").split("-")[0];
    return (I18N[lang] || I18N.en)[key] ?? I18N.en[key] ?? key;
  }

  _lang() {
    return this._hass?.locale?.language || this._hass?.language || "en";
  }

  async _call(service, data = {}) {
    const res = await this._hass.connection.sendMessagePromise({
      type: "call_service",
      domain: DOMAIN,
      service,
      service_data: data,
      return_response: true,
    });
    return res?.response ?? res;
  }

  async _load() {
    if (!this._hass || this._loading) return;
    this._loading = true;
    try {
      const base = this._config.entry_id ? { entry_id: this._config.entry_id } : {};
      if (!base.entry_id) {
        const entries = (await this._call("get_entries")).entries || [];
        if (entries.length === 0) throw new Error(this._t("not_configured"));
        if (entries.length > 1) throw new Error(this._t("choose_entry"));
      }
      const [summary, recent, programs] = await Promise.all([
        this._call("get_summary", base),
        this._call("get_recent", { ...base, limit: this._config.recent_limit + 1 }), // +1: a running cycle is not listed
        this._call("get_by_program", base),
      ]);
      this._data = { ...summary, washes: recent.washes, programs: programs.programs };
      this._error = null;
      const st = this._hass.states[this._data.entities?.status];
      this._statusKey = st ? `${st.state}|${st.last_changed}` : null;
    } catch (err) {
      this._error = err?.message || String(err);
    } finally {
      this._loading = false;
      this._render();
    }
  }

  // --- formatting ---------------------------------------------------------

  _num(v, digits) {
    if (v === null || v === undefined) return "–";
    return Number(v).toLocaleString(this._lang(), { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }

  _dur(seconds) {
    if (seconds === null || seconds === undefined) return "–";
    const m = Math.round(seconds / 60);
    return `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")} h`;
  }

  _time(iso) {
    return new Date(iso).toLocaleTimeString(this._lang(), { hour: "2-digit", minute: "2-digit" });
  }

  _when(iso) {
    const d = new Date(iso);
    const lang = this._lang();
    const day = d.toLocaleDateString(lang, { weekday: "short", day: "2-digit", month: "2-digit" });
    const time = d.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" });
    return `${day} ${time}`;
  }

  // Translated Miele state, e.g. program "cottons" -> "Baumwolle" (falls back to the raw value).
  _state(role, value) {
    if (value === null || value === undefined) return "";
    const id = this._data?.entities?.[role];
    const st = id ? this._hass.states[id] : null;
    if (st && typeof this._hass.formatEntityState === "function") {
      try {
        return this._hass.formatEntityState(st, value);
      } catch (e) { /* fall through */ }
    }
    return String(value).replace(/_/g, " ");
  }

  _entityValue(role) {
    const id = this._data?.entities?.[role];
    const st = id ? this._hass.states[id] : null;
    if (!st || st.state === "unknown" || st.state === "unavailable") return null;
    return st;
  }

  _settings(w) {
    const parts = [this._state("program", w.program)];
    if (w.target_temp_c !== null && w.target_temp_c !== undefined) parts.push(`${this._num(w.target_temp_c, 0)} °C`);
    if (w.spin_speed_rpm) parts.push(this._num(w.spin_speed_rpm, 0));
    return parts.filter(Boolean).join(" · ");
  }

  // --- sections -----------------------------------------------------------

  _running() {
    const st = this._entityValue("status");
    if (!st || st.state !== "in_use") return "";
    const fmt = (role, digits, unit) => {
      const s = this._entityValue(role);
      return s ? `${this._num(s.state, digits)} ${unit}` : "–";
    };
    const prog = this._entityValue("program");
    const temp = this._entityValue("target_temp_c");
    const spin = this._entityValue("spin_speed_rpm");
    const head = [prog ? this._state("program", prog.state) : "", temp ? `${this._num(temp.state, 0)} °C` : "", spin ? `${this._num(spin.state, 0)} ${this._t("rpm")}` : ""]
      .filter(Boolean).join(" · ");
    const rem = this._entityValue("remaining_min");
    const phase = this._entityValue("phase");
    // Progress = elapsed / (elapsed + remaining); omitted unless both are numbers (FDS WP-85).
    const ela = this._entityValue("elapsed_min");
    const e = ela ? Number(ela.state) : NaN;
    const r = rem ? Number(rem.state) : NaN;
    const pct = Number.isFinite(e) && Number.isFinite(r) && e + r > 0 ? Math.round((100 * e) / (e + r)) : null;
    const bar = pct === null ? "" : `<div class="progress"><div style="width:${pct}%"></div></div>`;
    return `<div class="run">
      <div class="row"><b>${esc(head || this._t("running"))}</b><span>${rem ? `${esc(this._t("left"))} ${this._num(rem.state, 0)} min` : ""}</span></div>${bar}
      <div class="row muted"><span>${phase ? esc(this._state("phase", phase.state)) : ""}</span>
      <span>${esc(this._t("so_far"))} ${fmt("energy", 1, "kWh")} · ${fmt("water", 1, "L")}</span></div>
    </div>`;
  }

  _summary() {
    const s = this._data.summary;
    const cols = ["today", "month", "year", "previous_year"];
    const row = (label, fn) => `<tr><td>${esc(this._t(label))}</td>${cols.map((c) => `<td>${fn(s[c])}</td>`).join("")}</tr>`;
    return `<h3>${esc(this._t("summary"))}</h3><table>
      <thead><tr><th></th>${cols.map((c) => `<th>${esc(this._t(c))}</th>`).join("")}</tr></thead>
      <tbody>
        ${row("cycles", (p) => (p.count ? this._num(p.count, 0) : "–"))}
        ${row("energy", (p) => (p.count ? `${this._num(p.energy_kwh, 1)} kWh` : "–"))}
        ${row("water", (p) => (p.count ? `${this._num(p.water_l, 0)} L` : "–"))}
        ${row("runtime", (p) => (p.count ? this._dur(p.duration_s) : "–"))}
      </tbody></table>`;
  }

  _recent() {
    const washes = (this._data.washes || []).filter((w) => w.status !== "running").slice(0, this._config.recent_limit);
    if (!washes.length) return `<h3>${esc(this._t("recent"))}</h3><div class="empty">${esc(this._t("none"))}</div>`;
    const rows = washes.map((w) => {
      const inc = w.status === "incomplete";
      const badge = inc ? ` <span class="badge">${esc(this._t("incomplete"))}</span>` : "";
      const fail = w.failure ? ` <span class="badge">${esc(this._t("failure"))}</span>` : "";
      const right = inc
        ? `<td>–</td><td>–</td>`
        : `<td>${this._dur(w.duration_s)}</td><td>${this._num(w.energy_kwh, 1)} kWh · ${this._num(w.water_l, 1)} L</td>`;
      const sub = esc(this._settings(w)) + (inc ? ` · ${esc(this._t("not_counted"))}` : "");
      return `<tr class="${inc ? "dim" : ""}"><td>${esc(this._when(w.start_time))}${badge}${fail}<div class="small">${sub}</div></td>${right}</tr>`;
    });
    return `<h3>${esc(this._t("recent"))}</h3><table class="list"><tbody>${rows.join("")}</tbody></table>`;
  }

  _programs() {
    const progs = this._data.programs || [];
    if (!progs.length) return "";
    return `<h3>${esc(this._t("programs"))}</h3><table>
      <thead><tr><th>${esc(this._t("program"))}</th><th>${esc(this._t("count"))}</th><th>${esc(this._t("avg_kwh"))}</th><th>${esc(this._t("avg_l"))}</th><th>${esc(this._t("avg_dur"))}</th></tr></thead>
      <tbody>${progs.map((p) => `<tr><td>${esc(this._state("program", p.program) || "–")}</td><td>${this._num(p.count, 0)}</td><td>${this._num(p.avg_energy_kwh, 2)}</td><td>${this._num(p.avg_water_l, 0)}</td><td>${this._dur(p.avg_duration_s)}</td></tr>`).join("")}</tbody></table>`;
  }

  _subtitle() {
    const st = this._entityValue("status");
    if (!st) return "";
    const state = this._hass.formatEntityState ? this._hass.formatEntityState(st) : st.state;
    if (st.state === "in_use") {
      const run = (this._data.washes || []).find((w) => w.status === "running");
      if (!run) return state;
      const no = this._data.records ? ` · ${this._t("cycle_no")} ${this._num(this._data.records, 0)}` : "";
      return `${state} · ${this._t("since")} ${this._time(run.start_time)}${no}`;
    }
    const last = (this._data.washes || []).find((w) => w.status === "finished");
    if (!last) return state;
    const start = new Date(last.start_time);
    const day = start.toDateString() === new Date().toDateString()
      ? this._t("today_word")
      : start.toLocaleDateString(this._lang(), { weekday: "short", day: "2-digit", month: "2-digit" });
    const end = last.end_time ? `–${this._time(last.end_time)}` : "";
    const prog = this._state("program", last.program);
    return `${state} · ${this._t("last")} ${day} ${this._time(last.start_time)}${end}${prog ? ` (${prog})` : ""}`;
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    let body;
    if (this._error) {
      body = `<div class="empty">${esc(this._error)}</div>`;
    } else if (!this._data || !this._hass) {
      body = `<div class="empty">…</div>`;
    } else {
      const parts = { running: () => this._running(), summary: () => this._summary(), recent: () => this._recent(), programs: () => this._programs() };
      body = (this._config.sections || SECTIONS).filter((s) => parts[s]).map((s) => parts[s]()).join("");
    }
    const title = this._config.title || this._data?.title || "Miele Wash Log";
    this.shadowRoot.innerHTML = `<style>${MieleWashLogCard.css}</style><ha-card>
      <div class="head"><ha-icon class="${this._entityValue("status")?.state === "in_use" ? "" : "off"}" icon="mdi:washing-machine"></ha-icon><div><div class="title">${esc(title)}</div>
      <div class="sub">${this._data && this._hass ? esc(this._subtitle()) : ""}</div></div></div>${body}</ha-card>`;
  }
}

MieleWashLogCard.css = `
  ha-card { overflow: hidden; padding-bottom: 8px; }
  .head { display: flex; align-items: center; gap: 12px; padding: 16px 16px 12px; }
  .head ha-icon { color: var(--state-icon-color, var(--primary-color)); }
  .head ha-icon.off { color: var(--disabled-text-color, var(--secondary-text-color)); }
  .progress { height: 4px; margin: 6px 0; border-radius: 2px; background: var(--divider-color); overflow: hidden; }
  .progress div { height: 100%; background: var(--primary-color); }
  .title { font-size: 17px; font-weight: 500; }
  .sub, .muted, .small, td:first-child, th { color: var(--secondary-text-color); }
  .sub { font-size: 13px; }
  .run { margin: 0 16px 12px; padding: 10px 12px; border-radius: 8px; background: var(--secondary-background-color); }
  .run .row { display: flex; justify-content: space-between; gap: 8px; font-size: 13px; }
  h3 { margin: 0; padding: 12px 16px 6px; font-size: 12px; font-weight: 500; text-transform: uppercase;
       letter-spacing: .04em; color: var(--secondary-text-color); border-top: 1px solid var(--divider-color); }
  table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: 14px; }
  th, td { padding: 5px 16px; text-align: right; white-space: nowrap; }
  th { font-weight: 500; font-size: 12px; }
  th:first-child, td:first-child { text-align: left; }
  tbody tr + tr td { border-top: 1px solid var(--divider-color); }
  .list td { vertical-align: top; padding: 6px 16px; }
  .list td:first-child { color: var(--primary-text-color); white-space: normal; }
  .small { font-size: 12px; }
  .dim td { opacity: .55; }
  .badge { display: inline-block; font-size: 11px; padding: 0 6px; border-radius: 4px;
           background: var(--warning-color, #ffa600); color: var(--text-primary-color, #fff); }
  .empty { padding: 8px 16px 12px; color: var(--secondary-text-color); }
`;

if (!customElements.get("miele-wash-log-card")) {
  customElements.define("miele-wash-log-card", MieleWashLogCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "miele-wash-log-card",
    name: "Miele Wash Log",
    description: "Wash cycles and consumption of a Miele washing machine",
  });
}
