// Full-window radar: a slow sweep with phosphor afterglow; devices are dots whose
// distance from the centre follows signal strength.

const SWEEP_SECONDS = 12;
const TRAIL = Math.PI / 5;
const RSSI_NEAR = -40;
const RSSI_FAR = -95;

function css(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function hashAngle(fp) {
  let h = 2166136261;
  for (const ch of fp) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return ((h >>> 0) / 2 ** 32) * Math.PI * 2;
}

function rgba(hex, a) {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`;
}

export class Radar {
  constructor(canvas, onPick) {
    this.c = canvas;
    this.ctx = canvas.getContext("2d");
    this.onPick = onPick;
    this.devices = new Map(); // fp -> {fp, callsign, rssi, paired, connected, r, a, glow, shown}
    this.hover = null;
    this.reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.t0 = performance.now();
    this.running = false;
    this.resize();
    addEventListener("resize", () => this.resize());
    canvas.addEventListener("mousemove", (e) => this.move(e));
    canvas.addEventListener("mouseleave", () => { this.hover = null; });
    canvas.addEventListener("click", (e) => {
      const d = this.hit(e);
      if (d) this.onPick(d);
    });
  }

  resize() {
    const dpr = devicePixelRatio || 1;
    const { clientWidth: w, clientHeight: h } = this.c;
    this.c.width = Math.max(1, w * dpr);
    this.c.height = Math.max(1, h * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.w = w;
    this.h = h;
  }

  set(list) {
    const seen = new Set();
    for (const d of list) {
      seen.add(d.fp);
      const prev = this.devices.get(d.fp);
      const radius = d.rssi == null
        ? 0.86
        : 0.12 + 0.82 * Math.min(1, Math.max(0, (RSSI_NEAR - d.rssi) / (RSSI_NEAR - RSSI_FAR)));
      this.devices.set(d.fp, {
        ...d,
        a: prev ? prev.a : hashAngle(d.fp),
        r: radius,
        rDraw: prev ? prev.rDraw : radius,
        glow: prev ? prev.glow : 1,
        born: prev ? prev.born : performance.now(),
      });
    }
    for (const fp of [...this.devices.keys()]) if (!seen.has(fp)) this.devices.delete(fp);
  }

  start() {
    if (this.running) return;
    this.running = true;
    this.resize();
    const frame = (now) => {
      if (!this.running) return;
      this.draw(now);
      requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  }

  stop() { this.running = false; }

  geometry() {
    const cx = this.w / 2;
    const cy = this.h / 2;
    const R = Math.min(this.w, this.h) * 0.42;
    return { cx, cy, R };
  }

  pos(d) {
    const { cx, cy, R } = this.geometry();
    return [cx + Math.cos(d.a) * d.rDraw * R, cy + Math.sin(d.a) * d.rDraw * R];
  }

  hit(e) {
    const rect = this.c.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    let best = null;
    let bestDist = 22;
    for (const d of this.devices.values()) {
      const [dx, dy] = this.pos(d);
      const dist = Math.hypot(dx - x, dy - y);
      if (dist < bestDist) { best = d; bestDist = dist; }
    }
    return best;
  }

  move(e) {
    this.hover = this.hit(e);
    this.c.classList.toggle("pointing", !!this.hover);
  }

  draw(now) {
    const ctx = this.ctx;
    const { cx, cy, R } = this.geometry();
    const ink = css("--ink");
    const dim = css("--dim");
    const sodium = css("--sodium");
    const verd = css("--verdigris");
    ctx.clearRect(0, 0, this.w, this.h);

    // rings + crosshair, hairlines
    ctx.lineWidth = 1;
    ctx.strokeStyle = rgba(dim, 0.35);
    for (let i = 1; i <= 4; i++) {
      ctx.beginPath();
      ctx.arc(cx, cy, (R * i) / 4, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.strokeStyle = rgba(dim, 0.18);
    ctx.beginPath();
    ctx.moveTo(cx - R * 1.08, cy); ctx.lineTo(cx + R * 1.08, cy);
    ctx.moveTo(cx, cy - R * 1.08); ctx.lineTo(cx, cy + R * 1.08);
    ctx.stroke();

    // range labels on the rings
    ctx.font = "11px 'Departure Mono', monospace";
    ctx.fillStyle = rgba(dim, 0.6);
    ctx.fillText("near", cx + 6, cy - R / 4 + 14);
    ctx.fillText("far", cx + 6, cy - R + 14);

    // sweep
    const sweep = this.reduced ? -Math.PI / 2
      : (((now - this.t0) / 1000) / SWEEP_SECONDS) * Math.PI * 2 - Math.PI / 2;
    if (!this.reduced) {
      const steps = 36;
      for (let i = 0; i < steps; i++) {
        const a = sweep - (TRAIL * i) / steps;
        ctx.strokeStyle = rgba(sodium, 0.22 * (1 - i / steps) ** 2);
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.lineTo(cx + Math.cos(a) * R, cy + Math.sin(a) * R);
        ctx.stroke();
      }
      ctx.strokeStyle = rgba(sodium, 0.9);
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(cx + Math.cos(sweep) * R, cy + Math.sin(sweep) * R);
      ctx.stroke();
    }

    // centre: you
    ctx.fillStyle = sodium;
    ctx.fillRect(cx - 2, cy - 2, 4, 4);

    // devices
    const norm = (x) => ((x % (Math.PI * 2)) + Math.PI * 2) % (Math.PI * 2);
    for (const d of this.devices.values()) {
      d.rDraw += (d.r - d.rDraw) * 0.04; // needle settling toward the new reading
      const behind = norm(sweep - d.a);
      if (!this.reduced && behind < 0.05) d.glow = 1;
      else d.glow = Math.max(0.35, d.glow - 0.006);
      const fade = Math.min(1, (now - d.born) / 1200);
      const [x, y] = this.pos(d);
      const hot = this.hover === d;
      const colour = hot ? sodium : d.paired ? verd : ink;
      const alpha = (this.reduced ? 1 : d.glow) * fade;

      if (d.glow > 0.9 && !this.reduced) {
        ctx.strokeStyle = rgba(colour, (d.glow - 0.9) * 4 * fade);
        ctx.beginPath();
        ctx.arc(x, y, 10 + (1 - d.glow) * 120, 0, Math.PI * 2);
        ctx.stroke();
      }
      ctx.fillStyle = rgba(colour, alpha);
      ctx.beginPath();
      ctx.arc(x, y, d.connected ? 4 : 3, 0, Math.PI * 2);
      ctx.fill();
      if (d.paired && !d.connected) {
        ctx.strokeStyle = rgba(colour, alpha);
        ctx.beginPath();
        ctx.arc(x, y, 6, 0, Math.PI * 2);
        ctx.stroke();
      }

      // hairline label
      const right = Math.cos(d.a) >= 0;
      const lx = x + (right ? 28 : -28);
      const ly = y - 18;
      ctx.strokeStyle = rgba(hot ? sodium : dim, 0.7 * fade);
      ctx.beginPath();
      ctx.moveTo(x + (right ? 5 : -5), y - 3);
      ctx.lineTo(lx, ly);
      ctx.lineTo(lx + (right ? 8 : -8), ly);
      ctx.stroke();
      ctx.textAlign = right ? "left" : "right";
      ctx.fillStyle = rgba(hot ? sodium : ink, Math.max(0.55, alpha));
      const tx = lx + (right ? 12 : -12);
      ctx.fillText(d.callsign || d.fp.slice(0, 6), tx, ly + 4);
      ctx.fillStyle = rgba(dim, 0.9 * fade);
      const via = d.transports.join("+");
      const tag = d.rssi == null ? via : `${via} ${d.rssi}`;
      const label = hot ? (d.paired ? "open ↵" : "pair ↵") : tag + (d.paired ? " · paired" : "");
      ctx.fillText(label, tx, ly + 18);
      ctx.textAlign = "left";
    }
  }
}
