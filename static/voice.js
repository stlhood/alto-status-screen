// Voice view: a flowing spectrum of colors, with an EQ-style analyzer of the
// Television voice agent over it while it speaks. kiosk.py feeds the audio
// through window.voice; index.html shows the view with voiceView.start/stop.
(() => {
const params = new URLSearchParams(location.search);
const RATE = 12000;                     // must match kiosk.py's capture rate

const FIELD_SCALE = 8;
const FFT_N = 1024;                     // analysis window (~85 ms at 12 kHz)
const BARS = 56;                        // analyzer bands, log-spaced
const F_LO = 90, F_HI = Math.min(5500, RATE / 2);  // speech range, Hz
const DB_RANGE = 54;                    // dB from the loudest band down to an empty bar
const SPEAK_LEVEL = 0.012;              // RMS above this counts as speech
const HANGOVER_MS = 900;                // stay on the waveform through pauses between sentences
const FADE_PER_S = 3.5;                 // crossfade speed

const fieldCanvas = document.getElementById("field");
const waveCanvas = document.getElementById("wave");
const fctx = fieldCanvas.getContext("2d");
const wctx = waveCanvas.getContext("2d");
let W, H, fieldImage;

function resize() {
  const dpr = window.devicePixelRatio || 1;
  W = waveCanvas.width = Math.round(innerWidth * dpr);
  H = waveCanvas.height = Math.round(innerHeight * dpr);
  fieldCanvas.width = Math.ceil(innerWidth / FIELD_SCALE);
  fieldCanvas.height = Math.ceil(innerHeight / FIELD_SCALE);
  fieldImage = fctx.createImageData(fieldCanvas.width, fieldCanvas.height);
}
addEventListener("resize", resize);
resize();

// hue (0..359) -> rgb at a vivid saturation/lightness
const HUE_LUT = new Uint8Array(360 * 3);
for (let h = 0; h < 360; h++) {
  const s = 0.85, l = 0.52, a = s * Math.min(l, 1 - l);
  const f = n => { const k = (n + h / 30) % 12; return l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1)); };
  HUE_LUT.set([f(0) * 255, f(8) * 255, f(4) * 255], h * 3);
}

// ---- audio state, fed by kiosk.py ----
const ring = new Float32Array(RATE * 4);
let writePos = 0, readPos = 0;
let level = 0, lastLoud = -1e9, connected = false;

window.voice = {
  connected(on) { connected = on; },
  push(b64) {
    const bin = atob(b64);
    const n = bin.length >> 1, samples = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      let v = bin.charCodeAt(2 * i) | (bin.charCodeAt(2 * i + 1) << 8);
      if (v & 0x8000) v -= 0x10000;
      samples[i] = v / 32768;
    }
    pushSamples(samples);
  },
};

function pushSamples(samples) {
  let sum = 0;
  for (let i = 0; i < samples.length; i++) {
    ring[(writePos + i) % ring.length] = samples[i];
    sum += samples[i] * samples[i];
  }
  writePos += samples.length;
  const rms = Math.sqrt(sum / samples.length);
  level += (rms - level) * 0.3;
  if (rms > SPEAK_LEVEL) lastLoud = performance.now();
}

// ---- drawing ----
// Only animates while the view is showing, so the other views cost nothing.
let running = false, mix = 0, hueBase = 0, last = 0;

window.voiceView = {
  start() {
    if (running) return;
    running = true;
    last = performance.now();
    requestAnimationFrame(frame);
  },
  stop() { running = false; },
};

function frame(now) {
  if (!running) return;
  const dt = Math.min(0.1, Math.max(0, now - last) / 1000);
  last = now;
  const t = now / 1000;

  const speaking = (connected || demo) && now - lastLoud < HANGOVER_MS;
  mix += Math.sign((speaking ? 1 : 0) - mix) * Math.min(Math.abs((speaking ? 1 : 0) - mix), FADE_PER_S * dt);
  hueBase = (hueBase + dt * (8 + 30 * mix)) % 360;

  drawField(t, 1 - 0.7 * mix + 0.15 * mix * Math.min(1, level * 6));
  drawWave(dt);
  requestAnimationFrame(frame);
}

function drawField(t, brightness) {
  const fw = fieldCanvas.width, fh = fieldCanvas.height, d = fieldImage.data;
  const aspect = fh / fw;
  for (let y = 0; y < fh; y++) {
    const v = y / fh * aspect * 4;
    for (let x = 0; x < fw; x++) {
      const u = x / fw * 4;
      // domain-warped sum of sines: slow, liquid drift
      const wx = u + 0.6 * Math.sin(v * 2.1 + t * 0.23) + 0.3 * Math.sin(u * 1.3 - t * 0.17);
      const wy = v + 0.5 * Math.sin(u * 1.7 - t * 0.19);
      const n = Math.sin(wx * 1.4 + t * 0.31) + Math.sin(wy * 2.3 - t * 0.27)
              + Math.sin((wx + wy) * 1.1 + t * 0.13);
      const hue = ((hueBase + x / fw * 160 + n * 55) % 360 + 360) % 360 | 0;
      const shade = brightness * (0.78 + 0.22 * Math.sin(n * 1.7 + t * 0.4));
      const i = (y * fw + x) * 4;
      d[i] = HUE_LUT[hue * 3] * shade;
      d[i + 1] = HUE_LUT[hue * 3 + 1] * shade;
      d[i + 2] = HUE_LUT[hue * 3 + 2] * shade;
      d[i + 3] = 255;
    }
  }
  fctx.putImageData(fieldImage, 0, 0);
}

const at = i => ring[((i % ring.length) + ring.length) % ring.length];

// ---- spectrum analysis ----
const hann = Float32Array.from({ length: FFT_N }, (_, i) => 0.5 - 0.5 * Math.cos(2 * Math.PI * i / FFT_N));
const re = new Float32Array(FFT_N), im = new Float32Array(FFT_N);
const bins = new Float32Array(FFT_N / 2);

function fft() {  // in place, radix-2
  for (let i = 1, j = 0; i < FFT_N; i++) {
    let bit = FFT_N >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) { [re[i], re[j]] = [re[j], re[i]]; [im[i], im[j]] = [im[j], im[i]]; }
  }
  for (let len = 2; len <= FFT_N; len <<= 1) {
    const ang = -2 * Math.PI / len, wr = Math.cos(ang), wi = Math.sin(ang);
    for (let i = 0; i < FFT_N; i += len) {
      let cr = 1, ci = 0;
      for (let k = 0; k < len / 2; k++) {
        const a = i + k, b = a + len / 2;
        const tr = re[b] * cr - im[b] * ci, ti = re[b] * ci + im[b] * cr;
        re[b] = re[a] - tr; im[b] = im[a] - ti;
        re[a] += tr; im[a] += ti;
        [cr, ci] = [cr * wr - ci * wi, cr * wi + ci * wr];
      }
    }
  }
}

// band edges in FFT bins, log-spaced so each octave gets the same width on screen
const edges = Array.from({ length: BARS + 1 }, (_, b) =>
  Math.max(1, Math.round(F_LO * (F_HI / F_LO) ** (b / BARS) / (RATE / FFT_N))));
const bars = new Float32Array(BARS);  // displayed heights, 0..1
let ref = -40;                         // loudest recent band, dB (auto gain)

function analyze(end, dt) {
  for (let i = 0; i < FFT_N; i++) { re[i] = at(end - FFT_N + i) * hann[i]; im[i] = 0; }
  fft();
  for (let k = 0; k < FFT_N / 2; k++) bins[k] = re[k] * re[k] + im[k] * im[k];
  const db = new Float32Array(BARS);
  let top = -120;
  for (let b = 0; b < BARS; b++) {
    let sum = 0;
    const lo = edges[b], hi = Math.max(lo + 1, edges[b + 1]);
    for (let k = lo; k < hi; k++) sum += bins[k];
    // +4.5 dB/octave tilt: speech is bass-heavy, this keeps the treble visible
    db[b] = 10 * Math.log10(sum / (hi - lo) + 1e-12) + 4.5 * Math.log2(edges[b] / edges[0]);
    top = Math.max(top, db[b]);
  }
  ref = top > ref ? top : ref + (top - ref) * Math.min(1, dt * 0.6);  // jump up, ease down
  for (let b = 0; b < BARS; b++) {
    const target = Math.max(0, Math.min(1, (db[b] - ref + DB_RANGE) / DB_RANGE)) ** 1.6;
    const rate = target > bars[b] ? 30 : 7;  // fast rise, slower fall
    bars[b] += (target - bars[b]) * Math.min(1, rate * dt);
  }
}

function drawWave(dt) {
  wctx.clearRect(0, 0, W, H);
  // Samples arrive in 20 ms bursts; advance the read head at the real rate,
  // a little behind the newest sample, so the bars move smoothly.
  const lag = RATE * 0.03;
  readPos += RATE * dt;
  if (readPos > writePos + RATE * 0.1) {
    // starved (no stream, or it went quiet): carry on with silence
    for (; writePos < readPos - lag; writePos++) ring[writePos % ring.length] = 0;
  }
  if (readPos > writePos || readPos < writePos - RATE * 0.15) readPos = writePos - lag;
  if (mix < 0.01) {
    bars.fill(0);
    return;
  }
  analyze(Math.floor(readPos), dt);

  const mid = H / 2, slot = W / BARS, barW = slot * 0.62, maxH = H * 0.44;
  const grad = wctx.createLinearGradient(0, 0, W, 0);
  for (let k = 0; k <= 4; k++) grad.addColorStop(k / 4, `hsl(${(hueBase + 180 + k * 40) % 360} 95% 70%)`);

  const glow = new Path2D(), body = new Path2D(), core = new Path2D();
  for (let b = 0; b < BARS; b++) {
    const x = (b + 0.5) * slot, h = Math.max(barW * 0.5, bars[b] * maxH);
    glow.roundRect(x - barW * 0.8, mid - h - barW * 0.3, barW * 1.6, 2 * h + barW * 0.6, barW * 0.8);
    body.roundRect(x - barW / 2, mid - h, barW, 2 * h, barW / 2);
    core.roundRect(x - barW * 0.18, mid - h * 0.8, barW * 0.36, 1.6 * h, barW * 0.18);
  }
  wctx.fillStyle = grad;
  wctx.globalAlpha = mix * 0.25;
  wctx.fill(glow);
  wctx.globalAlpha = mix * 0.92;
  wctx.fill(body);
  wctx.fillStyle = "#fff";
  wctx.globalAlpha = mix * 0.55;
  wctx.fill(core);
  wctx.globalAlpha = 1;
}

// ---- demo: fake speech bursts in place of live audio ----
const demo = params.has("demo");
if (demo) {
  let phase = 0, n = 0;
  const chunk = RATE / 50;
  setInterval(() => {
    if (!running) return;
    const out = new Float32Array(chunk);
    for (let i = 0; i < chunk; i++, n++) {
      const ts = n / RATE, cycle = ts % 6;  // 2.8 s of "speech", then quiet
      const syllable = cycle < 2.8 ? Math.max(0, Math.sin(Math.PI * cycle * 4.3)) ** 0.7 : 0;
      const f0 = 115 + 18 * Math.sin(ts * 3.1) + 10 * Math.sin(ts * 7.7);
      phase += 2 * Math.PI * f0 / RATE;
      let v = 0;
      for (let h = 1; h <= 12; h++) {
        const formant = Math.exp(-(((h * f0) - 600) ** 2) / 9e4) + 0.6 * Math.exp(-(((h * f0) - 1300) ** 2) / 2e5);
        v += (0.15 + formant) / h * Math.sin(h * phase);
      }
      out[i] = 0.35 * syllable * v + 0.004 * (Math.random() - 0.5);
    }
    pushSamples(out);
  }, 20);
}
})();
