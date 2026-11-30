/**
 * A small, dependency-free drag-point curve editor on <canvas>.
 * Used for both the GPU V/F curve (freq -> voltage) and fan curves
 * (temp -> percent). Coordinates are supplied/returned in data units;
 * the editor handles the pixel mapping.
 *
 * Safety features added after real-world feedback that a freeform
 * drag-anywhere chart makes it too easy to move a point much further than
 * intended, especially for something as consequential as GPU voltage:
 *   - xStep/yStep: dragging snaps to a fixed increment (e.g. 25MHz / 5mV)
 *     instead of raw pixel-precision, so a small mouse slip can't produce
 *     an oddly specific, unintended value.
 *   - onDrag(point, index): fires continuously while dragging (before the
 *     point is released) so the caller can show a live "you are about to
 *     set this to X" readout — separate from onChange, which fires on
 *     every edit including point add/remove.
 *   - referencePoints: an optional second curve drawn as a static dashed
 *     line (not interactive) so the person can see how far their edit has
 *     drifted from a known-safe baseline while they're dragging.
 */
class CurveEditor {
  /**
   * @param {HTMLCanvasElement} canvas
   * @param {Object} opts
   *   xMin, xMax, yMin, yMax: data-space bounds
   *   xLabel, yLabel: axis labels
   *   points: [[x, y], ...] initial points, sorted ascending by x
   *   xStep, yStep: snap increments (default 1 = no snapping)
   *   referencePoints: optional [[x, y], ...] drawn as a static dashed reference line
   *   onChange: callback(points) fired after any edit (add/remove/drag-release)
   *   onDrag: callback(point, index) fired continuously while dragging
   *   color: line/point color
   */
  constructor(canvas, opts) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.xMin = opts.xMin; this.xMax = opts.xMax;
    this.yMin = opts.yMin; this.yMax = opts.yMax;
    this.xLabel = opts.xLabel || 'x';
    this.yLabel = opts.yLabel || 'y';
    this.xStep = opts.xStep || 1;
    this.yStep = opts.yStep || 1;
    this.referencePoints = opts.referencePoints ? opts.referencePoints.map(p => [...p]) : null;
    this.points = (opts.points || []).map(p => [...p]);
    this.onChange = opts.onChange || (() => {});
    this.onDrag = opts.onDrag || (() => {});
    this.color = opts.color || '#22d3ee';
    this.dragging = -1;
    this.readOnly = opts.readOnly || false;
    this.pad = { l: 50, r: 20, t: 20, b: 36 };

    canvas.addEventListener('mousedown', e => this._onDown(e));
    canvas.addEventListener('mousemove', e => this._onMove(e));
    window.addEventListener('mouseup', () => {
      const wasDragging = this.dragging >= 0;
      this.dragging = -1;
      if (wasDragging) this._emit(); // finalize the drag: sort + redraw + notify (e.g. resync the points table)
    });
    canvas.addEventListener('contextmenu', e => this._onRightClick(e));
    this.draw();
  }

  setPoints(points) {
    this.points = points.map(p => [...p]);
    this.draw();
  }

  setReferencePoints(points) {
    this.referencePoints = points ? points.map(p => [...p]) : null;
    this.draw();
  }

  setReadOnly(readOnly) {
    this.readOnly = readOnly;
    this.canvas.style.cursor = readOnly ? 'default' : '';
  }

  _snap(value, step) {
    return Math.round(value / step) * step;
  }

  _toPx(x, y) {
    const w = this.canvas.width - this.pad.l - this.pad.r;
    const h = this.canvas.height - this.pad.t - this.pad.b;
    const px = this.pad.l + (x - this.xMin) / (this.xMax - this.xMin) * w;
    const py = this.pad.t + h - (y - this.yMin) / (this.yMax - this.yMin) * h;
    return [px, py];
  }

  _toData(px, py) {
    const w = this.canvas.width - this.pad.l - this.pad.r;
    const h = this.canvas.height - this.pad.t - this.pad.b;
    const x = this.xMin + (px - this.pad.l) / w * (this.xMax - this.xMin);
    const y = this.yMin + (this.pad.t + h - py) / h * (this.yMax - this.yMin);
    return [x, y];
  }

  _canvasPos(e) {
    const rect = this.canvas.getBoundingClientRect();
    const scaleX = this.canvas.width / rect.width;
    const scaleY = this.canvas.height / rect.height;
    return [(e.clientX - rect.left) * scaleX, (e.clientY - rect.top) * scaleY];
  }

  _findNear(px, py, radius = 14) {
    for (let i = 0; i < this.points.length; i++) {
      const [x, y] = this._toPx(...this.points[i]);
      if (Math.hypot(x - px, y - py) < radius) return i;
    }
    return -1;
  }

  _onDown(e) {
    if (this.readOnly) return;
    const [px, py] = this._canvasPos(e);
    const idx = this._findNear(px, py);
    if (idx >= 0) {
      this.dragging = idx;
      this.onDrag(this.points[idx], idx);
    } else {
      const [xRaw, yRaw] = this._toData(px, py);
      const x = this._snap(xRaw, this.xStep);
      const y = this._snap(yRaw, this.yStep);
      if (x >= this.xMin && x <= this.xMax && y >= this.yMin && y <= this.yMax) {
        this.points.push([x, y]);
        this.points.sort((a, b) => a[0] - b[0]);
        this._emit();
      }
    }
  }

  _onMove(e) {
    if (this.dragging < 0) return;
    const [px, py] = this._canvasPos(e);
    let [xRaw, yRaw] = this._toData(px, py);
    let x = this._snap(xRaw, this.xStep);
    let y = this._snap(yRaw, this.yStep);
    x = Math.max(this.xMin, Math.min(this.xMax, x));
    y = Math.max(this.yMin, Math.min(this.yMax, y));
    this.points[this.dragging] = [x, y];
    this.onDrag(this.points[this.dragging], this.dragging);
    this.draw();
  }

  _onRightClick(e) {
    e.preventDefault();
    if (this.readOnly) return;
    const [px, py] = this._canvasPos(e);
    const idx = this._findNear(px, py);
    if (idx >= 0 && this.points.length > 2) {
      this.points.splice(idx, 1);
      this._emit();
    }
  }

  _emit() {
    // Sort and re-settle dragging index only when an edit is actually
    // committed (point added/removed, or drag released via mouseup) —
    // NOT on every mousemove, so a point can't hop across a neighbor
    // mid-drag and confuse which one you're holding.
    this.points.sort((a, b) => a[0] - b[0]);
    this.draw();
    this.onChange(this.points.map(p => [...p]));
  }

  draw() {
    const ctx = this.ctx;
    const w = this.canvas.width, h = this.canvas.height;
    ctx.clearRect(0, 0, w, h);

    // grid (theme-aware)
    const cs = getComputedStyle(document.documentElement);
    ctx.strokeStyle = (cs.getPropertyValue('--border') || '#262a35').trim();
    ctx.lineWidth = 1;
    ctx.font = '11px sans-serif';
    ctx.fillStyle = (cs.getPropertyValue('--muted') || '#7d8494').trim();
    const steps = 5;
    for (let i = 0; i <= steps; i++) {
      const x = this.xMin + (this.xMax - this.xMin) * i / steps;
      const [px] = this._toPx(x, this.yMin);
      ctx.beginPath();
      ctx.moveTo(px, this.pad.t);
      ctx.lineTo(px, h - this.pad.b);
      ctx.stroke();
      ctx.fillText(Math.round(x), px - 10, h - this.pad.b + 16);

      const y = this.yMin + (this.yMax - this.yMin) * i / steps;
      const [, py] = this._toPx(this.xMin, y);
      ctx.beginPath();
      ctx.moveTo(this.pad.l, py);
      ctx.lineTo(w - this.pad.r, py);
      ctx.stroke();
      ctx.fillText(Math.round(y), 8, py + 4);
    }

    ctx.fillText(this.xLabel, w / 2 - 20, h - 6);
    ctx.save();
    ctx.translate(14, h / 2 + 20);
    ctx.rotate(-Math.PI / 2);
    ctx.fillText(this.yLabel, 0, 0);
    ctx.restore();

    // Reference curve (e.g. the last-known-good/documented baseline) —
    // static, dashed, not interactive. Drawn before the live curve so the
    // live curve and its points sit on top.
    if (this.referencePoints && this.referencePoints.length) {
      ctx.save();
      ctx.setLineDash([5, 4]);
      ctx.strokeStyle = 'rgba(255,255,255,0.28)';
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      this.referencePoints.forEach(([x, y], i) => {
        const [px, py] = this._toPx(x, y);
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      });
      ctx.stroke();
      ctx.restore();
    }

    if (this.points.length) {
      ctx.strokeStyle = this.color;
      ctx.lineWidth = 2.5;
      ctx.shadowColor = this.color;
      ctx.shadowBlur = 8;
      ctx.beginPath();
      this.points.forEach(([x, y], i) => {
        const [px, py] = this._toPx(x, y);
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      });
      ctx.stroke();
      ctx.shadowBlur = 0;

      this.points.forEach(([x, y], i) => {
        const [px, py] = this._toPx(x, y);
        ctx.beginPath();
        ctx.arc(px, py, i === this.dragging ? 8 : 5, 0, Math.PI * 2);
        ctx.fillStyle = i === this.dragging ? '#ffffff' : this.color;
        ctx.shadowColor = this.color;
        ctx.shadowBlur = i === this.dragging ? 14 : 6;
        ctx.fill();
        ctx.shadowBlur = 0;
        ctx.strokeStyle = '#14161c';
        ctx.stroke();

        // Live value label directly on the point being dragged.
        if (i === this.dragging) {
          const label = `${Math.round(x)}, ${Math.round(y)}`;
          ctx.font = '600 12px ui-monospace, monospace';
          const textWidth = ctx.measureText(label).width;
          const boxX = Math.min(Math.max(px - textWidth / 2 - 6, 0), w - textWidth - 12);
          ctx.fillStyle = 'rgba(20,22,28,0.9)';
          ctx.fillRect(boxX, py - 30, textWidth + 12, 20);
          ctx.strokeStyle = this.color;
          ctx.strokeRect(boxX, py - 30, textWidth + 12, 20);
          ctx.fillStyle = '#ffffff';
          ctx.fillText(label, boxX + 6, py - 16);
        }
      });
    }
  }
}
