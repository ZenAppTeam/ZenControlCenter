const API = {
  async get(path) {
    const r = await fetch(path);
    return r.json();
  },
  async post(path, body) {
    const r = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    return r.json();
  },
};

function toast(message, kind = 'success') {
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = message;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

function handleResult(result, successMsg) {
  if (result.ok) {
    if (successMsg) toast(successMsg, 'success');
  } else {
    toast(result.error || 'Something went wrong', 'error');
  }
  return result.ok;
}

// ---------------------------------------------------------------- Tabs
document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add('active');
    loadTab(btn.dataset.tab);
  });
});

function loadTab(name) {
  ({ monitor: loadMonitor, oc: loadOc, gpu: loadGpu, fan: loadFan, settings: loadSettingsTab, update: loadUpdateTab })[name]?.();
}

// ---------------------------------------------------------------- Monitor
function tempClass(value, warnAt, badAt) {
  if (value == null) return '';
  if (value >= badAt) return 'bad';
  if (value >= warnAt) return 'warn';
  return 'good';
}

let gauges = null;
let sparks = null;

function ensureGaugesBuilt() {
  if (gauges) return;
  const gaugeRow = document.getElementById('gauge-row');
  const specs = [
    { key: 'cpu_tctl', label: 'CPU', unit: '°C', min: 20, max: 100, thresholds: { warn: 75, bad: 90 }, accent: '#22d3ee' },
    { key: 'cpu_freq_mhz_max', label: 'CPU CLK', unit: 'MHz', min: 0, max: 4200, thresholds: null, accent: '#3b82f6' },
    { key: 'cpu_load_pct', label: 'CPU Load', unit: '%', min: 0, max: 100, thresholds: null, accent: '#a78bfa' },
    { key: 'gpu_edge', label: 'GPU', unit: '°C', min: 20, max: 100, thresholds: { warn: 85, bad: 90 }, accent: '#fb923c' },
    { key: 'gpu_clock_estimated_mhz', label: 'GPU CLK', unit: 'MHz', min: 0, max: 2400, thresholds: null, accent: '#fbbf24' },
    { key: 'gpu_load_pct', label: 'GPU Load', unit: '%', min: 0, max: 100, thresholds: null, accent: '#f472b6' },
    { key: 'fan_rpm', label: 'Fan', unit: 'RPM', min: 0, max: 3000, thresholds: null, accent: '#2dd4bf' },
  ];
  gauges = {};
  for (const spec of specs) {
    const card = document.createElement('div');
    card.className = 'gauge-card';
    const canvas = document.createElement('canvas');
    canvas.width = 175; canvas.height = 175;
    card.appendChild(canvas);
    gaugeRow.appendChild(card);
    gauges[spec.key] = new RadialGauge(canvas, spec);
  }
  setTimeout(applySkinColors, 0);

  const sparkGrid = document.getElementById('spark-grid');
  const sparkSpecs = [
    { key: 'cpu_tctl', label: 'CPU °C', max: 100, accent: '#22d3ee' },
    { key: 'cpu_freq_mhz_max', label: 'CPU MHz', max: 4200, accent: '#3b82f6' },
    { key: 'cpu_load_pct', label: 'CPU Load %', max: 100, accent: '#a78bfa' },
    { key: 'gpu_edge', label: 'GPU °C', max: 100, accent: '#fb923c' },
    { key: 'gpu_clock_estimated_mhz', label: 'GPU MHz', max: 2400, accent: '#fbbf24' },
    { key: 'gpu_load_pct', label: 'GPU Load %', max: 100, accent: '#f472b6' },
    { key: 'fan_rpm', label: 'Fan RPM', max: 3000, accent: '#2dd4bf' },
  ];
  sparks = {};
  for (const spec of sparkSpecs) {
    const block = document.createElement('div');
    block.className = 'spark-block';
    block.innerHTML = `<div class="spark-label"><span>${spec.label}</span><span id="spark-val-${spec.key}">—</span></div>`;
    const canvas = document.createElement('canvas');
    canvas.width = 400; canvas.height = 60;
    block.appendChild(canvas);
    sparkGrid.appendChild(block);
    sparks[spec.key] = new Sparkline(canvas, { max: spec.max, accent: spec.accent, capacity: 60 });
  }
}

async function loadMonitor() {
  const { ok, data, error } = await API.get('/api/status');
  if (!ok) { toast(error, 'error'); return; }

  ensureGaugesBuilt();

  const t = data.temps;
  const readings = { cpu_tctl: t.cpu_tctl, cpu_freq_mhz_max: data.cpu_freq_mhz_max, gpu_edge: t.gpu_edge, gpu_clock_estimated_mhz: data.gpu_clock_estimated_mhz, cpu_load_pct: data.cpu_load_pct, gpu_load_pct: data.gpu_load_pct, fan_rpm: data.fan_rpm, nvme: t.nvme };
  document.dispatchEvent(new CustomEvent('zen-readings', { detail: readings }));
  for (const key of Object.keys(gauges)) gauges[key].setValue(readings[key]);
  for (const key of Object.keys(sparks)) {
    sparks[key].push(readings[key]);
    const el = document.getElementById(`spark-val-${key}`);
    if (el) el.textContent = readings[key] == null ? '—' : Math.round(readings[key]);
  }

  const gpuClockNote = document.getElementById('gpu-clock-caveat');
  const gpuClockText = document.getElementById('gpu-clock-caveat-text');
  if (gpuClockNote && data.gpu_clock_reporting_unreliable) {
    gpuClockNote.style.display = 'block';
    gpuClockText.innerHTML =
      '⚠ GPU CLK is an estimate on this board (direct reporting is not available).' +
      '<span class="info-tip">i<span class="tip-content">Direct GPU clock reporting is broken on this board (8-core-unlock defect) — ' +
      'pp_dpm_sclk and umr --clock-scan both read the same underlying broken value. The kernel-level fix ' +
      '(higorprado\'s, in GabriWar/bc250-core-cu-unlock) is not applied by this app. The "GPU CLK (est.)" ' +
      'gauge above reads live GPU voltage (vddgfx, confirmed on this board to track load — 787mV idle vs ' +
      '918mV running Cyberpunk) and reverse-matches it against your own governor safe-points table. ' +
      'Validated: idle ≈ 935MHz, Cyberpunk ≈ 1680MHz — both plausible. It\'s an estimate derived from ' +
      'voltage, not direct telemetry.</span></span>';
  } else if (gpuClockNote) {
    gpuClockNote.style.display = 'none';
  }

  const gpuLoadNote = document.getElementById('gpu-load-caveat');
  const gpuLoadText = document.getElementById('gpu-load-caveat-text');
  if (gpuLoadNote && data.gpu_load_reporting_unreliable) {
    gpuLoadNote.style.display = 'block';
    gpuLoadText.textContent = 'GPU load is warming up or no GPU activity is visible yet. It reads a moment after the first sample.';
  } else if (gpuLoadNote) {
    gpuLoadNote.style.display = 'none';
  }

  const pillVer = document.getElementById('pill-ver');
  if (pillVer && data.app_version) {
    pillVer.textContent = 'v' + data.app_version.version;
    pillVer.title = data.app_version.build_date ? 'Built ' + data.app_version.build_date : 'Development build';
  }
  const pillOs = document.getElementById('pill-os');
  pillOs.textContent = `os: ${data.os_channel}`;
  pillOs.className = 'pill ' + (data.os_channel === 'stable' ? 'good' : data.os_channel === 'testing' ? 'warn' : '');
  const pillGov = document.getElementById('pill-gov');
  pillGov.textContent = `governor: ${data.governor_status}`;
  pillGov.className = 'pill ' + _governorStatusClass(data.governor_status);

  const grid = document.getElementById('monitor-grid');
  grid.innerHTML = `
    <div class="stat-card"><div class="label">CPU Config</div><div class="value">${data.cpu_cores_label}</div></div>
    <div class="stat-card" id="cu-card" style="cursor:pointer" title="Click to re-read the live CU count (asks for your password once)"><div class="label">GPU Compute Units ↻</div><div class="value">${data.cu_count == null ? '—' : data.cu_count + ' CU'}</div></div>
    <div class="stat-card"><div class="label">Governor</div><div class="value ${_governorStatusClass(data.governor_status)}">${data.governor_status}</div></div>
    <div class="stat-card"><div class="label">OS Channel</div><div class="value ${data.os_channel === 'stable' ? 'good' : 'warn'}">${data.os_channel}</div></div>
  `;
}

// systemctl is-active can report several normal, non-problem states —
// "activating"/"reloading" are ordinary transitional states that last a
// second or two during any restart we ourselves just triggered (e.g.
// applying a GPU curve), not a failure. Confirmed on real hardware: without
// this, switching to the Mild GPU preset showed a scary-looking "warn"
// governor status for the brief moment it takes the service to restart,
// reading as an error when nothing was actually wrong. Only "failed" is a
// genuine problem worth the strongest (bad/red) styling; anything else
// unrecognized still gets a mild warn, not full alarm.
function _governorStatusClass(status) {
  if (status === 'active' || status === 'activating' || status === 'reloading') return 'good';
  if (status === 'failed') return 'bad';
  return 'warn';
}

// ---------------------------------------------------------------- CPU OC
async function loadOc() {
  const { ok, data, error } = await API.get('/api/cpu-overclock');
  if (!ok) { toast(error, 'error'); return; }
  document.getElementById('oc-note').textContent = data.note;
  document.getElementById('oc-test').disabled = !data.installed;
  document.getElementById('oc-test-keep').disabled = !data.installed;
  const installBtn = document.getElementById('oc-install-tool');
  installBtn.disabled = data.installed;
  installBtn.textContent = data.installed
    ? '✓ bc250_smu_oc installed'
    : (data.tool_broken ? 'Repair bc250_smu_oc' : 'Install bc250_smu_oc');
  const installStatus = document.getElementById('oc-install-status');
  installStatus.textContent = data.installed ? 'installed' : (data.tool_broken ? 'needs repair' : 'not installed');
  installStatus.className = 'pill ' + (data.installed ? 'good' : (data.tool_broken ? 'bad' : 'warn'));
  if (data.tool_broken) {
    document.getElementById('oc-note').textContent =
      'bc250_smu_oc is present but fails to run (usually after an OS update changed the system Python). Click Repair to reinstall it.';
  }
  // Real clock + what is actually persistent — the saved test file alone
  // is NOT proof an overclock is applied.
  const live = document.getElementById('oc-live-status');
  if (live) {
    const mhz = data.live_mhz ? Math.round(data.live_mhz) + ' MHz' : 'unknown';
    live.textContent = 'Live CPU clock: ' + mhz + ' · Boot overclock: ' +
      (data.permanent_enabled ? (data.active_freq_mhz ? data.active_freq_mhz + ' MHz (permanent)' : 'permanent service on') : 'none (stock at boot)') +
      (data.saved_freq_mhz && !data.permanent_enabled ? ' · last tested: ' + data.saved_freq_mhz + ' MHz (not applied)' : '');
  }

  const permStatus = document.getElementById('oc-permanent-status');
  const makePermBtn = document.getElementById('oc-make-permanent');
  const removePermBtn = document.getElementById('oc-remove-permanent');
  if (data.permanent_enabled) {
    permStatus.textContent = '⚠ A permanent overclock IS currently installed and will reapply on every boot.';
    permStatus.style.color = 'var(--bad)';
  } else {
    permStatus.textContent = data.has_confirmed_config
      ? 'Not currently persistent. A confirmed test result is available to install.'
      : 'Not currently persistent. Run a test first — nothing to install yet.';
    permStatus.style.color = '';
  }
  makePermBtn.disabled = !data.installed || !data.has_confirmed_config;
  applyCpuCustom(data);
  removePermBtn.disabled = !data.permanent_enabled;
}
document.getElementById('oc-install-tool').addEventListener('click', async () => {
  const btn = document.getElementById('oc-install-tool');
  if (btn.disabled) return; // guard against double-click firing a second concurrent install
  btn.disabled = true;
  btn.textContent = 'Installing… this can take up to 5 minutes, please wait';
  document.getElementById('oc-note').textContent = 'Installing bc250_smu_oc (git clone + pip install) — do not click again, and do not close this window.';
  try {
    const result = await API.post('/api/cpu-overclock/install-tool');
    if (result.ok) {
      toast('bc250_smu_oc installed successfully', 'success');
      if (result.output) {
        console.log('Install output:', result.output);
        document.getElementById('oc-note').textContent = 'Install complete. Output logged to browser console (right-click → Inspect → Console).';
      }
    } else {
      toast(result.error || 'Install failed', 'error');
    }
  } finally {
    // loadOc() is the single source of truth for the button's final state
    // (disabled + relabeled if actually installed, re-enabled if not) —
    // no separate blind reset here, or it would undo a correct disable.
    await loadOc();
  }
});
document.getElementById('oc-make-permanent').addEventListener('click', async () => {
  const ok = await showConfirmModal(
    '⚠ Install as permanent — reapplies on every boot, no re-testing',
    `<p>This installs whatever your <strong>most recent</strong> test result was — not the numbers currently in the Manual fields unless you just tested them.</p>
     <p><strong>The boot service does zero re-validation.</strong> Every future startup blindly reapplies the exact same frequency/voltage, under whatever conditions exist then — no stepping, no throttle detection, none of the safety a live Test does. Only proceed if you've tested this result more than once and trust it.</p>
     <p><strong>Safety net:</strong> it starts as a trial. If the unit freezes or restarts badly in the first 5 minutes, or the next boot does not stay up 3 minutes and pass a short all-core load check, the overclock is switched off automatically (one strike). A previous proven overclock is put back instead, if there is one.</p>
     <p>"Remove Permanent Overclock" is always available afterward to fully undo this.</p>`,
    'Install Permanently'
  );
  if (!ok) return;
  const result = await API.post('/api/cpu-overclock/make-permanent');
  if (result.output) console.log('bc250-apply output:', result.output);
  if (handleResult(result, 'Installed as permanent — will reapply on every future boot')) loadOc();
});
document.getElementById('oc-remove-permanent').addEventListener('click', async () => {
  const ok = await showConfirmModal(
    'Remove permanent overclock?',
    '<p>Removes the boot-time service (so it won\'t reapply on future boots) AND reverts whatever\'s currently live to stock — both halves, in one action.</p>',
    'Remove It'
  );
  if (!ok) return;
  const result = await API.post('/api/cpu-overclock/remove-permanent');
  if (result.output) console.log('remove-permanent output:', result.output);
  if (handleResult(result, 'Permanent overclock removed, reverted to stock')) loadOc();
});

// ---- CPU preset curve (view only), Custom preset, Advanced danger popup
const CPU_PRESET_POINTS = [[3500, 1180], [3700, 1218], [3850, 1250], [3950, 1275]];
let cpuCurve = null;
let cpuCustom = null;
let lastOcData = null;
function drawCpuCurve(live) {
  const canvas = document.getElementById('oc-canvas');
  if (!canvas || typeof CurveEditor === 'undefined') return;
  const pts = CPU_PRESET_POINTS.map(p => [...p]);
  if (cpuCustom) { pts.push([cpuCustom.freq_mhz, cpuCustom.voltage_mv]); pts.sort((a, b) => a[0] - b[0]); }
  if (!cpuCurve) {
    cpuCurve = new CurveEditor(canvas, {
      xMin: 3400, xMax: 4200, yMin: 1100, yMax: 1320,
      xLabel: 'CPU MHz', yLabel: 'mV', points: pts, readOnly: true, color: '#22d3ee',
    });
    canvas.style.cursor = 'default';
  } else {
    cpuCurve.setPoints(pts);
  }
}
function applyCpuCustom(data) {
  lastOcData = data;
  cpuCustom = data.custom || null;
  const btn = document.getElementById('oc-tune-custom');
  if (btn) {
    btn.style.display = cpuCustom ? '' : 'none';
    if (cpuCustom) btn.textContent = `Custom — ${cpuCustom.freq_mhz}MHz`;
  }
  const st = document.getElementById('oc-custom-status');
  if (st) st.textContent = cpuCustom
    ? `Custom preset saved: ${cpuCustom.freq_mhz}MHz @ ${cpuCustom.voltage_mv}mV.`
    : 'Save as Custom unlocks after a setting is installed as permanent and passes the safeguard checks.';
  const saveBtn = document.getElementById('oc-save-custom');
  if (saveBtn) {
    const f = parseInt(document.getElementById('oc-freq').value, 10);
    const proven = !!(data.permanent_enabled && data.active_freq_mhz === f && lastSafeguard &&
      lastSafeguard.cpu_has_proven && !lastSafeguard.cpu_trial);
    saveBtn.disabled = !proven;
  }
  drawCpuCurve();
}
document.getElementById('oc-freq').addEventListener('input', () => { if (lastOcData) applyCpuCustom(lastOcData); });
document.getElementById('oc-tune-custom').addEventListener('click', async () => {
  if (!cpuCustom) return;
  document.getElementById('oc-freq').value = cpuCustom.freq_mhz;
  document.getElementById('oc-volt').value = cpuCustom.voltage_mv;
  const ok = await showConfirmModal(
    '⚠ Apply Custom preset',
    `<p>Runs a live test at <strong>${cpuCustom.freq_mhz}MHz @ ${cpuCustom.voltage_mv}mV</strong> — the setting you saved after it passed the safeguard. Non-persistent; use Install as Permanent afterwards to keep it.</p>`,
    'Run Preset'
  );
  if (!ok) return;
  const result = await API.post('/api/cpu-overclock/test', { freq_mhz: cpuCustom.freq_mhz, voltage_mv: cpuCustom.voltage_mv });
  handleResult(result, `Custom preset applied (live): ${cpuCustom.freq_mhz}MHz @ ${cpuCustom.voltage_mv}mV`);
});
document.getElementById('oc-save-custom').addEventListener('click', async () => {
  const freq_mhz = parseInt(document.getElementById('oc-freq').value, 10);
  const voltage_mv = parseInt(document.getElementById('oc-volt').value, 10);
  const result = await API.post('/api/cpu-overclock/custom', { freq_mhz, voltage_mv });
  if (handleResult(result, 'Saved as your Custom CPU preset')) loadOc();
});
// Advanced: must accept the risks before the manual fields open.
(() => {
  const det = document.getElementById('oc-advanced');
  let asking = false, accepted = false;
  det.addEventListener('toggle', async () => {
    if (!det.open || accepted || asking) return;
    asking = true;
    const ok = await showConfirmModal(
      '⚠ Danger: a bad overclock can damage your hardware',
      `<p>Manual entry skips the preset safety logic. Too little voltage for the frequency can <strong>freeze or crash the system, corrupt data or leave it unable to boot</strong>; too much voltage or heat can <strong>permanently damage the CPU</strong>. Nothing below the 1300&nbsp;mV hard cap is checked for you, and a setting that passes a short test can still fail later.</p>
       <p>Save your work, keep cooling in good shape, and only continue if you understand and accept these risks.</p>`,
      'I understand the risks'
    );
    asking = false;
    if (ok) accepted = true; else det.open = false;
  });
})();
document.getElementById('oc-refresh').addEventListener('click', loadOc);
document.getElementById('oc-test').addEventListener('click', async () => {
  const freq_mhz = parseInt(document.getElementById('oc-freq').value, 10);
  const voltage_mv = parseInt(document.getElementById('oc-volt').value, 10);
  const ok = await showConfirmModal(
    '⚠ Live CPU overclock test',
    `<p>About to run a live test at <strong>${freq_mhz}MHz @ ${voltage_mv}mV</strong>. This is non-persistent (reverts on reboot), but it takes effect immediately on real hardware. Make sure you have active cooling and are ready to stress-test.</p>`,
    'Run Test'
  );
  if (!ok) return;
  const result = await API.post('/api/cpu-overclock/test', { freq_mhz, voltage_mv });
  if (result.output) console.log('bc250-detect output:', result.output);
  handleResult(result, `Test applied: ${freq_mhz}MHz @ ${voltage_mv}mV (live, non-persistent) — see console for the tool's own output`);
});
document.getElementById('oc-test-keep').addEventListener('click', async () => {
  const freq_mhz = parseInt(document.getElementById('oc-freq').value, 10);
  const voltage_mv = parseInt(document.getElementById('oc-volt').value, 10);
  const ok = await showConfirmModal(
    '⚠ Keep until reboot — will NOT auto-revert',
    `<p>About to apply <strong>${freq_mhz}MHz @ ${voltage_mv}mV</strong> and leave it live — unlike Test, this does <strong>not</strong> revert when the command finishes. It stays until you next reboot, but it's not a permanent boot service either — a reboot returns you to stock with nothing further to undo. Make sure you have active cooling and are ready to stress-test.</p>`,
    'Apply and Keep'
  );
  if (!ok) return;
  const result = await API.post('/api/cpu-overclock/test-and-keep', { freq_mhz, voltage_mv });
  if (result.output) console.log('bc250-detect output:', result.output);
  handleResult(result, `Applied and kept live: ${freq_mhz}MHz @ ${voltage_mv}mV — stays until next reboot, see console for the tool's own output`);
});
const AUTO_TUNE_TIER_INFO = {
  low: { freq_mhz: 3700, voltage_mv: 1218, name: 'Low' },
  mid: { freq_mhz: 3850, voltage_mv: 1250, name: 'Mid' },
  high: { freq_mhz: 3950, voltage_mv: 1275, name: 'High' },
};
for (const tier of ['low', 'mid', 'high']) {
  document.getElementById(`oc-tune-${tier}`).addEventListener('click', async () => {
    const spec = AUTO_TUNE_TIER_INFO[tier];
    document.getElementById('oc-freq').value = spec.freq_mhz;
    document.getElementById('oc-volt').value = spec.voltage_mv;
    const ok = await showConfirmModal(
      `⚠ Apply ${spec.name} preset`,
      `<p>Targeting <strong>${spec.freq_mhz}MHz @ ${spec.voltage_mv}mV</strong> — the tool steps toward this and falls back to the last confirmed-safe point on its own if it can't get there. Non-persistent, reverts on completion. Watch temp and CPU CLK.</p>
       ${tier === 'low' ? '' : `<p><strong>Heads up:</strong> only the Low preset is validated across boards. This test runs a stress load at the target clock; a board that can't hold it can <strong>freeze or black-screen</strong> mid-test. Nothing is saved at that point, so a restart returns to stock — save your work first.</p>`}`,
      'Run Preset'
    );
    if (!ok) return;
    const result = await API.post(`/api/cpu-overclock/auto-tune/${tier}`);
    if (result.output) console.log('bc250-detect output:', result.output);
    handleResult(result, `${spec.name} preset applied (target ${spec.freq_mhz}MHz @ ${spec.voltage_mv}mV) — see console for what it actually achieved`);
  });
}
document.getElementById('oc-revert-stock').addEventListener('click', async () => {
  const ok = await showConfirmModal(
    'Revert to stock (3500MHz @ 1180mV)?',
    '<p>Runs a quick detect cycle at the documented stock reference point, then lets it exit normally — same self-reverting behavior as any test.</p>',
    'Revert Now'
  );
  if (!ok) return;
  const result = await API.post('/api/cpu-overclock/revert-to-stock');
  if (result.output) console.log('bc250-detect output:', result.output);
  handleResult(result, 'Reverted to stock reference point');
});

// ---------------------------------------------------------------- Confirm modal
let _confirmModalResolve = null;
function showConfirmModal(title, bodyHtml, okLabel = 'Apply Anyway') {
  document.getElementById('confirm-modal-title').textContent = title;
  document.getElementById('confirm-modal-body').innerHTML = bodyHtml;
  document.getElementById('confirm-modal-ok').textContent = okLabel;
  document.getElementById('confirm-modal').style.display = 'flex';
  return new Promise(resolve => { _confirmModalResolve = resolve; });
}
document.getElementById('confirm-modal-cancel').addEventListener('click', () => {
  document.getElementById('confirm-modal').style.display = 'none';
  if (_confirmModalResolve) _confirmModalResolve(false);
});
document.getElementById('confirm-modal-ok').addEventListener('click', () => {
  document.getElementById('confirm-modal').style.display = 'none';
  if (_confirmModalResolve) _confirmModalResolve(true);
});

// ---------------------------------------------------------------- GPU tuner
const GPU_VOLTAGE_WARN_MV = 30;
const GPU_FREQ_WARN_MHZ = 100;
// Matches backend/gpu_tuner.py's GPU_VOLTAGE_HARD_MIN_MV/MAX_MV exactly —
// basic-mode dropdowns are built from this range so they literally can't
// offer an out-of-bounds voltage; advanced mode still gets backend-validated.
const GPU_VOLT_HARD_MIN = 700, GPU_VOLT_HARD_MAX = 1100, GPU_VOLT_STEP = 5;
const GPU_FREQ_MIN = 500, GPU_FREQ_MAX = 2400, GPU_FREQ_STEP = 25;

const ADVANCED_FIELD_META = {
  sample_interval_ms:   { label: 'Sample interval (ms)', min: 10, max: 5000, step: 10, type: 'int' },
  adjust_interval_us:   { label: 'Adjust interval (µs)', min: 1000, max: 1000000, step: 1000, type: 'int' },
  flush_every:          { label: 'Flush every N samples', min: 1, max: 1000, step: 1, type: 'int' },
  gpu_usage_method:     { label: 'GPU usage method', type: 'enum', options: ['busy-flag', 'process', 'kernel'] },
  dbus_enabled:         { label: 'D-Bus service enabled', type: 'bool' },
  ramp_normal:          { label: 'Ramp rate, normal (MHz/ms)', min: 1, max: 1000, step: 1, type: 'int' },
  ramp_burst:           { label: 'Ramp rate, burst (MHz/ms)', min: 1, max: 1000, step: 1, type: 'int' },
  burst_samples:        { label: 'Burst samples', min: 1, max: 1000, step: 1, type: 'int' },
  down_events:          { label: 'Down events', min: 1, max: 100, step: 1, type: 'int' },
  freq_threshold_adjust: { label: 'Frequency adjust threshold (MHz)', min: 1, max: 500, step: 1, type: 'int' },
  load_upper:           { label: 'Load target, upper', min: 0.05, max: 0.95, step: 0.01, type: 'float' },
  load_lower:           { label: 'Load target, lower', min: 0.05, max: 0.95, step: 0.01, type: 'float' },
  throttling:           { label: 'Throttling temp (°C)', min: 50, max: 100, step: 1, type: 'int' },
  throttling_recovery:  { label: 'Throttling recovery temp (°C)', min: 40, max: 95, step: 1, type: 'int' },
};

let advancedMode = false;
let presetEditing = false;   // a preset was loaded: show only the edit table, not the full Advanced set
let loadedBaseline = null;   // points of the loaded preset, to tell manual edits from an untouched preset
const isEditing = () => advancedMode || presetEditing;
function updateEditState() {
  document.getElementById('gpu-advanced-panel').style.display = advancedMode ? 'block' : 'none';
  document.getElementById('gpu-curve-advanced-panel').style.display = advancedMode ? 'block' : 'none';
  document.getElementById('gpu-edit-panel').style.display = isEditing() ? 'block' : 'none';
  if (gpuEditor) gpuEditor.setReadOnly(!isEditing());
  renderRangeControls();
  renderPointsTable();
}
let gpuEditor = null;
let gpuCfg = null;

function diffGpuPoints(oldPoints, newPoints) {
  const changes = [];
  const structural = oldPoints.length !== newPoints.length;
  const n = Math.min(oldPoints.length, newPoints.length);
  for (let i = 0; i < n; i++) {
    const [of, ov] = oldPoints[i];
    const [nf, nv] = newPoints[i];
    if (of !== nf || ov !== nv) {
      changes.push({ of, ov, nf, nv, dFreq: nf - of, dVolt: nv - ov });
    }
  }
  const big = structural || changes.some(c => Math.abs(c.dVolt) >= GPU_VOLTAGE_WARN_MV || Math.abs(c.dFreq) >= GPU_FREQ_WARN_MHZ);
  return { changes, structural, big };
}

function _rangeOptions(min, max, step, current) {
  const opts = [];
  for (let v = min; v <= max; v += step) opts.push(v);
  if (!opts.some(v => Math.abs(v - current) < step / 2)) opts.push(current); // keep an off-grid value selectable
  opts.sort((a, b) => a - b);
  return opts.map(v => `<option value="${v}" ${Math.round(v) === Math.round(current) ? 'selected' : ''}>${v}</option>`).join('');
}

function renderRangeControls() {
  const el = document.getElementById('gpu-range-controls');
  if (!gpuCfg) return;
  if (isEditing()) {
    el.innerHTML = `
      <label>Min: <input type="number" id="gpu-freq-min" value="${gpuCfg.freq_min}" min="0" max="3000" step="1"></label>
      <label>Max: <input type="number" id="gpu-freq-max" value="${gpuCfg.freq_max}" min="0" max="3000" step="1"></label>
    `;
  } else {
    el.innerHTML = `
      <label>Min: <select id="gpu-freq-min">${_rangeOptions(GPU_FREQ_MIN, GPU_FREQ_MAX, GPU_FREQ_STEP, gpuCfg.freq_min)}</select></label>
      <label>Max: <select id="gpu-freq-max">${_rangeOptions(GPU_FREQ_MIN, GPU_FREQ_MAX, GPU_FREQ_STEP, gpuCfg.freq_max)}</select></label>
    `;
  }
}

function renderPointsTable() {
  const table = document.getElementById('gpu-points-table');
  if (!gpuEditor) return;
  let html = '<tr><th>Frequency (MHz)</th><th>Voltage (mV)</th><th></th></tr>';
  gpuEditor.points.forEach(([freq, volt], i) => {
    const freqCell = isEditing()
      ? `<input type="number" data-idx="${i}" data-field="freq" class="gpu-point-input" value="${freq}" min="0" max="3000" step="1">`
      : `<select data-idx="${i}" data-field="freq" class="gpu-point-input">${_rangeOptions(GPU_FREQ_MIN, GPU_FREQ_MAX, GPU_FREQ_STEP, freq)}</select>`;
    const voltCell = isEditing()
      ? `<input type="number" data-idx="${i}" data-field="volt" class="gpu-point-input" value="${volt}" min="${GPU_VOLT_HARD_MIN}" max="${GPU_VOLT_HARD_MAX}" step="1">`
      : `<select data-idx="${i}" data-field="volt" class="gpu-point-input">${_rangeOptions(GPU_VOLT_HARD_MIN, GPU_VOLT_HARD_MAX, GPU_VOLT_STEP, volt)}</select>`;
    html += `<tr><td>${freqCell}</td><td>${voltCell}</td><td><button data-idx="${i}" class="gpu-point-remove secondary">Remove</button></td></tr>`;
  });
  table.innerHTML = html;

  table.querySelectorAll('.gpu-point-input').forEach(input => {
    input.addEventListener('change', () => {
      const idx = parseInt(input.dataset.idx, 10);
      const field = input.dataset.field;
      const value = parseFloat(input.value);
      const pts = gpuEditor.points.map(p => [...p]);
      if (field === 'freq') pts[idx][0] = value; else pts[idx][1] = value;
      pts.sort((a, b) => a[0] - b[0]);
      gpuEditor.setPoints(pts);
      renderPointsTable();
    });
  });
  table.querySelectorAll('.gpu-point-remove').forEach(btn => {
    btn.addEventListener('click', () => {
      if (gpuEditor.points.length <= 2) { toast('Need at least two points', 'error'); return; }
      const idx = parseInt(btn.dataset.idx, 10);
      const pts = gpuEditor.points.filter((_, i) => i !== idx);
      gpuEditor.setPoints(pts);
      renderPointsTable();
    });
  });
}

function renderAdvancedFields() {
  const container = document.getElementById('gpu-advanced-fields');
  if (!gpuCfg) return;
  let html = '';
  for (const [name, meta] of Object.entries(ADVANCED_FIELD_META)) {
    const value = gpuCfg[name];
    let control;
    if (meta.type === 'bool') {
      control = `<select data-field="${name}"><option value="true" ${value ? 'selected' : ''}>true</option><option value="false" ${!value ? 'selected' : ''}>false</option></select>`;
    } else if (meta.type === 'enum') {
      control = `<select data-field="${name}">${meta.options.map(o => `<option value="${o}" ${o === value ? 'selected' : ''}>${o}</option>`).join('')}</select>`;
    } else {
      control = `<input type="number" data-field="${name}" value="${value ?? ''}" min="${meta.min}" max="${meta.max}" step="${meta.step}">`;
    }
    html += `<div class="card-row"><label>${meta.label}</label>${control}</div>`;
  }
  container.innerHTML = html;
}

async function loadGpu() {
  loadSafeguard();
  refreshGpuCustom();
  const { ok, data, error } = await API.get('/api/gpu-tuner');
  if (!ok) { toast(error, 'error'); return; }
  gpuCfg = data;
  const points = data.safe_points.map(p => [p.frequency, p.voltage]);
  const canvas = document.getElementById('gpu-canvas');
  const readout = document.getElementById('gpu-drag-readout');
  if (!gpuEditor) {
    gpuEditor = new CurveEditor(canvas, {
      xMin: 0, xMax: 2400, yMin: 600, yMax: 1150,
      xLabel: 'Frequency (MHz)', yLabel: 'Voltage (mV)',
      xStep: 25, yStep: 5,
      points, referencePoints: points, color: '#22d3ee',
      readOnly: !isEditing(),
      onChange: () => {
        readout.textContent = 'Drag a point to see its exact value here before releasing.';
        readout.style.color = '';
        renderPointsTable();
      },
      onDrag: (point, idx) => {
        const [freq, volt] = point;
        const baseline = gpuCfg.safe_points[idx];
        let deltaText = '';
        let big = false;
        if (baseline) {
          const dv = volt - baseline.voltage;
          const df = freq - baseline.frequency;
          big = Math.abs(dv) >= GPU_VOLTAGE_WARN_MV || Math.abs(df) >= GPU_FREQ_WARN_MHZ;
          deltaText = ` — Δ ${df >= 0 ? '+' : ''}${df}MHz, ${dv >= 0 ? '+' : ''}${dv}mV from applied${big ? ' ⚠ large change' : ''}`;
        }
        readout.textContent = `Dragging: ${freq} MHz @ ${volt} mV${deltaText}`;
        readout.style.color = big ? 'var(--warn)' : '';
      },
    });
  } else if (pendingPreset) {
    gpuEditor.setReferencePoints(points); // keep the user's loaded/edited curve
  } else {
    gpuEditor.setPoints(points);
    gpuEditor.setReferencePoints(points);
    readout.textContent = 'Drag a point to see its exact value here before releasing.';
    readout.style.color = '';
  }
  if (!pendingPreset) renderRangeControls();
  renderPointsTable();
  renderAdvancedFields();
  const fixStatus = document.getElementById('gpu-fixfreq-status');
  if (fixStatus) {
    fixStatus.textContent = data.fix_freq ? 'ON' : 'OFF';
    fixStatus.className = data.fix_freq ? 'good' : 'warn';
  }
  const fixMetricsStatus = document.getElementById('gpu-fixmetrics-status');
  if (fixMetricsStatus) {
    fixMetricsStatus.textContent = data.fix_metrics ? 'ON' : 'OFF';
    fixMetricsStatus.className = data.fix_metrics ? 'good' : 'warn';
  }
}

document.getElementById('gpu-advanced-toggle').addEventListener('change', (e) => {
  advancedMode = e.target.checked;
  document.getElementById('gpu-drag-readout').textContent = isEditing()
    ? 'Drag a point to see its exact value here before releasing.'
    : "Showing the selected preset's curve. Enable Advanced mode above to drag points directly.";
  updateEditState();
});
document.getElementById('gpu-add-point').addEventListener('click', () => {
  const pts = gpuEditor.points.map(p => [...p]);
  const lastFreq = pts.length ? pts[pts.length - 1][0] : 1000;
  const newFreq = Math.min(GPU_FREQ_MAX, lastFreq + GPU_FREQ_STEP);
  pts.push([newFreq, GPU_VOLT_HARD_MIN]);
  pts.sort((a, b) => a[0] - b[0]);
  gpuEditor.setPoints(pts);
  renderPointsTable();
});
document.getElementById('gpu-fixfreq-toggle').addEventListener('click', async () => {
  const enabling = !gpuCfg?.fix_freq;
  const result = await API.post('/api/gpu-tuner/fix-freq', { enable: enabling });
  if (handleResult(result, `GPU clock reporting fix ${enabling ? 'enabled' : 'disabled'}`)) loadGpu();
});
document.getElementById('gpu-fixmetrics-toggle').addEventListener('click', async () => {
  const enabling = !gpuCfg?.fix_metrics;
  const label = enabling ? 'Enabling' : 'Disabling';
  document.getElementById('gpu-fixmetrics-status').textContent = `${label}…`;
  const result = await API.post('/api/gpu-tuner/fix-metrics', { enable: enabling });
  if (result.output) console.log('fix-metrics toggle output:', result.output);
  if (handleResult(result, `fix-metrics ${enabling ? 'enabled' : 'disabled'} — check governor status to confirm it actually stayed running`)) loadGpu();
});
document.getElementById('gpu-save').addEventListener('click', async () => {
  const safe_points = gpuEditor.points.map(([frequency, voltage]) => ({ frequency, voltage }));
  const freq_min = parseFloat(document.getElementById('gpu-freq-min').value);
  const freq_max = parseFloat(document.getElementById('gpu-freq-max').value);
  const oldPoints = (gpuCfg.safe_points || []).map(p => [p.frequency, p.voltage]);
  const diff = diffGpuPoints(oldPoints, gpuEditor.points);
  const rangeChanged = freq_min !== gpuCfg.freq_min || freq_max !== gpuCfg.freq_max;

  const baseline = loadedBaseline || JSON.stringify(oldPoints);
  const manualEdit = JSON.stringify(gpuEditor.points) !== baseline || (!loadedBaseline && rangeChanged);
  if (manualEdit) {
    const accept = await showConfirmModal(
      "⚠ You've changed the curve by hand",
      `<p>You're setting exact frequency/voltage points yourself. A bad curve can cause <strong>artifacts, a crash, or no video output</strong>. The 700-1100&nbsp;mV hard cap still applies, but nothing below that is validated for you.</p><p>Go one small change at a time and watch Monitor after each.</p>`,
      'I understand — continue'
    );
    if (!accept) return;
  }

  if (diff.big || rangeChanged) {
    const rows = diff.changes.map(c =>
      `<tr><td>${c.of} → ${c.nf} MHz</td><td>${c.ov} → ${c.nv} mV (${c.dVolt >= 0 ? '+' : ''}${c.dVolt}mV)</td></tr>`
    ).join('');
    const structuralNote = diff.structural ? '<p>⚠ Point count changed — a point was added or removed.</p>' : '';
    const rangeNote = rangeChanged ? `<p>⚠ Frequency range: ${gpuCfg.freq_min}-${gpuCfg.freq_max} → ${freq_min}-${freq_max} MHz</p>` : '';
    const ok = await showConfirmModal(
      '⚠ Large GPU curve change',
      `<p>This is more than a small tweak from what's currently applied on the board:</p>${structuralNote}${rangeNote}<table>${rows}</table><p>Applying this restarts the governor immediately on real hardware.</p>`
    );
    if (!ok) return;
  }

  if (freq_max > 2000) {
    const go = await showConfirmModal(
      '⚠ Stability varies from board to board',
      `<p>This curve runs the GPU above 2000&nbsp;MHz. Voltages from community testing come from <em>other</em> boards — yours may need more, and an unstable curve shows up as a <strong>black screen or freeze</strong>, often minutes later when a game or Game Mode loads, with no error logged.</p>
       <p><strong>Safety net:</strong> it is applied as a <em>trial</em>. If the unit doesn't stay up for 5 minutes and then complete a full clean boot, it rolls back automatically to the rollback target on the next restart.</p>
       <p>Save your work first. If the screen goes black, hold the power button until it shuts off, then power on again.</p>`,
      'Apply as trial'
    );
    if (!go) return;
  }
  const result = await API.post('/api/gpu-tuner', { ...gpuCfg, safe_points, freq_min, freq_max });
  if (handleResult(result, 'GPU curve applied, governor restarted')) { clearPending(); loadGpu(); }
});
document.getElementById('gpu-reset-changes').addEventListener('click', () => {
  const points = gpuCfg.safe_points.map(p => [p.frequency, p.voltage]);
  gpuEditor.setPoints(points);
  renderRangeControls();
  renderPointsTable();
  document.getElementById('gpu-drag-readout').textContent = 'Reverted to the currently-applied curve — nothing saved.';
});
// Presets LOAD into the editor; nothing is applied until the user confirms.
const GPU_PRESET_NAMES = {
  factory_baseline: 'Stock', custom: 'Custom',
  conservative_air: 'Low', tested_air: 'Med', good_air: 'High',
};
async function loadPresetIntoEditor(id) {
  const { ok, data, error } = await API.get(`/api/gpu-tuner/preset/${id}`);
  if (!ok) { toast(error || 'Could not load preset', 'error'); return; }
  presetEditing = true;
  updateEditState();
  gpuEditor.setPoints(data.safe_points.map(p => [p.frequency, p.voltage]));
  loadedBaseline = JSON.stringify(gpuEditor.points);
  renderRangeControls();
  document.getElementById('gpu-freq-min').value = data.freq_min;
  document.getElementById('gpu-freq-max').value = data.freq_max;
  renderPointsTable();
  pendingPreset = id;
  document.getElementById('gpu-pending-title').textContent = `Preset loaded: ${GPU_PRESET_NAMES[id] || id} — ${data.freq_max} MHz max`;
  document.getElementById('gpu-pending-bar').style.display = 'block';
  document.getElementById('gpu-drag-readout').textContent = 'Preset loaded into the editor — edit it, then press Apply.';
  if (lastSafeguard) renderPresetLabels(lastSafeguard);
  document.getElementById('gpu-pending-bar').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}
function clearPending() {
  pendingPreset = null;
  loadedBaseline = null;
  presetEditing = false;
  updateEditState();
  document.getElementById('gpu-pending-bar').style.display = 'none';
  if (lastSafeguard) renderPresetLabels(lastSafeguard);
}
document.getElementById('gpu-pending-apply').addEventListener('click', () => document.getElementById('gpu-save').click());
document.getElementById('gpu-pending-discard').addEventListener('click', () => {
  document.getElementById('gpu-reset-changes').click();
  clearPending();
});
for (const id of Object.keys(GPU_PRESET_NAMES)) {
  const btnId = id === 'factory_baseline' ? 'gpu-load-baseline' : `gpu-oc-${id}`;
  document.getElementById(btnId).addEventListener('click', () => loadPresetIntoEditor(id));
}
document.getElementById('gpu-advanced-save').addEventListener('click', async () => {
  const body = {};
  document.querySelectorAll('#gpu-advanced-fields [data-field]').forEach(el => {
    const meta = ADVANCED_FIELD_META[el.dataset.field];
    let value = el.value;
    if (meta.type === 'bool') value = value === 'true';
    else if (meta.type === 'int') value = parseInt(value, 10);
    else if (meta.type === 'float') value = parseFloat(value);
    body[el.dataset.field] = value;
  });
  const result = await API.post('/api/gpu-tuner/advanced', body);
  if (handleResult(result, 'Advanced governor settings saved')) loadGpu();
});
document.getElementById('gpu-revert').addEventListener('click', async () => {
  const result = await API.post('/api/gpu-tuner/revert');
  if (handleResult(result, 'Reverted to backup config')) loadGpu();
});
document.getElementById('gpu-restart-governor').addEventListener('click', async () => {
  const statusEl = document.getElementById('gpu-restart-status');
  statusEl.textContent = 'Restarting…';
  statusEl.className = 'hint';
  const result = await API.post('/api/gpu-tuner/restart-governor');
  if (!result.ok) {
    statusEl.textContent = `Restart failed: ${result.error}`;
    statusEl.className = 'hint bad';
    toast(result.error, 'error');
    return;
  }
  const status = result.governor_status;
  const goodStates = ['active', 'activating', 'reloading'];
  statusEl.textContent = `Governor status after restart: ${status}`;
  statusEl.className = 'hint ' + (goodStates.includes(status) ? 'good' : 'bad');
  toast(`Governor restarted — status: ${status}`, goodStates.includes(status) ? 'success' : 'error');
});

async function refreshGpuCustom() {
  const { ok, data } = await API.get('/api/gpu-tuner/custom');
  const btn = document.getElementById('gpu-oc-custom');
  if (!btn) return;
  const has = ok && data;
  btn.style.display = has ? '' : 'none';
  if (has) {
    const top = [...data.safe_points].sort((a, b) => a.frequency - b.frequency).pop();
    btn.dataset.base = `Custom — ${data.freq_max || top.frequency}MHz`;
    btn.textContent = btn.dataset.base;
  }
  if (lastSafeguard) renderPresetLabels(lastSafeguard);
}
document.getElementById('gpu-save-custom').addEventListener('click', async () => {
  const result = await API.post('/api/gpu-tuner/custom');
  if (handleResult(result, 'Saved as your Custom GPU preset')) refreshGpuCustom();
});
document.getElementById('gpu-refresh').addEventListener('click', loadGpu);

// ---------------------------------------------------------------- Fan curve
// Rewritten: this board has ONE physical fan header, not separate
// CPU/GPU/VRAM zones — the old 3-curve design was wrong on two counts:
// wrong hwmon index (guessed hwmon2, real board is hwmon0) AND wrong
// premise (assumed 3 independently-controllable fans that don't exist).
// Default curve breakpoints still anchored to the owner's manual, Section
// 5 thermal table (<70°C normal, 70-85°C normal under load, 85-90°C
// elevated, >90°C throttle) — that table was written against GPU edge
// temp, reused here as a starting assumption for whichever sensor is picked.
const FAN_CURVE_DEFAULT_POINTS = [[50, 25], [70, 45], [85, 75], [90, 100]];

let fanEditor = null;
let selectedFanPwm = null;

function populateFanDiscoverSelect(availableHwmon) {
  const select = document.getElementById('fan-discover-select');
  const pwmOptions = availableHwmon.flatMap(chip => chip.pwms.map(p => ({ chip: chip.chip, path: p })));
  select.innerHTML = pwmOptions.map(o => `<option value="${o.path}">${o.chip}: ${o.path}</option>`).join('');
}

function renderFanPointsTable() {
  const table = document.getElementById('fan-points-table');
  if (!fanEditor) return;
  let html = '<tr><th>Temp (°C)</th><th>Fan %</th><th></th></tr>';
  fanEditor.points.forEach(([temp, pct], i) => {
    html += `<tr>
      <td><input type="number" data-idx="${i}" data-field="temp" class="fan-point-input" value="${temp}" min="20" max="100" step="1"></td>
      <td><input type="number" data-idx="${i}" data-field="pct" class="fan-point-input" value="${pct}" min="0" max="100" step="5"></td>
      <td><button data-idx="${i}" class="fan-point-remove secondary">Remove</button></td>
    </tr>`;
  });
  table.innerHTML = html;

  table.querySelectorAll('.fan-point-input').forEach(input => {
    input.addEventListener('change', () => {
      const idx = parseInt(input.dataset.idx, 10);
      const field = input.dataset.field;
      const value = parseFloat(input.value);
      const pts = fanEditor.points.map(p => [...p]);
      if (field === 'temp') pts[idx][0] = value; else pts[idx][1] = value;
      pts.sort((a, b) => a[0] - b[0]);
      fanEditor.setPoints(pts);
      renderFanPointsTable();
    });
  });
  table.querySelectorAll('.fan-point-remove').forEach(btn => {
    btn.addEventListener('click', () => {
      if (fanEditor.points.length <= 2) { toast('Need at least two points', 'error'); return; }
      const idx = parseInt(btn.dataset.idx, 10);
      const pts = fanEditor.points.filter((_, i) => i !== idx);
      fanEditor.setPoints(pts);
      renderFanPointsTable();
    });
  });
}

async function loadFan() {
  const { ok, data, error } = await API.get('/api/fan-curve');
  if (!ok) { toast(error, 'error'); return; }

  // No fan chip visible: newer kernels ship the driver but never load it.
  // Load it automatically (one password prompt, once per session).
  if (!data.fan_chip_present && !data.fan_driver_attempted && !loadFan._retrying) {
    toast('No fan chip found — loading the fan driver…', 'info');
    const r = await API.post('/api/fan-driver/ensure', {});
    loadFan._retrying = true;
    if (r.ok && r.data && r.data.present) {
      toast('Fan driver loaded and set to load at every boot', 'success');
    } else {
      toast('Could not load the fan driver: ' + ((r.data && r.data.message) || r.error || 'unknown'), 'error');
    }
    const again = await loadFan();
    loadFan._retrying = false;
    return again;
  }
  const fanMissing = document.getElementById('fan-driver-missing');
  if (fanMissing) fanMissing.style.display = data.fan_chip_present ? 'none' : 'block';

  populateFanDiscoverSelect(data.available_hwmon);

  // Default to the confirmed-by-ear channel if no curve saved yet — no
  // need to run discovery again on a fresh setup, that was a one-time
  // finding for this board design, not something to repeat every time.
  const curve = data.curve || { pwm: data.confirmed_pwm, sensor: 'cpu_tctl', points: FAN_CURVE_DEFAULT_POINTS };
  selectedFanPwm = curve.pwm;
  document.getElementById('fan-sensor-select').value = curve.sensor || 'cpu_tctl';
  document.getElementById('fan-selected-channel-path').textContent = selectedFanPwm || '—';
  const daemonStatusEl = document.getElementById('fan-daemon-status');
  daemonStatusEl.textContent = data.daemon_active ? 'active' : 'off';
  daemonStatusEl.className = data.daemon_active ? 'good' : 'bad';

  const canvas = document.getElementById('fan-canvas');
  if (!fanEditor) {
    fanEditor = new CurveEditor(canvas, {
      xMin: 20, xMax: 100, yMin: 0, yMax: 100,
      xStep: 1, yStep: 5,
      xLabel: 'Temp (°C)', yLabel: 'Fan %',
      points: curve.points, color: '#38bdf8',
      onChange: () => renderFanPointsTable(),
    });
  } else {
    fanEditor.setPoints(curve.points);
  }
  renderFanPointsTable();

  const customBtn = document.getElementById('fan-preset-custom');
  if (customBtn) customBtn.textContent = data.custom_curve ? 'Custom' : 'Custom (none saved)';

  const daemonBtn = document.getElementById('fan-daemon-toggle');
  daemonBtn.textContent = data.daemon_active ? 'Disable Background Daemon' : 'Enable Background Daemon';

  // Once enabled, systemctl enable --now makes this persist across every
  // future reboot on its own — no need to re-enable on every app launch.
  // This is just a nudge for the one real gap: a curve saved but the
  // daemon never actually turned on, so nothing is acting on it yet.
  if (data.curve && !data.daemon_active) {
    toast('You have a saved fan curve, but the background daemon isn\'t running — click "Enable Background Daemon" on the Fan Curve tab to actually apply it', 'error');
  }
}

document.getElementById('fan-discover-100').addEventListener('click', async () => {
  const pwm_id = document.getElementById('fan-discover-select').value;
  if (!pwm_id) return;
  const result = await API.post('/api/fan-curve/manual', { pwm_id, percent: 100 });
  if (result.ok) {
    document.getElementById('fan-discover-status').textContent = `${pwm_id} set to 100% — listen for the fan. If nothing changed, click "Set 40%" and try the next channel.`;
  } else {
    toast(result.error, 'error');
  }
});
document.getElementById('fan-discover-40').addEventListener('click', async () => {
  const pwm_id = document.getElementById('fan-discover-select').value;
  if (!pwm_id) return;
  const result = await API.post('/api/fan-curve/manual', { pwm_id, percent: 40 });
  if (result.ok) {
    document.getElementById('fan-discover-status').textContent = `${pwm_id} set back to 40% (safe default).`;
  } else {
    toast(result.error, 'error');
  }
});
document.getElementById('fan-discover-use').addEventListener('click', () => {
  const pwm_id = document.getElementById('fan-discover-select').value;
  if (!pwm_id) return;
  selectedFanPwm = pwm_id;
  document.getElementById('fan-selected-channel-path').textContent = `${selectedFanPwm} (not saved yet — click Save Curve below)`;
  document.getElementById('fan-discover-status').textContent = `Selected ${pwm_id} for the curve below. Remember to click "Save Curve" to make it stick.`;
});

document.getElementById('fan-reset-default').addEventListener('click', () => {
  fanEditor.setPoints(FAN_CURVE_DEFAULT_POINTS.map(p => [...p]));
  renderFanPointsTable();
  toast('Reset to recommended curve — not saved yet, click Save Curve to apply', 'success');
});
document.getElementById('fan-add-point').addEventListener('click', () => {
  const pts = fanEditor.points.map(p => [...p]);
  const lastTemp = pts.length ? pts[pts.length - 1][0] : 50;
  const newTemp = Math.min(100, lastTemp + 5);
  const lastPct = pts.length ? pts[pts.length - 1][1] : 25;
  pts.push([newTemp, lastPct]);
  pts.sort((a, b) => a[0] - b[0]);
  fanEditor.setPoints(pts);
  renderFanPointsTable();
});
['quiet', 'balanced', 'aggressive', 'custom'].forEach((name) => {
  document.getElementById(`fan-preset-${name}`).addEventListener('click', async () => {
    const result = await API.post('/api/fan-curve/preset', { name });
    if (handleResult(result, `Fan curve set to ${name.charAt(0).toUpperCase() + name.slice(1)}`)) loadFan();
  });
});
document.getElementById('fan-save-custom').addEventListener('click', async () => {
  const curve = { sensor: document.getElementById('fan-sensor-select').value, points: fanEditor.points };
  const result = await API.post('/api/fan-curve/custom', { curve });
  if (handleResult(result, 'Saved as your Custom fan preset')) loadFan();
});
document.getElementById('fan-save').addEventListener('click', async () => {
  if (!selectedFanPwm) {
    toast('Pick a channel in Step 1 first — no PWM path selected yet', 'error');
    return;
  }
  const curve = {
    pwm: selectedFanPwm,
    sensor: document.getElementById('fan-sensor-select').value,
    points: fanEditor.points,
  };
  // Informational only, never blocks — a curve that decreases in % as temp
  // rises is unusual for real cooling use, but a legitimate way to
  // deliberately make the fan loud at low temp just to confirm the daemon
  // is actually alive and controlling it, since a normal curve gives you
  // nothing to listen for at idle.
  const pts = curve.points;
  const nonMonotonic = pts.some((p, i) => i > 0 && p[1] < pts[i - 1][1]);
  if (nonMonotonic) {
    toast('Note: this curve decreases in speed as temp rises somewhere — fine if that\'s intentional (e.g. testing), unusual for real cooling use', 'success');
  }
  const go = await showConfirmModal(
    '⚠ Saving a curve alone doesn\'t do anything',
    '<p>The background daemon has to be enabled for this curve to actually run — otherwise the fan just stays wherever it already was.</p><p>"Save Curve" only writes the curve to disk. Use <strong>Enable Background Daemon</strong> afterwards if it is not already on.</p>',
    'Save Curve'
  );
  if (!go) return;
  const result = await API.post('/api/fan-curve', { curve });
  if (handleResult(result, 'Fan curve saved')) loadFan();
});
document.getElementById('fan-daemon-toggle').addEventListener('click', async (e) => {
  const enabling = e.target.textContent.startsWith('Enable');
  const result = await API.post('/api/fan-curve/daemon', { enable: enabling });
  if (handleResult(result, enabling ? 'Fan daemon enabled' : 'Fan daemon disabled')) {
    e.target.textContent = enabling ? 'Disable Background Daemon' : 'Enable Background Daemon';
  }
});
document.getElementById('fan-refresh').addEventListener('click', loadFan);

// ---------------------------------------------------------------- Settings (custom background)
let _backdropImageUrl = null; // cached so opacity dragging doesn't re-fetch the image on every tick

function _fitModeCSS(mode) {
  switch (mode) {
    case 'fit':     return { size: 'contain', repeat: 'no-repeat', position: 'center' };
    case 'stretch': return { size: '100% 100%', repeat: 'no-repeat', position: 'center' };
    case 'center':  return { size: 'auto', repeat: 'no-repeat', position: 'center' };
    case 'tile':    return { size: 'auto', repeat: 'repeat', position: 'top left' };
    case 'fill':
    default:        return { size: 'cover', repeat: 'no-repeat', position: 'center' };
  }
}

function updateBackdropFit(mode) {
  const fit = _fitModeCSS(mode);
  const backdrop = document.getElementById('app-backdrop');
  // Two comma-separated values per property: first applies to the scrim
  // gradient layer (always full-cover, regardless of the image's own fit
  // mode — the legibility scrim must always fill the whole viewport, or
  // text becomes unreadable in any gaps the image's fit mode leaves
  // uncovered — e.g. Fit/Center can leave empty space around the image).
  // Second value applies to the actual image layer, per the chosen mode.
  backdrop.style.backgroundSize = `cover, ${fit.size}`;
  backdrop.style.backgroundRepeat = `no-repeat, ${fit.repeat}`;
  backdrop.style.backgroundPosition = `center, ${fit.position}`;
}


// ---------------------------------------------------------------- Skins
function applySkinColors() {
  const cs = getComputedStyle(document.documentElement);
  const accent = cs.getPropertyValue('--accent').trim();
  const keys = ['cpu_tctl', 'cpu_freq_mhz_max', 'cpu_load_pct', 'gpu_edge', 'gpu_clock_estimated_mhz', 'gpu_load_pct', 'fan_rpm'];
  keys.forEach((k, i) => {
    const v = cs.getPropertyValue(`--g${i + 1}`).trim();
    for (const obj of [gauges && gauges[k], sparks && sparks[k]]) {
      if (!obj) continue;
      if (!obj._defaultAccent) obj._defaultAccent = obj.accent;
      obj.accent = v || obj._defaultAccent;
      if (obj.draw) obj.draw();
    }
  });
  for (const ed of [typeof gpuEditor !== 'undefined' && gpuEditor, typeof cpuCurve !== 'undefined' && cpuCurve, typeof fanEditor !== 'undefined' && fanEditor]) {
    if (ed) { ed.color = accent; ed.draw(); }
  }
}
function setSkinAttr(name) {
  if (name && name !== 'default') document.documentElement.setAttribute('data-skin', name);
  else document.documentElement.removeAttribute('data-skin');
  try { localStorage.setItem('zen-skin', name && name !== 'default' ? name : ''); } catch (e) {}
  document.querySelectorAll('.skin-choice').forEach(b => b.classList.toggle('active', b.dataset.skin === (name || 'default')));
  if (window.ZenSkins) ZenSkins.apply(name || 'default');
  applySkinColors();
}
document.querySelectorAll('.skin-choice').forEach(b => b.addEventListener('click', async () => {
  setSkinAttr(b.dataset.skin);
  const r = await API.post('/api/settings/skin', { skin: b.dataset.skin });
  if (!r.ok) toast(r.error || 'Could not save skin', 'error');
}));

async function applyBackdrop(data) {
  const backdrop = document.getElementById('app-backdrop');
  if (data.has_custom_background) {
    // Bug found by actually looking at a screenshot: applying element-level
    // `opacity` faded the dark legibility scrim right along with the image,
    // defeating the scrim's whole purpose — at 35% "opacity" the page was
    // nearly unreadable. Fix: bake the scrim into the background gradient
    // itself (always dark enough to read text) and keep element opacity at
    // 1 always — the user's slider only controls how strong that baked-in
    // scrim is, never lets it disappear entirely.
    if (!_backdropImageUrl) {
      _backdropImageUrl = `/api/settings/background-image?t=${Date.now()}`; // cache-bust once, not per opacity tick
    }
    updateBackdropScrim(data.background_opacity);
    updateBackdropFit(data.background_fit || 'fill');
    backdrop.style.opacity = '1';
    document.body.classList.add('has-custom-bg');
  } else {
    _backdropImageUrl = null;
    document.body.classList.remove('has-custom-bg');
    backdrop.style.opacity = '0';
    backdrop.style.backgroundImage = 'none';
  }
}

function updateBackdropScrim(userOpacity) {
  if (!_backdropImageUrl) return;
  userOpacity = Math.max(0, Math.min(1, userOpacity));
  const scrimAlpha = Math.max(0.45, 0.85 - userOpacity * 0.5); // floor of .45 even at max requested visibility
  document.getElementById('app-backdrop').style.backgroundImage =
    `linear-gradient(rgba(11,12,16,${scrimAlpha}), rgba(11,12,16,${scrimAlpha})), url('${_backdropImageUrl}')`;
}

async function loadSettingsTab() {
  const { ok, data, error } = await API.get('/api/settings');
  if (!ok) { toast(error, 'error'); return; }
  applyBackdrop(data);
  setSkinAttr(data.skin || 'default');
  const opacitySlider = document.getElementById('settings-bg-opacity');
  opacitySlider.value = data.background_opacity;
  document.getElementById('settings-bg-opacity-value').textContent = `${Math.round(data.background_opacity * 100)}%`;
  document.getElementById('settings-bg-fit').value = data.background_fit || 'fill';
  document.getElementById('settings-bg-status').textContent = data.has_custom_background
    ? 'Custom background active.'
    : 'No custom background set — using the default.';
  document.getElementById('settings-bg-clear').disabled = !data.has_custom_background;
  loadDeckyStatus();
}

async function loadDeckyStatus() {
  const { ok, data } = await API.get('/api/decky/status');
  const loaderEl = document.getElementById('decky-loader-status');
  const pluginEl = document.getElementById('decky-plugin-status');
  if (!ok || !data) {
    loaderEl.textContent = 'unknown';
    pluginEl.textContent = 'unknown';
    return;
  }
  if (data.decky_installed === null) {
    loaderEl.textContent = 'check failed';
    loaderEl.className = 'bad';
  } else {
    loaderEl.textContent = data.decky_installed ? 'installed' : 'not installed';
    loaderEl.className = data.decky_installed ? 'good' : 'warn';
  }
  if (data.plugin_installed === null) {
    pluginEl.textContent = 'check failed';
    pluginEl.className = 'bad';
  } else {
    pluginEl.textContent = data.plugin_installed ? 'installed' : 'not installed';
    pluginEl.className = data.plugin_installed ? 'good' : 'warn';
  }
  document.getElementById('decky-install-plugin').disabled = !data.bundled_plugin_ready;
}

document.getElementById('decky-refresh').addEventListener('click', loadDeckyStatus);

document.getElementById('decky-copy-cmd').addEventListener('click', async () => {
  const text = document.getElementById('decky-install-cmd').textContent;
  const btn = document.getElementById('decky-copy-cmd');
  let copied = false;
  // Most reliable: the desktop's own clipboard tool, via the app backend.
  try {
    const r = await API.post('/api/clipboard', { text });
    if (r && r.ok) copied = true;
  } catch (e) {}
  // Browser paths next
  // Modern path first — works in a real browser and in most current
  // embedded webviews (pywebview's Qt WebEngine included) on localhost.
  if (!copied && navigator.clipboard && navigator.clipboard.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      copied = true;
    } catch (e) {
      // Falls through — some embedded webview builds restrict the
      // Clipboard API even on localhost.
    }
  }
  if (!copied) {
    // Older/restricted-webview fallback: a temporary offscreen textarea
    // and the legacy execCommand copy path.
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.style.position = 'fixed';
    textarea.style.left = '-9999px';
    document.body.appendChild(textarea);
    textarea.select();
    try {
      copied = document.execCommand('copy');
    } catch (e) {
      copied = false;
    }
    document.body.removeChild(textarea);
  }
  if (copied) {
    const original = btn.textContent;
    btn.textContent = 'Copied!';
    setTimeout(() => { btn.textContent = original; }, 1500);
    return;
  }
  // Last resort, genuinely different from both attempts above rather than
  // a third variation on the same theme: both prior methods need
  // programmatic clipboard WRITE permission, which some embedded webviews
  // (pywebview's Qt WebEngine among them) restrict entirely regardless of
  // which API asks — so they can fail for the identical underlying reason
  // and aren't real independent fallbacks. This needs no such permission:
  // just a normal, ordinary text selection the user copies themselves.
  showConfirmModal(
    'Copy manually',
    `<p>Automatic copy isn't available here. The command is pre-selected below — press Ctrl+C (or Cmd+C):</p>
     <input id="decky-copy-manual-input" type="text" readonly value="${text.replace(/"/g, '&quot;')}"
            style="width:100%; padding:8px; margin-top:8px; background:var(--bg); color:var(--text); border:1px solid var(--border); border-radius:6px; font-family:monospace; font-size:12px;">`,
    'Done'
  );
  // Don't await the modal's promise before doing this — it only resolves
  // once the user dismisses the modal, which would mean focusing/selecting
  // the input AFTER it's already gone. The modal's HTML and visibility are
  // set synchronously inside showConfirmModal before that promise is even
  // created, so the element already exists in the DOM at this point.
  setTimeout(() => {
    const manualInput = document.getElementById('decky-copy-manual-input');
    if (manualInput) {
      manualInput.focus();
      manualInput.select();
    }
  }, 50);
});

document.getElementById('decky-install-loader').addEventListener('click', async () => {
  const statusEl = document.getElementById('decky-action-status');
  const installBtn = document.getElementById('decky-install-loader');
  const ok = await showConfirmModal(
    'Try automated Decky Loader install',
    '<p>The official installer may need an interactive password prompt this app can\'t provide — confirmed on real hardware to time out. Worth one try, but the manual command above is the reliable path right now.</p>',
    'Try Anyway'
  );
  if (!ok) return;

  installBtn.disabled = true;
  const startTime = Date.now();
  statusEl.className = 'hint';
  const tick = () => {
    const elapsed = Math.floor((Date.now() - startTime) / 1000);
    statusEl.innerHTML = `<span class="spinner"></span>Running installer… ${elapsed}s elapsed (may time out around 180s if it's waiting for a prompt)`;
  };
  tick();
  const tickInterval = setInterval(tick, 1000);

  const result = await API.post('/api/decky/install-decky');
  clearInterval(tickInterval);
  installBtn.disabled = false;
  if (result.output) console.log('decky installer output:', result.output);
  if (result.ok) {
    statusEl.textContent = 'Decky Loader installer finished.';
    statusEl.className = 'hint good';
  } else {
    statusEl.textContent = `${result.error}`;
    statusEl.className = 'hint bad';
  }
  loadDeckyStatus();
});

document.getElementById('decky-install-plugin').addEventListener('click', async () => {
  const statusEl = document.getElementById('decky-action-status');
  const pluginBtn = document.getElementById('decky-install-plugin');
  pluginBtn.disabled = true;
  statusEl.innerHTML = '<span class="spinner"></span>Installing Quick Access plugin…';
  statusEl.className = 'hint';
  const result = await API.post('/api/decky/install-plugin');
  pluginBtn.disabled = false;
  if (result.output) console.log('plugin install output:', result.output);
  if (result.ok) {
    statusEl.textContent = 'Quick Access plugin installed. Restart Game Mode (or reload Decky) to see it.';
    statusEl.className = 'hint good';
  } else {
    statusEl.textContent = result.error;
    statusEl.className = 'hint bad';
  }
  loadDeckyStatus();
});

document.getElementById('settings-bg-fit').addEventListener('change', async (e) => {
  updateBackdropFit(e.target.value); // live-preview immediately
  const result = await API.post('/api/settings/background/fit', { fit: e.target.value });
  handleResult(result, 'Background fit updated');
});

document.getElementById('settings-bg-choose').addEventListener('click', () => {
  document.getElementById('settings-bg-file').click();
});
document.getElementById('settings-bg-file').addEventListener('change', async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const formData = new FormData();
  formData.append('file', file);
  const r = await fetch('/api/settings/background', { method: 'POST', body: formData });
  const result = await r.json();
  if (handleResult(result, 'Background updated')) {
    applyBackdrop(result.data);
    loadSettingsTab();
  }
  e.target.value = ''; // allow re-choosing the same file later
});
document.getElementById('settings-bg-clear').addEventListener('click', async () => {
  const r = await fetch('/api/settings/background', { method: 'DELETE' });
  const result = await r.json();
  if (handleResult(result, 'Background cleared')) {
    applyBackdrop(result.data);
    loadSettingsTab();
  }
});
document.getElementById('settings-bg-opacity').addEventListener('input', (e) => {
  // Live-preview immediately, save (debounced via 'change') separately.
  document.getElementById('settings-bg-opacity-value').textContent = `${Math.round(e.target.value * 100)}%`;
  updateBackdropScrim(parseFloat(e.target.value));
});
document.getElementById('settings-bg-opacity').addEventListener('change', async (e) => {
  const result = await API.post('/api/settings/background/opacity', { opacity: parseFloat(e.target.value) });
  handleResult(result, 'Opacity saved');
});

// ---------------------------------------------------------------- Boot safeguard banner + preset labels
const GPU_PRESET_BUTTONS = {
  factory_baseline: 'gpu-load-baseline',
  custom: 'gpu-oc-custom',
  conservative_air: 'gpu-oc-conservative_air',
  tested_air: 'gpu-oc-tested_air',
  good_air: 'gpu-oc-good_air',
};
function _curveText(c) { return c ? `${c.label} (${c.summary})` : 'unknown'; }
let pendingPreset = null;
let lastSafeguard = null;
function renderPresetLabels(sf) {
  lastSafeguard = sf;
  if (typeof lastOcData !== 'undefined' && lastOcData) applyCpuCustom(lastOcData);
  for (const [pid, btnId] of Object.entries(GPU_PRESET_BUTTONS)) {
    const btn = document.getElementById(btnId);
    if (!btn) continue;
    if (!btn.dataset.base) btn.dataset.base = btn.textContent;
    const tags = [];
    if (sf.active && sf.active.preset === pid) tags.push(sf.trial ? 'ACTIVE · TRIAL' : 'ACTIVE');
    if (sf.proven && sf.proven.preset === pid && !(sf.active && sf.active.preset === pid && !sf.trial)) tags.push('rollback target');
    if (pendingPreset === pid) tags.push('loaded, not applied');
    if (sf.last_applied && sf.last_applied.preset === pid && !(sf.active && sf.active.preset === pid)) tags.push('last applied');
    btn.textContent = tags.length ? `${btn.dataset.base}  [${tags.join(' · ')}]` : btn.dataset.base;
    btn.classList.toggle('preset-active', !!(sf.active && sf.active.preset === pid));
    btn.classList.toggle('preset-rollback', !!(sf.proven && sf.proven.preset === pid));
    btn.classList.toggle('preset-pending', pendingPreset === pid);
  }
  const sum = document.getElementById('gpu-safeguard-summary');
  if (!sum) return;
  const lines = [];
  lines.push('Running now: ' + (sf.active ? sf.active.label : 'unknown') +
    (sf.trial ? (sf.stage === 'session' ? ' — ON TRIAL (needs 5 min stable)' : ' — held 5 min, needs one full restart to be confirmed') : ' — proven'));
  if (sf.proven && !(sf.active && sf.proven.summary === sf.active.summary && !sf.trial)) lines.push('Rollback target: ' + _curveText(sf.proven));
  if (sf.last_applied && sf.active && sf.last_applied.summary !== sf.active.summary) lines.push('Last applied (not running): ' + _curveText(sf.last_applied));
  if (sf.trial && sf.gpu_rollback_target_proven === false) lines.push('Note: no curve has been proven on this unit yet, so a rollback goes back to the original saved config.');
  const rb = document.getElementById('gpu-rollback-count');
  if (rb) rb.textContent = `Automatic rollbacks on this unit: ${sf.rollback_count || 0}`;
  const sc = document.getElementById('gpu-save-custom');
  if (sc) {
    const okToSave = !!(sf.active && !sf.trial && (sf.active.preset === null || sf.active.preset === 'custom'));
    sc.disabled = !okToSave;
    const cs = document.getElementById('gpu-custom-status');
    if (cs) cs.textContent = okToSave ? 'This curve has passed the safeguard — you can keep it as Custom.'
      : 'Unlocks after an edited curve is applied, runs 5 minutes stable, and survives a full restart.';
  }
  sum.innerHTML = '';
  lines.forEach(t => { const d = document.createElement('div'); d.textContent = t; sum.appendChild(d); });
  const recent = (sf.history || []).slice(-4).reverse();
  { const eb = document.getElementById('gpu-safeguard-events'); if (eb) eb.innerHTML = ''; }
  if (recent.length) {
    const det = document.createElement('details');
    const sm = document.createElement('summary');
    sm.textContent = 'Recent safeguard events';
    det.appendChild(sm);
    recent.forEach(h => {
      const d = document.createElement('div');
      d.textContent = `${h.time.replace('T', ' ').slice(0, 19)}  ${h.event}: ${h.detail}`;
      det.appendChild(d);
    });
    const evBox = document.getElementById('gpu-safeguard-events');
    if (evBox) { evBox.innerHTML = ''; evBox.appendChild(det); }
  }
}
async function loadSafeguard() {
  const { ok, data } = await API.get('/api/safeguard');
  const el = document.getElementById('safeguard-banner');
  if (!ok || !data || !el) return;
  renderPresetLabels(data);
  if (data.rolled_back) {
    el.style.display = 'block';
    el.innerHTML = '';
    const msg = document.createElement('span');
    msg.textContent = '⚠ Automatic rollback' + (data.rolled_back_at ? ' (' + data.rolled_back_at.replace('T', ' ').slice(0, 16) + ')' : '') +
      ': ' + data.rolled_back + '. The unit is running the last known-good settings.';
    const btn = document.createElement('button');
    btn.className = 'secondary';
    btn.style.marginLeft = '12px';
    btn.textContent = 'Dismiss';
    btn.addEventListener('click', async () => { await API.post('/api/safeguard/dismiss'); loadSafeguard(); });
    el.append(msg, btn);
  } else if (data.cpu_trial) {
    el.style.display = 'block';
    el.textContent = data.cpu_stage === 'session'
      ? '🛡 New permanent CPU overclock is on trial. If the unit freezes in the next 5 minutes, the next start switches it off (or puts the previous proven one back).'
      : '🛡 CPU overclock held 5 minutes. It is confirmed after the next restart stays up 3 minutes and passes a short all-core load check. One failure switches it off automatically.';
  } else if (data.trial) {
    el.style.display = 'block';
    el.textContent = data.stage === 'session'
      ? '🛡 New GPU settings are on trial. If the unit freezes in the next 5 minutes, a restart rolls them back automatically.'
      : '🛡 GPU settings held for 5 minutes. They become permanent after the next restart stays up for 3 minutes; if that restart fails, they roll back automatically.';
  } else {
    el.style.display = 'none';
  }
}

// ---------------------------------------------------------------- CU count refresh
document.addEventListener('click', async (ev) => {
  const card = ev.target.closest && ev.target.closest('#cu-card');
  if (!card || card.dataset.busy) return;
  card.dataset.busy = '1';
  const val = card.querySelector('.value');
  const old = val.textContent;
  val.textContent = 'reading…';
  const r = await API.post('/api/cu-count/refresh');
  delete card.dataset.busy;
  if (r.ok) { toast('CU count: ' + (r.data && r.data.cu_count), 'success'); }
  else { val.textContent = old; toast(r.error || 'Could not read the CU count', 'error'); }
  loadMonitor();
});

// ---------------------------------------------------------------- Boot
loadSafeguard();
setInterval(loadSafeguard, 15000);
loadMonitor();
loadOc(); // unprivileged now — safe to check at boot, no surprise auth prompt
loadFan(); // also unprivileged (systemctl is-active is a plain status query) — lets us nudge if a curve is saved but the daemon isn't running yet, without auto-triggering the privileged enable itself
API.get('/api/settings').then(({ ok, data }) => { if (ok) { applyBackdrop(data); setSkinAttr(data.skin || 'default'); } }); // apply any saved custom background immediately, regardless of which tab is active
setInterval(loadMonitor, 4000);

document.addEventListener('DOMContentLoaded', () => {
  const btn = document.getElementById('fan-driver-retry');
  if (btn) btn.addEventListener('click', async () => {
    const r = await API.post('/api/fan-driver/ensure', { force: true });
    toast(r.ok && r.data && r.data.present ? 'Fan driver loaded' : 'Could not load the fan driver: ' + ((r.data && r.data.message) || r.error || 'unknown'),
          r.ok && r.data && r.data.present ? 'success' : 'error');
    loadFan();
  });
});


// ---------- Updates ----------
let updPoll = null;
let updInfo = null;
const fmtMB = (n) => (n / 1048576).toFixed(0) + ' MB';

function updShowBadge(on) {
  const b = document.getElementById('update-badge');
  if (b) b.hidden = !on;
}

function updRender(info, st) {
  document.getElementById('upd-current').textContent = 'v' + info.current;
  document.getElementById('upd-latest').textContent = info.latest ? 'v' + info.latest : '—';
  const main = document.getElementById('upd-main');
  const msg = document.getElementById('upd-message');
  const prog = document.getElementById('upd-progress');
  const progText = document.getElementById('upd-progress-text');
  const phase = st ? st.phase : 'idle';
  const busy = ['downloading', 'verifying', 'installing'].includes(phase);
  msg.textContent = info.message || (info.update_available ? `Version ${info.latest} is available.` : '');
  if (info.update_available && info.installable) msg.textContent = `Version ${info.latest} is available (${fmtMB(info.size)}).`;
  main.hidden = !(info.update_available && info.installable);
  main.disabled = busy;
  main.textContent = phase === 'ready' ? 'Install and restart' : 'Update now';
  document.getElementById('upd-check').disabled = busy;
  prog.hidden = progText.hidden = !busy && phase !== 'ready';
  if (phase === 'downloading') {
    const pct = st.total ? Math.min(100, st.bytes / st.total * 100) : 0;
    document.getElementById('upd-bar').style.width = pct + '%';
    progText.textContent = `Downloading… ${fmtMB(st.bytes)} of ${fmtMB(st.total)}`;
  } else if (phase === 'verifying') {
    document.getElementById('upd-bar').style.width = '100%';
    progText.textContent = 'Checking the download…';
  } else if (phase === 'installing') {
    document.getElementById('upd-bar').style.width = '100%';
    progText.textContent = 'Installing — enter your password if asked. The app will then close and reopen by itself.';
  } else if (phase === 'ready') {
    document.getElementById('upd-bar').style.width = '100%';
    progText.textContent = 'Downloaded and verified.';
  } else if (phase === 'error') {
    msg.textContent = 'Update failed: ' + st.error;
  }
  const notes = document.getElementById('upd-notes');
  document.getElementById('upd-notes-wrap').hidden = !(info.update_available && info.notes);
  notes.textContent = info.notes || '';
  updShowBadge(info.update_available && info.installable);
}

async function updRefresh(force) {
  const [c, s] = await Promise.all([
    API.get('/api/update/check' + (force ? '?force=1' : '')),
    API.get('/api/update/status'),
  ]);
  if (!c.ok) return;
  updInfo = c.data;
  const st = s.ok ? s.data : null;
  updRender(updInfo, st);
  if (st && st.result && st.result.rc !== 0) {
    toast('The last update did not install: ' + (st.result.log || 'see log').trim().split('\n').pop(), 'error');
    API.post('/api/update/result', {});
  }
  return st;
}

function updStartPolling() {
  if (updPoll) return;
  updPoll = setInterval(async () => {
    const s = await API.get('/api/update/status');
    if (!s.ok) return;
    if (updInfo) updRender(updInfo, s.data);
    if (s.data.phase === 'ready' && updPoll) {
      clearInterval(updPoll); updPoll = null;
      updInstall();           // one click: download finishes -> install straight away
    } else if (s.data.phase === 'error' && updPoll) {
      clearInterval(updPoll); updPoll = null;
    }
  }, 700);
}

async function updInstall() {
  const r = await API.post('/api/update/install', {});
  if (!r.ok) { toast(r.error || 'Could not start the install', 'error'); return; }
  const st = await API.get('/api/update/status');
  if (st.ok && updInfo) updRender(updInfo, st.data);
  // The app is about to be replaced and restarted; if we are still here after
  // a while the install was refused (e.g. password prompt cancelled).
  const t0 = Date.now();
  const watch = setInterval(async () => {
    const s = await API.get('/api/update/status');
    if (!s.ok) return;                         // server gone = restarting
    if (s.data.result && s.data.result.rc !== 0) {
      clearInterval(watch);
      toast('Update was not installed' + (s.data.result.log ? ': ' + s.data.result.log.trim().split('\n').pop() : ''), 'error');
      API.post('/api/update/result', {});
      await updRefresh(true);
    } else if (Date.now() - t0 > 180000) { clearInterval(watch); }
  }, 2000);
}

async function loadUpdateTab() {
  await updRefresh(false);
  const s = await API.get('/api/settings');
  if (s.ok) document.getElementById('upd-auto').checked = s.data.update_check_on_launch !== false;
  const st = await API.get('/api/update/status');
  if (st.ok && ['downloading', 'verifying'].includes(st.data.phase)) updStartPolling();
}

document.getElementById('upd-check').addEventListener('click', async () => {
  document.getElementById('upd-message').textContent = 'Checking…';
  await updRefresh(true);
});
document.getElementById('upd-main').addEventListener('click', async () => {
  const st = await API.get('/api/update/status');
  if (st.ok && st.data.phase === 'ready') return updInstall();
  const r = await API.post('/api/update/download', {});
  if (!r.ok) { toast(r.error || 'Could not start the download', 'error'); return; }
  updStartPolling();
});
document.getElementById('upd-auto').addEventListener('change', (e) => {
  API.post('/api/settings/update-check', { enabled: e.target.checked });
});

// If the last update failed, tell the person once when the app reopens.
API.get('/api/update/status').then(({ ok, data }) => {
  if (ok && data.result && data.result.rc !== 0) {
    toast('The last update was not installed: ' + (data.result.log || '').trim().split('\n').pop(), 'error');
    API.post('/api/update/result', {});
  }
});

// Quiet check at startup (if enabled); only shows a badge and one toast.
API.get('/api/settings').then(async ({ ok, data }) => {
  if (!ok || data.update_check_on_launch === false) return;
  const c = await API.get('/api/update/check');
  if (c.ok && c.data.update_available && c.data.installable) {
    updInfo = c.data;
    updShowBadge(true);
    toast(`Update available: v${c.data.latest} — open the Updates tab`, 'success');
  }
});
