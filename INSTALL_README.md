# zen Control Center — Install Package

## Install

```bash
./scripts/install-desktop-entry.sh
```

That's it — adds "zen Control Center" to your application menu. No Python,
no pip, no venv — everything needed is bundled inside `dist/zen-control-center`.

Don't move this folder after installing — the desktop entry points at
these exact files in place. If you do need to move it, just re-run the
install script from the new location.

## Pre-shipping a unit? Use the system-wide installer instead

```bash
sudo ./scripts/install-desktop-entry-systemwide.sh
```

Installs to /usr/local/share/zen-tools/ and adds a system-wide menu entry
visible for any user account, including one a buyer creates fresh on
first boot. Run this during your normal per-board bring-up, alongside
governor/CU/8-core setup, before the buyer's account ever exists.

## Safety net for overclocks

Every GPU curve change is a **trial**. It becomes the permanent "known
good" curve only after it has (1) run 5 minutes and (2) a later full boot
has stayed up 3 minutes. If the unit freezes or black-screens before
that, the next restart rolls back to the last known-good curve
automatically, before Game Mode loads — no GRUB editing needed. A banner
in the app (and a line in the Decky panel) says when a rollback
happened. Restarting inside the 5-minute window also rolls the trial
back. The permanent CPU overclock is switched off if two boots in a row
die within 3 minutes.

The CPU Overclock tab also detects a broken `bc250_smu_oc` install (this
happens after an OS update changes the system Python) and offers a
**Repair** button.

## Launch without the menu entry

```bash
./scripts/launch-zen-control-center.sh
```

## If "os" or "governor" show as "unknown"

Launch from a terminal instead of the menu icon and watch for lines
starting with "zen Control Center:" — they'll say exactly which command
failed and why, instead of the app just showing "unknown" with no
explanation:

```bash
./dist/zen-control-center
```

## Before first use — system tools this app controls but doesn't bundle

This app is a control panel for several community tools that need to
already be on the board — it doesn't install them for you:

- **GPU governor** (`cyan-skillfish-governor-smu`, via `filippor/bazzite` COPR)
- **CU manager** (`bc250-cu-live-manager.sh`) — controlled from terminal only;
  not in this app's UI by design (factory-set-once, rarely touched again)
- **CPU overclock tool** (`bc250_smu_oc`) — this app *can* install this one
  itself, from the CPU Overclock tab
- **Fan control** — needs nothing extra, talks to hwmon PWM directly

If none of these are installed yet, the app still opens and Settings still
works — the tabs that need a missing tool will say so clearly rather than
fail silently.

The very first privileged action you take (a CPU/GPU/fan setting change)
installs a small helper script and prompts for your password once —
expected, not an error. After that, password prompts are cached for the
rest of your session (not asked again on every click).

## Game Mode (optional)

Settings → Game Mode (Decky) → Install/Repair Quick Access, once Decky
Loader itself is installed (the same section has a button and a fallback
manual command for that too).

## Preset labels and rollback notices

- GPU tab: each preset shows `ACTIVE` (plus `TRIAL` until confirmed), `rollback target`, or `last applied`. A summary line shows what is running, the rollback target, rollback count, and recent safeguard events. Hand-edited curves show as "Custom".
- After an automatic rollback: a banner in the app, a desktop notification at login (autostart entry installed by both installers), and a one-time toast in Game Mode (Decky; reinstall via Install/Repair Quick Access, then restart Game Mode).
- "Proven" means the settings survived a full restart plus 3 minutes. It does not guarantee stability under heavy load, so soak-test new curves with a game.

## Presets load first, apply second

Clicking a GPU preset loads its curve into the editor (Advanced mode turns on automatically) and shows a cyan "Preset loaded" bar. Nothing is applied until you press **Apply as trial**, so you can edit the points first. Button colors: green = running now, amber = rollback target, dashed cyan = loaded in the editor but not applied.

## Overclock tiers (revised)

Low/Med/High are built on the board's own captured curve (stock through 1850 MHz @ 930 mV) with about +25 mV margin on the points above it: Low 2000 @ 1035, Med up to 2175 @ 1075, High up to 2300 @ 1100 (the app's voltage cap). They are starting points, so load one and lower the voltage if your board allows. The Extreme (2400 MHz) tier was removed because its documented voltage exceeds the cap.

## Safeguard fix: clean short boots are not failures

A boot that ends in a clean shutdown/reboot before the 3-minute mark (the 8-core unlock's auto-reboot, or a user restart) is no longer counted as a failed boot, so it no longer rolls back a good curve. A freeze, which can never shut down cleanly, still rolls back. Applying any GPU curve once also installs the new shutdown marker; until then the previous boot's journal is used as proof.

## Latest changes in this package

- GPU High tier is now 2225 MHz @ 1100 mV (2300 froze on the dev board).
- OS channel is read from the image's own file, so it shows even if rpm-ostree is down.
- Game Mode panel no longer flags a healthy CPU tool as needing repair.
- Safeguard counts a clean short boot (8-core auto-reboot) as normal, not a failure.

## Fan driver loads itself

Newer Bazzite kernels ship the fan-chip driver (nct6683) but never load it, which leaves the Fan tab empty and fan speed blank. The app now detects a missing fan chip, loads the driver (one password prompt, once per session), and writes /etc/modules-load.d/nct6683.conf so it loads at every boot. The Fan tab shows a "Load fan driver" button if the automatic attempt fails. The Game Mode plugin does the same check when it loads (needs the helper updated by opening the desktop app once).

## GPU tiers (v0.9.1)

Stock 1500 MHz (true factory clock) / Low 1850 MHz @ 930 mV (stock curve, proven) / Med 2000 MHz @ 1035 mV / High 2100 MHz @ 1055 mV. Presets load into the editor first and apply on confirm. Nothing above 2100: 2300 froze on the dev board and 2225 needed the full 1100 mV cap.

## GPU load probe

scripts/gpu-load-probe.sh checks which GPU-load sources work on a given board. Run it with the system idle and again during a game:
    sudo bash scripts/gpu-load-probe.sh idle
    sudo bash scripts/gpu-load-probe.sh load
