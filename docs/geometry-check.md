# Goodix Milan-G geometry and unpack verification (gfspi.dll)

Independent static-analysis audit. **No hardware was accessed.** Sources:
`/tmp/gfspi.asm` (`objdump -d --no-show-raw-insn -M intel vendor/gfspi.dll`, image
base `0x180000000`), raw bytes of `vendor/gfspi.dll` (`.rdata`, file offset =
VA − `0x180000000` − `0x18002d000` + `0x2c400`), `vendor/gfspi.inf`,
`vendor/item.txt`. Existing docs (`docs/capture-sequence.md`,
`docs/init-sequence.md`) already asserted most of this; every claim below was
re-derived from the disassembly independently and only then cross-checked
against them (see §6 for where they agree/disagree).

## 0. Verdict

**All four assumptions in the task brief are correct, and are confirmed
bit-for-bit against the vendor's own code:**

* chipid `0x002208A4` → sensorType 2 (Milan-G) — **confirmed**, §2.
* geometry table row 2 = width 176, height 54, frame length 17956 —
  **confirmed**, §1.
* buffer allocations imply 176×54 = 9504 pixels — **confirmed**, §3.
* our unpack (13×6-byte groups + one 4-byte tail per 82-of-102-byte line,
  transposed into `out[x*176+y] = img[y*54+x]`) reproduces **exactly** the
  vendor's own two-stage pipeline (unpack, `0x18000a9fc`, then a *separate*
  transpose, `0x18000c242`-`0x18000c26f`, both called from `Milan_ReadRawData`
  at `0x18000c202`) — **confirmed instruction-by-instruction**, §4.

Geometry and the transpose are not the explanation for the poor image
quality / 3-minutiae problem — that theory is now eliminated. Whatever is
degrading modulation and minutiae count (DAC register `0x0220`, contrast,
finger-up detection, etc.) is a separate question this report does not
address.

## 1. Geometry table at `0x18002ecd0`

`.rdata` VA `0x18002ecd0` = file offset `0x2e0d0` (section `.rdata`: VMA
`0x18002d000`, file off `0x2c400`, so offset-in-section `0x1cd0`).

Consumers (`0x180007468`/`Milan_ReadRawData`-adjacent code for milanF,
`0x18000a7da` for milanG's `GxG_MilanOpen`, `0x18000cd3f` in
`Local_milan_enable`, `0x18000fff4`) all index it the same way:

```
18000cd3f  movsxd rdx, DWORD PTR [rcx+0x28]      ; rdx = sensorType (0/1/2)
18000cd43  lea    r8, [0x18002ecd0]               ; table base
18000cd4a  lea    rcx, [rdx+rdx*2]                ; rcx = rdx*3
18000cd4e  movzx  eax, WORD PTR [r8+rcx*4]        ; table[rdx*12 + 0]  -> width
18000cd57  movzx  eax, WORD PTR [r8+rcx*4+0x2]    ; table[rdx*12 + 2]  -> height
```

i.e. **stride 12 bytes/entry**, `entry = table_base + sensorType*12`. The
fuller consumers (`0x18000a8b3`-`0x18000a8e6`, `GxG_MilanOpen`) read all five
fields of the entry:

| entry offset | field | struct field it's copied to (`GxG_MilanOpen`, `0x18000a7c4`) |
|---|---|---|
| +0x0 (u16) | width | `ctx+0x13a` |
| +0x2 (u16) | height | `ctx+0x138` |
| +0x4 (u16) | nav width | `ctx+0x13e` |
| +0x6 (u16) | nav height | `ctx+0x13c` |
| +0x8 (u32) | wire frame length | `ctx+0x140` |

("width"/"height" naming per §4's transpose analysis: the field placed
in the row-length/width slot of the delivered image really does end up as
the delivered image's row length.)

Raw bytes at file offset `0x2e0d0`, decoded as `<HHHH I` per 12-byte entry:

| idx | width | height | nav_w | nav_h | frame_len | raw bytes |
|---|---|---|---|---|---|---|
| 0 (milanF) | 108 | 88 | 108 | 14 | 14260 (`0x37B4`) | `6c0058006c000e00b4370000` |
| 1 (milanE) | 176 | 64 | 16 | 64 | 17956 (`0x4624`) | `b00040001000400024460000` |
| **2 (milanG)** | **176** | **54** | **16** | **54** | **17956 (`0x4624`)** | `b00036001000360024460000` |
| 3-6 | 0 | 0 | 0 | 0 | 0 | all-zero padding |

Entries 7+ are not part of this table — they decode as a UTF-16LE string
(`...device_verify context is null...` etc.), i.e. unrelated adjacent
`.rdata` content. **The table has exactly 3 real rows.**

Frame length 17956 for row 2 matches `GOODIXSPI_FRAME_LEN` (goodixspi.h:139)
exactly, and matches the observed size of `phase5/dac-*.bin` /
`phase2/driver-frame-raw.bin` (17956 bytes).

## 2. Chipid → sensorType mapping (`0x180005b32`/`3d`/`48`)

```
180005af9  reg_read(addr=0x0000, len=4, buf=rsp+0x70)      ; chip-id read
180005b04-b27  chipid = (b[2]<<24)|(b[3]<<16)|(b[0]<<8)|b[1]
180005b29  [0x18003ee24] = chipid
180005b2f  eax = chipid >> 8                                 ; drop OTP-rev byte
180005b32  cmp eax,0x2202 ; je 0x180005bf6   -> edi=0   (sensorType 0, milanF)
180005b3d  cmp eax,0x2207 ; je 0x180005bf8   -> edi=1   (sensorType 1, milanE;
                                                          edi was pre-set to 1
                                                          at 180005aea)
180005b48  cmp eax,0x2208 ; je 0x180005bef   -> edi=2   (sensorType 2, milanG)
```

`chipid = 0x002208A4` ⇒ `chipid >> 8 = 0x2208` ⇒ takes the `je 0x180005bef`
branch ⇒ `edi = 2`. That `edi` is stored to `[0x18003ee28]`
(`180005c34`) and is the `sensorType` field read at `Local_milan_enable`'s
`[rcx+0x28]` and at `GxG_MilanOpen`'s `[rcx+0x1c4]` (`180008fc2`/`18000a8a8`)
— all consumers of the geometry table index it with this same value.
`0xA4` (the low byte, dropped by the `>>8`) is the OTP revision byte,
independently confirmed against `ctx+0x234` (`docs/init-sequence.md` §"4.
otp_rev").

**Confirmed: chipid `0x002208A4` → sensorType 2 → table row 2 (176/54/16/54/17956).**

## 3. Buffer allocations (`0x18000a970`, `0x18000a99b`, in `GxG_MilanOpen`)

```
18000a95a  movzx ecx, WORD PTR [rbx+0x138]     ; height = 54
18000a961  movzx eax, WORD PTR [rbx+0x13a]     ; width  = 176
18000a968  imul  ecx, eax                      ; 54 * 176 = 9504
18000a96b  add   ecx, ecx                      ; * 2 (u16 samples) = 19008
18000a970  call  0x18001bcf0                   ; malloc(19008)      -> image buffer
...
18000a985  movzx ecx, WORD PTR [rbx+0x13c]     ; nav_h = 54
18000a98c  movzx eax, WORD PTR [rbx+0x13e]     ; nav_w = 16
18000a993  imul  ecx, eax                      ; 54 * 16 = 864
18000a996  add   ecx, ecx                      ; * 2 = 1728
18000a99b  call  0x18001bcf0                   ; malloc(1728)       -> nav buffer
```

`19008 = 176 * 54 * 2` bytes. **Confirms 9504 total pixels = 176 × 54**,
consistent with the geometry table and with `GOODIXSPI_WIRE_LINES *
GOODIXSPI_PIXELS_PER_LINE * sizeof(guint16)` at goodixspi.c:1462-1463. Nav
buffer is 864 pixels = 16 × 54, i.e. an unrelated, much smaller
navigation/finger-detect image that our driver does not use.

## 4. Wire layout, unpack order, and the transpose

### 4.1 Row stride and packing — vendor's own unpack, `0x18000a9fc`

Called (indirectly, via `Milan_ReadRawData`, `0x18000c202`) as
`unpack(src=frame, dst=img16, total_len=17956, line_count=176)`:

```
18000aa52  eax = total_len - 4                    ; 17956-4 = 17952 (strip CRC)
18000aa55  ecx = line_count * 0x52                 ; 176*82 = 14432 (0x52=82, immediate)
18000aa5f  idiv line_count                         ; row_stride = 17952/176 = 102
```

`row_stride = 102` is *computed*, but the "82 significant bytes" figure is a
**hard-coded immediate** (`0x52`) — the vendor's own binary encodes 82 as a
constant, not something derived from geometry. The next loop
(`18000aa79`-`18000aabb`, five `movups` + one `movzx`/`mov` word) copies
exactly those first 82 of each 102-byte line into a packed scratch buffer,
discarding the remaining 20 bytes/line — this is the wire padding.

The bit-unpack loop (`18000aadf`-`18000ab97` and its continuation at
`18000acd9`-`18000ae08`) walks the packed 82-byte-per-line scratch buffer in
6-byte groups, using a magic-multiply division by 54 (`imul eax edx` with
constant `0x4bda12f7`, `sar edx,4`) to detect `pixel_index % 54 == 52`
(`0x34`, i.e. `13*4`) and switch to the 4-byte/2-pixel tail. Per full group
(bytes `b0..b5` at scratch offsets `+0..+5`):

```
18000aafe-ab27  p0 = ((b0 & 0x0F) << 8) | b1      ; out[r14d]
18000ab27-ab3e  p1 = (b3 << 4) | (b0 >> 4)         ; out[r14d+1]
18000ad02-ad38  p2 = ((b5 & 0x0F) << 8) | b2       ; out[r14d+2]
18000adb1-adf4  p3 = (b4 << 4) | (b5 >> 4)         ; out[r14d+3]
```

and for the 4-byte tail (`b0..b3`, when `pixel_index%54==52`):

```
18000acd9-ad12  p0 = ((b0 & 0x0F) << 8) | b1       ; out[r14d]
18000ad1d-ad38  p1 = (b3 << 4) | (b0 >> 4)          ; out[r14d+1]   (b2 unused)
```

This is **byte-for-byte identical** to `GOODIXSPI_ROW_STRIDE`/`ROW_USED`
(goodixspi.h:143-144), to `goodixspi_unpack_frame()`'s per-group formulas
(goodixspi.c:542-559), and to `tools/decode_frame.py`'s `unpack_lines()`
(decode_frame.py:97-126, same four-pixel and tail formulas).

**Destination indexing in this vendor function is a single flat counter**
(`r14d`, incremented by 4 per full group / 2 per tail, never reset — see
`18000ae02`/`18000aba9`). It writes `dst[0], dst[1], dst[2], ...` in strict
scan order: 54 pixels of wire-line 0, then 54 pixels of wire-line 1, etc.
**The vendor's own unpack step does NOT transpose** — its output is
`img16[wireline*54 + pixel] = img16[y*54+x]`, exactly the *intermediate*
layout `decode_frame.py`'s `unpack_lines()` (comment at decode_frame.py:41)
and our driver's per-line source reads (`goodixspi.c:530`, `row = frame +
line * GOODIXSPI_ROW_STRIDE`) both use as their input model.

### 4.2 The transpose is a *separate* vendor step: `0x18000c242`-`0x18000c26f`

`Milan_ReadRawData` (`0x18000c202`) calls the unpack function above, then
immediately runs a second, distinct nested loop over the *same* geometry
fields (`ctx+0x138`=height=54, `ctx+0x13a`=width=176):

```
18000c218  edx = 0                        ; outer counter (height range)
18000c231  r9d = 0                        ; inner counter, reset every outer iter (width range)
18000c242  eax = r9 * height(54) + edx     ; source index  = inner*54 + outer
18000c257  eax = img16[eax]                ; img16[inner*54 + outer]
18000c25c  dst[r10d] = eax                 ; r10d is a flat counter, ++ every inner step,
                                            ;   never reset across outer iterations
18000c261  inner++, loop while inner < width(176)
18000c267  outer++, loop while outer < height(54)
```

`r10d` (the destination flat counter) increments once per inner step and is
never reset, so consecutive writes go: outer=0 → inner=0..175 (176 writes),
outer=1 → inner=0..175, etc. That means the destination buffer is row-major
with **outer as the row index (0..53) and inner as the column index
(0..175)**: `dst[outer*176 + inner] = img16[inner*54 + outer]`.

Relabelling with `x = outer` (0..53, pixel-in-line position) and
`y = inner` (0..175, wire line number):

```
dst[x*176 + y] = img16[y*54 + x],   x in [0,54), y in [0,176)
```

**This is exactly** `goodixspi_unpack_frame()`'s output indexing
(`out[(x)*GOODIXSPI_WIRE_LINES + line]`, goodixspi.c:542/543/556-559, our
driver fuses unpack+transpose into one pass instead of two) and exactly
`decode_frame.py`'s `transpose()` (`out[x*176+y] = img[y*54+x]`,
decode_frame.py:129-136). Confirmed field-for-field, index-for-index.

The destination buffer for this transpose (`r15`, loaded from global
`0x180040d58`) is the same pointer stored by the `0x18000a970` `malloc` in
§3 — i.e. this transpose writes into the very buffer whose size we already
confirmed is `176*54*2` bytes.

### 4.3 Verdict on unpack + transpose

**Our unpack/transpose is correct and reproduces the vendor's own
two-stage pipeline exactly**: same row stride (102), same 82-of-102 split,
same 12-bit group/tail bit formulas, same final index mapping
`out[x*176+y] = img[y*54+x]`. `goodixspi.h`'s comment at line 146
(`/* Delivered image after the 18000c242 transpose: ... */`) already names
the correct address; this audit independently re-derives that the function
at that address does exactly what the comment claims, instruction by
instruction, rather than taking it on faith.

`GOODIXSPI_IMG_WIDTH = GOODIXSPI_WIRE_LINES = 176`,
`GOODIXSPI_IMG_HEIGHT = GOODIXSPI_PIXELS_PER_LINE = 54`
(goodixspi.h:147-148) — row length (width) 176, row count (height) 54 —
matches the transposed layout derived above (`dst[x*176+y]`: 54 rows of 176
columns each, row stride 176). `fp_image_new(GOODIXSPI_IMG_WIDTH,
GOODIXSPI_IMG_HEIGHT)` (goodixspi.c:1146) and `img_class->img_width /
img_height` (goodixspi.c:1502-1503) use these same constants — consistent.

## 5. Physical resolution (dpi)

No dpi, resolution, or pixel-pitch value exists anywhere in the evidence
available:

* `strings -a vendor/gfspi.dll` — no `dpi`/`resolution`/`pixel pitch`/`mm`
  string anywhere in the binary (checked case-insensitively).
* `vendor/gfspi.inf` — no such string either (checked with `strings`).
* `vendor/item.txt` — three lines, vendor/category/module only, no
  resolution.
* No physical-dimension constant is loaded anywhere the geometry table or
  its consumers are used; the table's own fields are exhaustively width,
  height, nav width, nav height, frame length (§1) — there is no sixth
  field for dpi/pitch.

**This cannot be determined by static analysis of the artifacts in this
repository.** The PDB path string embedded in the DLL
(`...\milanFspi\x64\Release\gfspi.pdb`) and the driver header's own
description ("capacitive strip sensor", goodixspi.c:22) are the only hints
of physical form factor, and neither gives a number. Whether NBIS's
built-in ~500 dpi assumption matches this sensor's true pixel pitch is
**unresolved** and independent of the geometry/transpose question this
report answers — that question would need a hardware measurement (e.g. a
capture of a feature of known physical size) that is out of scope here.

## 6. Cross-check against earlier reports

`docs/capture-sequence.md` §4.2 (lines 215-246) and `docs/init-sequence.md`
(lines 115-122) already state the 176/54/16/54/17956 row and the
`18000c242`-`18000c26f` transpose claim. This audit re-derived both
independently (table bytes read directly from the file, transpose loop
traced instruction-by-instruction) and found them correct in every detail
checked, including the width/height field order, the tail special-case at
`pixel_index%54==52`, and the flat-counter (non-transposing) nature of the
*unpack* stage as distinct from the transposing *second* stage. No
discrepancy was found between the two reports or between either report and
the current driver/tool source.
