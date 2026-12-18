"""The 4x8 font of the 40-column VIC-20 client: makes font_vic40.asm.

The client draws Commodore screen codes (the lower/upper case set: 1-26
a-z, 65-90 A-Z, 64-127 the lines and blocks), so the font is in that order.
The letters, digits and punctuation come from the wide80 module's font
(modules/wide80/font4x8.py, where they are ASCII); the PETSCII lines and
blocks are drawn here, four pixels wide so boxes join up. Codes 128-255 are
the same characters reversed (the client inverts them). Run:
    python3 font_vic40.py > font_vic40.asm
Each row is stored in both nybbles; the client keeps the half it needs.
"""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "font4x8", Path(__file__).resolve().parent.parent / "modules" / "wide80" / "font4x8.py")
f4 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(f4)
G = f4.G                                     # wide80: ASCII 32-126, graphics 0-31, 127


def rows(*r):
    r = list(r) + ["...."] * (8 - len(r))
    assert len(r) == 8 and all(len(x) == 4 for x in r), r
    return r


def fill(top, bottom, pattern):
    return ["####" if top <= y <= bottom else "...." for y in range(8)] if pattern is None else \
        [pattern if top <= y <= bottom else "...." for y in range(8)]


S = {}
S[0] = G[ord("@")]
for i in range(26):
    S[1 + i] = G[ord("a") + i]
S[27], S[28], S[29], S[30], S[31] = G[ord("[")], G[29], G[ord("]")], G[21], G[23]  # [ £ ] ↑ ←
for c in range(32, 64):
    S[c] = G[c]
S[64] = G[0]                                 # ─
for i in range(26):
    S[65 + i] = G[ord("A") + i]
S[91] = G[10]                                # ┼
S[92] = ["#.#.", ".#..", "#.#.", ".#..", "#.#.", ".#..", "#.#.", ".#.."]    # left half shaded
S[93] = G[1]                                 # │
S[94] = G[17]                                # ▒
S[95] = ["####", ".###", "..##", "...#", "....", "....", "....", "...."]    # ◤ diagonal
S[96] = rows()                               # (a space)
S[97] = G[14]                                # ▌
S[98] = G[12]                                # ▄
S[99] = fill(0, 0, None)                     # ▔
S[100] = fill(7, 7, None)                    # ▁
S[101] = ["#..."] * 8                        # ▏
S[102] = G[17]                               # ▒
S[103] = ["...#"] * 8                        # ▕
S[104] = rows("....", "....", "....", "....", "#.#.", ".#.#", "#.#.", ".#.#")  # lower half shaded
S[105] = ["####", "###.", "##..", "#...", "....", "....", "....", "...."]   # ◸ diagonal
S[106] = ["..##"] * 8                        # right quarter
S[107] = G[6]                                # ├
S[108] = rows("....", "....", "....", "....", "..##", "..##", "..##", "..##")  # ▗
S[109] = G[4]                                # └
S[110] = G[3]                                # ┐
S[111] = fill(6, 7, None)                    # ▂
S[112] = G[2]                                # ┌
S[113] = G[9]                                # ┴
S[114] = G[8]                                # ┬
S[115] = G[7]                                # ┤
S[116] = ["#..."] * 8                        # left quarter
S[117] = ["##.."] * 8                        # left 3/8
S[118] = ["..##"] * 8                        # right 3/8
S[119] = fill(0, 1, None)                    # upper quarter
S[120] = fill(0, 2, None)                    # upper 3/8
S[121] = fill(5, 7, None)                    # lower 3/8
S[122] = G[31]                               # ✓
S[123] = rows("....", "....", "....", "....", "##..", "##..", "##..", "##..")  # ▖
S[124] = rows("..##", "..##", "..##", "..##")                                 # ▝
S[125] = G[5]                                # ┘
S[126] = rows("##..", "##..", "##..", "##..")                                 # ▘
S[127] = rows("##..", "##..", "##..", "##..", "..##", "..##", "..##", "..##")  # ▚

assert sorted(S) == list(range(128)), sorted(set(range(128)) - set(S))

if __name__ == "__main__":
    print("// font_vic40.asm: made by font_vic40.py (edit that, not this). The")
    print("// 40-column VIC-20 client's 4x8 font in screen-code order (0-127),")
    print("// 8 bytes each, each row in both nybbles.")
    for c in range(128):
        vals = []
        for r in S[c]:
            n = int(r.replace("#", "1").replace(".", "0"), 2)
            vals.append(n << 4 | n)
        print("        .byte " + ",".join(f"${v:02x}" for v in vals) + f"   // {c}")
