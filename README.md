# zen Control Center

A standalone Linux GUI for ASRock **BC-250** boards running **Bazzite**: live monitoring, CPU overclock, GPU tuning, fan curves, custom presets with automatic safeguard rollback, skins, a Decky "Quick Access" plugin for Game Mode, and one-click in-app updates.

Made by the Zen team for Zen gaming consoles. It should work on any BC-250 running Bazzite with the cyan-skillfish-governor.

> ⚠️ Overclocking can crash or damage hardware. Changes are tested and rolled back by a safeguard, but you use this at your own risk.

## Install

1. Download `zen-control-center-install-vX.Y.Z.zip` from the [latest release](../../releases/latest).
2. Run:
```bash
cd ~/Downloads
unzip -oq zen-control-center-install-v*.zip
cd zen-install-package
chmod +x dist/zen-control-center scripts/*.sh
sudo bash scripts/install-desktop-entry-systemwide.sh
```
3. Open **zen Control Center** from the app menu.

## Updating

Open the **Updates** tab and click **Update now**. Downloads come only from this repository's releases and are verified against their SHA-256 before installing.

## Run from source

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python3 app.py
```

## License

MIT — see [LICENSE](LICENSE) and [THIRD_PARTY.md](THIRD_PARTY.md).
