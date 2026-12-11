"""
Game Mode (Decky) support — installs Decky Loader itself if missing, then
installs/repairs the bundled zen-quick-access plugin.

IMPORTANT, stated plainly rather than buried: Decky Loader's own FAQ states
it officially only supports genuine SteamOS on real Steam Deck hardware.
Bazzite is third-party, unsupported territory for Decky itself — this
isn't unique to our plugin, it's the state of the whole ecosystem here.
The reference project this plugin's scope was modeled on (bc250-control-
center) describes Bazzite the same way: "SteamOS is the primary target;
Bazzite... are compatibility targets." Surface this honestly in the UI,
not just here.

Also unverified as of this writing: whether pkexec's password prompt
renders correctly from inside Decky's own runtime under gamescope. This
module doesn't route Decky's own installer through pkexec — its official
installer handles its own privilege escalation — but the PLUGIN's own
backend (main.py) does call our privileged helper the normal way, and
that specific interaction with gamescope has not been tested on real
hardware.
"""
import os
import subprocess
import sys

from backend.privileged import HelperError
from backend.privileged import run as priv_run

DECKY_INSTALLER_URL = (
    "https://github.com/SteamDeckHomebrew/decky-installer/releases/latest/download/install_release.sh"
)


def _bundled_plugin_dir():
    """Mirrors privileged.py's _bundled_helper_path() pattern — works both
    from source and from a PyInstaller onefile bundle."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "decky-plugin")


def status():
    """
    Read-only check, safe to call on every Settings tab load. Goes through
    zen-helper (via pkexec) rather than checking paths directly from the
    unprivileged app process, since it needs to resolve the real invoking
    user's home directory the same way the install verb does — checking
    from an unprivileged process would just use the app's own $HOME, which
    could differ from Decky's actual runtime user in some setups.
    """
    bundled_dir = _bundled_plugin_dir()
    bundled_ready = os.path.exists(os.path.join(bundled_dir, "main.py")) and \
        os.path.exists(os.path.join(bundled_dir, "dist", "index.js"))
    try:
        out = priv_run("decky-status")
    except HelperError as exc:
        return {
            "bundled_plugin_ready": bundled_ready,
            "decky_installed": None,
            "plugin_installed": None,
            "error": str(exc),
        }
    decky_installed = "decky_installed=true" in out
    plugin_installed = "plugin_installed=true" in out
    return {
        "bundled_plugin_ready": bundled_ready,
        "decky_installed": decky_installed,
        "plugin_installed": plugin_installed,
    }


def install_decky_loader():
    """
    Runs the OFFICIAL Decky Loader install script directly — NOT through
    zen-helper/pkexec. This is a deliberate exception to this app's normal
    "everything privileged goes through the whitelisted helper" rule: the
    official installer is a much larger, more privileged surface than
    anything zen-helper exposes (it writes a systemd service and patches
    the Steam client), and re-implementing an equivalent of it inside
    zen-helper's narrow verb whitelist would mean re-auditing a moving
    third-party target inside our own trusted codebase. It manages its own
    privilege escalation and its own password prompt, separate from ours.

    GENUINE UNCERTAINTY, not glossed over: whether that internal privilege
    escalation is pkexec-based (would work fine triggered from this
    backend process) or expects an interactive sudo prompt on a real TTY
    (would likely just hang here, since this Flask process isn't one) is
    not confirmed — the installer's own source wasn't available to check,
    only text descriptions of its behavior. This function attempts it with
    a bounded timeout so a hang surfaces as a clear, timed-out failure
    rather than silently blocking forever; the caller should always show
    the manual command as a fallback regardless of outcome, not only when
    this raises.
    """
    try:
        # Run the installer from a file named install_release.sh: it picks
        # stable vs pre-release from its own name, and piping it into sh makes
        # it always choose the pre-release build.
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                ["sh", "-c",
                 f"cd '{tmp}' && curl -fL -o install_release.sh {DECKY_INSTALLER_URL} "
                 "&& chmod +x install_release.sh && ./install_release.sh"],
                capture_output=True, text=True, timeout=180,
            )
    except subprocess.TimeoutExpired:
        raise HelperError(
            "Decky Loader install timed out after 180s. This may mean it's waiting "
            "for an interactive password prompt this app can't provide — use the "
            "manual command shown below in a real terminal instead."
        )
    if result.returncode != 0:
        raise HelperError(
            f"Decky Loader install failed: {result.stderr.strip() or result.stdout.strip() or 'unknown error'} "
            "— try the manual command shown below in a real terminal instead."
        )
    return result.stdout


def install_plugin():
    """Copies the bundled, pre-built plugin into the real user's
    ~/homebrew/plugins/ via zen-helper (needs to resolve their actual home
    directory correctly under pkexec — see the verb itself). Also installs
    the NOPASSWD sudoers rule the plugin needs to reach zen-helper from
    Game Mode at all — see install_decky_sudoers() below for why."""
    bundled_dir = _bundled_plugin_dir()
    if not os.path.exists(os.path.join(bundled_dir, "dist", "index.js")):
        raise HelperError(
            "Bundled plugin not found or not built — this is a packaging problem "
            "with this release, not something you can fix from here."
        )
    install_decky_sudoers()
    return priv_run("decky-install-plugin", bundled_dir, timeout=30)


def install_decky_sudoers():
    """
    One-time setup, run here in Desktop Mode where pkexec's normal GUI
    authentication actually works — confirmed on real hardware that Game
    Mode's gamescope session has no polkit agent at all ("Error creating
    textual authentication agent"), so pkexec can never prompt from
    inside the Decky plugin itself, no matter what. This installs a
    narrow NOPASSWD sudoers rule (only for zen-helper, nothing broader)
    so the plugin can call `sudo -n zen-helper ...` instead — the same
    pattern several other real BC-250 Decky plugins already use for this
    identical problem. Idempotent — safe to call every time
    install_plugin() runs, not just the first.
    """
    return priv_run("decky-install-sudoers", timeout=15)


