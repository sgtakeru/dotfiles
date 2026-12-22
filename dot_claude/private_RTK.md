# Command output

Command output here is condensed to save tokens, keeping every signal and
dropping costly noise. Treat it as the complete result: run commands
normally, and batch related commands into one call to avoid extra turns.
Truncated results state their recovery path in their own output. Re-run a
command as `rtk bypass <cmd>` only when its result is unusable: empty when
output was clearly expected, contradicting its exit code, or garbled.

In Claude Code, a PreToolUse hook (`rtk hook claude`) rewrites Bash commands
just before they run. The screen and the transcript show the command before
the rewrite, so do not add `rtk` yourself; its absence there does not mean
rtk is off.

The hook leaves these unrewritten, so their output is not condensed:
- some commands with a pipe (`gh pr list | head`, `cat file | head`); `ls`,
  `git log` and `grep` are rewritten even in a pipe
- `gh ... --json`
- `sed -n`
- the command inside `aws-vault exec ... --`

To condense one of these, put `rtk` before the first command explicitly, as
in `rtk gh pr list | head`.

`ls -t` breaks under the rewrite: `rtk ls` reads `-t` as `--time <FIELD>`.
Run it as `command ls -t` or `rtk bypass ls -t`.
