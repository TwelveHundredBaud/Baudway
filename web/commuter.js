// Baudway Commuter for the web (the web client).
//
// Speaks the same protocol as the C64 client (docs/protocol.md) over a
// WebSocket, and draws a C64-style 40x25 screen on a canvas. It follows the
// C64 client's own logic (client/commuter_c64.asm) step by step: the main
// loop, the menu, paging, help, input requests, game scripts, pictures and
// backgrounds, sprites, sound effects and SID music (sid.js). Files go to
// and from the visitor's computer ('F' messages, FILE lines). Modules (C64 machine
// code) never run here; the server doesn't send them to the web client.
"use strict";

// ---------------------------------------------------------------------------
// The screen
// ---------------------------------------------------------------------------
const COLS = 40, ROWS = 25, BX = 32, BY = 36;            // border sizes, in pixels
const W = COLS * 8 + BX * 2, H = ROWS * 8 + BY * 2;
// The C64's 16 colours, from Pepto's model of the VIC-II's output (the one
// behind colodore.com): each colour's luma and its angle on the colour wheel,
// turned into RGB. PAL and NTSC differ in the TV's gamma (2.8 and 2.2), so
// NTSC colours come out a little lighter and stronger.
function makePalette(sourceGamma) {
  const luma = [0, 32, 10, 20, 12, 16, 8, 24, 12, 8, 16, 10, 15, 24, 15, 20];
  const angle = [0, 0, 4, 12, 2, 10, 15, 7, 5, 6, 4, 0, 0, 10, 15, 0];
  const grey = [0, 1, 11, 12, 15];
  const sector = 360 / 16, screen = 1 / 5, saturation = 50 * (1 - screen);
  const clamp = x => Math.max(0, Math.min(255, x));
  const fix = x => {
    x = clamp(Math.pow(255, 1 - sourceGamma) * Math.pow(clamp(x), sourceGamma));
    return Math.round(clamp(Math.pow(255, 1 - 1 / 2.2) * Math.pow(x, 1 / 2.2)));
  };
  return luma.map((l, i) => {
    const a = (sector / 2 + angle[i] * sector) * Math.PI / 180;
    const chroma = grey.includes(i) ? 0 : saturation * (1 + screen);
    const y = l * 8 * (1 + screen), u = Math.cos(a) * chroma, v = Math.sin(a) * chroma;
    return [fix(y + 1.140 * v), fix(y - 0.396 * u - 0.581 * v), fix(y + 2.029 * u)];
  });
}
const PALETTES = { pal: makePalette(2.8), ntsc: makePalette(2.2) };

// PAL or NTSC: the colours, and what the client tells the server in HELLO
// (it tunes sound pitches to the machine). ?video=ntsc in the address sets
// it, or V on the start screen; the browser remembers it.
let video = (() => {
  const q = (new URLSearchParams(location.search).get("video") || "").toLowerCase();
  if (q === "pal" || q === "ntsc") return q;
  try { return localStorage.getItem("simplenet-video") === "ntsc" ? "ntsc" : "pal"; }
  catch (e) { return "pal"; }
})();
let PALETTE = PALETTES[video];

const BASE_FONT = Uint8Array.from(atob(FONT_B64), c => c.charCodeAt(0));

const scr = {
  codes: new Uint8Array(1000).fill(32),
  colors: new Uint8Array(1000).fill(14),
  font: BASE_FONT.slice(),
  bg: 6, border: 14,
  mc: false, mc1: 0, mc2: 0,          // multicolour tiles (cells with colour 8-15)
  picture: null,                      // a 'P' picture being shown
};

// Sprites, as the VIC chip shows them: 8 sprites, shapes in 16 slots of 63
// bytes, VIC coordinates (the text area's top left is x 24, y 50).
const spr = {
  shapes: Array.from({ length: 16 }, () => new Uint8Array(63)),
  s: Array.from({ length: 8 }, () => ({
    on: false, ptr: 0, x: 0, y: 0, fx: 0x80, fy: 0x80, color: 1,
    multi: false, wide: false, tall: false, behind: false, frames: 0, dx: 0, dy: 0,
  })),
  mc1: 0, mc2: 0,
  hidden: false,                      // help or a picture is showing
};

function spritesOff() {
  for (const t of spr.s) Object.assign(t, { on: false, frames: 0, multi: false, wide: false,
                                            tall: false, behind: false });
  dirty = true;
}

// One glide step for every gliding sprite (the C64 does this 60 times a second).
function glideTick() {
  let any = false;
  for (const t of spr.s) {
    if (!t.frames) continue;
    t.frames--;
    const x = ((t.x << 8) | t.fx) + t.dx, y = ((t.y << 8) | t.fy) + t.dy;
    t.x = (x >> 8) & 0x1ff; t.fx = x & 0xff;
    t.y = (y >> 8) & 0xff; t.fy = y & 0xff;
    any = true;
  }
  if (any) dirty = true;
}

// The 80-column screen for door games: the wide80 module's job on a C64,
// done here from the same commands ('Y' "wide80"). 80 x 25 characters in a
// 4x8 font, colours per pair of characters (high nybble ink, low paper).
// F5 scrolls back (CRSR up/down, lines asked from the server with "MOD SB").
const FONT80 = Uint8Array.from(atob(FONT80_B64), c => c.charCodeAt(0));
const wide = {
  on: false,
  text: new Uint8Array(2000).fill(32), cols: new Uint8Array(1000).fill(0x10),   // the live copy
  dtext: new Uint8Array(2000).fill(32), dcols: new Uint8Array(1000).fill(0x10), // what's shown
  curx: 255, cury: 0, sbmode: false, sb: 0,
};

function wideShown() {
  return wide.on && L && !lay.mw && !spr.hidden && !scr.picture;
}

function wideMsg(d) {
  let p = 0;
  const g = () => (p < d.length ? d[p++] : 0);

  for (;;) {
    const cmd = g();
    if (cmd === 1) {                              // SHOW
      if (wide.sbmode) endScrollback();
      wide.dtext.set(wide.text); wide.dcols.set(wide.cols);
      wide.on = true;
    } else if (cmd === 2) {                       // OFF
      wide.on = false; wide.sbmode = false; wide.sb = 0;
    } else if (cmd === 3) {                       // CLEAR colour
      const c = g();
      wide.text.fill(32); wide.cols.fill(c);
      if (!wide.sbmode) { wide.dtext.fill(32); wide.dcols.fill(c); }
    } else if (cmd === 4 || cmd === 7) {          // RUN y x n codes colours / FILL y x n code colour
      const y = g(), x = g(), n = g();
      const codes = [];
      if (cmd === 4) for (let i = 0; i < n; i++) codes.push(g());
      else { const c = g(); for (let i = 0; i < n; i++) codes.push(c); }
      const first = x >> 1, last = (x + n - 1) >> 1;
      const colours = [];
      if (cmd === 4) for (let q = first; q <= last; q++) colours.push(g());
      else { const c = g(); for (let q = first; q <= last; q++) colours.push(c); }
      for (let i = 0; i < n && x + i < 80; i++) {
        wide.text[y * 80 + x + i] = codes[i];
        if (!wide.sbmode) wide.dtext[y * 80 + x + i] = codes[i];
      }
      colours.forEach((c, i) => {
        if (first + i >= 40) return;
        wide.cols[y * 40 + first + i] = c;
        if (!wide.sbmode) wide.dcols[y * 40 + first + i] = c;
      });
    } else if (cmd === 5) {                       // CURSOR x y
      wide.curx = g(); wide.cury = g();
    } else if (cmd === 6) {                       // LINE row, 80 codes, 40 colours
      const row = g();
      const codes = d.slice(p, p + 80), colours = d.slice(p + 80, p + 120);
      p += 120;
      if (!wide.sbmode) continue;
      if (row === 0) { wideScroll(1); wide.sb++; }
      else { wideScroll(-1); wide.sb--; }
      wide.dtext.set(codes, row * 80);
      wide.dcols.set(colours, row * 40);
    } else break;                                 // END
  }
  dirty = true;
}

function wideScroll(dir) {                        // 1: everything down a row, -1: up
  if (dir > 0) {
    wide.dtext.copyWithin(80, 0, 24 * 80); wide.dcols.copyWithin(40, 0, 24 * 40);
  } else {
    wide.dtext.copyWithin(0, 80); wide.dcols.copyWithin(0, 40);
  }
}

function endScrollback() {
  wide.sbmode = false; wide.sb = 0;
  wide.dtext.set(wide.text); wide.dcols.set(wide.cols);
  dirty = true;
}

// The wide screen's keys (as wide80's key hook): true if used up here.
async function wideKey(k) {
  if (!wide.on) return false;
  if (!wide.sbmode) {
    if (k !== K.F5) return false;
    wide.sbmode = true; wide.sb = 0; dirty = true;
    return true;
  }
  if (k === K.UP) {
    if (wide.sb < 255) await sendWait("MOD SB " + (wide.sb + 1) + " 0");
    return true;
  }
  if (k === K.DOWN) {
    if (!wide.sb) return true;
    const sb = wide.sb - 1;
    if (sb < 25) {                                // the bottom row from the live copy
      wide.sb = sb;
      wideScroll(-1);
      const src = 24 - sb;
      wide.dtext.set(wide.text.subarray(src * 80, src * 80 + 80), 24 * 80);
      wide.dcols.set(wide.cols.subarray(src * 40, src * 40 + 40), 24 * 40);
      dirty = true;
    } else await sendWait("MOD SB " + (sb - 24) + " 24");
    return true;
  }
  endScrollback();
  return k === K.F5;                              // (any other key goes to the door)
}

function renderWide() {
  for (let row = 0; row < 25; row++) {
    for (let col = 0; col < 80; col++) {
      const code = wide.dtext[row * 80 + col], c = wide.dcols[row * 40 + (col >> 1)];
      const ink = c >> 4, paper = c & 15, rev = code & 0x80 ? 0xf0 : 0;
      const g = (code & 0x7f) * 8, x0 = BX + col * 4, y0 = BY + row * 8;
      const cursor = !wide.sbmode && col === wide.curx && row === wide.cury;
      for (let r = 0; r < 8; r++) {
        let bits = FONT80[g + r] ^ rev;
        if (cursor && r === 7) bits ^= 0xf0;
        for (let b = 0; b < 4; b++) setPixel(x0 + b, y0 + r, bits & (0x80 >> b) ? ink : paper);
      }
    }
  }
}

const canvas = document.getElementById("screen");
const ctx2d = canvas.getContext("2d");
canvas.width = W;
canvas.height = H;
const image = ctx2d.createImageData(W, H);
const fg = new Uint8Array(W * H);     // text pixels in front (for sprites behind text)
let dirty = true;

function plot(col, row, code, color) {
  if (col < 0 || col >= COLS || row < 0 || row >= ROWS) return;
  const i = row * COLS + col;
  scr.codes[i] = code;
  scr.colors[i] = color;
  dirty = true;
}

function setPixel(x, y, c) {
  const p = PALETTE[c & 15], o = (y * W + x) * 4;
  image.data[o] = p[0]; image.data[o + 1] = p[1]; image.data[o + 2] = p[2]; image.data[o + 3] = 255;
}

function render() {
  if (saver.on) { renderSaver(); ctx2d.putImageData(image, 0, 0); return; }
  const border = scr.picture ? scr.picture.bg : wideShown() && wide.sbmode ? 12 : scr.border;
  for (let y = 0; y < H; y++)
    for (let x = 0; x < W; x++)
      if (y < BY || y >= BY + 200 || x < BX || x >= BX + 320) setPixel(x, y, border);
  if (scr.picture) renderPicture(scr.picture);
  else if (wideShown()) { renderWide(); renderSprites(); }
  else { renderText(); if (!spr.hidden) renderSprites(); }
  ctx2d.putImageData(image, 0, 0);
}

function renderText() {
  for (let row = 0; row < ROWS; row++) {
    for (let col = 0; col < COLS; col++) {
      const i = row * COLS + col, code = scr.codes[i], color = scr.colors[i];
      const g = code * 8, x0 = BX + col * 8, y0 = BY + row * 8;
      const multi = scr.mc && color >= 8;
      for (let r = 0; r < 8; r++) {
        const bits = scr.font[g + r];
        if (multi) {
          for (let p = 0; p < 4; p++) {
            const v = (bits >> (6 - p * 2)) & 3;
            const c = [scr.bg, scr.mc1, scr.mc2, color & 7][v];
            setPixel(x0 + p * 2, y0 + r, c);
            setPixel(x0 + p * 2 + 1, y0 + r, c);
            fg[(y0 + r) * W + x0 + p * 2] = fg[(y0 + r) * W + x0 + p * 2 + 1] = v >= 2 ? 1 : 0;
          }
        } else {
          for (let b = 0; b < 8; b++) {
            const on = bits & (128 >> b);
            setPixel(x0 + b, y0 + r, on ? color : scr.bg);
            fg[(y0 + r) * W + x0 + b] = on ? 1 : 0;
          }
        }
      }
    }
  }
}

function renderSprites() {
  for (let i = 7; i >= 0; i--) {                         // sprite 0 is in front
    const t = spr.s[i];
    if (!t.on) continue;
    const shape = spr.shapes[t.ptr] || null;
    if (!shape) continue;
    const sx = BX + t.x - 24, sy = BY + t.y - 50;
    const xs = t.wide ? 2 : 1, ys = t.tall ? 2 : 1;
    for (let r = 0; r < 21; r++) {
      for (let c = 0; c < 24; c++) {
        const byte = shape[r * 3 + (c >> 3)];
        let color = -1;
        if (t.multi) {
          const v = (byte >> (6 - (c & 6))) & 3;
          if (v) color = [0, spr.mc1, t.color, spr.mc2][v];
        } else if (byte & (128 >> (c & 7))) color = t.color;
        if (color < 0) continue;
        for (let yy = 0; yy < ys; yy++) {
          const py = sy + r * ys + yy;
          if (py < 0 || py >= H) continue;
          for (let xx = 0; xx < xs; xx++) {
            const px = sx + c * xs + xx;
            if (px < 0 || px >= W) continue;
            if (t.behind && fg[py * W + px]) continue;
            setPixel(px, py, color);
          }
        }
      }
    }
  }
}

// A 'P' message: a multicolour bitmap. Payload: colour RAM (1000), 24 spare,
// screen colours (1000), 24 spare, bitmap (8000), background colour.
function renderPicture(p) {
  const d = p.data, colorRam = 0, screen = 1024, bitmap = 2048;
  for (let cell = 0; cell < 1000; cell++) {
    const cx = cell % 40, cy = (cell / 40) | 0;
    const cols = [p.bg, d[screen + cell] >> 4, d[screen + cell] & 15, d[colorRam + cell] & 15];
    for (let r = 0; r < 8; r++) {
      const bits = d[bitmap + cell * 8 + r];
      for (let q = 0; q < 4; q++) {
        const c = cols[(bits >> (6 - q * 2)) & 3];
        setPixel(BX + cx * 8 + q * 2, BY + cy * 8 + r, c);
        setPixel(BX + cx * 8 + q * 2 + 1, BY + cy * 8 + r, c);
      }
    }
  }
}

// ---------------------------------------------------------------------------
// The screen saver: the C64's saver module (modules/saver), done here. The
// server keeps the time and sends 'Y' "saver" with the logo (width 2 bytes,
// height, moving, then the rows, a bit a pixel) to start it, an empty one
// to stop it. Any key sends "MOD SAVER END", as the module does.
// ---------------------------------------------------------------------------
const SAVER_COLOURS = [1, 7, 3, 13, 14, 10, 4, 5, 8, 15, 2, 12];
const saver = { on: false, x: 0, y: 0, dx: 1, dy: 1, hue: 0, ticks: 0, w: 0, h: 0,
                moving: false, bits: null };

function saverMsg(d) {
  if (d.length < 4) { saver.on = false; dirty = true; return; }
  saver.w = d[0] | (d[1] << 8); saver.h = d[2]; saver.moving = !!d[3];
  saver.bits = d.subarray(4);
  saver.x = Math.min(60, Math.max(0, 320 - saver.w)); saver.y = Math.min(40, Math.max(0, 200 - saver.h));
  saver.dx = saver.dy = 1;
  saver.hue = saver.ticks = 0;
  saver.on = true;
  dirty = true;
}

function saverTick() {
  const next = () => { saver.hue = (saver.hue + 1) % SAVER_COLOURS.length; };
  saver.x += saver.dx;
  saver.y += saver.dy;
  if (saver.x <= 0 || saver.x >= 320 - saver.w) { saver.dx = -saver.dx; if (!saver.moving) next(); }
  if (saver.y <= 0 || saver.y >= 200 - saver.h) { saver.dy = -saver.dy; if (!saver.moving) next(); }
  if (saver.moving && ++saver.ticks % 16 === 0) next();
  dirty = true;
}

function renderSaver() {
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) setPixel(x, y, 0);
  const c = SAVER_COLOURS[saver.hue], row = (saver.w + 7) >> 3;
  for (let r = 0; r < saver.h; r++)
    for (let b = 0; b < saver.w; b++)
      if (saver.bits[r * row + (b >> 3)] & (0x80 >> (b & 7)))
        setPixel(BX + saver.x + b, BY + saver.y + r, c);
}

let tickTime = performance.now();
function frame(now) {
  if (now - tickTime > 500) tickTime = now;               // (a hidden tab: don't catch up)
  while (now - tickTime >= 1000 / 60) {
    tickTime += 1000 / 60;
    glideTick();
    if (saver.on) saverTick();
  }
  if (dirty) { dirty = false; render(); }
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

function fitScreen() {
  const bar = document.getElementById("keys").offsetHeight + 16;
  const s = Math.max(1, Math.min(window.innerWidth / W, (window.innerHeight - bar) / H));
  const scale = s >= 2 ? Math.floor(s) : s;                // whole steps when there's room
  canvas.style.width = (W * scale) + "px";
  canvas.style.height = (H * scale) + "px";
}
window.addEventListener("resize", fitScreen);

// ---------------------------------------------------------------------------
// Sound: sid.js, a 6502 and a SID in an AudioWorklet. Browsers only allow sound
// after a key press or click, so it starts with the RETURN that connects.
// ---------------------------------------------------------------------------
let audio = null, sidNode = null, sidQueue = [];
let soundOn = (() => { try { return localStorage.getItem("simplenet-sound") !== "off"; } catch (e) { return true; } })();

function startAudio() {
  if (!soundOn) return;
  try {
    if (!audio) {
      audio = new (window.AudioContext || window.webkitAudioContext)();
      audio.audioWorklet.addModule("sid.js").then(() => {
        sidNode = new AudioWorkletNode(audio, "sid", { outputChannelCount: [2] });
        sidNode.connect(audio.destination);
        for (const m of sidQueue) sidNode.port.postMessage(m);
        sidQueue = [];
      }).catch(e => { console.warn("no sound:", e); audio = null; });
    }
    audio.resume();
  } catch (e) {
    console.warn("no sound:", e);
    audio = null;
  }
  sound({ t: "machine", ntsc: video === "ntsc" });
}

function sound(msg) {
  if (!soundOn || !audio) return;
  if (sidNode) sidNode.port.postMessage(msg);
  else sidQueue.push(msg);
}

let soundBank = {};                  // game sounds (SOUND / PLAY steps)

// Sampled sounds ('W'), where a C64 would run the sample player: the page's
// WAV files for keys 1-9 (0 stops), or one to play now. 0 clears them;
// 1 key play size starts one, 2 is a piece, 3 the end.
let samples = {}, sampleIn = null, samplePlaying = null;

function sampleMsg(d) {
  if (d[0] === 0) { samples = {}; stopSample(); return; }
  if (d[0] === 1) { sampleIn = { key: d[1], play: d[2], parts: [] }; return; }
  if (d[0] === 2 && sampleIn) { sampleIn.parts.push(d.slice(1)); return; }
  if (d[0] !== 3 || !sampleIn) return;
  const s = sampleIn;
  sampleIn = null;
  if (!audio) return;
  const all = new Uint8Array(s.parts.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of s.parts) { all.set(p, o); o += p.length; }
  audio.decodeAudioData(all.buffer).then(buf => {
    if (s.key) samples[s.key] = buf;
    if (s.play) playSample(buf);
  }).catch(e => console.warn("sample:", e));
}

function playSample(buf) {
  if (!audio || !soundOn) return;
  stopSample();
  const src = audio.createBufferSource();
  src.buffer = buf;
  src.connect(audio.destination);
  src.start();
  samplePlaying = src;
}

function stopSample() {
  if (samplePlaying) { try { samplePlaying.stop(); } catch (e) { /* ended */ } samplePlaying = null; }
}

// ---------------------------------------------------------------------------
// Files: 'F' messages bring a file to save (0 start: size, name; 1 a piece;
// 2 the end), or ask for one (3: the most bytes). The browser's file picker
// opens on the next RETURN (browsers only open it on a key press or click).
// ---------------------------------------------------------------------------
let fileIn = null;                   // the file arriving: {name, parts}
let uploadMax = 0;                   // > 0: RETURN opens the file picker
let pendingUpload = null;            // a picked file, for the main loop to send

const picker = document.createElement("input");
picker.type = "file";
picker.style.display = "none";
document.body.appendChild(picker);
picker.addEventListener("change", async () => {
  const f = picker.files[0];
  picker.value = "";
  if (!f) { pushKey(K.STOP); return; }
  pendingUpload = { name: f.name, data: f.size > uploadPickedMax ? null : new Uint8Array(await f.arrayBuffer()) };
  wake();
});
picker.addEventListener("cancel", () => pushKey(K.STOP));
let uploadPickedMax = 0;

function openPicker() {
  uploadPickedMax = uploadMax;
  uploadMax = 0;
  picker.click();
}

function fileMsg(d) {
  const kind = d[0];
  if (kind === 0) {
    fileIn = { name: new TextDecoder().decode(d.subarray(5)) || "file.prg", parts: [] };
  } else if (kind === 1 && fileIn) {
    fileIn.parts.push(d.slice(1));
  } else if (kind === 2 && fileIn) {
    const url = URL.createObjectURL(new Blob(fileIn.parts, { type: "application/octet-stream" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = fileIn.name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    fileIn = null;
  } else if (kind === 3) {
    uploadMax = d[1] | (d[2] << 8) | (d[3] << 16) | (d[4] << 24);
  }
}

function base64(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 32768)
    s += String.fromCharCode.apply(null, bytes.subarray(i, i + 32768));
  return btoa(s);
}

async function sendUpload() {
  const u = pendingUpload;
  pendingUpload = null;
  const name = base64(new TextEncoder().encode(u.name));
  await sendWait("FILE " + name + " " + (u.data ? base64(u.data) : "-"));
}

// ---------------------------------------------------------------------------
// Text helpers
// ---------------------------------------------------------------------------
function asciiToScreen(a) {                                // as the C64 client's
  if (a >= 0x60) return (a - 0x60) & 255;                  // a-z -> 1-26
  if (a === 0x40) return 0;
  if (a >= 0x5b && a < 0x60) return a - 0x40;              // [ \ ] ^ _
  return a;                                                // space, digits, A-Z
}

function printAt(col, row, text, color) {
  for (let i = 0; i < text.length; i++)
    plot(col + i, row, asciiToScreen(text.charCodeAt(i)), color);
}

function clearScreen() {
  scr.codes.fill(32);
  dirty = true;
}

// ---------------------------------------------------------------------------
// The connection: a stream of messages (type, length low, length high, payload)
// ---------------------------------------------------------------------------
class Hangup extends Error {}

let ws = null;
let rx = new Uint8Array(0);
let msgs = [], msgWaiters = [];
let connected = false;

function wsUrl() {
  const q = new URLSearchParams(location.search).get("ws");
  if (q) return q;
  return (location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws";
}

function send(text) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(text + "\n");
}

function onData(bytes) {
  const all = new Uint8Array(rx.length + bytes.length);
  all.set(rx);
  all.set(bytes, rx.length);
  rx = all;
  for (;;) {
    if (rx.length < 3) break;
    const len = rx[1] | (rx[2] << 8);
    if (rx.length < 3 + len) break;
    const m = { type: String.fromCharCode(rx[0]), data: rx.slice(3, 3 + len) };
    rx = rx.slice(3 + len);
    if (msgWaiters.length) msgWaiters.shift().resolve(m);
    else msgs.push(m);
    wake();
  }
}

// The modem speed: 0 = as fast as the connection goes, or a baud rate to let
// the bytes trickle in like a real modem (8N1: 10 bits a byte). ?baud=2400 in
// the address sets it, or B on the start screen; the browser remembers it.
const SPEEDS = [0, 300, 1200, 2400, 9600, 38400];
let baud = (() => {
  const q = new URLSearchParams(location.search).get("baud");
  if (q !== null) return Math.max(0, parseInt(q, 10) || 0);
  try { return parseInt(localStorage.getItem("simplenet-baud"), 10) || 0; } catch (e) { return 0; }
})();
let slowQueue = [], slowTimer = null, slowLast = 0, slowCredit = 0;

function received(bytes) {
  if (!baud && !slowQueue.length) { onData(bytes); return; }
  slowQueue.push(bytes);
  if (slowTimer) return;
  slowLast = performance.now();
  slowCredit = 0;
  slowTimer = setInterval(() => {
    const now = performance.now();
    slowCredit += (now - slowLast) * (baud || 1e9) / 10000;
    slowLast = now;
    let n = Math.floor(slowCredit);
    slowCredit -= n;
    while (n > 0 && slowQueue.length) {
      const head = slowQueue[0];
      if (head.length <= n) { slowQueue.shift(); n -= head.length; onData(head); }
      else { onData(head.subarray(0, n)); slowQueue[0] = head.subarray(n); n = 0; }
    }
    if (!slowQueue.length) { clearInterval(slowTimer); slowTimer = null; }
  }, 15);
}

function speedName() {
  return baud ? baud + " baud" : "unlimited";
}

function nextMsg() {
  if (msgs.length) return Promise.resolve(msgs.shift());
  if (!connected) return Promise.reject(new Hangup());
  return new Promise((resolve, reject) => msgWaiters.push({ resolve, reject }));
}

function hangupAll() {
  connected = false;
  stopSample();
  uploadMax = 0; pendingUpload = null; fileIn = null;
  sound({ t: "hush" });
  slowQueue = [];
  if (slowTimer) { clearInterval(slowTimer); slowTimer = null; }
  for (const w of msgWaiters) w.reject(new Hangup());
  msgWaiters = [];
  wake();
}

// ---------------------------------------------------------------------------
// Keys: browser keys -> the PETSCII codes a C64 would send
// ---------------------------------------------------------------------------
const K = {
  RETURN: 13, DOWN: 17, UP: 145, RIGHT: 29, LEFT: 157, DEL: 20, STOP: 3, SPACE: 32,
  F1: 133, F3: 134, F5: 135, F7: 136, F2: 137, F4: 138, F6: 139, F8: 140, BACK: 95,
};
const SPECIAL = {
  Enter: K.RETURN, ArrowDown: K.DOWN, ArrowUp: K.UP, ArrowRight: K.RIGHT,
  ArrowLeft: K.LEFT, Backspace: K.DEL, Delete: K.DEL, Escape: K.STOP, Home: 19,
  Insert: 148, F1: K.F1, F2: K.F2, F3: K.F3, F4: K.F4, F5: K.F5, F6: K.F6,
  F7: K.F7, F8: K.F8, "`": K.BACK,
};

let keys = [];                       // the keyboard buffer (10 keys, like the C64's)
let wakers = [];

function wake() {
  const w = wakers;
  wakers = [];
  for (const f of w) f();
}

function pushKey(k) {
  if (keys.length < 10) keys.push(k);
  wake();
}

function keyFromEvent(e) {
  if (e.ctrlKey || e.metaKey || e.altKey) return null;
  if (e.key in SPECIAL) return SPECIAL[e.key];
  if (e.key.length !== 1) return null;
  const c = e.key.charCodeAt(0);
  if (c >= 97 && c <= 122) return c - 32;                  // a-z -> 65-90
  if (c >= 65 && c <= 90) return c + 128;                  // A-Z -> 193-218
  if (e.key === "£" || e.key === "\\") return 92;
  if (e.key === "^") return 94;
  if (c >= 32 && c <= 93) return c;                        // space, digits, punctuation, [ ]
  return null;
}

document.addEventListener("keydown", e => {
  const k = keyFromEvent(e);
  if (k === null) return;
  e.preventDefault();
  if (connected && uploadMax) {                            // a file asked for
    if (k === K.RETURN) { openPicker(); return; }
    uploadMax = 0;
  }
  if (!connected) {
    if (k === K.RETURN) connect();
    if (k === 86 && !ws) {                                  // V: PAL or NTSC
      video = video === "pal" ? "ntsc" : "pal";
      PALETTE = PALETTES[video];
      try { localStorage.setItem("simplenet-video", video); } catch (e) { /* no storage */ }
      startScreen("");
    }
    if (k === 83 && !ws) {                                  // S: sound on or off
      soundOn = !soundOn;
      try { localStorage.setItem("simplenet-sound", soundOn ? "on" : "off"); } catch (e) { /* no storage */ }
      startScreen("");
    }
    if (k === 66 && !ws) {                                  // B: the modem speed
      baud = SPEEDS[(SPEEDS.indexOf(baud) + 1) % SPEEDS.length] || 0;
      try { localStorage.setItem("simplenet-baud", String(baud)); } catch (e) { /* no storage */ }
      startScreen("");
    }
    return;
  }
  pushKey(k);
});

for (const b of document.querySelectorAll("#keys button")) {
  b.addEventListener("click", () => {
    const k = Number(b.dataset.key);
    if (!connected) { if (k === K.RETURN) connect(); return; }
    if (uploadMax) {
      if (k === K.RETURN) { openPicker(); return; }
      uploadMax = 0;
    }
    pushKey(k);
  });
}

function getKey() {                                        // GETIN: 0 = none
  return keys.length ? keys.shift() : 0;
}

// Wait until a key, a message or the timeout (ms), whichever comes first.
function waitInput(ms) {
  if (keys.length || msgs.length || pendingUpload || !connected) return Promise.resolve();
  return new Promise(resolve => {
    const t = setTimeout(resolve, ms);
    wakers.push(() => { clearTimeout(t); resolve(); });
  });
}

const sleep = ms => new Promise(r => setTimeout(r, ms));

async function waitKey() {                                 // for help and pictures
  for (;;) {
    const k = getKey();
    if (k) return k;
    if (!connected) throw new Hangup();
    await waitInput(1000);
  }
}

// ---------------------------------------------------------------------------
// The page: layout, menu, text (as the C64 client keeps them)
// ---------------------------------------------------------------------------
let L = null;                        // the layout message
let items = 0, sel = 0, menuTop = 0;
let text = new Uint8Array(1), textLines = 0, topLine = 0;
let colorRuns = [];                  // 'K': [offset, length, colour]
let appKeys = 0, pollWanted = false;
const bgLayer = { has: false, codes: new Uint8Array(1000).fill(32), colors: new Uint8Array(1000) };
let lastPing = Date.now();

const lay = {
  get bg() { return L[0]; }, get border() { return L[1]; },
  get bx() { return L[2]; }, get by() { return L[3]; }, get bw() { return L[4]; },
  get bh() { return L[5]; }, get div1() { return L[6]; }, get bframe() { return L[7]; },
  get btext() { return L[8]; },
  get mx() { return L[9]; }, get my() { return L[10]; }, get mw() { return L[11]; },
  get mh() { return L[12]; }, get div2() { return L[13]; }, get mframe() { return L[14]; },
  get mtext() { return L[15]; }, get mhi() { return L[16]; },
  get count() { return L[17]; }, get sel() { return L[18]; },
  frames(i) { return L[19 + i]; },             // 0-7 the box's, 8-15 the menu's
  get boxIw() { return L[4] - 2; }, get boxIh() { return L[5] - 2; }, get menuIw() { return L[11] - 2; },
};

function applyLayout(data) {
  L = data;
  scr.mc = false;
  items = lay.count;
  sel = lay.sel < items ? lay.sel : 0;
  menuTop = 0;                       // (a new menu: from its top, scrolled to sel)
}

function applyBg(data) {
  scr.font = BASE_FONT.slice();
  bgLayer.has = data.length > 0 && data[0] !== 0;
  if (!bgLayer.has) return;
  bgLayer.codes.set(data.subarray(1, 1001));
  bgLayer.colors.set(data.subarray(1001, 2001));
  let p = 2001;
  const n = data[p++] || 0;
  for (let t = 0; t < n && p + 9 <= data.length; t++, p += 9)
    scr.font.set(data.subarray(p + 1, p + 9), data[p] * 8);
}

function drawFrame(x, y, w, h, color, f) {      // f: index of tl, tr, bl, br, hz, vt
  const [tl, tr, bl, br, hz, vt] = [0, 1, 2, 3, 4, 5].map(i => lay.frames(f + i));
  for (let r = 0; r < h; r++) {
    const top = r === 0, bottom = r === h - 1;
    for (let c = 0; c < w; c++) {
      let ch;
      if (top) ch = c === 0 ? tl : c === w - 1 ? tr : hz;
      else if (bottom) ch = c === 0 ? bl : c === w - 1 ? br : hz;
      else ch = c === 0 || c === w - 1 ? vt : 32;
      plot(x + c, y + r, ch, color);
    }
  }
}

function drawScreen() {
  scr.border = lay.border;
  scr.bg = lay.bg;
  if (bgLayer.has) {
    scr.codes.set(bgLayer.codes);
    scr.colors.set(bgLayer.colors);
    dirty = true;
  } else clearScreen();
  if (lay.bw) drawFrame(lay.bx, lay.by, lay.bw, lay.bh, lay.bframe, 0);   // (0: hidden)
  if (lay.mw) drawFrame(lay.mx, lay.my, lay.mw, lay.mh, lay.mframe, 8);
}

function drawMenu() {
  if (!lay.mw) return;
  const rows = lay.mh - 2, iw = lay.menuIw;
  if (sel < menuTop) menuTop = sel;
  if (menuTop + rows === 0 || menuTop + rows <= sel) menuTop = sel - rows + 1;
  for (let r = 0; r < rows; r++) {
    const idx = menuTop + r, hi = idx === sel;
    const color = hi ? lay.mhi : lay.mtext, rev = hi ? 0x80 : 0;
    for (let c = 0; c < iw; c++) {
      const ch = idx < items ? L[35 + idx * iw + c] | rev : 32;
      plot(lay.mx + 1 + c, lay.my + 1 + r, ch, color);
    }
  }
  const markX = lay.mx + lay.mw - 2, hz = lay.frames(12);
  plot(markX, lay.my, menuTop > 0 ? 0x1e : hz, lay.mframe);
  plot(markX, lay.my + lay.mh - 1, menuTop + rows < items ? 0x16 : hz, lay.mframe);
}

function drawPage() {
  if (!lay.bw) return;                                     // a hidden box: no text
  const iw = lay.boxIw, ih = lay.boxIh;
  for (let r = 0; r < ih; r++) {
    const line = topLine + r;
    for (let c = 0; c < iw; c++) {
      const ch = line < textLines ? text[1 + line * iw + c] : 32;
      plot(lay.bx + 1 + c, lay.by + 1 + r, ch === undefined ? 32 : ch, lay.btext);
    }
  }
  for (const d of [lay.div1, lay.div2]) {                  // the lines across the box
    if (!d) continue;
    const row = lay.by + d;
    for (let c = 0; c < lay.bw; c++)
      plot(lay.bx + c, row, c === 0 ? lay.frames(6) : c === lay.bw - 1 ? lay.frames(7) : lay.frames(4),
           lay.bframe);
  }
  if (lay.bw >= 7) {                                       // "more" in the bottom frame
    const row = lay.by + lay.bh - 1, col = lay.bx + lay.bw - 6;
    const more = topLine + ih < textLines;
    const word = [0x0d, 0x0f, 0x12, 0x05];
    for (let i = 0; i < 4; i++) plot(col + i, row, more ? word[i] : lay.frames(4), lay.bframe);
  }
  for (const [off, n, color] of colorRuns)                 // the text's colours
    for (let i = 0; i < n && off + i < 1000; i++) { scr.colors[off + i] = color; dirty = true; }
}

function redrawAll() {
  drawScreen();
  drawMenu();
  drawPage();
}

// ---------------------------------------------------------------------------
// Replies: receive up to the wanted message, then act (handle_msgs)
// ---------------------------------------------------------------------------
async function handleMsgs(want) {
  const got = {};
  for (;;) {
    const m = await nextMsg();
    if (m.type === "A") appKeys = m.data.length ? m.data[0] & 1 : 0;   // (bits 1-2: modules)
    if (m.type === "N" && m.data.length === 0) pollWanted = true;
    if (m.type === "F") { fileMsg(m.data); continue; }     // (several in a reply)
    if (m.type === "W") { sampleMsg(m.data); continue; }
    if (m.type === "Y") {                                  // a stand-in for a module
      const name = new TextDecoder().decode(m.data.subarray(1, 1 + m.data[0]));
      if (name === "wide80") wideMsg(m.data.subarray(1 + m.data[0]));
      if (name === "saver") saverMsg(m.data.subarray(1 + m.data[0]));
      continue;
    }
    got[m.type] = m.data;
    if (m.type === want || (m.type === "T" && want === "N")) break;
  }
  await act(got);
  return got;
}

async function act(got) {
  const needDraw = got.B || got.L || got.P;
  if (got.B) applyBg(got.B);
  if (got.L) applyLayout(got.L);
  if (got.M) sound({ t: "music", data: got.M });
  if (got.X) sound({ t: "sfx", data: got.X });
  if (got.P) await showPicture(got.P);
  if (got.K) {
    colorRuns = [];
    const d = got.K;
    for (let i = 0; i < d[0] && 1 + i * 4 + 3 < d.length; i++) {
      const o = 1 + i * 4;
      colorRuns.push([d[o] | (d[o + 1] << 8), d[o + 2], d[o + 3]]);
    }
  }
  if (needDraw && L) { drawScreen(); drawMenu(); }
  if (got.T && L) {
    text = got.T;
    textLines = text[0];
    topLine = 0;
    if (!got.K) colorRuns = [];
    drawPage();
  }
  if (got.G) await runScript(got.G);
  if (got.I) await inputMode(got.I);
}

async function fetchText() {
  scr.mc = false;
  send("GET " + sel);
  await handleMsgs("T");
}

async function sendWait(line) {
  send(line);
  await handleMsgs("T");
}

// check_push: news from the server while idle. True if the page was redrawn.
async function checkPush() {
  if (Date.now() - lastPing > 119000) {
    lastPing = Date.now();
    send("PING");
  }
  if (msgs.length) await handleMsgs("N");
  if (!pollWanted) return false;
  pollWanted = false;
  await sendWait("POLL");
  return true;
}

// ---------------------------------------------------------------------------
// Pictures, help
// ---------------------------------------------------------------------------
async function showPicture(data) {
  scr.picture = { data, bg: data[2048 + 8000] & 15 };
  dirty = true;
  await waitKey();
  scr.picture = null;
  clearScreen();
}

async function fetchHelp() {
  spr.hidden = true;                                       // (sprites back afterwards)
  try { await helpScreens(); } finally { spr.hidden = false; dirty = true; }
}

async function helpScreens() {
  for (let n = 0; ; n++) {                                 // HELP 0, then 1, 2... for F1 again
    send("HELP " + n);
    const got = await handleMsgs("H");
    clearScreen();
    const lines = [];
    let cur = [];
    for (const b of got.H || []) {
      if (b === 0xff) break;
      if (b === 0) { lines.push(cur); cur = []; } else cur.push(b);
    }
    lines.forEach((l, i) => {
      for (let c = 0; c < 39; c++) plot(1 + c, 1 + i, c < l.length ? asciiToScreen(l[c]) : 32, 1);
    });
    const k = await waitKey();
    if (k !== K.F1) return;
  }
}

// ---------------------------------------------------------------------------
// Input requests ('I'): RETURN sends LINE, RUN/STOP (Esc) sends CANCEL
// ---------------------------------------------------------------------------
async function inputMode(req) {
  const fx = req[0], fy = req[1], fw = req[2], max = Math.min(req[3] & 0x7f, 120);
  const hidden = req[3] & 0x80, color = req[4];
  const px = req[5], py = req[6], plen = req[7], prompt = req.subarray(8, 8 + plen);
  let line = "";
  const drawPrompt = () => prompt.forEach((ch, i) =>        // (rows of the field's width)
    plot(px + i % fw, py + Math.floor(i / fw), ch, color));
  const drawField = () => {
    const first = Math.max(0, line.length + 1 - fw);
    for (let i = 0; i < fw; i++) {
      const j = first + i;
      let ch = 32;
      if (j < line.length) ch = hidden ? 0x2a : asciiToScreen(line.charCodeAt(j));
      else if (j === line.length) ch = 0xa0;               // the cursor
      plot(fx + i, fy, ch, color);
    }
  };
  drawPrompt();
  drawField();
  for (;;) {
    if (await checkPush()) { drawPrompt(); drawField(); }
    const k = getKey();
    if (!k) { await waitInput(1000); continue; }
    if (k === K.RETURN) return sendWait("LINE " + line);
    if (k === K.STOP) return sendWait("CANCEL");
    if (k === K.DEL) { line = line.slice(0, -1); drawField(); continue; }
    let a = k;                                              // petscii_to_ascii
    if (k >= 65 && k <= 90) a = k + 32;
    else if (k >= 193 && k <= 218) a = k - 128;
    if (a < 0x20 || a >= 0x7b || line.length >= max) continue;
    line += String.fromCharCode(a);
    drawField();
  }
}

// ---------------------------------------------------------------------------
// Game scripts ('G')
// ---------------------------------------------------------------------------
function plotLayer(col, row, code, color) {
  plot(col, row, code, color);
  if (col < 0 || col >= COLS || row < 0 || row >= ROWS) return;
  bgLayer.codes[row * COLS + col] = code;
  bgLayer.colors[row * COLS + col] = color;
  bgLayer.has = true;
}

async function runScript(s) {
  let p = 0;
  const n = () => (p < s.length ? s[p++] : 0);
  for (;;) {
    const step = n();
    if (step === 0 || step >= 16) break;
    switch (step) {
      case 1: await sleep(n() * 1000 / 60); break;                  // WAIT
      case 2: {                                                     // CELLS
        const x = n(), y = n(), cnt = n(), color = n();
        for (let i = 0; i < cnt; i++) plotLayer(x + i, y, n(), color);
        break;
      }
      case 3: {                                                     // FILL
        const x = n(), y = n(), w = n(), h = n(), ch = n(), color = n();
        for (let r = 0; r < h; r++) for (let c = 0; c < w; c++) plotLayer(x + c, y + r, ch, color);
        break;
      }
      case 4: {                                                     // TILE
        const ch = n();
        for (let i = 0; i < 8; i++) scr.font[ch * 8 + i] = n();
        dirty = true;
        break;
      }
      case 5: {                                                     // SPRITE
        const t = spr.s[n() & 7];
        t.ptr = n(); t.frames = 0; t.fx = t.fy = 0x80;
        t.x = n() | ((n() & 1) << 8); t.y = n(); t.color = n() & 15;
        const f = n();
        t.multi = !!(f & 1); t.wide = !!(f & 2); t.tall = !!(f & 4); t.behind = !!(f & 8);
        t.on = true;
        dirty = true;
        break;
      }
      case 6: { const t = spr.s[n() & 7]; t.frames = 0; t.on = false; dirty = true; break; }  // HIDE
      case 7: {                                                     // MOVE
        const t = spr.s[n() & 7];
        const dx = n() | (n() << 8), dy = n() | (n() << 8);
        t.dx = dx >= 0x8000 ? dx - 0x10000 : dx;
        t.dy = dy >= 0x8000 ? dy - 0x10000 : dy;
        t.frames = n();
        break;
      }
      case 8: {                                                     // SHAPE
        const slot = n();
        const shape = slot < 16 ? spr.shapes[slot] : new Uint8Array(63);
        for (let i = 0; i < 63; i++) shape[i] = n();
        dirty = true;
        break;
      }
      case 9: soundBank = {}; break;                                // SNDRESET
      case 10: {                                                    // SOUND
        const id = n(), len = n();
        soundBank[id] = s.slice(p, p + len);
        p += len;
        break;
      }
      case 11: { const id = n(); if (soundBank[id]) sound({ t: "sfx", data: soundBank[id] }); break; }  // PLAY
      case 12: {                                                    // MCOLOR
        const on = n();
        scr.mc1 = n(); scr.mc2 = n(); scr.mc = !!on;
        dirty = true;
        break;
      }
      case 13: {                                                    // CLEAR
        const color = n();
        bgLayer.codes.fill(32);
        bgLayer.colors.fill(color);
        bgLayer.has = true;
        redrawAll();
        break;
      }
      case 14: {                                                    // COLORS
        const border = n(), bg = n();
        scr.border = border; scr.bg = bg;
        if (L) { L[1] = border; L[0] = bg; }
        dirty = true;
        break;
      }
      case 15: spritesOff(); spr.mc1 = n(); spr.mc2 = n(); break;   // SPRITES
    }
  }
  keys = [];                                                        // (as the C64)
}

// ---------------------------------------------------------------------------
// The main loop (ui_loop)
// ---------------------------------------------------------------------------
async function session() {
  sel = 0; menuTop = 0; appKeys = 0; pollWanted = false;
  bgLayer.has = false;
  scr.font = BASE_FONT.slice();
  spritesOff();
  spr.hidden = false;
  soundBank = {};
  samples = {};
  wide.on = false; wide.sbmode = false;
  send(video === "ntsc" ? "HELLO NTSC V2" : "HELLO PAL V2");   // (V2: HELP n, prompts...)
  saver.on = false;
  await handleMsgs("L");
  await fetchText();
  for (;;) {
    await checkPush();
    if (pendingUpload) { await sendUpload(); continue; }
    const k = getKey();
    if (!k) { await waitInput(1000); if (!connected) throw new Hangup(); continue; }
    if (saver.on) { await sendWait("MOD SAVER END"); continue; }   // (any key wakes it)
    if (k === K.F1) { await fetchHelp(); redrawAll(); continue; }
    if (k === K.F2) { send("QUIT"); ws.close(); throw new Hangup(); }
    if (k === K.F4) { await sendWait("NOTICES"); continue; }
    if (await wideKey(k)) continue;                          // (as wide80)
    if (Object.keys(samples).length && k >= 48 && k <= 57) {   // (as the sample player)
      if (k === 48) stopSample(); else if (samples[k - 48]) playSample(samples[k - 48]);
      continue;
    }
    if (!lay.mw) {                                   // a full-screen page
      if (k === K.BACK) { await sendWait("MENU"); continue; }
      if (appKeys) { await sendWait("KEY " + k); continue; }
    }
    if (k === K.DOWN) { if (sel + 1 < items) { sel++; drawMenu(); } continue; }
    if (k === K.UP) { if (sel > 0) { sel--; drawMenu(); } continue; }
    if (k === K.RETURN) { await fetchText(); continue; }
    if (k === K.SPACE || k === K.RIGHT) {
      if (topLine + lay.boxIh < textLines) { topLine += lay.boxIh; drawPage(); }
      continue;
    }
    if (k === K.LEFT) {
      if (topLine > 0) { topLine = Math.max(0, topLine - lay.boxIh); drawPage(); }
      continue;
    }
    if (appKeys) await sendWait("KEY " + k);
  }
}

// ---------------------------------------------------------------------------
// The start screen
// ---------------------------------------------------------------------------
function startScreen(message) {
  scr.picture = null;
  spritesOff();
  scr.font = BASE_FONT.slice();
  scr.mc = false;
  scr.bg = 6; scr.border = 14;
  scr.colors.fill(14);
  clearScreen();
  printAt(16, 3, "Commuter", 1);
  printAt(4, 5, "The web client", 3);
  printAt(4, 8, "Server: " + wsUrl().replace(/^wss?:\/\//, "").replace(/\/ws$/, "").slice(0, 28), 14);
  if (message) printAt(4, 10, message.slice(0, 34), 7);
  printAt(4, 12, "RETURN    connect", 14);
  printAt(4, 13, "B         modem speed: " + speedName(), 14);
  printAt(4, 14, "V         video: " + video.toUpperCase(), 14);
  printAt(4, 15, "S         sound: " + (soundOn ? "on" : "off"), 14);
  printAt(4, 17, "Once connected:", 3);
  printAt(4, 18, "Cursor keys, RETURN, SPACE", 14);
  printAt(4, 19, "F1 help  F2 hang up  F4 notices", 14);
  printAt(4, 20, "Key left of 1 = the C64's _ key", 14);
  printAt(4, 21, "Esc = RUN/STOP", 14);
  for (let r = 0; r < 2; r++)                               // the 16 colours
    for (let c = 0; c < 8; c++) plot(4 + c * 2, 23 + r, 0xa0, r * 8 + c), plot(5 + c * 2, 23 + r, 0xa0, r * 8 + c);
}

function connect() {
  if (ws) return;
  startAudio();                                             // (needs the key press)
  startScreen("Connecting...");
  rx = new Uint8Array(0);
  msgs = [];
  keys = [];
  let opened = false;
  try {
    ws = new WebSocket(wsUrl());
  } catch (e) {
    ws = null;
    startScreen("Can't connect: " + e.message);
    return;
  }
  ws.binaryType = "arraybuffer";
  ws.onopen = () => {
    opened = true;
    connected = true;
    lastPing = Date.now();
    session().catch(e => {
      if (!(e instanceof Hangup)) console.error(e);
    }).finally(() => {
      if (ws) ws.close();
    });
  };
  ws.onmessage = e => received(new Uint8Array(e.data));
  ws.onclose = () => {
    ws = null;
    hangupAll();
    startScreen(opened ? "Disconnected." : "Couldn't reach the server.");
  };
}

startScreen("");
fitScreen();
