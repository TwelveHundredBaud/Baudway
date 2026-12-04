// SimpleNet web client: sound. An AudioWorklet with a 6502 CPU and a SID chip,
// so the server's sound effects ('X', and game sounds) and SID tunes ('M')
// play as on the C64. Like the C64 client's interrupt: at the tune's timer
// rate (60 times a second without one) it calls the tune's play routine, then
// plays one frame of the sound effect. Both write to the same SID.
//
// The SID here is a simple model (oscillators, envelopes, a state-variable
// filter), not a cycle-exact one: tunes and effects sound right, if not
// identical to a real 6581 or 8580.
"use strict";

// ---------------------------------------------------------------------------
// The SID
// ---------------------------------------------------------------------------
const ATTACK = [9, 32, 63, 95, 149, 220, 267, 313, 391, 977, 1954, 3126, 3907, 11720, 19532, 31251];
const DECAY = ATTACK;   // (the same step rates: decay and release are slower through the exponential divider)

class Voice {
  constructor() { this.reset(); }
  reset() {
    this.freq = 0; this.pw = 0; this.ctrl = 0; this.ad = 0; this.sr = 0;
    this.acc = 0; this.msbRose = false; this.noise = 0x7ffff8;
    this.env = 0; this.state = "release"; this.rate = 0; this.exp = 0;
    this.out = 2048;
  }
}

class SID {
  constructor(clock, sampleRate) {
    this.v = [new Voice(), new Voice(), new Voice()];
    this.regs = new Uint8Array(32);
    this.setClock(clock, sampleRate);
    this.low = 0; this.band = 0;
    this.dcIn = 0; this.dcOut = 0;
  }
  setClock(clock, sampleRate) {
    this.cps = clock / sampleRate;              // SID cycles per sample
    this.sampleRate = sampleRate;
  }
  reset() {
    for (const v of this.v) v.reset();
    this.regs.fill(0);
  }
  write(r, val) {
    this.regs[r] = val;
    if (r < 21) {
      const v = this.v[(r / 7) | 0], k = r % 7;
      if (k === 0) v.freq = (v.freq & 0xff00) | val;
      else if (k === 1) v.freq = (v.freq & 0xff) | (val << 8);
      else if (k === 2) v.pw = (v.pw & 0xf00) | val;
      else if (k === 3) v.pw = (v.pw & 0xff) | ((val & 15) << 8);
      else if (k === 4) {
        const gateOn = (val & 1) && !(v.ctrl & 1), gateOff = !(val & 1) && (v.ctrl & 1);
        v.ctrl = val;
        if (gateOn) { v.state = "attack"; v.rate = 0; }
        if (gateOff) { v.state = "release"; v.rate = 0; }
        if (val & 8) { v.acc = 0; v.noise = 0x7ffff8; }   // test bit
      } else if (k === 5) v.ad = val;
      else if (k === 6) v.sr = val;
    }
  }
  read(r) {
    if (r === 0x1b) return this.v[2].out >> 4;  // oscillator 3
    if (r === 0x1c) return this.v[2].env;       // envelope 3
    return 0;
  }

  envelope(v) {
    const period = v.state === "attack" ? ATTACK[v.ad >> 4]
      : v.state === "decay" ? DECAY[v.ad & 15]
      : v.state === "release" ? DECAY[v.sr & 15] : 0;
    if (!period) return;
    v.rate += this.cps;
    while (v.rate >= period) {
      v.rate -= period;
      if (v.state === "attack") {
        if (++v.env >= 255) { v.env = 255; v.state = "decay"; break; }
      } else {
        const e = v.env, div = e >= 93 ? 1 : e >= 54 ? 2 : e >= 26 ? 4 : e >= 14 ? 8 : e >= 6 ? 16 : 30;
        if (++v.exp < div) continue;
        v.exp = 0;
        const floor = v.state === "decay" ? (v.sr >> 4) * 17 : 0;
        if (v.env > floor) v.env--;
        if (v.state === "decay" && v.env <= floor) { v.state = "sustain"; break; }
        if (v.env === 0) break;
      }
    }
  }

  sample() {
    const inc = this.cps;
    // oscillators
    for (const v of this.v) {
      if (v.ctrl & 8) { v.msbRose = false; continue; }
      const before = v.acc;
      v.acc = (v.acc + v.freq * inc) % 16777216;
      v.msbRose = before < 8388608 && (v.acc >= 8388608 || v.acc < before);
      // noise: the shift register steps each time bit 19 rises
      const steps = Math.min(16, Math.floor((before + v.freq * inc) / 1048576) - Math.floor(before / 1048576));
      for (let s = 0; s < steps; s++) {
        const bit = ((v.noise >> 22) ^ (v.noise >> 17)) & 1;
        v.noise = ((v.noise << 1) | bit) & 0x7fffff;
      }
    }
    for (let i = 0; i < 3; i++) {                // hard sync from the voice before
      const v = this.v[i], src = this.v[(i + 2) % 3];
      if ((v.ctrl & 2) && src.msbRose) v.acc = 0;
    }
    let filtered = 0, direct = 0;
    const route = this.regs[0x17], mode = this.regs[0x18];
    for (let i = 0; i < 3; i++) {
      const v = this.v[i], src = this.v[(i + 2) % 3];
      this.envelope(v);
      const acc = v.acc | 0, wave = v.ctrl >> 4;
      let out = 0xfff, any = false;
      if (wave & 1) {                            // triangle (ring mod: the source's top bit)
        const msb = ((acc >> 23) ^ ((v.ctrl & 4) ? (src.acc | 0) >> 23 : 0)) & 1;
        out &= ((msb ? ~acc : acc) >> 11) & 0xfff; any = true;
      }
      if (wave & 2) { out &= acc >> 12; any = true; }                   // sawtooth
      if (wave & 4) { out &= ((acc >> 12) >= v.pw) ? 0xfff : 0; any = true; }  // pulse
      if (wave & 8) {                                                   // noise
        const n = v.noise;
        out &= (((n >> 22) & 1) << 11) | (((n >> 20) & 1) << 10) | (((n >> 16) & 1) << 9) |
               (((n >> 13) & 1) << 8) | (((n >> 11) & 1) << 7) | (((n >> 7) & 1) << 6) |
               (((n >> 4) & 1) << 5) | (((n >> 2) & 1) << 4);
        any = true;
      }
      v.out = any ? out : 2048;
      const s = (v.out - 2048) * v.env / 256;
      if (route & (1 << i)) filtered += s;
      else if (!(i === 2 && (mode & 0x80))) direct += s;
    }
    // the filter: a state-variable filter, cutoff from $D415/$D416, resonance $D417
    const cut = (this.regs[0x15] & 7) | (this.regs[0x16] << 3);
    const fc = Math.min(30 + cut * 5.8, this.sampleRate / 4);
    const f = 2 * Math.sin(Math.PI * fc / this.sampleRate);
    const damp = 1 / (0.707 + (route >> 4) / 15 * 1.6);
    const high = filtered - this.low - damp * this.band;
    this.band += f * high;
    this.low += f * this.band;
    let fout = 0;
    if (mode & 0x10) fout += this.low;
    if (mode & 0x20) fout += this.band;
    if (mode & 0x40) fout += high;
    const mixed = (direct + fout) * (mode & 15) / 15 / 6144;
    // (a gentle high-pass, as a TV's input would, so no DC offset reaches the speakers)
    const y = mixed - this.dcIn + 0.999 * this.dcOut;
    this.dcIn = mixed;
    this.dcOut = y;
    return y * 0.6;
  }
}

// ---------------------------------------------------------------------------
// The 6502 (the documented opcodes and the usual undocumented ones)
// ---------------------------------------------------------------------------
class CPU {
  constructor(mem, sid) {
    this.m = mem; this.sid = sid;
    this.a = 0; this.x = 0; this.y = 0; this.s = 0xff; this.p = 0x24; this.pc = 0;
  }
  rd(a) { a &= 0xffff; return (a >= 0xd400 && a < 0xd800) ? this.sid.read(a & 0x1f) : this.m[a]; }
  wr(a, v) {
    a &= 0xffff; v &= 255;
    if (a >= 0xd400 && a < 0xd800) this.sid.write(a & 0x1f, v);
    else this.m[a] = v;
  }
  push(v) { this.m[0x100 + this.s] = v & 255; this.s = (this.s - 1) & 255; }
  pull() { this.s = (this.s + 1) & 255; return this.m[0x100 + this.s]; }
  nz(v) { v &= 255; this.p = (this.p & 0x7d) | (v & 0x80) | (v ? 0 : 2); return v; }

  // Call a routine (as JSR from nowhere); stops at its RTS or after max steps.
  call(addr, a, max) {
    this.a = a & 255; this.x = 0; this.y = 0; this.s = 0xfd; this.p = 0x24;
    this.push(0xff); this.push(0xfe);           // returns to $FFFF: the end
    this.pc = addr;
    for (let n = 0; n < max; n++) {
      if (this.pc === 0xffff) return true;
      if (!this.step()) return false;
    }
    return false;
  }

  adc(v) {
    const c = this.p & 1;
    if (this.p & 8) {                           // decimal mode
      let lo = (this.a & 15) + (v & 15) + c, hi = (this.a >> 4) + (v >> 4);
      if (lo > 9) { lo += 6; hi++; }
      const bin = (this.a + v + c) & 255;
      this.p = (this.p & 0x3c) | (bin ? 0 : 2) | ((hi << 4) & 0x80) |
               ((~(this.a ^ v) & (this.a ^ (hi << 4)) & 0x80) ? 0x40 : 0);
      if (hi > 9) hi += 6;
      this.p |= hi > 15 ? 1 : 0;
      this.a = ((hi << 4) | (lo & 15)) & 255;
      return;
    }
    const r = this.a + v + c;
    this.p = (this.p & 0x3c) | (r > 255 ? 1 : 0) | ((~(this.a ^ v) & (this.a ^ r) & 0x80) ? 0x40 : 0);
    this.a = this.nz(r);
  }
  sbc(v) {
    if (this.p & 8) {
      const c = this.p & 1, r = this.a - v - (1 - c);
      let lo = (this.a & 15) - (v & 15) - (1 - c), hi = (this.a >> 4) - (v >> 4);
      if (lo < 0) { lo -= 6; hi--; }
      if (hi < 0) hi -= 6;
      this.p = (this.p & 0x3c) | (r >= 0 ? 1 : 0) | (((this.a ^ v) & (this.a ^ r) & 0x80) ? 0x40 : 0);
      this.nz(r);
      this.a = ((hi << 4) | (lo & 15)) & 255;
      return;
    }
    this.adc(v ^ 255);
  }
  cmp(r, v) { const t = r - v; this.p = (this.p & 0xfe) | (t >= 0 ? 1 : 0); this.nz(t); }

  step() {
    const op = this.rd(this.pc);
    this.pc = (this.pc + 1) & 0xffff;
    const b1 = () => { const v = this.rd(this.pc); this.pc = (this.pc + 1) & 0xffff; return v; };
    const w = () => { const lo = b1(); return lo | (b1() << 8); };
    // addressing: the effective address
    const mode = MODE[op];
    let ea = 0;
    switch (mode) {
      case "zp": ea = b1(); break;
      case "zx": ea = (b1() + this.x) & 255; break;
      case "zy": ea = (b1() + this.y) & 255; break;
      case "ab": ea = w(); break;
      case "ax": ea = (w() + this.x) & 0xffff; break;
      case "ay": ea = (w() + this.y) & 0xffff; break;
      case "ix": { const z = (b1() + this.x) & 255; ea = this.m[z] | (this.m[(z + 1) & 255] << 8); break; }
      case "iy": { const z = b1(); ea = ((this.m[z] | (this.m[(z + 1) & 255] << 8)) + this.y) & 0xffff; break; }
      case "im": ea = this.pc; this.pc = (this.pc + 1) & 0xffff; break;
      case "re": ea = b1(); break;
      case "in": { const t = w(); ea = this.rd(t) | (this.rd((t & 0xff00) | ((t + 1) & 255)) << 8); break; }
    }
    const v = () => this.rd(ea);
    const branch = cond => { if (cond) this.pc = (this.pc + ((ea ^ 0x80) - 0x80)) & 0xffff; };
    const rmw = f => { this.wr(ea, f(this.rd(ea))); };
    const asl = x => { this.p = (this.p & 0xfe) | (x >> 7); return this.nz(x << 1); };
    const lsr = x => { this.p = (this.p & 0xfe) | (x & 1); return this.nz(x >> 1); };
    const rol = x => { const c = this.p & 1; this.p = (this.p & 0xfe) | (x >> 7); return this.nz((x << 1) | c); };
    const ror = x => { const c = this.p & 1; this.p = (this.p & 0xfe) | (x & 1); return this.nz((x >> 1) | (c << 7)); };
    switch (NAME[op]) {
      case "LDA": this.a = this.nz(v()); break;
      case "LDX": this.x = this.nz(v()); break;
      case "LDY": this.y = this.nz(v()); break;
      case "STA": this.wr(ea, this.a); break;
      case "STX": this.wr(ea, this.x); break;
      case "STY": this.wr(ea, this.y); break;
      case "ADC": this.adc(v()); break;
      case "SBC": this.sbc(v()); break;
      case "AND": this.a = this.nz(this.a & v()); break;
      case "ORA": this.a = this.nz(this.a | v()); break;
      case "EOR": this.a = this.nz(this.a ^ v()); break;
      case "CMP": this.cmp(this.a, v()); break;
      case "CPX": this.cmp(this.x, v()); break;
      case "CPY": this.cmp(this.y, v()); break;
      case "BIT": { const t = v(); this.p = (this.p & 0x3d) | (t & 0xc0) | ((this.a & t) ? 0 : 2); break; }
      case "INC": rmw(t => this.nz(t + 1)); break;
      case "DEC": rmw(t => this.nz(t - 1)); break;
      case "INX": this.x = this.nz(this.x + 1); break;
      case "INY": this.y = this.nz(this.y + 1); break;
      case "DEX": this.x = this.nz(this.x - 1); break;
      case "DEY": this.y = this.nz(this.y - 1); break;
      case "ASL": if (mode === "ac") this.a = asl(this.a); else rmw(asl); break;
      case "LSR": if (mode === "ac") this.a = lsr(this.a); else rmw(lsr); break;
      case "ROL": if (mode === "ac") this.a = rol(this.a); else rmw(rol); break;
      case "ROR": if (mode === "ac") this.a = ror(this.a); else rmw(ror); break;
      case "TAX": this.x = this.nz(this.a); break;
      case "TAY": this.y = this.nz(this.a); break;
      case "TXA": this.a = this.nz(this.x); break;
      case "TYA": this.a = this.nz(this.y); break;
      case "TSX": this.x = this.nz(this.s); break;
      case "TXS": this.s = this.x; break;
      case "PHA": this.push(this.a); break;
      case "PHP": this.push(this.p | 0x30); break;
      case "PLA": this.a = this.nz(this.pull()); break;
      case "PLP": this.p = (this.pull() & 0xef) | 0x20; break;
      case "JMP": this.pc = ea; break;
      case "JSR": { const r = (this.pc - 1) & 0xffff; this.push(r >> 8); this.push(r); this.pc = ea; break; }
      case "RTS": this.pc = ((this.pull() | (this.pull() << 8)) + 1) & 0xffff; break;
      case "RTI": this.p = (this.pull() & 0xef) | 0x20; this.pc = this.pull() | (this.pull() << 8); break;
      case "BRK": return false;                 // a tune shouldn't: stop it
      case "BPL": branch(!(this.p & 0x80)); break;
      case "BMI": branch(this.p & 0x80); break;
      case "BVC": branch(!(this.p & 0x40)); break;
      case "BVS": branch(this.p & 0x40); break;
      case "BCC": branch(!(this.p & 1)); break;
      case "BCS": branch(this.p & 1); break;
      case "BNE": branch(!(this.p & 2)); break;
      case "BEQ": branch(this.p & 2); break;
      case "CLC": this.p &= 0xfe; break;
      case "SEC": this.p |= 1; break;
      case "CLI": this.p &= 0xfb; break;
      case "SEI": this.p |= 4; break;
      case "CLV": this.p &= 0xbf; break;
      case "CLD": this.p &= 0xf7; break;
      case "SED": this.p |= 8; break;
      case "NOP": break;
      // the undocumented ones tunes use
      case "LAX": this.a = this.x = this.nz(v()); break;
      case "SAX": this.wr(ea, this.a & this.x); break;
      case "DCP": rmw(t => { t = (t - 1) & 255; this.cmp(this.a, t); return t; }); break;
      case "ISC": rmw(t => { t = (t + 1) & 255; this.sbc(t); return t; }); break;
      case "SLO": rmw(t => { t = asl(t); this.a = this.nz(this.a | t); return t; }); break;
      case "RLA": rmw(t => { t = rol(t); this.a = this.nz(this.a & t); return t; }); break;
      case "SRE": rmw(t => { t = lsr(t); this.a = this.nz(this.a ^ t); return t; }); break;
      case "RRA": rmw(t => { t = ror(t); this.adc(t); return t; }); break;
      case "ANC": this.a = this.nz(this.a & v()); this.p = (this.p & 0xfe) | (this.a >> 7); break;
      case "ALR": this.a = lsr(this.a & v()); break;
      case "SBX": { const t = (this.a & this.x) - v(); this.p = (this.p & 0xfe) | (t >= 0 ? 1 : 0); this.x = this.nz(t); break; }
      default: return false;                    // (a JAM): stop
    }
    return true;
  }
}

// The opcode table: name and addressing mode for each of the 256 opcodes.
const NAME = new Array(256).fill("JAM"), MODE = new Array(256).fill("");
(function table() {
  const def = (ops, name) => {
    for (const [op, m] of ops) { NAME[op] = name; MODE[op] = m; }
  };
  const alu = (base, name) => def([[base + 9, "im"], [base + 5, "zp"], [base + 0x15, "zx"], [base + 0xd, "ab"],
    [base + 0x1d, "ax"], [base + 0x19, "ay"], [base + 1, "ix"], [base + 0x11, "iy"]], name);
  alu(0x00, "ORA"); alu(0x20, "AND"); alu(0x40, "EOR"); alu(0x60, "ADC");
  alu(0xa0, "LDA"); alu(0xc0, "CMP"); alu(0xe0, "SBC");
  def([[0x85, "zp"], [0x95, "zx"], [0x8d, "ab"], [0x9d, "ax"], [0x99, "ay"], [0x81, "ix"], [0x91, "iy"]], "STA");
  const shift = (base, name) => def([[base + 0xa, "ac"], [base + 6, "zp"], [base + 0x16, "zx"],
    [base + 0xe, "ab"], [base + 0x1e, "ax"]], name);
  shift(0x00, "ASL"); shift(0x20, "ROL"); shift(0x40, "LSR"); shift(0x60, "ROR");
  def([[0xa2, "im"], [0xa6, "zp"], [0xb6, "zy"], [0xae, "ab"], [0xbe, "ay"]], "LDX");
  def([[0xa0, "im"], [0xa4, "zp"], [0xb4, "zx"], [0xac, "ab"], [0xbc, "ax"]], "LDY");
  def([[0x86, "zp"], [0x96, "zy"], [0x8e, "ab"]], "STX");
  def([[0x84, "zp"], [0x94, "zx"], [0x8c, "ab"]], "STY");
  def([[0xe0, "im"], [0xe4, "zp"], [0xec, "ab"]], "CPX");
  def([[0xc0, "im"], [0xc4, "zp"], [0xcc, "ab"]], "CPY");
  def([[0x24, "zp"], [0x2c, "ab"]], "BIT");
  def([[0xe6, "zp"], [0xf6, "zx"], [0xee, "ab"], [0xfe, "ax"]], "INC");
  def([[0xc6, "zp"], [0xd6, "zx"], [0xce, "ab"], [0xde, "ax"]], "DEC");
  def([[0x4c, "ab"], [0x6c, "in"]], "JMP");
  def([[0x20, "ab"]], "JSR");
  const one = { 0xe8: "INX", 0xc8: "INY", 0xca: "DEX", 0x88: "DEY", 0xaa: "TAX", 0xa8: "TAY",
    0x8a: "TXA", 0x98: "TYA", 0xba: "TSX", 0x9a: "TXS", 0x48: "PHA", 0x08: "PHP", 0x68: "PLA",
    0x28: "PLP", 0x60: "RTS", 0x40: "RTI", 0x00: "BRK", 0x18: "CLC", 0x38: "SEC", 0x58: "CLI",
    0x78: "SEI", 0xb8: "CLV", 0xd8: "CLD", 0xf8: "SED", 0xea: "NOP" };
  for (const op in one) def([[Number(op), ""]], one[op]);
  const br = { 0x10: "BPL", 0x30: "BMI", 0x50: "BVC", 0x70: "BVS", 0x90: "BCC", 0xb0: "BCS",
    0xd0: "BNE", 0xf0: "BEQ" };
  for (const op in br) def([[Number(op), "re"]], br[op]);
  // undocumented
  for (const op of [0x1a, 0x3a, 0x5a, 0x7a, 0xda, 0xfa]) def([[op, ""]], "NOP");
  for (const op of [0x80, 0x82, 0x89, 0xc2, 0xe2]) def([[op, "im"]], "NOP");
  for (const op of [0x04, 0x44, 0x64]) def([[op, "zp"]], "NOP");
  for (const op of [0x14, 0x34, 0x54, 0x74, 0xd4, 0xf4]) def([[op, "zx"]], "NOP");
  def([[0x0c, "ab"]], "NOP");
  for (const op of [0x1c, 0x3c, 0x5c, 0x7c, 0xdc, 0xfc]) def([[op, "ax"]], "NOP");
  def([[0xa7, "zp"], [0xb7, "zy"], [0xaf, "ab"], [0xbf, "ay"], [0xa3, "ix"], [0xb3, "iy"]], "LAX");
  def([[0x87, "zp"], [0x97, "zy"], [0x8f, "ab"], [0x83, "ix"]], "SAX");
  const rmw = (base, name) => def([[base + 7, "zp"], [base + 0x17, "zx"], [base + 0xf, "ab"],
    [base + 0x1f, "ax"], [base + 0x1b, "ay"], [base + 3, "ix"], [base + 0x13, "iy"]], name);
  rmw(0x00, "SLO"); rmw(0x20, "RLA"); rmw(0x40, "SRE"); rmw(0x60, "RRA");
  rmw(0xc0, "DCP"); rmw(0xe0, "ISC");
  def([[0xeb, "im"]], "SBC");
  def([[0x0b, "im"], [0x2b, "im"]], "ANC");
  def([[0x4b, "im"]], "ALR");
  def([[0xcb, "im"]], "SBX");
})();

// ---------------------------------------------------------------------------
// The player: the C64 client's interrupt, at the tune's timer rate
// ---------------------------------------------------------------------------
const PAL = { clock: 985248, timer: 0x4025 }, NTSC = { clock: 1022727, timer: 0x4295 };

class SidProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.machine = PAL;
    this.sid = new SID(PAL.clock, sampleRate);
    this.mem = new Uint8Array(65536);
    this.cpu = new CPU(this.mem, this.sid);
    this.timer = PAL.timer;
    this.until = 0;                             // cycles to the next interrupt
    this.music = null;                          // the play routine's address
    this.sfx = null; this.sfxPos = 0;
    this.port.onmessage = e => this.message(e.data);
  }

  message(d) {
    if (d.t === "machine") {
      this.machine = d.ntsc ? NTSC : PAL;
      this.sid.setClock(this.machine.clock, sampleRate);
      if (!this.music) this.timer = this.machine.timer;
    } else if (d.t === "music") {               // 'M': load, init, play, song, timer, tune
      const m = d.data;
      if (m.length < 9) return;
      const load = m[0] | (m[1] << 8), init = m[2] | (m[3] << 8), play = m[4] | (m[5] << 8);
      const song = m[6], timer = m[7] | (m[8] << 8);
      this.timer = timer || this.machine.timer;
      if (!play) { this.stop(); return; }
      this.mem.set(m.subarray(9, Math.min(m.length, 9 + 65536 - load)), load);
      this.music = null;
      this.cpu.call(init, song, 2000000);
      this.music = play;
    } else if (d.t === "sfx") {
      this.sfx = d.data; this.sfxPos = 0;
      if (!this.music) this.sid.write(0x18, (this.sid.regs[0x18] & 0xf0) | 0x0f);
    } else if (d.t === "hush") {
      this.stop();
      this.timer = this.machine.timer;
    }
  }

  stop() {                                      // music_stop: silence the SID
    this.music = null;
    this.sfx = null;
    for (let r = 0; r <= 0x18; r++) this.sid.write(r, 0);
  }

  interrupt() {
    if (this.music !== null && !this.cpu.call(this.music, 0, 200000)) this.music = null;
    const s = this.sfx;
    if (!s) return;
    let p = this.sfxPos;
    const n = s[p++];
    if (n === undefined || n === 0xff) { this.sfx = null; return; }
    for (let i = 0; i < n && p + 1 < s.length; i++, p += 2) this.sid.write(s[p] & 0x1f, s[p + 1]);
    this.sfxPos = p;
  }

  process(inputs, outputs) {
    const out = outputs[0][0];
    if (!out) return true;
    const cps = this.sid.cps;
    for (let i = 0; i < out.length; i++) {
      this.until -= cps;
      if (this.until <= 0) {
        this.until += Math.max(this.timer, 1000);
        this.interrupt();
      }
      out[i] = this.sid.sample();
    }
    for (let c = 1; c < outputs[0].length; c++) outputs[0][c].set(out);
    return true;
  }
}

registerProcessor("sid", SidProcessor);
