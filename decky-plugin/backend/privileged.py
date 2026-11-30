"""
Every privileged write in the app funnels through this one module, which
calls a single installed helper script via pkexec:

    pkexec /usr/local/bin/zen-helper <action> [args...]

Design goals (see the project's open question #4 — narrow pkexec scoping):
  - The app itself never runs as root.
  - The helper only accepts a fixed, whitelisted set of <action> verbs
    (see scripts/zen-helper.sh) and validates every argument itself
    (e.g. only known sysfs paths, only 0-255 for PWM, only known systemd
    unit names) so a compromised/renamed caller can't be turned into a
    generic "run anything as root" primitive.
  - The helper is installed the first time any privileged action is
    requested. Its polkit policy file (see below) is ALSO attempted, but
    as a genuinely non-blocking, best-effort, try-once operation — see
    "Read-only /usr" below for why that distinction matters.

Password-caching (Option A) and getting it working on an immutable OS:
without the bundled policy/com.zen.controlcenter.policy installed, pkexec
falls back to polkit's generic org.freedesktop.policykit.exec action,
which prompts on every single click with no caching. The policy file
declares auth_admin_keep to fix that — a genuine authentication happens
once, then polkit itself caches it for the rest of the active session,
without opening any standing permission the way a NOPASSWD sudoers rule
would. Nothing about this weakens zen-helper's own fixed verb whitelist,
which remains the real security boundary regardless of how the policy
file installs.

Real bug found and fixed on real hardware: this originally installed to
/usr/share/polkit-1/actions/, which is read-only at runtime on Bazzite
(and any other ostree/rpm-ostree immutable distro) — confirmed directly:
attempting that install returns "Read-only file system". That produced
exactly the repeated-password-prompt symptom this policy file exists to
prevent. Fixed by installing to /usr/local/share/polkit-1/actions/
instead — confirmed via polkit's own official documentation (the real
action-file search path is /usr/local/share/polkit-1/actions/*.policy
THEN /usr/share/polkit-1/actions/*.policy) that this is a genuine,
polkit-searched location, not a workaround — and /usr/local/ has been
proven writable on this system all along (zen-helper itself has always
lived there). Same fix pattern as the desktop-entry install issue, same
underlying reason: /usr/local/ is the intended writable-override tier on
these distros, /usr/share/ is the read-only base image.
  - The policy install is still attempted at most ONCE per machine
    (tracked via a local marker file, not retried on every action) —
    genuinely just a "try once, don't keep re-attempting" optimization
    now, not a workaround for an expected permanent failure.
  - Its failure still never blocks or fails the helper install (the
    actually-required piece) — kept as defense in depth in case some
    other system's /usr/local/ genuinely isn't writable either.

NOTE (Decky-plugin copy): none of the above actually runs from here —
this plugin's run() below fully overrides the install/auth flow, since
Game Mode's gamescope session has no polkit agent at all (see run()'s
own comment). Kept in sync with the desktop app's copy for consistency
only, in case this file is ever read for reference or this override is
revisited.
"""
import hashlib
import os
import shlex
import shutil
import subprocess
import sys

HELPER_INSTALL_PATH = "/usr/local/bin/zen-helper"
POLICY_INSTALL_PATH = "/usr/local/share/polkit-1/actions/com.zen.controlcenter.policy"
# Local, always-writable marker so we try the policy install at most once
# per machine, regardless of whether it succeeded or failed.
POLICY_ATTEMPT_MARKER = os.path.expanduser("~/.local/share/zen-control-center/.policy_install_attempted")


class HelperError(RuntimeError):
    """Raised when the privileged helper refuses or fails an action."""


def _bundled_helper_path():
    # Works both from source (backend/../scripts) and from a PyInstaller
    # onefile bundle (sys._MEIPASS holds the extracted temp dir).
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "scripts", "zen-helper.sh")


def _bundled_policy_path():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "policy", "com.zen.controlcenter.policy")


def _sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _needs_install(bundled_path, installed_path):
    """True if bundled_path exists and differs from (or is missing at) installed_path."""
    if not os.path.exists(bundled_path):
        return False
    if not os.path.exists(installed_path):
        return True
    return _sha256(installed_path) != _sha256(bundled_path)


def _policy_already_attempted():
    """Checks not just whether an attempt was ever made, but against
    which path — self-healing across a future path change. See the
    matching function in the desktop app's copy of this file."""
    try:
        with open(POLICY_ATTEMPT_MARKER) as fh:
            return fh.read().strip() == POLICY_INSTALL_PATH
    except OSError:
        return False


def _mark_policy_attempted():
    try:
        os.makedirs(os.path.dirname(POLICY_ATTEMPT_MARKER), exist_ok=True)
        with open(POLICY_ATTEMPT_MARKER, "w") as fh:
            fh.write(POLICY_INSTALL_PATH + "\n")
    except OSError:
        pass  # best-effort marker; worst case we retry the (also best-effort) policy install later


def _ensure_helper_installed():
    bundled_helper = _bundled_helper_path()
    if not os.path.exists(bundled_helper):
        raise HelperError(f"bundled helper script missing: {bundled_helper}")

    bundled_policy = _bundled_policy_path()
    need_helper = _needs_install(bundled_helper, HELPER_INSTALL_PATH)
    need_policy = _needs_install(bundled_policy, POLICY_INSTALL_PATH) and not _policy_already_attempted()

    if not need_helper and not need_policy:
        return  # already installed and current — no prompt needed

    cmds = []
    if need_helper:
        cmds.append(f"install -m 0755 {shlex.quote(bundled_helper)} {shlex.quote(HELPER_INSTALL_PATH)}")
    if need_policy:
        # `|| true`: a failure here (e.g. read-only /usr on an immutable
        # OS) must NEVER fail the overall command — the helper install is
        # the required piece, this is a nice-to-have.
        cmds.append(f"(install -m 0644 {shlex.quote(bundled_policy)} {shlex.quote(POLICY_INSTALL_PATH)} || true)")
        _mark_policy_attempted()  # try-once, regardless of outcome — see module docstring
    combined = " && ".join(cmds)

    try:
        result = subprocess.run(
            ["pkexec", "sh", "-c", combined],
            capture_output=True, text=True,
        )
    except FileNotFoundError:
        raise HelperError(
            "pkexec is not available on this system — privileged actions require it. "
            "This should never happen on real Bazzite hardware; if you see this, "
            "something about the environment is unusual."
        )
    if need_helper and result.returncode != 0:
        # With the policy command wrapped in `|| true`, a nonzero exit here
        # can only mean the helper install itself failed.
        raise HelperError(
            "Could not install the privileged helper "
            f"(needed once per version): {result.stderr.strip() or 'authorization declined'}"
        )
    if need_policy and not os.path.exists(POLICY_INSTALL_PATH):
        print(
            "zen Control Center: could not install the polkit policy file for cached "
            "authorization (likely a read-only /usr on an immutable OS like Bazzite). "
            "This is not an error — privileged actions still work, you'll just be "
            "prompted for a password more often."
        )


def run(action, *args, timeout=60):
    """
    Run one whitelisted privileged action and return its stdout.

    Timeouts are normalized into HelperError (not left as a raw
    subprocess.TimeoutExpired) so every caller gets one consistent
    exception type and a clean message — a real gap found during CPU
    overclock tool install testing: the default 60s timeout is fine for a
    config write but far too short for `git clone` + `pip install`, and the
    resulting TimeoutExpired wasn't being surfaced clearly. Callers doing a
    slow install-type action should pass a longer explicit timeout.

    FileNotFoundError (pkexec itself missing) is normalized the same way —
    found via a Decky-plugin status check failing with an unhandled
    traceback in an environment with no pkexec at all. Shouldn't happen on
    real Bazzite hardware (pkexec is always present there), but an
    unhandled crash is strictly worse than a clean, catchable error in any
    edge case where it somehow isn't.
    """
    # Decky-plugin copy: skip the bundled-install check entirely — that
    # logic is for the desktop app's PyInstaller packaging (sys._MEIPASS),
    # which doesn't exist in Decky's runtime. zen-helper is already
    # installed by the desktop app before this plugin is ever usable.
    #
    # Uses `sudo -n` here, NOT pkexec — confirmed on real hardware that
    # Game Mode's gamescope session has no polkit authentication agent at
    # all ("Error creating textual authentication agent"), so pkexec can
    # never prompt from inside this plugin, no matter what. Desktop
    # Mode's Settings → Install/Repair Quick Access installs a narrow
    # NOPASSWD sudoers rule (only for zen-helper) using pkexec, where it
    # actually works — see decky_manager.install_decky_sudoers() in the
    # desktop app. `-n` (non-interactive) makes a missing/stale rule fail
    # immediately with a clear error instead of hanging on a prompt that
    # could never be answered here either way.
    try:
        result = subprocess.run(
            ["sudo", "-n", HELPER_INSTALL_PATH, action, *[str(a) for a in args]],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise HelperError(
            f"'{action}' timed out after {timeout}s. If this was an install step "
            "(git clone, pip install), it may just need more time on a slow "
            "connection — or check whether root's network access differs from "
            "your regular user's (e.g. proxy/DNS not forwarded under sudo)."
        )
    except FileNotFoundError:
        raise HelperError(
            "sudo is not available on this system — privileged actions require it. "
            "This should never happen on real Bazzite hardware; if you see this, "
            "something about the environment is unusual."
        )
    if result.returncode == 1 and "password is required" in (result.stderr or "").lower():
        raise HelperError(
            "Not authorized yet — the NOPASSWD sudoers rule for Game Mode isn't "
            "installed. In the desktop app: Settings → Install/Repair Quick Access, "
            "then try this again in Game Mode."
        )
    if result.returncode != 0:
        raise HelperError(result.stderr.strip() or f"'{action}' failed (exit {result.returncode})")
    return result.stdout


def which(binary):
    return shutil.which(binary)
