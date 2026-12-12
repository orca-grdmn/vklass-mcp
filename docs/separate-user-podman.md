# Running the server under a separate user

This guide runs vklass-mcp in rootless Podman under its own Unix account (here `vklass`), so that an
AI agent working as your normal user cannot read the server's secrets: the state key, the encrypted
Vklass sessions and the OAuth database. The agent then reaches the server only over HTTP, with an
OAuth token that is limited to the scopes you approved and can be revoked.

## Why a separate user

Rootless Podman isolates the container from the network, not from the account that owns it. Anyone
running as the owning user, including an agent, can:

- print the state key with `podman secret inspect --showsecret vklass-mcp-state-key`;
- read the data volume with `podman unshare`, even though its files belong to the container's uid;
- run commands inside the server with `podman exec`.

With a dedicated account, all of that belongs to `vklass`. Your own account (and the agent) only
sees the published loopback port. This only holds if your account cannot become `vklass`: no
`sudo` rights, no membership in `wheel`/`sudo`, and no write access to `vklass`'s home.

## What the agent can still do

The MCP client stores its OAuth token for the server (Claude Code keeps it in
`~/.claude/.credentials.json`). An agent that reads it could call the server directly instead of
through the tools, but that gives it nothing beyond what the tools already offer: the same scopes,
no Vklass cookies, no state key. Two settings shrink that further:

- `VKLASS_READ_ONLY=true` on the server, so no token can ever get `vklass.write`.
- Claude Code deny rules for the credentials file (see the end of this guide).

## Setup

Steps 1–2 need an administrator. Everything after runs as `vklass`.

### 1. Create the account

```bash
sudo useradd --create-home --shell /bin/bash vklass
grep vklass /etc/subuid /etc/subgid     # rootless Podman needs both ranges
sudo loginctl enable-linger vklass       # keep its services running without a login
```

If the `subuid`/`subgid` lines are missing, add them with
`sudo usermod --add-subuids 200000-265535 --add-subgids 200000-265535 vklass`, using a range that no
other account uses.

### 2. Hand over the code

`vklass` usually cannot read your home directory. Either clone the fork once the branch is pushed,
or pass a bundle:

```bash
# as your normal user
git bundle create /tmp/vklass-mcp.bundle botkyrka-support
chmod 644 /tmp/vklass-mcp.bundle
```

### 3. Open a proper session as `vklass`

```bash
sudo machinectl shell vklass@
```

Use `machinectl` rather than `su`: it creates a systemd user session, which `systemctl --user` and
rootless Podman need (`XDG_RUNTIME_DIR`, the user bus).

### 4. Build and install

```bash
git clone /tmp/vklass-mcp.bundle -b botkyrka-support ~/vklass-mcp   # or clone the fork
cd ~/vklass-mcp
make build              # rootless images are per user, so vklass builds its own
make install-quadlet    # server.env, Quadlet unit and the vklass-mcp-state-key secret
```

Remove the bundle afterwards: `rm /tmp/vklass-mcp.bundle`.

### 5. Configure `~/.config/vklass-mcp/server.env`

The installer created it from `.env.example`. For local use set:

```bash
VKLASS_PUBLIC_BASE_URL=http://127.0.0.1:8787   # the published port, not the container's 8000
VKLASS_ALLOWED_HOSTS=localhost:*,127.0.0.1:*
VKLASS_STATE_KEY_FILE=/run/secrets/state-key   # where the Quadlet mounts the secret
VKLASS_MUNICIPALITY=botkyrka                   # or goteborg
VKLASS_READ_ONLY=true                          # recommended when an agent uses the server
```

Plain `http://` is accepted only because the URL is loopback. The public URL is the OAuth issuer:
changing it later means every client has to log in again. For access from other machines, put a
TLS reverse proxy in front instead (see the README) and use its `https://` URL here.

### 6. Start it

```bash
systemctl --user start vklass-mcp.service
systemctl --user status vklass-mcp.service
journalctl --user -u vklass-mcp.service -f
```

The unit has `WantedBy=default.target`, so with linger enabled it starts at boot.

## Connect from your own account

```bash
curl -fsS http://127.0.0.1:8787/healthz
claude mcp add --transport http vklass http://127.0.0.1:8787/mcp
claude mcp login vklass --no-browser
```

`claude mcp login --no-browser` prints an authorization URL. In a second terminal, run the QR login
from your own checkout:

```bash
uv run vklass-mcp qr '<authorization URL>'
```

Scan the QR with BankID on your phone, approve the requested access, and the helper hands the
result back to Claude Code's local callback. `vklass-mcp qr` only talks HTTP to the server, so it
works across the account boundary.

## Check the isolation

As your normal user, all of these should fail or show nothing:

```bash
podman ps -a                                   # vklass's containers are not listed
podman secret ls                               # no vklass-mcp-state-key
ls /home/vklass/.local/share/vklass-mcp        # Permission denied
journalctl --user -u vklass-mcp.service        # no entries
sudo -l -U "$USER"                             # should not allow becoming vklass or root
```

## Agent backstops

These do not replace the account boundary, but they stop casual workarounds such as an agent
reading tokens to bypass a broken tool. In `~/.claude/settings.json`:

```json
{
  "permissions": {
    "deny": [
      "Read(~/.claude/.credentials.json)",
      "Bash(*credentials.json*)",
      "Bash(podman secret inspect*)"
    ]
  }
}
```

A bash deny rule matches command text, so it is a tripwire, not a guarantee; the Claude Code
sandbox gives stronger filesystem limits. Also tell agents in `CLAUDE.md` to report broken tools
instead of working around them with tokens or session data.

## Updating

```bash
sudo machinectl shell vklass@
cd ~/vklass-mcp && git pull && make build
systemctl --user restart vklass-mcp.service
```

Re-run `make install-quadlet` only when the unit file changes; it keeps the existing secret and
`server.env`.
