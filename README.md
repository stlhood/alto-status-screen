# Spark status screen

Full-screen dashboard for a 1424×280 touchscreen showing GPU and memory utilization
for two DGX Sparks. Tap anywhere to cycle through utilization, CPU/GPU temperature, and a
voice view that visualizes the Television voice agent.

- `agent/spark_agent.py` runs on each Spark and serves `GET /metrics` on port 9877.
- `server.py` runs on this machine. It polls the agents every 2 s and serves the page
  plus `/api/status` on http://127.0.0.1:8080.
- `config.json` lists the machines to poll.

Python 3 stdlib only; nothing to install.

## Install the agent (on each Spark)

```sh
scp agent/spark_agent.py agent/spark-agent.service spark1:
ssh spark1 'sudo mkdir -p /opt/spark-agent && sudo mv spark_agent.py /opt/spark-agent/ \
  && sudo mv spark-agent.service /etc/systemd/system/ \
  && sudo systemctl daemon-reload && sudo systemctl enable --now spark-agent'
curl http://spark1:9877/metrics
```

Do the same for spark2.

## Run the server (on this machine)

```sh
mkdir -p ~/.config/systemd/user
cp status-screen.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now status-screen
./kiosk.py           # or ./kiosk.py "?demo" for fake data and fake speech
```

The server then starts at boot (user lingering must be on: `loginctl enable-linger`).
To open the dashboard automatically at login:

```sh
cp spark-status.desktop ~/.config/autostart/
```

Add `?mode=temp` or `?mode=voice` to the URL to start on the temperature or voice view.

## Voice view (third tap)

Shows a flowing field of shifting colors. While the Television voice agent speaks (the Hermes
plugin synthesizes with Kokoro; the Television desktop app plays it), the field dims and a
standing EQ-style analyzer of the voice pulses over it: 56 log-spaced bars from 90 Hz to 5.5 kHz,
mirrored about the center line, rising fast and falling slowly. It fades back to the colors
about a second after the voice stops, so pauses between sentences don't interrupt it.

The drawing code is `static/voice.js`, loaded by the dashboard page; it only animates while the
view is showing. The audio comes straight from PipeWire: `kiosk.py` watches for the desktop app's
playback stream (PipeWire application name `Television`; change it with `--app`) and taps only
that stream with `pw-record`, so other sounds on the machine don't show up. Nothing in the
Television checkout or the Hermes plugin was changed for it.

How it works:

- `kiosk.py` polls `pw-dump` every 0.25 s for a `Stream/Output/Audio` node whose
  application (or owning client) is named `Television`. The app creates that stream only around
  a reply. While it exists, `pw-record` captures it as 12 kHz mono s16. `node.dont-fallback` and
  `node.dont-reconnect` keep the capture from ever being linked to the microphone. Each 20 ms
  chunk goes to the page as base64 through `voice.push()`; `voice.connected()` reports whether
  the stream is there.
- `static/voice.js` draws the color field at 1/8 resolution, a domain-warped sum of sines, and
  lets the browser smooth it on upscaling. It reads the audio about 30 ms behind the newest sample
  at real-time speed, so the 20 ms bursts don't make the bars stutter. Each frame runs a 1024-point
  FFT, sums it into the bands, and adds a +4.5 dB/octave tilt so the treble shows. An auto-gain
  tracks the loudest band. Speech is detected by RMS above 0.012. The tuning constants
  (`BARS`, `DB_RANGE`, `SPEAK_LEVEL`, `HANGOVER_MS`, and so on) are at the top of the script.
- `?demo` feeds the view synthetic speech bursts instead of live audio (and skips the tap).

Status (2026-10-22): working and running on the small display, checked in demo mode and with a
test tone posing as the app. The capture path has been checked end to end, including tearing
down when the stream goes away. Not yet seen with a real spoken reply, so the analyzer's tuning
(the tilt, `DB_RANGE`, how fast the bars rise and fall) is set from synthetic speech. If nothing
appears when the agent speaks, check the stream's real application name with `pw-dump` during a
reply and pass it to `--app`.

It was a separate `voice-kiosk.py` until 2026-10-24, when it became the dashboard's third view, so
it now starts at login along with the rest of the dashboard.

## Notes

- Memory is system RAM from `/proc/meminfo`. The Spark's 128 GB is unified CPU/GPU memory, and
  `nvidia-smi` reports GPU memory as N/A on GB10.
- CPU temperature is the hottest non-GPU thermal zone.
- Temperature meters go amber with a "HOT" label at 80 °C and red (same "HOT" label) at 90 °C.
  The thresholds are at the top of the script in `static/index.html`.
- A machine is shown as offline if its agent can't be reached or its data is more than 10 s old.
