# claude-top

A live terminal monitor of Claude Code usage limits and sessions, for all users
of one machine who share one Claude account.

```
claude-top                     |

Limit  [████████░░░░░░░░░░░░]  41%   resets in 2h 13m
Week   [██░░░░░░░░░░░░░░░░░░]  12%   resets in 4d 6h

STATE   SESSION     MODEL  EFFORT  CONTEXT  DIR
ACTIVE  fix-parser  Opus   high    23%      /home/user/project
```

`Limit` is the 5-hour limit and `Week` the 7-day limit. Percentages show how
much is used.

## Requirements

- Linux with systemd
- Python 3.9 or later
- Claude Code signed in with a Claude subscription (Pro, Max or Ultra)

For now, only subscription limits are supported: with other kinds of access,
such as an API key, sessions are shown but limits are not. A universal version
is planned.

## Usage

- `claude-top`: live view, refreshed every 10 seconds. Press `h` for help;
  quit with `q`, `Esc` or `Ctrl-C`.
- `claude-top --once`: print one snapshot.

The spinner turns while the monitor is running. Green means that
at least one session reported within the last 20 seconds, even if the numbers
did not change; otherwise it is yellow, with the text `no active data`.

## How it works

Claude Code runs `claude-top collect` as its
[status line](https://code.claude.com/docs/en/statusline) command, on events and
every 10 seconds. The collector stores one file per session in `/run/claude-top`
and prints the status line shown inside Claude Code. The monitor only reads
those files. Nothing reads credentials or uses the network.

| State | Meaning |
|---|---|
| `ACTIVE` | the session changed within the last 30 seconds |
| `IDLE` | the session reports, but nothing changed |
| `LOST` | no report for 20 seconds: closed, suspended, or status line not running |

Lost sessions disappear 20 minutes after their last report.

## Limitations

- Limits change only when Claude Code receives a response. Usage in the browser
  appears after the next response in Claude Code.
- A long-running command looks `IDLE`: the status line does not report whether
  Claude is working.
- After a reboot, limits appear with the first response.
- All sessions are assumed to use the same Claude account.
- Every local user can read session names and directories.

## Install

```bash
git clone https://github.com/caveeagle/claude-top.git
cd claude-top
sudo install -m 755 claude-top /usr/local/bin/claude-top
sudo install -m 644 deploy/tmpfiles.conf /etc/tmpfiles.d/claude-top.conf
sudo systemd-tmpfiles --create /etc/tmpfiles.d/claude-top.conf
sudo install -D -m 644 deploy/managed-settings.json /etc/claude-code/managed-settings.d/claude-top.json
```

The last file enables the status line for all users and overrides a `statusLine`
in their own settings.

## Uninstall

```bash
sudo rm /etc/claude-code/managed-settings.d/claude-top.json
sudo rm /etc/tmpfiles.d/claude-top.conf /usr/local/bin/claude-top
sudo rm -r /run/claude-top
```

## Configuration

Color thresholds and intervals are constants at the top of `claude-top`. The
reporting interval is `refreshInterval` in `deploy/managed-settings.json`.
Reinstall after a change.

## Tests

```bash
python3 tests/test_claude_top.py
```

## License

[MIT](LICENSE)
