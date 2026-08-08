# Supremacy WW3 Discord Bot v3 — Text Lobby System

Railway-ready Discord bot focused on private 5-player text lobbies.

## Main flow

1. Use `/create` in a public matchmaking channel.
2. Bot creates a private text room and posts a public lobby card.
3. Players click **JOIN LOBBY** on the card.
4. The card updates from 1/5 up to 5/5.
5. Players who joined can click **OPEN ROOM** to jump directly to the private channel.
6. Players can click **LEAVE LOBBY** or use `/leave`.
7. Empty lobbies are removed automatically.
8. Host/mod can use `/finish` to close the room after 10 seconds or `/close` immediately.

## Lobby commands

- `/create` — create a new lobby and public JOIN card
- `/join` — join the next open lobby; creates one if none exists
- `/leave` — leave your current lobby
- `/players` — show lobby players
- `/lobby` — show lobby status
- `/rooms` — show active lobbies
- `/invite @player` — host/mod adds a player
- `/kick @player` — host/mod removes a player
- `/lock` — stop new players joining
- `/unlock` — reopen the lobby
- `/finish` — finish game and delete lobby after 10 seconds
- `/close` — immediately close lobby

## Buttons

Each public lobby card has:

- **JOIN LOBBY** — grants access and adds the player, max 5
- **LEAVE LOBBY** — removes the player and their private-channel permission
- **OPEN ROOM** — direct Discord link to the private text room

Buttons are restored after Railway restarts as long as the SQLite database persists on a Railway Volume.

## Railway variables

Required:

- `DISCORD_TOKEN`

Recommended:

- `GUILD_ID`

For persistent SQLite, attach a Railway Volume. The bot automatically uses `RAILWAY_VOLUME_MOUNT_PATH` when Railway provides it.

## Railway start

`railway.toml` starts:

```text
python main.py
```

## Required bot permissions

For easiest setup, Administrator works. More restrictive permissions should include Manage Channels, View Channels, Send Messages, Read Message History, Embed Links, and permission to manage channel overwrites.
