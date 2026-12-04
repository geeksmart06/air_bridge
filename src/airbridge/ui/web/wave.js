// A thin live-signal trace across the top of the chat. Flat and dim with no link;
// a slow, noisy carrier when linked; an orange pulse runs along it when you send.

function css(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

export class Wave {
  constructor(canvas) {
    this.c = canvas;
    this.ctx = canvas.getContext("2d");
    this.link = null; // "ble" | "lan" | "loopback" | null
    this.level = 0; // eased amplitude 0..1
    this.pulses = []; // start times
    this.reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.running = false;
    addEventListener("resize", () => this.resize());
  }

  resize() {
    const dpr = devicePixelRatio || 1;
    this.w = this.c.clientWidth;
    this.h = this.c.clientHeight;
    this.c.width = Math.max(1, this.w * dpr);
    this.c.height = Math.max(1, this.h * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  pulse() { this.pulses.push(performance.now()); }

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

  draw(now) {
    const { ctx, w, h } = this;
    const mid = h / 2;
    const target = this.link ? (this.link === "ble" ? 0.55 : 0.8) : 0;
    this.level += (target - this.level) * 0.03;
    ctx.clearRect(0, 0, w, h);

    const t = now / 1000;
    const amp = (h / 2 - 4) * this.level;
    const dim = css("--dim");
    const live = css("--verdigris");
    const sodium = css("--sodium");
    this.pulses = this.pulses.filter((p) => now - p < 1400);

    ctx.lineWidth = 1;
    ctx.strokeStyle = this.link ? live : dim;
    ctx.beginPath();
    for (let x = 0; x <= w; x += 2) {
      let y = 0;
      if (!this.reduced) {
        y = Math.sin(x * 0.045 + t * 1.7) * 0.5
          + Math.sin(x * 0.013 - t * 0.9) * 0.35
          + Math.sin(x * 0.11 + t * 3.1) * 0.15;
      }
      ctx.lineTo(x, mid + y * amp);
    }
    ctx.stroke();

    // send pulses: a bright bump travelling left to right, easing out
    for (const p of this.pulses) {
      const k = (now - p) / 1400;
      const ease = 1 - (1 - k) ** 3;
      const px = ease * w;
      ctx.strokeStyle = sodium;
      ctx.globalAlpha = 1 - k * 0.6;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      for (let x = Math.max(0, px - 60); x <= Math.min(w, px + 60); x += 1) {
        const g = Math.exp(-(((x - px) / 18) ** 2));
        ctx.lineTo(x, mid - g * (h / 2 - 3));
      }
      ctx.stroke();
      ctx.globalAlpha = 1;
      ctx.lineWidth = 1;
    }
  }
}
