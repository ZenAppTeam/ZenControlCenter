/** Small canvas widgets: a radial gauge (temp/clock dials) and a rolling sparkline. */

class RadialGauge {
  constructor(canvas, opts) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.min = opts.min;
    this.max = opts.max;
    this.label = opts.label || '';
    this.unit = opts.unit || '';
    this.thresholds = opts.thresholds || null; // {warn, bad} in data units
    this.value = opts.value ?? null;
    this.accent = opts.accent || '#22d3ee';
    this.draw();
  }

  setValue(value) {
    this.value = value;
    this.draw();
  }

  _colorFor(value) {
    if (value == null || !this.thresholds) return this.accent;
    if (value >= this.thresholds.bad) return '#ff5a5a';
    if (value >= this.thresholds.warn) return '#f0a83a';
    return this.accent;
  }

  draw() {
    const ctx = this.ctx;
    const w = this.canvas.width, h = this.canvas.height;
    const cx = w / 2, cy = h / 2 + 2;
    const r = Math.min(w, h) / 2 - 22;
    const startAngle = Math.PI * 0.75;
    const endAngle = Math.PI * 2.25;
    const totalAngle = endAngle - startAngle;
    ctx.clearRect(0, 0, w, h);

    const frac = this.value == null ? 0 : Math.max(0, Math.min(1, (this.value - this.min) / (this.max - this.min)));
    const color = this._colorFor(this.value);

    // Soft ambient glow behind the whole dial when a value is present —
    // this is the "bloom" that reads as premium/instrument-panel rather
    // than flat/utilitarian.
    if (this.value != null) {
      const glow = ctx.createRadialGradient(cx, cy, r * 0.2, cx, cy, r * 1.35);
      glow.addColorStop(0, color + '26');
      glow.addColorStop(1, color + '00');
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(cx, cy, r * 1.35, 0, Math.PI * 2);
      ctx.fill();
    }

    // Tick marks around the sweep — major ticks every 4th, minor between.
    const tickCount = 24;
    for (let i = 0; i <= tickCount; i++) {
      const a = startAngle + (i / tickCount) * totalAngle;
      const isMajor = i % 4 === 0;
      const rOuter = r + 10;
      const rInner = isMajor ? r + 2 : r + 5;
      const x1 = cx + Math.cos(a) * rInner, y1 = cy + Math.sin(a) * rInner;
      const x2 = cx + Math.cos(a) * rOuter, y2 = cy + Math.sin(a) * rOuter;
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.strokeStyle = isMajor ? 'rgba(255,255,255,0.28)' : 'rgba(255,255,255,0.12)';
      ctx.lineWidth = isMajor ? 1.5 : 1;
      ctx.stroke();
    }

    // Thin outer decorative ring, full circle — gives the dial a housed,
    // instrument-cluster edge instead of the arc floating on its own.
    ctx.beginPath();
    ctx.arc(cx, cy, r + 15, 0, Math.PI * 2);
    ctx.strokeStyle = 'rgba(255,255,255,0.07)';
    ctx.lineWidth = 1;
    ctx.stroke();

    // track
    ctx.beginPath();
    ctx.arc(cx, cy, r, startAngle, endAngle);
    ctx.strokeStyle = 'rgba(255,255,255,0.08)';
    ctx.lineWidth = 12;
    ctx.lineCap = 'round';
    ctx.stroke();

    if (this.value != null) {
      ctx.beginPath();
      ctx.arc(cx, cy, r, startAngle, startAngle + frac * totalAngle);
      ctx.strokeStyle = color;
      ctx.lineWidth = 12;
      ctx.lineCap = 'round';
      ctx.shadowColor = color;
      ctx.shadowBlur = 18;
      ctx.stroke();
      ctx.shadowBlur = 0;

      // Marker dot at the live end of the progress arc — a small bright
      // "needle tip" that makes the current position read at a glance.
      if (frac > 0.02) {
        const endA = startAngle + frac * totalAngle;
        const mx = cx + Math.cos(endA) * r, my = cy + Math.sin(endA) * r;
        ctx.beginPath();
        ctx.arc(mx, my, 5.5, 0, Math.PI * 2);
        ctx.fillStyle = '#ffffff';
        ctx.shadowColor = color;
        ctx.shadowBlur = 12;
        ctx.fill();
        ctx.shadowBlur = 0;
      }
    }

    // value
    ctx.textAlign = 'center';
    ctx.fillStyle = '#f4f6f8';
    ctx.font = '700 32px ui-monospace, "SF Mono", Consolas, monospace';
    ctx.fillText(this.value == null ? '—' : Math.round(this.value), cx, cy + 3);

    // unit
    ctx.font = '600 11px sans-serif';
    ctx.fillStyle = '#8b93a3';
    ctx.fillText(this.unit.toUpperCase(), cx, cy + 24);

    // label, bottom of dial, tinted with the gauge's own accent
    ctx.font = '700 11px sans-serif';
    ctx.fillStyle = color;
    ctx.fillText(_spaceOut(this.label.toUpperCase()), cx, cy + r - 4);
  }
}

// Canvas fillText doesn't reliably support letter-spacing across engines —
// insert thin spaces manually for a more "instrument label" look on the
// gauge captions.
function _spaceOut(text) {
  return text.split('').join('\u200a\u200a');
}

class Sparkline {
  constructor(canvas, opts) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.max = opts.max || 100;
    this.min = opts.min || 0;
    this.accent = opts.accent || '#22d3ee';
    this.points = [];
    this.capacity = opts.capacity || 60;
  }

  push(value) {
    this.points.push(value);
    if (this.points.length > this.capacity) this.points.shift();
    this.draw();
  }

  draw() {
    const ctx = this.ctx;
    const w = this.canvas.width, h = this.canvas.height;
    ctx.clearRect(0, 0, w, h);

    // Faint horizontal gridlines — reads as a real graph, not a bare shape.
    ctx.strokeStyle = 'rgba(255,255,255,0.05)';
    ctx.lineWidth = 1;
    for (let i = 1; i < 3; i++) {
      const y = (h / 3) * i;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }

    if (this.points.length < 2) return;

    const step = w / (this.capacity - 1);
    // Clamp to the canvas bounds — without this, a value at or above `max`
    // computes a negative y (above the visible canvas) and the line simply
    // vanishes rather than pinning to the top edge. Confirmed on real
    // hardware: GPU clock estimate reaching its configured ceiling made the
    // whole sparkline go blank until the value dropped back under it.
    // RadialGauge already clamps its own fraction the same way; Sparkline
    // never did.
    const scaleY = v => Math.max(1, Math.min(h - 1, h - ((v - this.min) / (this.max - this.min)) * h));

    ctx.beginPath();
    this.points.forEach((v, i) => {
      const x = w - (this.points.length - 1 - i) * step;
      const y = v == null ? h : scaleY(v);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, this.accent + '88');
    grad.addColorStop(0.6, this.accent + '30');
    grad.addColorStop(1, this.accent + '00');
    ctx.lineTo(w, h);
    ctx.lineTo(w - (this.points.length - 1) * step, h);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    ctx.beginPath();
    this.points.forEach((v, i) => {
      const x = w - (this.points.length - 1 - i) * step;
      const y = v == null ? h : scaleY(v);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = this.accent;
    ctx.lineWidth = 2;
    ctx.shadowColor = this.accent;
    ctx.shadowBlur = 6;
    ctx.stroke();
    ctx.shadowBlur = 0;

    // Bright dot at the current (rightmost) reading.
    const lastV = this.points[this.points.length - 1];
    if (lastV != null) {
      ctx.beginPath();
      ctx.arc(w - 1, scaleY(lastV), 3, 0, Math.PI * 2);
      ctx.fillStyle = '#ffffff';
      ctx.shadowColor = this.accent;
      ctx.shadowBlur = 8;
      ctx.fill();
      ctx.shadowBlur = 0;
    }
  }
}
