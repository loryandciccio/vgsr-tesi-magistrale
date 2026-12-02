"""Run a lab command using a model-specific API key stored in macOS Keychain.

Usage:
    .venv/bin/python scripts/with_lab_keychain.py qwen -- <command> [args...]
    .venv/bin/python scripts/with_lab_keychain.py glm -- <command> [args...]

No key is accepted on the command line, printed, or stored in project files.
The selected credential is available to the child process via its existing
environment-variable interface; this preserves frozen experimental sources.
"""
from __future__ import annotations

import argparse
import os
import pwd
import subprocess
import sys

ITEMS = {
    "qwen": ("it.lorenzo.ailab.qwen", "AILAB_QWEN_API_KEY"),
    "glm": ("it.lorenzo.ailab.glm", "AILAB_GLM_API_KEY"),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=tuple(ITEMS))
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("Specify the command to run after '--'.")

    if sys.platform != "darwin":
        parser.error("macOS Keychain is required.")

    service, var = ITEMS[args.model]
    username = pwd.getpwuid(os.getuid()).pw_name
    try:
        found = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-a", username,
             "-s", service, "-w"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=90,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        print("Cannot access Keychain; command not started.", file=sys.stderr)
        return 2

    if found.returncode != 0:
        print(
            f"Keychain item for {args.model} unavailable or access denied; "
            "command not started.",
            file=sys.stderr,
        )
        return 2

    # Tokens supplied by the laboratory are ASCII. Do not log or display them.
    secret = found.stdout.rstrip(b"\r\n")
    if not secret or any(c < 33 or c > 126 for c in secret):
        print("Keychain credential is empty or invalid; command not started.",
              file=sys.stderr)
        return 2

    env = os.environ.copy()
    # A child authorized for one model must not inherit the other model key.
    for _, environment_name in ITEMS.values():
        env.pop(environment_name, None)
    env[var] = secret.decode("ascii")
    try:
        # Replaces this process; no shell interpolation, argv secrets, or files.
        os.execvpe(command[0], command, env)
    except OSError:
        print("Unable to start the requested command.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
