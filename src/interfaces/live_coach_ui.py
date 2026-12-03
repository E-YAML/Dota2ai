"""Lightweight, zero-dependency Second-Screen Live Coach UI served by FastAPI at /coach."""

from __future__ import annotations


def get_live_coach_html() -> str:
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Dota 2 AI — Live Coach</title>
  <style>
    :root {
      --bg: #0b0f17;
      --card: #131a26;
      --border: #232f45;
      --text: #e6edf7;
      --muted: #8b9bb4;
      --accent: #38bdf8;
      --good: #22c55e;
      --warn: #f59e0b;
      --crit: #ef4444;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      padding: 18px;
      background: var(--bg);
      color: var(--text);
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    }
    .container { max-width: 1080px; margin: 0 auto; display: grid; gap: 14px; }
    .topbar {
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
      gap: 10px; background: var(--card); border: 1px solid var(--border);
      border-radius: 12px; padding: 12px 16px;
    }
    .brand { font-weight: 700; font-size: 1.05rem; display: flex; align-items: center; gap: 10px; }
    .pill {
      font-size: 0.75rem; padding: 3px 9px; border-radius: 999px;
      background: #1e293b; color: var(--muted); border: 1px solid var(--border);
    }
    .pill.live { background: rgba(34, 197, 94, 0.15); color: var(--good); border-color: rgba(34, 197, 94, 0.4); }
    .controls { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
    button, a.btn {
      background: #1e293b; color: var(--text); border: 1px solid var(--border);
      border-radius: 8px; padding: 6px 12px; font-size: 0.82rem; cursor: pointer;
      text-decoration: none;
    }
    button:hover, a.btn:hover { border-color: var(--accent); }
    button.active { background: rgba(56, 189, 248, 0.18); border-color: var(--accent); color: var(--accent); }
    .grid { display: grid; grid-template-columns: 1.4fr 1fr; gap: 14px; }
    @media (max-width: 820px) { .grid { grid-template-columns: 1fr; } }
    .card {
      background: var(--card); border: 1px solid var(--border);
      border-radius: 12px; padding: 14px 16px;
    }
    .card h2 {
      margin: 0 0 10px 0; font-size: 0.88rem; text-transform: uppercase;
      letter-spacing: 0.06em; color: var(--muted);
    }
    .stats-row { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }
    .stat { background: #0f1520; border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; }
    .stat .label { font-size: 0.72rem; color: var(--muted); }
    .stat .val { font-size: 1.05rem; font-weight: 700; margin-top: 2px; }
    .suggestion {
      border-left: 4px solid var(--accent); background: #0f1520;
      border-radius: 8px; padding: 12px 14px; margin-bottom: 10px;
    }
    .suggestion.critical { border-left-color: var(--crit); background: rgba(239, 68, 68, 0.08); }
    .suggestion .title { font-weight: 700; font-size: 1.02rem; }
    .suggestion .reason { color: #cbd5e1; font-size: 0.9rem; margin-top: 4px; }
    .suggestion .meta { font-size: 0.75rem; color: var(--muted); margin-top: 6px; display: flex; gap: 10px; }
    .silent-box {
      padding: 18px; text-align: center; color: var(--muted);
      border: 1px dashed var(--border); border-radius: 8px;
    }
    .alerts-list { display: flex; flex-direction: column; gap: 6px; }
    .alert-item {
      font-size: 0.85rem; padding: 7px 10px; border-radius: 6px;
      background: rgba(245, 158, 11, 0.1); border: 1px solid rgba(245, 158, 11, 0.3); color: #fde68a;
    }
    .matchup-form { display: flex; gap: 8px; }
    .matchup-form input {
      flex: 1; background: #0f1520; color: var(--text); border: 1px solid var(--border);
      border-radius: 8px; padding: 7px 10px; font-size: 0.88rem;
    }
    .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
    .chip {
      font-size: 0.78rem; padding: 3px 9px; border-radius: 6px;
      background: #1e293b; border: 1px solid var(--border);
    }
  </style>
</head>
<body>
  <div class="container">
    <div class="topbar">
      <div class="brand">
        <span>Dota 2 AI Live Coach</span>
        <span id="conn-pill" class="pill">WAITING FOR GSI</span>
      </div>
      <div class="controls">
        <button id="tts-btn" type="button">Voice Callouts: OFF</button>
        <a class="btn" href="/gsi/config" download="gamestate_integration_dota2ai.cfg">Download GSI .cfg</a>
      </div>
    </div>

    <div class="card">
      <h2>Live Match State</h2>
      <div class="stats-row">
        <div class="stat"><div class="label">Hero &amp; Level</div><div id="st-hero" class="val">—</div></div>
        <div class="stat"><div class="label">Clock</div><div id="st-clock" class="val">00:00</div></div>
        <div class="stat"><div class="label">Gold / Net Worth</div><div id="st-gold" class="val">0g / 0g</div></div>
        <div class="stat"><div class="label">K / D / A</div><div id="st-kda" class="val">0 / 0 / 0</div></div>
      </div>
      <div id="st-items" class="chips"></div>
      <div id="st-zone" class="chips"></div>
    </div>

    <div class="card">
      <h2>Match Context (Mode / Role / Lane &amp; Enemy Lineup)</h2>
      <div style="display:flex; gap:8px; flex-wrap:wrap; margin-bottom:8px;">
        <select id="mode-select" style="background:#0f1520;color:var(--text);border:1px solid var(--border);border-radius:8px;padding:6px 10px;">
          <option value="all_pick">All Pick</option>
          <option value="turbo">Turbo</option>
        </select>
        <select id="role-select" style="background:#0f1520;color:var(--text);border:1px solid var(--border);border-radius:8px;padding:6px 10px;">
          <option value="">Role (Auto)</option>
          <option value="Pos 1 Carry">Pos 1 Carry</option>
          <option value="Pos 2 Mid">Pos 2 Mid</option>
          <option value="Pos 3 Offlane">Pos 3 Offlane</option>
          <option value="Pos 4 Soft Support">Pos 4 Soft Support</option>
          <option value="Pos 5 Hard Support">Pos 5 Hard Support</option>
        </select>
        <select id="lane-select" style="background:#0f1520;color:var(--text);border:1px solid var(--border);border-radius:8px;padding:6px 10px;">
          <option value="">Lane (Auto)</option>
          <option value="Safelane">Safelane</option>
          <option value="Mid">Mid</option>
          <option value="Offlane">Offlane</option>
        </select>
      </div>
      <form id="matchup-form" class="matchup-form">
        <input id="enemy-input" type="text" placeholder="e.g. Lion, Puck, Axe, Juggernaut, Crystal Maiden" />
        <button type="submit">Save Context</button>
      </form>
      <div id="enemy-chips" class="chips"></div>
    </div>

    <div class="grid">
      <div class="card">
        <h2>Live Decisions</h2>
        <div id="suggestions-box">
          <div class="silent-box">Intentional Silence — waiting for high-confidence match events.</div>
        </div>
      </div>
      <div class="card">
        <h2>Macro Timers &amp; Trust Calibration</h2>
        <div id="alerts-box" class="alerts-list">
          <div class="pill">No active timing alerts</div>
        </div>
        <div id="compliance-box" class="chips" style="margin-top: 12px;"></div>
      </div>
    </div>

    <div class="card">
      <h2>Post-Match OpenDota Review</h2>
      <form id="review-form" class="matchup-form">
        <input id="match-id-input" type="number" placeholder="Paste Dota 2 Match ID after game ends..." />
        <button type="submit">Review Match</button>
      </form>
      <div id="review-output" style="margin-top:10px;font-size:0.86rem;color:#cbd5e1;white-space:pre-wrap;"></div>
    </div>
  </div>

  <script>
    let ttsEnabled = false;
    const spokenIds = new Set();
    const spokenAlerts = new Map();
    const ttsBtn = document.getElementById("tts-btn");

    function speakText(text) {
      if (!("speechSynthesis" in window)) return;
      try {
        const utter = new SpeechSynthesisUtterance(text);
        utter.rate = 1.05;
        window.speechSynthesis.speak(utter);
      } catch (_) {}
    }

    ttsBtn.addEventListener("click", () => {
      if (!("speechSynthesis" in window)) {
        ttsBtn.textContent = "Voice Unsupported";
        return;
      }
      ttsEnabled = !ttsEnabled;
      ttsBtn.textContent = ttsEnabled ? "Voice Callouts: ON" : "Voice Callouts: OFF";
      ttsBtn.classList.toggle("active", ttsEnabled);
      window.speechSynthesis.cancel();
      if (ttsEnabled) {
        // Unlock mobile browser audio inside the user gesture
        speakText("Voice callouts enabled");
      }
    });

    function speakIfNeeded(suggestions, alerts) {
      if (!ttsEnabled || !("speechSynthesis" in window)) return;
      for (const s of suggestions || []) {
        if (spokenIds.has(s.id)) continue;
        spokenIds.add(s.id);
        speakText(s.title);
      }
      const now = Date.now();
      for (const a of alerts || []) {
        if (!/(Tormentor|Healing Lotus|Wisdom Rune|Power Rune|Buyback ready)/i.test(a)) continue;
        const key = a.slice(0, 20);
        const last = spokenAlerts.get(key) || 0;
        if (now - last > 90000) {
          spokenAlerts.set(key, now);
          speakText(a);
        }
      }
    }

    function renderPayload(data) {
      const st = data.state || {};
      const dec = data.decision || {};
      const pill = document.getElementById("conn-pill");
      if (st.active) {
        pill.textContent = "LIVE";
        pill.classList.add("live");
      } else {
        pill.textContent = "WAITING FOR GSI";
        pill.classList.remove("live");
      }

      document.getElementById("st-hero").textContent = st.hero_name ? `${st.hero_name} (Lv ${st.level})` : "—";
      document.getElementById("st-clock").textContent = `${st.clock_display || "00:00"} (${st.daytime ? "Day" : "Night"})`;
      document.getElementById("st-gold").textContent = `${st.gold || 0}g / ${st.net_worth || 0}g`;
      document.getElementById("st-kda").textContent = `${st.kills || 0} / ${st.deaths || 0} / ${st.assists || 0}`;

      const itemsEl = document.getElementById("st-items");
      itemsEl.innerHTML = (st.items || []).map(i => `<span class="chip">${i}</span>`).join("");

      const zoneEl = document.getElementById("st-zone");
      const zoneChips = [];
      if (st.map_zone) zoneChips.push(`<span class="chip">Zone: ${st.map_zone}${st.overextended ? " (Enemy Side)" : ""}</span>`);
      if (st.game_mode) zoneChips.push(`<span class="chip">Mode: ${st.game_mode}</span>`);
      if (st.role) zoneChips.push(`<span class="chip">${st.role}</span>`);
      if (st.lane) zoneChips.push(`<span class="chip">${st.lane}</span>`);
      zoneEl.innerHTML = zoneChips.join("");

      const enemyEl = document.getElementById("enemy-chips");
      enemyEl.innerHTML = (st.enemy_heroes || []).map(h => `<span class="chip">${h}</span>`).join("");

      const sugBox = document.getElementById("suggestions-box");
      const suggestions = dec.suggestions || [];
      if (!dec.silent && suggestions.length > 0) {
        sugBox.innerHTML = suggestions.map(s => `
          <div class="suggestion ${s.priority === "critical" ? "critical" : ""}">
            <div class="title">${s.title}</div>
            <div class="reason">${s.reason}</div>
            <div class="meta">
              <span>Category: ${s.category}</span>
              <span>Confidence: ${Math.round((s.confidence || 0) * 100)}%</span>
              <span>Trigger: ${s.trigger_event || "rule"}</span>
            </div>
          </div>
        `).join("");
        speakIfNeeded(suggestions, st.alerts || dec.active_alerts || []);
      } else {
        const reason = dec.silence_reason || "intentional_silence";
        sugBox.innerHTML = `<div class="silent-box">Intentional Silence (${reason})</div>`;
        speakIfNeeded([], st.alerts || dec.active_alerts || []);
      }

      const alertsBox = document.getElementById("alerts-box");
      const alerts = st.alerts || dec.active_alerts || [];
      alertsBox.innerHTML = alerts.length
        ? alerts.map(a => `<div class="alert-item">${a}</div>`).join("")
        : `<div class="pill">No active timing alerts</div>`;

      const comp = dec.compliance_stats || {};
      const rate = comp.compliance_rate !== null && comp.compliance_rate !== undefined
        ? `${Math.round(comp.compliance_rate * 100)}%` : "—";
      document.getElementById("compliance-box").innerHTML = `
        <span class="chip">Surfaced: ${comp.surfaced || 0}</span>
        <span class="chip">Suppressed: ${comp.suppressed || 0}</span>
        <span class="chip">Followed: ${comp.followed || 0}</span>
        <span class="chip">Ignored: ${comp.ignored || 0}</span>
        <span class="chip">Compliance: ${rate}</span>
      `;
    }

    document.getElementById("matchup-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const raw = document.getElementById("enemy-input").value || "";
      const heroes = raw.split(",").map(s => s.trim()).filter(Boolean).slice(0, 5);
      const role = document.getElementById("role-select").value;
      const lane = document.getElementById("lane-select").value;
      const game_mode = document.getElementById("mode-select").value;
      const payload = { role, lane, game_mode };
      if (heroes.length > 0) payload.enemy_heroes = heroes;
      const resp = await fetch("/gsi/matchup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (resp.ok) {
        const latest = await fetch("/gsi");
        const sugg = await fetch("/gsi/suggestions");
        if (latest.ok && sugg.ok) {
          renderPayload({ state: await latest.json(), decision: await sugg.json() });
        }
      }
    });

    document.getElementById("review-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const matchId = parseInt(document.getElementById("match-id-input").value || "0", 10);
      const out = document.getElementById("review-output");
      if (!matchId) return;
      out.textContent = "Fetching OpenDota replay data & coaching audit...";
      const resp = await fetch("/gsi/review", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ match_id: matchId }),
      });
      if (resp.ok) {
        const data = await resp.json();
        out.textContent = data.takeaway || data.match_evidence || JSON.stringify(data.coach_summary, null, 2);
      } else {
        out.textContent = "Failed to fetch match review.";
      }
    });

    const evtSource = new EventSource("/gsi/stream");
    evtSource.onmessage = (ev) => {
      try {
        renderPayload(JSON.parse(ev.data));
      } catch (_) {}
    };
  </script>
</body>
</html>
"""
