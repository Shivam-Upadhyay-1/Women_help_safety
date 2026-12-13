# Haven SMS/call gateway phone

A spare Android phone with its own SIM sends the SOS SMS and places the SOS calls. It runs
`gateway.py` in Termux and takes one job at a time from the Haven backend.

## How it works

When a signed-in user presses SOS and the 5-second countdown ends:

1. Every trusted contact gets an email and an in-app alert, as before.
2. Every contact with a saved phone number gets an SMS with the time and a map link. Then each one gets
   a call, one at a time and 45 seconds apart, in the order they were added.
3. The Emergency page shows what really happened for each person: Sent, Called, Failed, or not possible.
   "Called" means the phone started dialling, never that someone answered.
4. "I'm safe, end alert" cancels calls still waiting, and texts "safe now" to everyone who got the SOS SMS.

Numbers come only from the user's own saved contacts (10-digit Indian mobiles), never from a request.
If the phone is offline, jobs wait up to 10 minutes and then show "Not sent"; email and 112 still work.
Timings live in `config/map_settings.json` (block `sos_gateway`).

## What you need

- The spare phone with a SIM that has SMS and call balance.
- From F-Droid (not the Play Store versions): **Termux**, **Termux:API** and **Termux:Boot**.
- The phone and the laptop on the **same Wi-Fi**, or the laptop connected to the phone's hotspot.

## 1. Laptop (once)

1. Make a token and put it in the project's `.env`:
   ```powershell
   backend\.venv\Scripts\python.exe -c "import secrets; print('GATEWAY_TOKEN=' + secrets.token_urlsafe(24))"
   ```
2. Start the API so the phone can reach it. Use the `haven-api-lan` entry in `.claude/launch.json`, or:
   ```powershell
   backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000 --no-access-log
   ```
3. Let port 8000 through Windows Firewall (PowerShell as administrator, once):
   ```powershell
   New-NetFirewallRule -DisplayName "Haven API (gateway phone)" -Direction Inbound -Protocol TCP -LocalPort 8000 -Profile Private -Action Allow
   ```

## 2. Phone (once)

In Termux:

```sh
pkg update && pkg install python termux-api
pip install websockets
termux-setup-storage          # optional, to copy files from Downloads
mkdir -p ~/haven ~/.termux/boot
```

1. Copy `gateway.py` to `~/haven/gateway.py`.
2. Copy `gateway.env.example` to `~/haven/gateway.env` and set `TOKEN=` to the same value as in the
   laptop's `.env`. Leave `SERVER=auto`.
3. Copy `start-haven` to `~/.termux/boot/start-haven`, then `chmod +x ~/.termux/boot/start-haven`.
4. Open Termux:Boot once, so Android lets it run at start-up.
5. Allow Termux:API to send SMS and make calls: run `termux-sms-send -n <your other number> test` once
   and accept the permission prompts.
6. Battery: set Termux and Termux:API to **Unrestricted**, and allow Termux to "Display over other apps".
7. Start it now: `termux-wake-lock; python ~/haven/gateway.py`. You should see `connected to ws://…`.
   The Trusted circle page then shows **Automatic SMS and calls: on**.
8. In your contacts' phones, save the gateway number as **HAVEN SOS**, so they know what the silent call means.

Optional: restart the script automatically if it crashes:
```sh
pkg install termux-services     # then close and reopen Termux
mkdir -p $PREFIX/var/service/haven
printf '#!/data/data/com.termux/files/usr/bin/sh\nexec python $HOME/haven/gateway.py 2>&1\n' > $PREFIX/var/service/haven/run
chmod +x $PREFIX/var/service/haven/run
sv-enable haven
```
If you use this, remove `~/.termux/boot/start-haven` and put `termux-wake-lock; sv-enable haven` in it
instead, so the script does not run twice.

## When the Wi-Fi changes

You don't need to change anything on the phone. With `SERVER=auto` the script finds the laptop again:

1. It tries the last address that worked.
2. It listens for the laptop's beacon. While the API runs with a `GATEWAY_TOKEN`, it broadcasts on UDP
   port 47321 every 3 seconds.
3. It scans the phone's own network (x.x.x.1 to 254) for port 8000.

It reconnects within about 10 to 20 seconds of both devices joining the new network. Before it sends
the token anywhere, the script checks that the address knows the token (`/v1/gateway/hello`), so
another laptop on a shared Wi-Fi cannot collect it.

On the laptop, after joining a **new** Wi-Fi:

- **Mark the network as Private.** Windows asks "allow other devices to find this PC?"; answer Yes,
  or go to Settings > Network > Wi-Fi > *network name* > Private. On a Public network the firewall rule
  above does not apply and the phone cannot connect.
- **Some Wi-Fi blocks devices from reaching each other.** Hotel, college and café networks often do
  ("client isolation"); nothing on the phone or laptop can get round it. Use the phone's hotspot for
  the laptop instead. The phone finds the laptop on its own hotspot network too.

## What stops the script

| Event | Keeps running? |
|---|---|
| Screen locked | Yes, with battery Unrestricted and `termux-wake-lock` on |
| Termux swiped away from recent apps | Usually yes. Some phone brands kill it: lock Termux in recents |
| **Exit** pressed in the Termux notification, or `exit` typed | **No**: start it again |
| Phone rebooted | Yes, through Termux:Boot |
| Script crashes | Only restarts under `termux-services` (above) |
| Wi-Fi drops or changes | Yes: it searches again every 5 s |

## Known limits

- **Calls are silent.** Android cannot play a message into a call. The call is the alarm; the SMS
  carries the details.
- **No answer detection.** The app shows "Called" when the phone starts dialling, never "Answered".
- **Android 12+** may kill Termux background processes. Turn off the child-process limit (Developer
  options on Android 14+; an ADB command on 12L and 13).
- **SMS limits.** Many prepaid packs allow about 100 SMS a day.
- **Plain `ws://` on the local network.** WPA2/WPA3 Wi-Fi encrypts it from other devices on the network.
  On an open (no password) network, use the hotspot instead.

## Testing on a computer

`HAVEN_FAKE_TERMUX=1` prints jobs instead of sending them. `HAVEN_TOKEN`, `HAVEN_SERVER`, `HAVEN_PORT`
and `HAVEN_HOME` override the config file.
