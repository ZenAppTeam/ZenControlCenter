# zen Control Center

A control panel for **ASRock BC-250** boards running **Bazzite**. It gives you live monitoring, CPU and GPU overclock presets, fan curves, a Game Mode quick-access panel, skins, and one-click updates, all with safeguards that roll back a bad overclock for you.

Made by the Zen team for Zen gaming consoles. It should work on any BC-250 running Bazzite with the cyan-skillfish-governor installed.

> ⚠️ **Overclocking can crash or damage hardware.** The safeguards below are there to catch problems, but you use this at your own risk.

---

## Contents

1. [Install](#install)
2. [A quick tour](#a-quick-tour)
3. [Monitor](#monitor)
4. [GPU Overclock](#gpu-overclock)
5. [CPU Overclock](#cpu-overclock)
6. [Fan Curve](#fan-curve)
7. [Updates](#updates)
8. [Settings: skins, background, Game Mode](#settings)
9. [Game Mode quick-access panel (Decky)](#game-mode-quick-access-panel-decky)
10. [How the safeguards work](#how-the-safeguards-work)
11. [Troubleshooting](#troubleshooting)
12. [Run from source](#run-from-source)
13. [Acknowledgments](#acknowledgments)
14. [License](#license)

---

## Install

1. Download `zen-control-center-install-vX.Y.Z.zip` from the [latest release](../../releases/latest).
2. Open a terminal and run:
   ```bash
   cd ~/Downloads
   unzip -oq zen-control-center-install-v*.zip
   cd zen-install-package
   chmod +x dist/zen-control-center scripts/*.sh
   sudo bash scripts/install-desktop-entry-systemwide.sh
   ```
3. Open **zen Control Center** from the app menu.

This is the only time you need to install by hand. After that, use the [Updates tab](#updates).

The installer works for every user account on the machine, including ones created later. Nothing is layered onto the OS with `rpm-ostree`, and no Python setup is needed, because everything is bundled in one file.

## A quick tour

The sidebar has six tabs:

| Tab | What it's for |
|---|---|
| **Monitor** | Live temperatures, clocks, load and fan speed |
| **CPU Overclock** | One-tap CPU presets, plus advanced manual tuning |
| **GPU Overclock** | One-tap GPU presets, plus an advanced curve editor |
| **Fan Curve** | Quiet / Balanced / Aggressive presets and a custom curve editor |
| **Updates** | Check for and install new versions |
| **Settings** | Skins, custom background, Game Mode panel install |

Some actions need administrator rights, such as applying a clock change. The app asks for your password through the normal system prompt when it needs it. It never asks for it otherwise.

---

## Monitor

The first tab shows seven gauges: CPU temperature, CPU clock, CPU load, GPU temperature, GPU clock, GPU load and fan speed. Under them are live history graphs, so you can see what a game or test does over time.

Use this tab to check on your system after any change. Turn something up, run a game or a stress test, and watch the temperatures and clocks here.

The small version pill in the corner shows which version you're running.

## GPU Overclock

### Presets (the quick way)

Tap a preset to load it:

| Preset | GPU clock |
|---|---|
| Stock | 1500 MHz |
| Low | 1850 MHz |
| Med | 2000 MHz |
| High | 2100 MHz |
| Custom | Your own saved curve (appears only after you save one) |

Tapping a preset opens a small editing table with that preset's values. From there you can:

- **Apply as trial** applies it. It is a *trial* until it proves itself. See [How the safeguards work](#how-the-safeguards-work).
- **Discard** closes the table without changing anything.

If you edit a value by hand and then click Save or Apply, a warning popup asks you to confirm, because manual changes can be unstable.

### Advanced mode

Switch on **Advanced mode** to see the full toolset:

- **Edit Curve** lets you change the frequency/voltage curve. Click empty space on the chart to add a point, drag a point to move it, and right-click a point to remove it. Points snap to 25 MHz and 5 mV, and voltage is limited to 700–1100 mV.
- **Save & Apply** applies your curve as a trial. **Reset Unsaved Changes** goes back to what's loaded.
- **Revert to Backup** restores the last known-good curve. **Restart Governor Service** restarts the governor.
- **Advanced Governor Settings** changes when and how the governor reacts. Go slowly, because a badly tuned value here can look like instability even when voltage and frequency are fine. There is no confirmation popup on these, so check the Monitor tab after each change.
- **fix-metrics** and **fix-freq** are on by default so that Steam's overlay and MangoHud show real numbers. After you change either one, do a full power-off and power-on, not a restart.
- **Safeguard events** lists recent trials, saves and automatic rollbacks.

### Saving your own Custom preset

1. In Advanced mode, build a curve and apply it.
2. Leave it running for 5 minutes without problems, then do a full restart and let it stay up for 3 minutes.
3. **Save running curve as Custom** unlocks. Click it.

Custom now appears as a one-tap preset here and in the Game Mode panel. It only exists once it has passed, so a Custom preset is always one that has already proven it can boot.

## CPU Overclock

### Presets

| Preset | CPU clock |
|---|---|
| Stock | 3500 MHz |
| Low | 3700 MHz |
| Mid | 3850 MHz |
| High | 3950 MHz |
| Custom | Your own saved setting (appears only after you save one) |

The graph shows the preset's frequency-versus-voltage curve. It is for viewing only.

### Testing, then making it permanent

A preset is first a live **test**: it applies, the app checks that the system holds, and the setting reverts on its own when the test ends. If you like the result and trust it, use **Install Last Test Result as Permanent**. That installs a boot service that applies the same numbers on every startup. **Remove Permanent Overclock** undoes both the boot service and whatever is currently live.

Only install a result you've tested more than once. The boot service applies the numbers without re-checking them at startup.

### Advanced: manual frequency and voltage

Open the **Advanced** section (it shows a risk warning first) to enter a frequency (MHz) and voltage (Vid, mV):

- **Test This Setting** applies it live and reverts when the test finishes.
- **Keep Until Reboot** keeps it live until you next restart. It is not a boot service.
- **Save as Custom** saves it as your Custom preset, once it has been proven. See below.

### The Custom CPU preset

Custom needs three checks to pass:
1. The unit stays up for 5 minutes at those settings.
2. After the next restart, it stays up for 3 minutes.
3. It passes a short all-core load test.

If the unit freezes or fails a check, the overclock is switched off automatically and the last proven setting stays in place.

### Install bc250_smu_oc

CPU overclocking uses a tool called `bc250_smu_oc`. If it isn't installed, or an OS update has broken it, the tab offers an **Install bc250_smu_oc** button.

## Fan Curve

Four quick presets: **Quiet**, **Balanced**, **Aggressive** and **Custom**. These are the same four the Game Mode panel offers.

For your own curve:
1. Click **+ Add Point** to add a point, then drag points on the chart to set the fan speed at each temperature.
2. Click **Save Curve**. A popup asks you to confirm.
3. Click **Save as Custom** if you want it as a one-click preset here and in Game Mode.
4. **Reset to Recommended** goes back to the default curve.

The **background daemon** is what actually follows your curve. If it isn't running, use **Enable Background Daemon**.

If the fan driver isn't loaded, the speed and channel list will be empty. The app tries to load it for you. Use **Load fan driver** if that didn't work or you dismissed the password prompt.

Under **Advanced** is channel discovery. This board has one physical fan header, but the chip exposes eight PWM channels and only one does anything. You only need this if the fan stops responding or you're on a different board revision.

## Updates

The **Updates** tab shows the version you have, the latest version, and what's new.

1. Click **Check now** (the app also checks when it opens, unless you turn that off with the checkbox).
2. If a newer version exists, click **Update now**.
3. The app downloads it, checks it against its published checksum, asks for your password, then closes and reopens on the new version.

Your presets and settings are kept. Updates come only from this repository's releases, and nothing is installed unless the download matches its published SHA-256.

If an update fails or you cancel the password prompt, the app stays on the version you had.

## Settings

### Skin

Pick how the whole app looks. Your choice is remembered, and the Game Mode panel follows it.

- **Default**: cyan on black
- **Steampunk**: a futuristic dark-teal workshop with a brass frame, pipes and dials
- **Team Red**: black and red, sharp edges, top navigation bar
- **Neon Coast**: sunset pink and orange glow over a frosted-glass layout

### Custom Background

Choose an image from your computer to show through the gaps between panels. The image stays on your machine and isn't uploaded anywhere. You can set its **opacity** and choose how it fits: Fill, Fit, Stretch, Center or Tile. **Clear Background** removes it.

### Game Mode (Decky)

Installs the quick-access panel for Game Mode. See the next section.

## Game Mode quick-access panel (Decky)

The panel sits in Steam's Quick Access menu in Game Mode. It shows the live gauges and lets you switch the GPU presets, the CPU presets and the fan curves without leaving your game. Custom presets appear there only after you've saved them in the desktop app. Curve editors and Advanced mode stay desktop-only.

### Installing it

1. **Install Decky Loader** (once). The app's Settings tab has a **Copy** button for the command, and the recommended way is to run it in a terminal yourself:
   ```bash
   cd ~ && curl -L -o install_release.sh https://github.com/SteamDeckHomebrew/decky-installer/releases/latest/download/install_release.sh && chmod +x install_release.sh && ./install_release.sh
   ```
   The command saves the installer under its real name and runs it from disk. Don't pipe it into `sh`: the installer picks stable or pre-release from its own file name, and piping makes it install the pre-release build. The automated install in the app is there as a backup, but Decky's installer wants an interactive password prompt that the app can't reliably provide.
2. In **Settings → Game Mode (Decky)**, click **Install / Repair Quick Access**.
3. Switch to Game Mode, press the **…** button and open **zen Quick Access**.

Decky Loader's own project officially supports genuine SteamOS on Steam Deck hardware. Running it on Bazzite is not an officially supported setup, so treat it as best effort.

The panel picks up the skin and refreshes its data each time you open it. After an app update, click **Install / Repair Quick Access** again if you want the newest panel.

---

## How the safeguards work

**GPU changes are trials.** Every GPU curve change starts as a trial. It becomes the permanent known-good curve only after:
1. it has run for 5 minutes, and
2. a later full boot has stayed up for 3 minutes.

If the unit freezes or the screen goes black before that, the **next restart rolls back to the last known-good curve** automatically, before Game Mode loads. You don't need to edit anything at boot. Restarting inside the first 5 minutes also rolls the trial back. A banner in the app, and a line in the Game Mode panel, tell you when a rollback happened.

**CPU overclocks are switched off after two bad boots.** If the permanent CPU overclock is active and two boots in a row die within 3 minutes, it is switched off.

**Custom presets must be proven first.** Neither the GPU nor the CPU Custom preset can be saved until it has passed its checks, so the Custom button never offers a setting that hasn't booted.

**Updates are verified.** Every download is checked against its published SHA-256 before anything is installed, and the check runs again with administrator rights just before installing.

## Troubleshooting

**The app asks for a password a lot.** It asks when it needs to change a system setting. Some actions ask once and then remember the permission for a few minutes.

**A banner says my GPU settings were rolled back.** That's the safeguard working. The unit restarted before the trial finished, so it went back to the last known-good curve. Try a lower preset, or raise the voltage a little in Advanced mode.

**The fan speed and channels are empty.** The fan driver isn't loaded. Use **Load fan driver** on the Fan Curve tab.

**The overlay or MangoHud shows wrong GPU numbers.** Make sure **fix-metrics** and **fix-freq** are on (GPU tab, Advanced mode), then do a full power-off and power-on.

**CPU overclock says `bc250_smu_oc` is missing or broken.** This often follows an OS update. Click **Install bc250_smu_oc** on the CPU tab.

**An update didn't reopen the app.** Open it from the app menu. If it's still the old version, check `~/.cache/zen-control-center/update/install.log` and include it when you report the problem.

**The Game Mode panel doesn't show a Custom preset.** Custom only appears after you've saved and proven it in the desktop app.

**The Game Mode panel crashes or doesn't load.** Open Settings and click **Install / Repair Quick Access**, then switch out of Game Mode and back in.

## Run from source

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python3 app.py
```

Building the release binary needs PyInstaller (`pyinstaller build.spec`), and the Game Mode panel needs Node (`cd decky-plugin && npm install && npx rollup -c`). `release.sh X.Y.Z` does both and packages the install zip and its checksum.

## Acknowledgments

zen Control Center builds on the work of others, and none of it would exist without them:

- **[cyan-skillfish-governor](https://github.com/filippor/cyan-skillfish-governor)** (the `smu` branch, packaged by filippor), the GPU governor this app controls. The original project is [Magnap/cyan-skillfish-governor](https://github.com/Magnap/cyan-skillfish-governor).
- **[bc250_smu_oc](https://github.com/bc250-collective/bc250_smu_oc)**, used for CPU overclocking.
- **[bc250-core-cu-unlock](https://github.com/GabriWar/bc250-core-cu-unlock)** by GabriWar, the software 8-core and compute-unit unlock.
- **[BC250-DXE-SMU-Core-Unlock](https://github.com/RescueMei/BC250-DXE-SMU-Core-Unlock)** by RescueMei, the BIOS-level core unlock.
- **[amd-bc250-docs](https://github.com/elektricM/amd-bc250-docs)** and the wider BC-250 community, for the research and testing behind these boards.
- **[Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader)** (SteamDeckHomebrew), the framework behind the Game Mode panel.
- Case design by **Gadget**.
- The open-source libraries listed in [THIRD_PARTY.md](THIRD_PARTY.md).

Thank you to everyone who documented and tested this hardware first.

## License

MIT, see [LICENSE](LICENSE) and [THIRD_PARTY.md](THIRD_PARTY.md).
