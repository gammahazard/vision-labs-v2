/**
 * services/dashboard/static/js/pages/radar.js
 *
 * Radar screen: live target dots over a polar grid. WebSocket data,
 * requestAnimationFrame render loop, per-target trails with coordinate
 * labels. Reconnects with backoff on close. Status pill driven by data
 * cadence (no frames for >5s → offline).
 */
(function () {
    'use strict';

    const MAX_RANGE_MM = 6500;             // visible radius (a touch past the 6m spec)
    const TRAIL_LENGTH = 30;               // ~3 sec of history at 10 Hz
    const STALE_OFFLINE_MS = 5000;         // no message for >5s → status flips offline
    const RATE_WINDOW_MS = 5000;           // sliding window for fps calculation
    const SLOT_COLORS = [
        'rgba(239, 68, 68, 0.95)',         // T0 red
        'rgba(59, 130, 246, 0.95)',        // T1 blue
        'rgba(245, 158, 11, 0.95)',        // T2 orange
    ];

    const canvas = document.getElementById('radarCanvas');
    const ctx = canvas.getContext('2d');
    const selectEl = document.getElementById('radarSelect');
    const statusPill = document.getElementById('statusPill');
    const statusText = document.getElementById('statusText');
    const ratePill = document.getElementById('ratePill');
    const emptyOverlay = document.getElementById('emptyOverlay');

    // Per-slot ring buffer of {x, y, speed} positions.
    let trails = [[], [], []];
    let lastMessageAt = 0;
    // Ring buffer of message arrival timestamps (ms) for live-rate calculation.
    let messageTimestamps = [];
    let ws = null;
    let backoff = 1000;
    let currentRadarId = null;

    // -----------------------------------------------------------------
    // Canvas sizing — keep crisp on HiDPI displays + recompute on resize
    // -----------------------------------------------------------------
    function resizeCanvas() {
        const rect = canvas.parentElement.getBoundingClientRect();
        const dpr = window.devicePixelRatio || 1;
        canvas.width = rect.width * dpr;
        canvas.height = rect.height * dpr;
        canvas.style.width = rect.width + 'px';
        canvas.style.height = rect.height + 'px';
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    window.addEventListener('resize', resizeCanvas);

    // -----------------------------------------------------------------
    // Coordinate transform: radar (x_mm, y_mm) → canvas (px, py)
    // Origin at canvas center-bottom, +Y up, +X right.
    // -----------------------------------------------------------------
    function transform(x_mm, y_mm) {
        const w = canvas.width / (window.devicePixelRatio || 1);
        const h = canvas.height / (window.devicePixelRatio || 1);
        const scale = (Math.min(w, h) * 0.95) / (2 * MAX_RANGE_MM);
        return {
            px: w / 2 + x_mm * scale,
            py: h - 20 - y_mm * scale,
        };
    }

    // -----------------------------------------------------------------
    // Polar grid: concentric range rings + forward FOV cone + radar dot
    // -----------------------------------------------------------------
    function drawGrid() {
        const w = canvas.width / (window.devicePixelRatio || 1);
        const h = canvas.height / (window.devicePixelRatio || 1);
        ctx.clearRect(0, 0, w, h);

        const origin = transform(0, 0);

        // Forward FOV cone (~120°, so ±60° from forward axis)
        ctx.fillStyle = 'rgba(34, 197, 94, 0.05)';
        ctx.strokeStyle = 'rgba(34, 197, 94, 0.12)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(origin.px, origin.py);
        const coneRadius = Math.min(w, h) * 0.95;
        ctx.lineTo(
            origin.px - coneRadius * Math.sin(Math.PI / 3),
            origin.py - coneRadius * Math.cos(Math.PI / 3)
        );
        ctx.arc(origin.px, origin.py, coneRadius, -Math.PI / 2 - Math.PI / 3, -Math.PI / 2 + Math.PI / 3);
        ctx.lineTo(origin.px, origin.py);
        ctx.fill();
        ctx.stroke();

        // Range rings at 1, 2, 4, 6 m
        ctx.strokeStyle = 'rgba(34, 197, 94, 0.25)';
        for (const mm of [1000, 2000, 4000, 6000]) {
            const edge = transform(0, mm);
            const radius = Math.abs(edge.py - origin.py);
            ctx.beginPath();
            ctx.arc(origin.px, origin.py, radius, Math.PI, 2 * Math.PI);
            ctx.stroke();
            ctx.fillStyle = 'rgba(34, 197, 94, 0.5)';
            ctx.font = '11px monospace';
            ctx.fillText(`${mm / 1000}m`, origin.px + 4, origin.py - radius + 12);
        }

        // Radar position dot at origin
        ctx.fillStyle = 'rgba(34, 197, 94, 0.9)';
        ctx.beginPath();
        ctx.arc(origin.px, origin.py, 4, 0, 2 * Math.PI);
        ctx.fill();
    }

    // -----------------------------------------------------------------
    // Targets — trails (older = fainter) + current dot + coord label
    // -----------------------------------------------------------------
    function drawTargets() {
        // On narrow viewports, drop the "T0:" prefix from labels to save
        // ~25 px of horizontal space per target (helps when targets are
        // close together on a phone screen).
        const narrow = window.innerWidth <= 700;
        let anyActive = false;
        for (let slot = 0; slot < 3; slot++) {
            const trail = trails[slot];
            if (!trail.length) continue;
            anyActive = true;

            // Trail (oldest first, fading)
            for (let i = 0; i < trail.length - 1; i++) {
                const alpha = ((i + 1) / trail.length) * 0.4;
                const p = transform(trail[i].x, trail[i].y);
                ctx.fillStyle = SLOT_COLORS[slot].replace('0.95', alpha.toFixed(2));
                ctx.beginPath();
                ctx.arc(p.px, p.py, 3, 0, 2 * Math.PI);
                ctx.fill();
            }

            // Current dot
            const cur = trail[trail.length - 1];
            const p = transform(cur.x, cur.y);
            ctx.fillStyle = SLOT_COLORS[slot];
            ctx.beginPath();
            ctx.arc(p.px, p.py, 6, 0, 2 * Math.PI);
            ctx.fill();
            ctx.strokeStyle = 'white';
            ctx.lineWidth = 1.5;
            ctx.stroke();

            // Coordinate label — full on desktop, condensed on narrow screens
            ctx.fillStyle = 'white';
            ctx.font = '11px monospace';
            const label = narrow ? `(${cur.x}, ${cur.y})` : `T${slot}: (${cur.x}, ${cur.y})`;
            ctx.fillText(label, p.px + 10, p.py - 2);
            ctx.fillStyle = 'rgba(255, 255, 255, 0.55)';
            ctx.font = '10px monospace';
            ctx.fillText(`${cur.speed} cm/s`, p.px + 10, p.py + 11);
        }
        emptyOverlay.classList.toggle('hidden', anyActive);
    }

    // -----------------------------------------------------------------
    // Render loop — independent of WS, runs at 60 fps
    // -----------------------------------------------------------------
    function render() {
        drawGrid();
        drawTargets();

        // Update status pill based on data cadence
        if (ws && ws.readyState === WebSocket.OPEN) {
            if (Date.now() - lastMessageAt < STALE_OFFLINE_MS) {
                setStatus('online', currentRadarId);
            } else {
                setStatus('offline', currentRadarId);
            }
        }
        updateRatePill();

        requestAnimationFrame(render);
    }

    function setStatus(kind, label) {
        statusPill.className = 'status-pill ' + kind;
        statusText.textContent = label ? `${kind} — ${label}` : kind;
    }

    // Compute frames/sec from the sliding-window timestamp buffer and color
    // the pill: green ≥8 Hz (healthy at 10 Hz native), amber 1-8 Hz
    // (degraded — usually WiFi or radar issue), red <1 Hz (broken).
    //
    // Effective-window guard: when the WS reconnects, the browser can deliver
    // a small backlog of TCP-buffered messages within 1-2 ms of each other.
    // Computing rate = (count - 1) / span gave nonsense numbers like 6900 Hz
    // in that case. Now we divide by the LARGER of (elapsed since oldest
    // timestamp) or 1 second — so the denominator never collapses to ~0.
    function updateRatePill() {
        if (!ratePill) return;
        const now = Date.now();
        // Trim stale timestamps so the pill drops to 0 when the WS goes silent.
        const cutoff = now - RATE_WINDOW_MS;
        while (messageTimestamps.length > 0 && messageTimestamps[0] < cutoff) {
            messageTimestamps.shift();
        }
        // Need at least 3 samples before the rate is meaningful — protects
        // against the reconnect-burst spike that artificially compresses
        // the first two timestamps into the same millisecond.
        if (messageTimestamps.length < 3) {
            ratePill.classList.add('hidden');
            return;
        }
        const elapsedSec = (now - messageTimestamps[0]) / 1000;
        const denomSec = Math.max(elapsedSec, 1);   // never less than 1s
        const rate = messageTimestamps.length / denomSec;
        const tier = rate >= 8 ? 'good' : (rate >= 1 ? 'degraded' : 'bad');
        ratePill.className = 'rate-pill ' + tier;
        ratePill.textContent = `${rate.toFixed(1)} Hz`;
    }

    // -----------------------------------------------------------------
    // WebSocket lifecycle
    // -----------------------------------------------------------------
    function connectWS(radarId) {
        currentRadarId = radarId;
        const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
        ws = new WebSocket(`${proto}//${location.host}/ws/radar?radar_id=${encodeURIComponent(radarId)}`);

        ws.onopen = () => {
            lastMessageAt = Date.now();
            backoff = 1000;
            // Clear stale rate-buffer on reconnect — old timestamps from
            // before the disconnect would otherwise mix with fresh ones
            // and skew the rate reading until they age out of the window.
            messageTimestamps = [];
            setStatus('online', radarId);
        };

        ws.onmessage = (event) => {
            const now = Date.now();
            lastMessageAt = now;
            // Track for live-rate display. Trim entries older than the window.
            messageTimestamps.push(now);
            const cutoff = now - RATE_WINDOW_MS;
            while (messageTimestamps.length > 0 && messageTimestamps[0] < cutoff) {
                messageTimestamps.shift();
            }
            let msg;
            try { msg = JSON.parse(event.data); } catch (e) { return; }
            const seen = new Set();
            for (const t of (msg.targets || [])) {
                seen.add(t.slot);
                const trail = trails[t.slot];
                trail.push({ x: t.x, y: t.y, speed: t.speed });
                if (trail.length > TRAIL_LENGTH) trail.shift();
            }
            // Drop trails for slots that went silent
            for (let s = 0; s < 3; s++) {
                if (!seen.has(s)) trails[s] = [];
            }
        };

        ws.onclose = (event) => {
            setStatus('disconnected', radarId);
            if (event.code === 4401) {
                location.href = '/login.html';
                return;
            }
            if (event.code === 4404) {
                statusText.textContent = 'radar not found — was it deleted?';
                return;
            }
            // network/server drop → reconnect with backoff
            setTimeout(() => connectWS(radarId), backoff);
            backoff = Math.min(backoff * 2, 30000);
        };

        ws.onerror = () => {
            try { ws.close(); } catch (e) { /* ignore */ }
        };
    }

    window.addEventListener('beforeunload', () => {
        try { if (ws) ws.close(1000); } catch (e) { /* ignore */ }
    });

    // -----------------------------------------------------------------
    // Dropdown setup — populated once on load
    // -----------------------------------------------------------------
    async function loadRadars() {
        try {
            const r = await fetch('/api/radars/');
            if (!r.ok) throw new Error('list radars failed');
            const radars = await r.json();
            if (radars.length === 0) {
                statusText.textContent = 'no radars registered';
                return;
            }
            for (const radar of radars) {
                const opt = document.createElement('option');
                opt.value = radar.id;
                opt.textContent = `${radar.name} (${radar.id})`;
                selectEl.appendChild(opt);
            }
            if (radars.length > 1) selectEl.classList.remove('hidden');

            const urlId = new URLSearchParams(location.search).get('radar_id');
            const startId = urlId || radars[0].id;
            selectEl.value = startId;
            selectEl.addEventListener('change', () => {
                trails = [[], [], []];
                messageTimestamps = [];
                if (ws) ws.close(1000);
                connectWS(selectEl.value);
            });
            connectWS(startId);
        } catch (e) {
            statusText.textContent = 'failed to load radars';
        }
    }

    // -----------------------------------------------------------------
    // Boot
    // -----------------------------------------------------------------
    resizeCanvas();
    render();
    loadRadars();
})();
