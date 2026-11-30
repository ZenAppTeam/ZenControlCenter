// Skin chrome: decorative DOM that some skins need beyond CSS.
// Only the Steampunk skin builds extra parts (lamp, pipe, dials, knobs, jewels).
// The dials are live: needles follow CPU / GPU temperature readings.
(function () {
  const STEAM = `
    <div class="sp-rail"><i class="sp-valve l"></i><div class="sp-dome"></div><i class="sp-valve r"></i></div>
    <div class="sp-lamp"><div class="ring"></div><div class="ring2"></div><div class="coil"></div><div class="bulb"></div></div>
    <div class="sp-shelf"></div>
    <div class="sp-edison l"><div class="base"></div><div class="neck"></div><div class="glass"></div></div>
    <div class="sp-edison r"><div class="base"></div><div class="neck"></div><div class="glass"></div></div>
    <div class="sp-mid">
      <div class="sp-dial"><div class="needle" data-key="cpu_tctl"></div><div class="hub"></div><small>CPU</small></div>
      <div class="sp-jewel g"><i>Z</i></div>
      <div class="sp-jewel r"><i>E</i></div>
      <div class="sp-jewel b"><i>N</i></div>
      <div class="sp-dial"><div class="needle" data-key="gpu_edge"></div><div class="hub"></div><small>GPU</small></div>
    </div>`;
  function apply(name) {
    const el = document.getElementById('skin-chrome');
    if (el) el.innerHTML = name === 'steampunk' ? STEAM : '';
  }
  document.addEventListener('zen-readings', (e) => {
    const r = e.detail || {};
    document.querySelectorAll('.sp-dial .needle').forEach(n => {
      const v = r[n.dataset.key];
      if (v == null) return;
      const pct = Math.max(0, Math.min(1, (v - 20) / 80));   // 20-100 degC across the dial
      n.style.transform = `rotate(${-120 + pct * 240}deg)`;
    });
  });
  window.ZenSkins = { apply };
})();
