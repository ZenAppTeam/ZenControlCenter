import * as React from "react";
import {
  ButtonItem,
  PanelSection,
  PanelSectionRow,
  ServerAPI,
  definePlugin,
} from "decky-frontend-lib";
import { useEffect, useState } from "react";
import logo from "./zen-control-center.svg";

const COLOR: Record<string, string> = {
  cyan: "#22d3ee",
  blue: "#3b82f6",
  orange: "#fb923c",
  amber: "#fbbf24",
  teal: "#2dd4bf",
  purple: "#c084fc",
  muted: "#8b93a7",
  bad: "#f87171",
  good: "#4ade80",
  track: "#2a2e3a",
};

// Skin palettes mirror the desktop app's skins (gauge colours g1..g7, accent,
// status colours). COLOR is updated in place when the skin is loaded.
const DEFAULT_COLOR: Record<string, string> = { ...COLOR, purple2: COLOR.purple };
const SKIN_PALETTES: Record<string, Record<string, string>> = {
  default: {},
  steampunk: { cyan: "#f0b24a", blue: "#3ec8d8", purple: "#7fe8c8", orange: "#ff7a50", amber: "#f6d070", purple2: "#c8955a", teal: "#58e0e8", muted: "#86a9aa", bad: "#ff6a50", good: "#6fe0a6", track: "#1d2d30" },
  teamred: { cyan: "#e60023", blue: "#ffb800", purple: "#3ecf5a", orange: "#ff4d5e", amber: "#ffb800", purple2: "#9b4dff", teal: "#37b4ff", muted: "#9a9a9a", bad: "#ff4d4d", good: "#3ecf5a", track: "#2a2a2a" },
  neon: { cyan: "#ff4fa0", blue: "#ff9a4d", purple: "#52e0ff", orange: "#ff7a4d", amber: "#ffd84d", purple2: "#b46bff", teal: "#46ffc0", muted: "#d6b9ee", bad: "#ff6a85", good: "#46ffc0", track: "#3a2358" },
};
const ACCENT = () => COLOR.cyan;

function applySkin(name: string) {
  Object.assign(COLOR, DEFAULT_COLOR, SKIN_PALETTES[name] ?? {});
}

function useSkin(serverAPI: ServerAPI): string {
  const [skin, setSkin] = useState<string>("default");
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const r = await callPlugin(serverAPI, "get_skin");
        const name = r && r.ok ? String(r.data) : "default";
        applySkin(name);
        if (alive) setSkin(name);
      } catch (e) {}
    })();
    return () => { alive = false; };
  }, []);
  return skin;
}

function Title({ serverAPI }: { serverAPI: ServerAPI }) {
  useSkin(serverAPI);
  return <div style={{ color: ACCENT() }}>zen Quick Access</div>;
}

async function callPlugin(serverAPI: ServerAPI, method: string, args: Record<string, any> = {}): Promise<any> {
  const response = await serverAPI.callPluginMethod<Record<string, any>, any>(method, args);
  if (!response.success) {
    return { ok: false, error: String(response.result) };
  }
  return response.result;
}

const GPU_TIERS = [
  { tier: "stock", label: "Stock — 1500MHz" },
  { tier: "low", label: "Low — 1850MHz" },
  { tier: "mid", label: "Mid — 2000MHz" },
  { tier: "high", label: "High — 2100MHz" },
];

const CPU_TIERS = [
  { tier: "stock", label: "Stock" },
  { tier: "low", label: "Low — 3700MHz" },
  { tier: "mid", label: "Mid — 3850MHz" },
  { tier: "high", label: "High — 3950MHz" },
];

// Custom slots are added only when the desktop app has saved one (after it
// passed the safeguard) — status.gpu_custom / status.cpu_custom.
function withCustom(base: { tier: string; label: string }[], customLabel: string | null) {
  return customLabel ? [...base, { tier: "custom", label: customLabel }] : base;
}

const FAN_CURVES = [
  { tier: "quiet", label: "Quiet" },
  { tier: "balanced", label: "Balanced" },
  { tier: "aggressive", label: "Aggressive" },
  { tier: "custom", label: "Custom" },
];

function Gauge({ value, max, label, unit, color }: { value: number | null; max: number; label: string; unit: string; color: string }) {
  const size = 78;
  const stroke = 7;
  const r = (size - stroke) / 2;
  const circumference = 2 * Math.PI * r;
  const pct = value == null ? 0 : Math.max(0, Math.min(1, value / max));
  const offset = circumference * (1 - pct);
  return (
    <div style={{ display: "inline-flex", flexDirection: "column", alignItems: "center", width: "78px" }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={COLOR.track} strokeWidth={stroke} />
        <circle
          cx={size / 2} cy={size / 2} r={r} fill="none" stroke={color} strokeWidth={stroke}
          strokeDasharray={circumference} strokeDashoffset={offset} strokeLinecap="round"
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
        <text x="50%" y="46%" textAnchor="middle" fill="#fff" fontSize="15" fontWeight="700">
          {value == null ? "—" : Math.round(value)}
        </text>
        <text x="50%" y="62%" textAnchor="middle" fill={COLOR.muted} fontSize="8">
          {unit}
        </text>
      </svg>
      <div style={{ color, fontSize: "10px", fontWeight: 600, marginTop: "2px", textAlign: "center" }}>{label}</div>
    </div>
  );
}

function ConfirmLine({ color, children }: { color: string; children: React.ReactNode }) {
  return <div style={{ color, fontSize: "12px", marginTop: "6px", opacity: 0.9 }}>✓ {children}</div>;
}

/** Prefixes the currently-active option's label with a checkmark, so the
 * matching button visibly shows it's the one that's live right now. */
function activeLabel(label: string, tier: string, activeTier: string | null | undefined) {
  return tier === activeTier ? `✓ ${label}` : label;
}

/** GPU labels: ✓ active (· trial), plus rollback-target / last-applied tags. */
function gpuLabel(label: string, tier: string, status: any) {
  const tags: string[] = [];
  if (tier === status?.active_gpu_tier) tags.push(status?.safeguard?.trial ? "✓ active · trial" : "✓ active");
  else {
    if (tier === status?.proven_gpu_tier) tags.push("rollback target");
    if (tier === status?.last_gpu_tier) tags.push("last applied");
  }
  return tags.length ? `${label} [${tags.join(" · ")}]` : label;
}

function Content({ serverAPI }: { serverAPI: ServerAPI }) {
  useSkin(serverAPI);
  const [monitor, setMonitor] = useState<any>(null);
  const [status, setStatus] = useState<any>(null);
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  // Two-tap confirm for tiers above the documented-safe range: first tap arms
  // the button for 6s, second tap applies. No modal dependency on purpose.
  const [armed, setArmed] = useState<string | null>(null);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(null), 6000);
    return () => clearTimeout(t);
  }, [armed]);
  const [busy, setBusy] = useState(false);
  const [lastCpuTestedTier, setLastCpuTestedTier] = useState<string | null>(null);

  // Fast, lightweight — just gauge data, matches the app's own 4s cadence.
  const refreshMonitor = async () => {
    try {
      const result = await callPlugin(serverAPI, "get_monitor");
      if (result?.ok) {
        setMonitor(result.data);
        setLoaded(true);
        setLoadError(null);
      } else {
        setLoadError(result?.error ?? "Unknown error loading monitor data");
      }
    } catch (e: any) {
      setLoadError(String(e?.message ?? e));
    }
  };

  // Slower — GPU/CPU/fan config, active-tier matching. None of this needs
  // per-second freshness; keeping it on its own slower cycle is what
  // keeps the fast poll above genuinely fast.
  const refreshStatus = async () => {
    try {
      const result = await callPlugin(serverAPI, "get_status");
      if (result?.ok) setStatus(result.data);
    } catch (e: any) {
      // Non-fatal — the fast monitor poll above still reports its own
      // errors; losing one slow-poll cycle shouldn't block the gauges.
    }
  };

  useEffect(() => {
    refreshMonitor();
    refreshStatus();
    const fastInterval = setInterval(refreshMonitor, 4000);
    const slowInterval = setInterval(refreshStatus, 8000);
    return () => {
      clearInterval(fastInterval);
      clearInterval(slowInterval);
    };
  }, []);

  const notify = (result: any, successMsg: string) => {
    if (result?.ok) {
      serverAPI.toaster.toast({ title: "zen Quick Access", body: successMsg });
    } else {
      serverAPI.toaster.toast({ title: "zen Quick Access — failed", body: result?.error ?? "Unknown error" });
    }
    return !!result?.ok;
  };

  const runAction = async (method: string, args: Record<string, any>, successMsg: string) => {
    setBusy(true);
    try {
      const result = await callPlugin(serverAPI, method, args);
      return notify(result, successMsg);
    } catch (e: any) {
      notify({ ok: false, error: String(e?.message ?? e) }, "");
      return false;
    } finally {
      setBusy(false);
      refreshMonitor();
      refreshStatus();
    }
  };

  const m = monitor ?? {};
  const gpuMaxMhz = status?.gpu_config?.freq_max;
  const activeGpuTier = status?.active_gpu_tier;
  const activeFanCurve = status?.active_fan_curve;
  const cpuPermanentActive = status?.cpu_oc?.permanent_enabled;
  const activeCpuTier = status?.active_cpu_tier;
  const testedCpuTier = status?.tested_cpu_tier;
  const liveCpuMhz = status?.cpu_oc?.live_mhz;
  const cpuToolBroken = status?.cpu_oc?.tool_broken;
  const fanDaemonActive = status?.fan?.daemon_active;
  const safeguard = status?.safeguard;

  return (
    <>
      <PanelSection title="Monitoring">
        <PanelSectionRow>
          {loadError ? (
            <div style={{ color: COLOR.bad }}>⚠ {loadError}</div>
          ) : !loaded ? (
            <div style={{ color: COLOR.muted }}>Loading…</div>
          ) : (
            <div style={{ display: "flex", flexWrap: "wrap", gap: "8px", justifyContent: "space-between" }}>
              <Gauge value={m.temps?.cpu_tctl ?? null} max={100} label="CPU" unit="°C" color={COLOR.cyan} />
              <Gauge value={m.cpu_freq_mhz_max ?? null} max={4200} label="CPU CLK" unit="MHz" color={COLOR.blue} />
              <Gauge value={m.temps?.gpu_edge ?? null} max={100} label="GPU" unit="°C" color={COLOR.orange} />
              <Gauge value={m.gpu_clock_estimated_mhz ?? null} max={2400} label="GPU CLK" unit="MHz" color={COLOR.amber} />
              <Gauge value={m.cpu_load_pct ?? null} max={100} label="CPU Load" unit="%" color={COLOR.purple} />
              <Gauge value={m.gpu_load_pct ?? null} max={100} label="GPU Load" unit="%" color={COLOR.purple2} />
              <Gauge value={m.fan_rpm ?? null} max={3000} label="Fan" unit="RPM" color={COLOR.teal} />
            </div>
          )}
        </PanelSectionRow>
        {loaded && !loadError && (
          <PanelSectionRow>
            <div style={{ color: COLOR.muted, fontSize: "11px" }}>Governor: {m.governor_status ?? "unknown"}</div>
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection title="GPU Overclock">
        {withCustom(GPU_TIERS, status?.gpu_custom ? `Custom — ${status.gpu_custom.freq_max ?? "?"}MHz` : null).map(({ tier, label }) => (
          <PanelSectionRow key={tier}>
            <ButtonItem
              layout="below"
              disabled={busy}
              onClick={() => {
                const risky = tier === "mid" || tier === "high" || tier === "custom";
                if (risky && armed !== `gpu:${tier}`) {
                  setArmed(`gpu:${tier}`);
                  return;
                }
                setArmed(null);
                runAction("gpu_apply_preset", { name: tier }, `GPU set to ${label}`);
              }}
            >
              {armed === `gpu:${tier}`
                ? "⚠ Tap again — may be unstable on this board (auto-rollback if it fails)"
                : gpuLabel(label, tier, status)}
            </ButtonItem>
          </PanelSectionRow>
        ))}
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={() => runAction("gpu_revert", {}, "GPU: last change undone")}>
            Undo Last Change
          </ButtonItem>
        </PanelSectionRow>
        {safeguard?.rolled_back && (
          <PanelSectionRow>
            <ConfirmLine color={COLOR.amber}>⚠ Auto-rollback: {safeguard.rolled_back}</ConfirmLine>
          </PanelSectionRow>
        )}
        {safeguard?.trial && !safeguard?.rolled_back && (
          <PanelSectionRow>
            <ConfirmLine color={COLOR.blue}>
              {safeguard.stage === "session"
                ? "🛡 On trial — a freeze in the next 5 min rolls this back on restart"
                : "🛡 Held 5 min — confirmed after the next restart stays up 3 min"}
            </ConfirmLine>
          </PanelSectionRow>
        )}
        {safeguard?.cpu_trial && !safeguard?.rolled_back && (
          <PanelSectionRow>
            <ConfirmLine color={COLOR.blue}>
              {safeguard.cpu_stage === "session"
                ? "🛡 CPU overclock on trial — a freeze in the next 5 min switches it off on restart"
                : "🛡 CPU overclock held 5 min — confirmed after the next restart stays up 3 min and passes a load check"}
            </ConfirmLine>
          </PanelSectionRow>
        )}
        {gpuMaxMhz && (
          <PanelSectionRow>
            <ConfirmLine color={activeGpuTier ? COLOR.good : COLOR.orange}>
              {activeGpuTier ? `Active: ${activeGpuTier} (${gpuMaxMhz}MHz)` : `Currently applied: ${gpuMaxMhz}MHz ceiling (not a known preset — Advanced Mode?)`}
            </ConfirmLine>
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection title="CPU Overclock">
        {withCustom(CPU_TIERS, status?.cpu_custom ? `Custom — ${status.cpu_custom.freq_mhz}MHz` : null).map(({ tier, label }) => (
          <PanelSectionRow key={tier}>
            <ButtonItem
              layout="below"
              disabled={busy}
              onClick={async () => {
                const risky = tier === "mid" || tier === "high" || tier === "custom";
                if (risky && armed !== `cpu:${tier}`) {
                  setArmed(`cpu:${tier}`);
                  return;
                }
                setArmed(null);
                const ok = await runAction("cpu_test_tier", { tier }, `Testing ${label}`);
                if (ok) setLastCpuTestedTier(tier);
              }}
            >
              {armed === `cpu:${tier}`
                ? "⚠ Tap again — the test can freeze this unit if the board can't hold it"
                : <>Test {activeLabel(label, tier, activeCpuTier)}</>}
            </ButtonItem>
          </PanelSectionRow>
        ))}
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            disabled={busy || !lastCpuTestedTier}
            onClick={() => runAction("cpu_make_permanent", { tier: lastCpuTestedTier }, `${lastCpuTestedTier} made permanent`)}
          >
            {lastCpuTestedTier ? `Make ${lastCpuTestedTier} Permanent` : "Make Permanent (test a tier first)"}
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ConfirmLine color={activeCpuTier ? COLOR.good : COLOR.blue}>
            {cpuToolBroken
              ? "CPU tool needs repair — open the desktop app → CPU Overclock → Repair"
              : `Live: ${liveCpuMhz ? Math.round(liveCpuMhz) + " MHz" : "?"}`}
            {" · "}Boot OC: {cpuPermanentActive ? (activeCpuTier ?? "permanent") : "none (stock)"}
            {testedCpuTier && !cpuPermanentActive ? ` · last tested: ${testedCpuTier} (not applied)` : ""}
            {lastCpuTestedTier ? ` · this session: ${lastCpuTestedTier}` : ""}
          </ConfirmLine>
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Fan">
        {FAN_CURVES.map(({ tier, label }) => (
          <PanelSectionRow key={tier}>
            <ButtonItem layout="below" disabled={busy} onClick={() => runAction("fan_apply_curve", { name: tier }, `Fan curve set to ${label}`)}>
              {activeLabel(label, tier, activeFanCurve)}
            </ButtonItem>
          </PanelSectionRow>
        ))}
        <PanelSectionRow>
          <ConfirmLine color={fanDaemonActive ? COLOR.good : COLOR.bad}>
            Daemon: {fanDaemonActive ? "active" : "off — curve alone does nothing"}
          </ConfirmLine>
        </PanelSectionRow>
      </PanelSection>

      <PanelSection>
        <PanelSectionRow>
          <div style={{ color: COLOR.muted, fontSize: "11px", textAlign: "center" }}>
            zen Quick Access v{status?.app_version?.version ?? "?"}
          </div>
        </PanelSectionRow>
      </PanelSection>
    </>
  );
}

export default definePlugin((serverAPI: ServerAPI) => {
  // One-time Game Mode toast after an automatic rollback.
  (async () => {
    try {
      const r = await callPlugin(serverAPI, "get_safeguard");
      const sg = r?.safeguard;
      if (sg?.rolled_back) {
        const key = `zen-rollback-seen:${sg.rolled_back_at ?? sg.rolled_back}`;
        let seen = false;
        try { seen = localStorage.getItem(key) === "1"; localStorage.setItem(key, "1"); } catch (e) {}
        if (!seen) {
          serverAPI.toaster.toast({
            title: "zen: GPU settings rolled back",
            body: `${sg.rolled_back}. Running last known-good settings.`,
            duration: 15000,
          });
        }
      }
    } catch (e) {}
  })();
  return {
    title: <Title serverAPI={serverAPI} />,
    content: <Content serverAPI={serverAPI} />,
    icon: <img src={logo} style={{ width: "24px", height: "24px" }} />,
    onDismount() {},
  };
});
