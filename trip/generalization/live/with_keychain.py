"""Run a command with the Qwen key from macOS Keychain in its environment.

Standalone clone of the thesis launcher, restricted to Qwen, for ``generalization/``:

    python3 live/with_keychain.py -- <command> [args...]

No key is accepted on the command line, printed, or stored in files. The key is read
from the same Keychain item as the thesis launcher and handed to the child process as
``AILAB_QWEN_API_KEY``; any other lab key is removed from the child's environment.
Starting a command with the key is not an authorization to call the model: the
programs in ``generalization/`` also require the authorized protocol hash.
"""
import os
import pwd
import subprocess
import sys

SERVICE, VARIABLE = 'it.lorenzo.ailab.qwen', 'AILAB_QWEN_API_KEY'
OTHER_LAB_VARIABLES = ('AILAB_GLM_API_KEY',)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv[1:] if argv[:1] == ['--'] else argv
    if not command:
        print('Specify the command to run after --.', file=sys.stderr)
        return 2
    if sys.platform != 'darwin':
        print('macOS Keychain is required.', file=sys.stderr)
        return 2
    user = pwd.getpwuid(os.getuid()).pw_name
    try:
        found = subprocess.run(['/usr/bin/security', 'find-generic-password', '-a', user, '-s', SERVICE, '-w'],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=90, check=False)
    except (OSError, subprocess.TimeoutExpired):
        print('Cannot access Keychain; command not started.', file=sys.stderr)
        return 2
    if found.returncode != 0:
        print('Keychain item for qwen unavailable or access denied; command not started.', file=sys.stderr)
        return 2
    secret = found.stdout.rstrip(b'\r\n')
    if not secret or any(c < 33 or c > 126 for c in secret):
        print('Keychain credential is empty or invalid; command not started.', file=sys.stderr)
        return 2
    env = os.environ.copy()
    for name in (VARIABLE, *OTHER_LAB_VARIABLES):
        env.pop(name, None)
    env[VARIABLE] = secret.decode('ascii')
    try:
        os.execvpe(command[0], command, env)   # no shell, no argv secret, no file
    except OSError:
        print('Unable to start the requested command.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
