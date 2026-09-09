# Goodix Milan bring-up, configuration and calibration — recovered from `vendor/gfspi.dll`

Static analysis only. **No hardware was accessed.** Every claim below cites an instruction
address in `/tmp/gfspi.asm` (image base `0x180000000`) or a file offset in `vendor/gfspi.dll`.

Scope: power-on reset → identity → OTP → register configuration → base calibration → armed
for finger-down. The image read-out loop itself is `CaptureSeq`'s area and is only referenced
here where the init path calls into it. Transport framing is `ProtoAudit`'s area and is taken
as given (see `docs/protocol-audit.md`).

---

## 0. Method note: the log strings are UTF-16, not ASCII

`strings vendor/gfspi.dll` finds none of the `Milan_*` names because every literal is
`UTF-16LE` in `.rdata`. Sections:

| section  | VA           | vsize     | file offset | raw size |
|----------|--------------|-----------|-------------|----------|
| `.text`  | `0x180001000`| `0x2bf40` | `0x400`     | `0x2c000`|
| `.rdata` | `0x18002d000`| `0x1083c` | `0x2c400`   | `0x10a00`|
| `.data`  | `0x18003e000`| `0x47f0`  | `0x3ce00`   | `0x2200` |
| `.pdata` | `0x180043000`| `0x2208`  | `0x3f000`   | `0x2400` |

`.pdata` holds 726 `RUNTIME_FUNCTION` records, which gives exact function boundaries.
The logger is `0x1800024f0(ctx, level, file, func, line, fmt, args…)`; `r8` = source file
name, `r9` = function name, `[rsp+0x20]` = source line. That triple names every function.

### Requested strings → address → enclosing function

| string | VA | file off | referencing `lea` | function |
|---|---|---|---|---|
| `------->sensorType:0x%x chipid:%x` | `0x18002ee00` | `0x2e200` | `0x180005bfc` | `device_enable` @ `0x180005a2c` (`hal/gf_hal.c`) |
| `Milan_GetSensorOTP` | `0x18002eed8` | `0x2e2d8` | `0x180006c7b`, `0x180006d3c` | `Milan_GetSensorOTP` @ `0x180006c14` (`milan/gx_otp.c`) |
| `Milan_CheckSensor` | `0x18002f038` | `0x2e438` | `0x180007d1f` / `0x180009208` / `0x18000b11c` | three copies: `0x180007bfc` (milanE), `0x180009194` (milanF), `0x18000b0a8` (milanG) |
| `Milan_SetSleepMode` | `0x18002f168` | `0x2e568` | `0x1800089b8` / `0x180009fac` / `0x18000c480` | `0x180008988` (E), `0x180009f7c` (F), `0x18000c450` (G) |
| `Milan_GetDacVal` | `0x18002f5a8` | `0x2e9a8` | `0x18000975e`, `0x18000b74a` | `0x18000972c` (F), `0x18000b718` (G) |
| `Milan_DlCfg` | `0x18002f760` | `0x2eb60` | `0x18000b427` | `Milan_DlCfg` @ `0x18000b410` (`milan/milanG/gf_milanG.c`) |
| `Milan_GetFdtUpReg` | `0x18002f7a8` | `0x2eba8` | `0x18000baba` | `0x18000ba4c` |
| `Milan_GetFdtDownReg` | `0x18002f850` | `0x2ec50` | `0x18000b9ca` | `0x18000b9a0` |
| `Milan_FDTUpBaseCalib` | `0x18002f8d0` | `0x2ecd0` | `0x18000b611` | `0x18000b574` |
| `Local_milan_register_item` | `0x180030140` | `0x2f540` | `0x18000d16c` | `0x18000d14c` (`milan/milan_local_hal.c`) |
| `Milan_ReadImg` | `0x180030190` | `0x2f590` | `0x18000d421` | `0x18000d3d8` |
| `Milan_update_allbase` | `0x18002fc08` | `0x2f008` | `0x18000dd31` … | `0x18000dc38` |
| `Milan_ESD_Happend` | `0x1800301f0` | `0x2f5f0` | `0x18000d1cf` | `0x18000d1ac` |
| `Milan_SetWaitFingerDown` | `0x18002f460` | `0x2e860` | `0x18000a07b`, `0x18000c54f` | `0x18000a044` (F), `0x18000c518` (G) |
| `Milan_SetWaitFingerUp` | `0x18002f4c8` | `0x2e8c8` | `0x18000a17f`, `0x18000c655` | `0x18000a140` (F), `0x18000c614` (G) |
| `Milan_ReadRawData` | `0x18002f928` | `0x2ed28` | `0x18000c076` | `0x18000c000` (G) |
| `Milan_ReadImageItem` | `0x18002f2c8` | `0x2e6c8` | `0x180009b99` | `0x180009b54` (F) |

Source-module strings: `milan\gx_otp.c` `0x18002ef00`, `milan\milanE\gf_milanE.c` `0x18002f060`,
`milan\milanF\gf_milanF.c` `0x18002f1e0`, `milan\milanG\gf_milanG.c` `0x18002f5e8`,
`milan\milan_local_hal.c` `0x18002fab0`, `hal\gf_hal.c` `0x18002ed70`.

---

## 1. The single most important finding: this unit takes the **milanG** code path

`device_enable` @ `0x180005a2c` reads **4 bytes from register `0x0000`** and folds them into a
32-bit chip id at `0x180005b04`–`0x180005b29`:

```
b = read(addr=0x0000, len=4)              ; 180005aef  ecx=0, edx=4, r8=buf
chipid = (b[2]<<24) | (b[3]<<16) | (b[0]<<8) | b[1]
                                           ; 180005b04..180005b25 (note the odd byte order)
[0x18003ee24] = chipid                     ; 180005b29
switch (chipid >> 8) {                     ; 180005b2f
  case 0x2202: sensorType = 0; break;      ; 180005b32 -> 180005bf6 (edi=0)
  case 0x2207: sensorType = 1; break;      ; 180005b3d -> 180005bf8 (edi stays 1, set at 180005aea)
  case 0x2208: sensorType = 2; break;      ; 180005b48 -> 180005bef (edi=2)
  default:  retry, up to 6 attempts        ; 180005b53..180005b5b
}
[0x18003ee28] = sensorType                 ; 180005c34
```

`Local_milan_enable` @ `0x18000ccd4` dispatches on that value at `0x18000cdb8`:

| sensorType | chip id (`>>8`) | open function | module |
|---|---|---|---|
| 0 | `0x2202` | `GxF_MilanOpen` @ `0x180008ed8` | `gf_milanF.c` |
| 1 | `0x2207` | `GxE_MilanOpen` @ `0x18000744c` | `gf_milanE.c` |
| 2 | `0x2208` | `GxG_MilanOpen` @ `0x18000a7c4` | `gf_milanG.c` |

(`0x18000cdec`→`0x180008ed8`, `0x18000cdd7`→`0x18000744c`, `0x18000cdc9`→`0x18000a7c4`;
confirmed again by `Local_milan_disable` @ `0x18000cc00`, which calls `0x180008e98` / `0x1800073fc`
/ `0x18000a774` for the same three cases.)

**Live chip: `phase0/reg-dump.txt` gives `0x0000 = 08 a4 00 22 …`.**
So `b[0]=0x08 b[1]=0xa4 b[2]=0x00 b[3]=0x22` →
`chipid = 0x00<<24 | 0x22<<16 | 0x08<<8 | 0xa4 = 0x002208a4`, `chipid>>8 = 0x2208`
→ **sensorType 2 → `gf_milanG.c`**, despite the driver package being named `milanFspi`
(PDB `…\driver\milanFspi\x64\Release\gfspi.pdb`, file offset `0x39ad4`).

Two independent cross-checks that the milanG path is the right one for this hardware:

* milanG's wake routine `0x18000c39c` polls `read16(0x0E) == 0x0010` (`0x18000c3d7`,
  `0x18000c3e1`). The live dump has `0x0008 = 10 10 00 00 00 00 00 10`, i.e. **`0x0E = 0x0010`**.
  milanF's wake routine `0x180009f38` has no such poll.
* milanG's wake routine then tests `read16(0x126) & 0x0400` (`0x18000c408`, `0x18000c412`).
  The live dump has `0x0120 = 04 00 00 05 00 00 04 00`, i.e. **`0x126 = 0x0400`** — bit set.

**Conclusion for the Linux driver:** the identity check is
`read 4 bytes @ 0x0000`, and the discriminator is the pair `(b[2], b[3], b[0])` interpreted as
the 24-bit value `chipid>>8`. In terms of big-endian 16-bit reads that the probe already does:
`read16(0x0002) == 0x0022` and `read16(0x0000) >> 8 == 0x08` ⇒ `chipid>>8 == 0x2208`.
The low byte `b[1] = 0xa4` is *not* used in the identity switch, but see §2.

### Sensor geometry table — `0x18002ecd0`, file offset `0x2e0d0`

Indexed by `sensorType` (`ctx+0x1c4`, loaded at `0x180008fc2` / `0x18000a8a8` / `0x180007536`),
stride **12 bytes**, 3 valid entries:

| idx (=sensorType) | `+0`→`ctx+0x13a` | `+2`→`ctx+0x138` | `+4`→`ctx+0x13e` | `+6`→`ctx+0x13c` | `+8`→`ctx+0x140` |
|---|---|---|---|---|---|
| 0 (milanF) | 108 | 88  | 108 | 14 | 14260 = `0x37b4` |
| 1 (milanE) | 176 | 64  | 16  | 64 | 17956 = `0x4624` |
| 2 (milanG) | 176 | 54  | 16  | 54 | 17956 = `0x4624` |

`ctx+0x13a * ctx+0x138 * 2` is the 16-bit image buffer size (`0x18000c01b`–`0x18000c02c`);
`ctx+0x140` is the raw SPI transfer length for one frame (`0x18000c04f`).
So **this unit is 176 × 54, raw frame 17956 bytes** (`0x4620` payload + 4-byte CRC32 — the CRC
length constants `0x37b0` / `0x4620` appear at `0x1800016dd`–`0x1800016f1`).

---

## 2. `Local_milan_register_item` is **not** a static table

`Local_milan_register_item` @ `0x18000d14c` is a 0x60-byte thunk:

```
18000d150  cmp BYTE [0x180040f60], 0        ; "hal enabled" flag
18000d157  jne 18000d194
18000d18d  call log(...)                     ; "Local_milan_action" fmt, line 0x3a5 -> error exit
18000d194  mov rax,[0x180040ee0]             ; ops->register_item
18000d1a0  call rax
```

`0x180040ee0` is offset `+0x120` of the per-family op table that lives at **`0x180040dc0`**
(`.data` BSS — RVA `0x40dc0` is past the section's `0x2200` bytes of raw data, so it has no file
offset; it is zero-filled at load and populated at open time). Assignments:

* `GxF_MilanOpen` `0x180008ef8`…: `+0x120 = 0x180009b54` = `Milan_ReadImageItem`
* `GxG_MilanOpen` `0x18000a7f2`: `+0x120 = 0x18000bc7c`

For milanG, `0x18000bc7c` simply re-dispatches on the driver state `ctx+0x14c`:
`state==0x04 → Milan_ReadRawData (0x18000c000)`, `state==0x20 → Milan_ReadNavData (0x18000be04)`.

**There is therefore no `Local_milan_register_item` register-init blob to extract.**
The real static register tables are the `Milan_DlCfg` tables in §4, and they *are*
`(u16 addr, u16 value)` arrays in `.data`.

Op-table layout recovered from the three `Gx*_MilanOpen` functions (base `0x180040dc0`):

| offset | milanF | milanG | role |
|---|---|---|---|
| `+0x000` | `0x180009194` | `0x18000b0a8` | `Milan_CheckSensor` |
| `+0x028` | `0x180009f7c` | `0x18000c450` | `Milan_SetSleepMode` |
| `+0x040` | `0x180009a88` | `0x18000bba0` | capture one image |
| `+0x050` | `0x180009ed0` | `0x18000c334` | store + program FDT base |
| `+0x060` | `0x1800097f0` | `0x18000b7dc` | read FDT base (12 words @ `0xA2`) |
| `+0x068` | `0x180009968` | `0x18000bb6c` | read FDT threshold (`read16(0x82)`) |
| `+0x070` | `0x1800090a4` | `0x18000ae34` | post-process FDT words |
| `+0x078` | `0x180009d18` | `0x18000bcb8` | `Milan_ReadNavBase` |
| `+0x098` | `0x18000a000` | `0x18000c4d4` | arm finger-down / finger-up |
| `+0x0d0` | `0x18000972c` | `0x18000b718` | `Milan_GetDacVal` |
| `+0x0d8` | `0x180009e68` | `0x18000c2cc` | set DAC (`write16(0x220,…)`) |
| `+0x110` | `0x18000bf58` | `0x18000bf58` | read one OTP byte (shared) |
| `+0x118` | `0x180008c14` | `0x18000a470` | `Gx*_InterruptIrq` |
| `+0x120` | `0x180009b54` | `0x18000bc7c` | "register item" (read image/nav) |

---

## 3. OTP

### Wire sequence — one byte per call, `0x18000bf58` (shared by all three families)

`read_otp_byte(word_index = cx, byte_index = dx, out = r8)`:

```
18000bf86  write16(0x102, 0x0020)
18000bf93  write16(0x104, word_index)          ; ebx = 0x102+2
18000bf9f  write16(0x102, 0x0021)
18000bfab  write16(0x102, 0x0020)
18000bfb9  write16(0x104, byte_index << 8)     ; 18000bfb0  shl di,8
18000bfc5  write16(0x102, 0x0022)
18000bfd1  write16(0x102, 0x0020)
18000bfde  v = read16(0x106)                   ; ecx = 0x102+4
18000bfe3  *out = (uint8)v                     ; LOW byte of the big-endian word
```

Registers `0x102 / 0x104 / 0x106` exist on the live part: `phase0/reg-dump.txt` shows the
`0x0100` island `01 00 00 00 00 00 00 2f`.

### `Milan_GetSensorOTP` @ `0x180006c14` (`milan/gx_otp.c`)

```
for i in 0..31:                                ; 180006c5c .. 180006cca
    ops[+0x110](i >> 2, i & 3, &otp[i])        ; 180006c70
otp_file = read("C:\ProgramData\Goodix\goodix.dat"-adjacent 32-byte blob)   ; 180006cd2 -> 180006bd8
if first 16 bytes match -> use the file copy   ; 180006cdb..180006d15  ("using otp frome file!!!!!!")
else                                            -> keep the chip copy      ; ("using otp frome chip!!!!!!")
if !otp_valid(otp): sleep(5ms); retry, up to 10 times                      ; 180006d61..180006d73
on final failure (180006d79):
    otp[0x0a]=0x5A; otp[0x0b]=0xA5; otp[0x1a]=0xF1; otp[0x1b]=0xFB; otp[0x1c]=0x09
    return -1
```

`otp_valid` @ `0x180006f1c`:
* If `otp[i] == 0` for every `i` in `{0x08,0x09,0x0a,0x0b,0x0c,0x0d,0x0e,0x0f,0x10,0x11,0x1e}`
  → **accepted as "blank OTP"**, and the global `0x180040bd0` is set to 1
  (`0x180006f7b`), which makes `Milan_GetSensorOTP` zero `otp[1..3]` at `0x180006db8`.
* Else the byte at `otp[0x1e]` must match one of four checksums:
  1. `(sum(otp[0x00..0x13]) + otp[0x1d] + otp[0x1f]) & 0xff` (`0x180006fa5`–`0x180006fbe`)
  2. `crc8(otp[0x00..0x13] ++ otp[0x1d] ++ otp[0x1f])`, 22 bytes (`0x180006fd6`, `0x180006fe6`)
  3. if `otp[0x1c]==0xC0`: `crc8(otp[0x00..0x13] ++ otp[0x1c] ++ otp[0x1d] ++ otp[0x1f])`,
     23 bytes (`0x180007008`)
  4. else: `crc8(otp[0x00..0x13] ++ otp[0x1a] ++ otp[0x1b] ++ otp[0x1c] ++ otp[0x1d] ++ otp[0x1f])`,
     25 bytes (`0x18000703c`)

  `crc8` is `0x1800017e0`: table-driven, poly `0x07`, init `0x00`, final complement; the
  256-byte table is at VA `0x18002d540`, file offset `0x2c940` (`lea` at `0x1800017ef`).

### What the OTP is used for — `Milan_CheckSensor` (`0x18000b0a8` for G, `0x180009194` for F, identical code)

```
v = read16(0x126)                              ; 18000b105
write16(0x124, v)                              ; 18000b159   (ecx = 0x126-2)
v = read16(0x126)                              ; 18000b164   (log only)
rc = Milan_GetSensorOTP(ctx, otp[32])          ; 18000b1a3
if rc == 0:
    copy otp[0..31] to ctx+0x1a1 and to globals 0x180040d29..                ; 18000b1c2..18000b1e1
    t = otp[0x16]                                                            ; 18000b1e2
    if t != 0 and (t + otp[0x17]) == 0xFF:                                   ; 18000b1ef..18000b1fd
        gain  = ((t >> 4) + 1) << 4                     -> [0x180040d4a]     ; 18000b221
        fdtth = ((t & 0x0F) + 2) * 0x6400 / gain / 24   -> [0x180040d4c]     ; 18000b229..18000b250
    else gain = 0, fdtth = 0                                                 ; 18000b23c..18000b246
    setup_algo_config(sensorType, fdtth, gain)                               ; 18000b25d -> 180005dd8
    ctx+0x130 = 1  (otp valid)                                               ; 18000b272
    ctx+0x144 = otp[0x1c]; ctx+0x145 = otp[0x1b]; ctx+0x146 = otp[0x1a]      ; 18000b278..18000b2a2
else:
    ctx+0x130 = 0                                                            ; 18000b33c
    if otp[0x0a]==0x5A and otp[0x0b]==0xA5:  write16(0x220, 8)               ; 18000b342..18000b356
    ctx+0x144/145/146 = otp[0x1c]/otp[0x1b]/otp[0x1a]  (= 0x09/0xFB/0xF1)    ; 18000b35b..18000b395
```

`setup_algo_config` @ `0x180005dd8` → `0x180005e7c` writes **no chip registers at all**; it only
fills a host-side struct at `0x180040b60`… consumed by the matching/reconstruction code
(`config id 0x66` for 108×88, `0x65` for 176×64, `0x67` for 176×54 — `0x180005f81`,
`0x180006055`, `0x18000611b`). Defaults `fdtth=0x15, gain=0x80` are substituted if both are zero
(`0x180005df5`).

**Can a Linux driver skip the OTP read?** Yes, with one caveat.
The OTP influences exactly three things:
1. `gain` (`[0x180040d4a]`) — only used as the value written to **register `0x5C`** immediately
   before an image capture, and only when non-zero (`0x18000bbdc`–`0x18000bbed`). When zero the
   register keeps whatever `Milan_DlCfg` wrote (`0x005c = 0x0100` / `0x0080`).
2. `fdtth` (`[0x180040d4c]`) — only used as the **high byte of register `0x82`** when arming
   finger-down (`0x18000c5a7`–`0x18000c5e8`) / finger-up (`fdtth-2`, `0x18000c6ef`–`0x18000c734`),
   and again only when non-zero.
3. `ctx+0x144/145/146` — passed to the host-side image algorithm, never to the chip.

So: skipping OTP is safe for *transport and image acquisition*. You lose the per-part FDT
threshold and the per-part gain, which affects finger-detect sensitivity, not the raw frame.
The driver itself tolerates OTP failure (it just logs and continues with `ctx+0x130 = 0`).
The one non-optional side effect on failure is `write16(0x220, 8)` — a DAC default — which only
fires when the OTP read failed *and* the fallback marker `5A A5` is present. A Linux driver that
never reads OTP should either replicate `write16(0x220, 8)` or read the DAC back from `0x220`
(see `Milan_GetDacVal`, §6).

---

## 4. The static register-init tables: `Milan_DlCfg`

`Milan_DlCfg(type)` @ `0x18000b410` (milanG) selects a static `(u16 addr, u16 value)` array in
`.data` and writes it one `write16` at a time:

```
18000b543  ecx = tbl[i].addr        ; movzx ecx, WORD [rbx+rdi*4]
18000b547  edx = tbl[i].value       ; movzx edx, WORD [rbx+rdi*4+2]
18000b54c  call 0x180005db8         ; HAL write16
18000b555  i++ ; loop while i < count
```

**Entry stride = 4 bytes, little-endian `u16 addr` then little-endian `u16 value`.**
The `ctx+0x128 ∈ {0x10,0x13}` test at `0x18000b4f3` / `0x18000b51c` picks an alternate table;
`ctx+0x128` is `0x180040ee8`, which is only ever written with `1` (`0x18000ce26`,
`0x18000ca2b`) or `0` (`0x18000d074`), so in this build **the alternate tables are unreachable**
— listed anyway for completeness.

### milanG tables (the ones this unit uses)

| type | VA | file off | n | entries `addr=value` |
|---|---|---|---|---|
| 0 (finger-down cfg) | `0x18003f260` | `0x3e060` | 13 | `00ba=8001, 012a=0082, 0022=2001, 0024=0014, 00ca=0006, 0080=0001, 005c=0100, 0056=2a02, 0058=0005, 0082=1580, 0066=0200, 007c=4401, 0020=4010` |
| 0 alt | `0x18003f3b0` | `0x3e1b0` | 14 | `00ba=8000, 012a=0082, 0022=2001, 0024=0014, 0080=0001, 00ca=0000, 005c=0100, 0056=240c, 0058=0005, 0032=0208, 0082=1580, 0066=0200, 007c=4400, 0020=4010` |
| 1 (finger-up cfg) | `0x18003f298` | `0x3e098` | 12 | `00ba=8001, 012a=0200, 0022=2001, 0024=0014, 0080=0003, 005c=0100, 0056=2a02, 0058=0005, 0066=0200, 0082=1380, 007c=4401, 0020=4010` |
| 1 alt | `0x18003f378` | `0x3e178` | 14 | `00ba=8000, 012a=0280, 0022=2001, 0024=0014, 00ca=0000, 0080=0003, 005c=0100, 0056=240c, 0058=0005, 0032=0208, 0082=1380, 0066=0200, 007c=4400, 0020=4010` |
| 2 (idle / post-reset) | `0x18003f2d0` | `0x3e0d0` | 26 | `00ba=8001, 00ca=0000, 0084=c6c8, 0086=c6ce, 0088=c7bf, 008a=cfc3, 008c=c8c8, 008e=c9c9, 0090=bfbf, 0092=c2c2, 0094=c000, 0096=c200, 0098=0000, 009a=0000, 00d2=0000, 00d4=0000, 00d6=0000, 00d8=0000, 0050=0501, 00d0=0000, 0070=0000, 0072=5678, 0074=1234, 0026=1200, 0012=0403, 0020=4010` |
| 3 | `0x18003f338` | `0x3e138` | 11 | `012a=0002, 0022=2001, 0024=0032, 0080=0001, 005c=0080, 0056=4830, 0058=0002, 0032=0208, 0082=1580, 0066=0200, 007c=4400` |
| 4 | `0x18003f368` | `0x3e168` | 4 | `0120=0408, 0022=0810, 005c=0100, 0080=0001` |
| 5 (image capture) | `0x18003f1f0` | `0x3dff0` | 10 | `012a=0008, 005c=0080, 0052=0008, 0054=0100, 0066=0200, 007c=4401, 0228=0000, 0070=0001, 0072=5678, 0074=1234` |
| 6 (nav capture) | `0x18003f218` | `0x3e018` | 12 | `012a=0008, 005c=0080, 0054=0100, 0062=0438, 0064=0010, 0066=0200, 007c=4401, 0228=0000, 0022=2000, 0070=0000, 0072=5678, 0074=1234` |
| 7 | `0x18003f248` | `0x3e048` | 5 | `005c=0080, 0120=0408, 0052=0004, 0050=0501, 0054=0100` |

Dispatch addresses: type0 `0x18000b50f`, type1 `0x18000b4e6`, type2 `0x18000b4db`,
type3 `0x18000b4d0`, type4 `0x18000b4c5`, type5 `0x18000b4ba`, type6 `0x18000b4ac`,
type7 `0x18000b49e`.

Cross-check against the live dump: type2 writes `0x0026 = 0x1200`, and `phase0/reg-dump.txt`
shows the `0x0020` island as `00 10 00 01 ff ff 12 00`, i.e. `0x0026 = 0x1200`. type6 writes
`0x0062 = 0x0438` and `0x0064 = 0x0010`; the live `0x0060` island is `00 00 04 38 00 10 01 01`.

### milanF tables (`0x1800094fc`, same loop shape at `0x1800095db`)

Kept for completeness — not used by this unit.

| type | VA | file off | n | entries |
|---|---|---|---|---|
| 0 | `0x18003f0a8` | `0x3dea8` | 9 | `0120=0482, 0020=4010, 0022=2001, 0024=0014, 005c=0100, 0228=0000, 022a=0000, 0082=1580, 0080=0001` |
| 0 alt | `0x18003f1c0` | `0x3dfc0` | 10 | `0120=0482, 0020=4010, 0022=2001, 0024=0005, 005c=0100, 0228=0000, 022a=0000, 00ca=0000, 0082=1580, 0080=0001` |
| 1 | `0x18003f0d0` | `0x3ded0` | 9 | `0120=0482, 0020=4010, 0022=2001, 0024=0014, 005c=0100, 0228=0000, 022a=0000, 0082=1380, 0080=0003` |
| 1 alt | `0x18003f198` | `0x3df98` | 10 | `0120=0482, 0020=4010, 0022=2001, 0024=0005, 005c=0100, 0228=0000, 022a=0000, 00ca=0000, 0082=1380, 0080=0003` |
| 2 | `0x18003f100` | `0x3df00` | 20 | `00ca=0007, 0020=4010, 0024=0080, 0056=2808, 0058=0148, 00ba=0001, 0084=8180, 0086=8c80, 0088=9780, 008a=b080, 008c=8680, 008e=8c80, 0090=a080, 0092=b380, 0094=8480, 0096=8880, 0098=a080, 009a=b880, 0070=0000, 00d0=0000` |
| 3 | `0x18003f150` | `0x3df50` | 9 | `0120=0402, 0020=4010, 0022=2001, 0024=0032, 005c=0080, 0228=0000, 022a=0000, 0082=0c80, 0080=0001` |
| 4 | `0x18003f178` | `0x3df78` | 7 | `0120=0408, 0022=0810, 005c=0080, 0228=0000, 022a=0000, 0082=0c80, 0080=0001` |
| 5 | `0x18003f070` | `0x3de70` | 4 | `005c=0080, 0120=0408, 0052=0008, 0050=0501` |
| 6 | `0x18003f080` | `0x3de80` | 4 | `005c=0080, 0120=0408, 0052=0008, 0050=0501` |
| 7 | `0x18003f090` | `0x3de90` | 5 | `005c=0080, 0120=0408, 0052=0004, 0050=0501, 0054=0100` |

**There is no bulk "download config" blob.** Everything is `write16` loops over these arrays.
(Confirmed independently by `ProtoAudit`: 161 `write16` call sites, no multi-register frame.)

---

## 5. Inline register sequences

### 5.1 Reset pulse — `0x180005934`

```
180005943  EnterCriticalSection(0x180040870)
18000595c  gpio_write(1 byte, value 0x01)      ; 180005440, WDF GPIO target 0x180040860
180005969  Sleep(1)
180005976  gpio_write(1 byte, value 0x00)      ; [rsp+0x31] == 0
180005983  Sleep(1)
180005990  gpio_write(1 byte, value 0x01)
18000599d  Sleep(1)
```

So: **RST high 1 ms → low 1 ms → high 1 ms**. The DLL drives exactly one GPIO output; the
interrupt line is a separate WDF interrupt resource. (Hardware line numbers — reset =
`gpiochip0` 130, IRQ = `gpiochip0` 88 — come from the ACPI/probe work, not from the binary.)

### 5.2 Wake to idle — milanG `0x18000c39c` (milanF: `0x180009f38`)

```
18000c3bc  loop up to 6 times:
             cmd_byte(0xC0)                    ; 1-byte frame, own CS
             Sleep(1)
             if read16(0x0E) == 0x0010: break  ; 18000c3d7 / 18000c3e1
           on exhaustion -> return -1
18000c403  s = read16(0x126)
18000c417  if (s & 0x0400):
18000c420      Milan_DlCfg(2)                  ; the 26-entry idle table
18000c42c      program_fdt_regs(&fdt_nav[0])   ; 18000c764, regs 0x84..0x9A
18000c439  write16(0x124, 0x00FF)
18000c445  ctx+0x14c = 0x10                    ; state = IDLE
```

milanF's version has no `0x0E` poll and no `0x126` test — it is just
`cmd_byte(0xC0); Sleep(1); write16(0x124, 0x00FF); state = 0x10`.

### 5.3 Program the 12 FDT registers — milanG `0x18000c764`

```
write16(0x84, w[0])  write16(0x86, w[1])  write16(0x88, w[2])  write16(0x8A, w[3])
write16(0x8C, w[4])  write16(0x8E, w[5])  write16(0x90, w[6])  write16(0x92, w[7])
write16(0x94, w[8])  write16(0x96, w[9])  write16(0x98, w[10]) write16(0x9A, w[11])
```
(`0x18000c76a`…`0x18000c80f`.) milanF's equivalent `0x18000a24c` ORs `0x0080` into every word and
then appends `write16(0xCA,0x0007) 0x20=0x4010 0x24=0x0014 0x56=0x2808 0x58=0x0048
0xBA=0x0001 0x82=0x1580 0xD0=0x0000 0x70=0x0000 0x204=0x0000 0xD0=0x0002`
(`0x18000a311`–`0x18000a38b`).

Three 24-byte FDT word arrays live in `.data`, all filled by op `+0x50`
(`0x18000c334`, which copies the same 12 words into all three and then calls `0x18000c764`):
`0x180040d68` (nav), `0x180040d80` (down), `0x180040d98` (up).

### 5.4 Read the FDT base — milanG `0x18000b7dc` (op `+0x60`)

This is the "type-0 config, inline" path, and it is the sequence `ProtoAudit` spotted at
`0x1800098fd` in the milanF copy:

```
18000b7e5  wake()                              ; 18000c39c
18000b7fd  program_fdt_regs(&fdt_down[0])      ; 18000c764 on 0x180040d80
18000b80c  write16(0x00BA, 0x8001)
18000b818  write16(0x012A, 0x0000)
18000b827  write16(0x0022, 0x2010)
18000b834  write16(0x0024, 0x0014)
18000b841  write16(0x0080, 0x0001)
18000b850  write16(0x005C, 0x0100)
18000b85f  write16(0x0056, 0x2A02)
18000b86c  write16(0x0058, 0x0005)
18000b87b  write16(0x0082, 0x1580)
18000b88a  write16(0x0066, 0x0200)
18000b899  write16(0x007C, 0x4400)
18000b8a8  write16(0x0020, 0x4010)
18000b8af  if fdtth != 0:                      ; [0x180040d4c]
18000b8c7      v = read16(0x82)
18000b8ed      write16(0x82, (v & 0x00FF) | (fdtth << 8))
18000b8fe  write16(0x00D0, 0x0000)
18000b908  write16(0x0070, 0x0000)
18000b914  write16(0x0204, 0x0000)
18000b920  write16(0x012A, 0x0000)
18000b92f  write16(0x0022, 0x2010)
18000b936  cmd_byte(0xC1) ; Sleep(1)
18000b948  cmd_byte(0xA1) ; Sleep(6)
18000b95a  cmd_byte(0xC0) ; Sleep(1)
18000b977  read(0x00A2, 24) -> 12 words
18000b981  byte-swap each of the 12 words      ; big-endian on the wire
```

`Milan_GetFdtDownReg` @ `0x18000b9a0` = `read16(0xC8)` (log) → `read(0xA2, 24)` → byte-swap →
post-process `0x18000ae34`. `Milan_GetFdtUpReg` @ `0x18000ba4c` = same, plus `read16(0xC8)`.

The post-processor `0x18000ae34` rewrites each of the 12 words as
`w = ((w & 0xFFFE) * 0x80) + (w >> 1)`, with indices 8 and 9 forced to `(w & 0xFFFE) << 7`
and indices 10 and 11 forced to 0 (`0x18000ae5e`–`0x18000ae9e`).

### 5.5 Arm finger-down / finger-up — milanG `0x18000c518` / `0x18000c614`

```
Milan_SetWaitFingerDown:                        Milan_SetWaitFingerUp:
  wake()                       18000c527          wake()                    18000c629
  program_fdt_regs(fdt_down)   18000c542          program_fdt_regs(fdt_up)  18000c644
  Milan_DlCfg(0)               18000c5a2          Milan_DlCfg(1)            18000c6ea
  if fdtth != 0:               18000c5a7          if fdtth != 0:            18000c6ef
      v = read16(0x82)                                v = read16(0x82)
      write16(0x82, (v & 0xFF) | (fdtth<<8))          write16(0x82, (v & 0xFF) | ((fdtth-2)<<8))
  write16(0x228, 0x0000)       18000c5ef          write16(0x228, 0x0000)    18000c73b
  cmd_byte(0xC1)               18000c5fb          cmd_byte(0xC1)            18000c747
```

Wrapper `0x18000c4d4` (op `+0x98`) picks down for `arg==1` (state `0xF0`) and up for `arg==0`
(state `0xF1`).

### 5.6 Sleep — `Milan_SetSleepMode` milanG `0x18000c450`

```
arg == 2 : wake(); cmd_byte(0xC8); ctx+0x14c = 2      ; 18000c4a5..18000c4c1
arg == 4 : Milan_DlCfg(2)                             ; 18000c464
other    : no-op
```

---

## 6. DAC

`Milan_GetDacVal(mode)` @ `0x18000b718`:
```
18000b73e  ctx+0x1c8 = read16(0x0220)              ; the DAC register
18000b793  v = read16(0x005C)
18000b7a0  if v != 0:
               ctx+0x1cc = (mode == 0 ? 0x200 : mode == 1 ? 0xF00 : —) / v
```
Set-DAC (op `+0xd8`, `0x18000c2cc`):
```
mode 0 : write16(0x220, ctx+0x1c8 - (ctx+0x1cc << 4))     ; 18000c2d2..18000c2ee
mode 1 : write16(0x220, ctx+0x1c8 + (ctx+0x1cc << 4))     ; 18000c2f5..18000c311
mode 2 : write16(0x220, ctx+0x1c8)                        ; 18000c318
```

---

## 7. Ordered pseudocode: power-on reset → configured sensor

Entry point is `gfspiEvtDeviceD0Entry` @ `0x180003b60`.

```
D0Entry(device):                                                  ; 180003b60
  if device->resume_flag (ctx+0x15ba8) == 1:                      ; 180003c2f  -- S3 resume path
      reset_pulse()                                               ; 180003c38 -> 180005934
      Sleep(10)                                                   ; 180003c42
      write16(0x0124, 0x0500)                                     ; 180003c52
      write16(0x0204, 0x0000)                                     ; 180003c60
      hal_action(0x0D, NULL)      ; -> Milan_SetSleepMode(4)      ; 180003c6c -> 1800059c0
      hal_action(0x08, NULL)      ; -> Milan_checkbase_isexist    ; 180003c76
      hal_action(0x0B, &1)        ; -> arm finger-down            ; 180003c85
      return
  else:                                                           -- cold start
      device_enable(device)                                       ; 180003c8f -> 180005a2c
      cmd_byte(0xC8)              ; park the sensor asleep        ; 180003ca4 -> 180005d94

device_enable(device):                                            ; 180005a2c
   1  reset_pulse()                       RST 1 / 0 / 1, 1 ms each ; 180005aa7 -> 180005934
   2  Sleep(10)                                                    ; 180005ab3
   3  write16(0x0124, 0x0500)                                      ; 180005ac3
   4  write16(0x0204, 0x0000)                                      ; 180005acf
   5  cmd_byte(0xC0)                                               ; 180005ada
   6  Sleep(10)                                                    ; 180005ae1
   7  for attempt in 0..5:                                         ; 180005aef .. 180005b5b
        b[4] = read(0x0000, 4)
        chipid = (b[2]<<24)|(b[3]<<16)|(b[0]<<8)|b[1]
        sensorType = { 0x2202:0, 0x2207:1, 0x2208:2 }[chipid>>8]   ; 180005b32/3d/48
      -> this unit: chipid = 0x002208A4, sensorType = 2 (milanG)
   8  [0x18003ee24] = chipid ; [0x18003ee28] = sensorType          ; 180005b29 / 180005c34
   9  Local_milan_enable(&hal_ctx @ 0x18003ee00)                   ; 180005c56 -> 18000ccd4
  10  propagate image w/h to the WDF context                       ; 180005c63..180005c78

Local_milan_enable(hal):                                           ; 18000ccd4
  11  geom = geometry_table[sensorType]                            ; 18000cd3f (tbl 0x18002ecd0)
  12  Gx{F,E,G}_MilanOpen(&ops @ 0x180040dc0)                      ; 18000cdc9/dd7/df3
        - fill the 16 op pointers
        - ops->w/h/nav_w/nav_h/frame_len from geometry_table       ; e.g. 18000a8b3..18000a8e6
        - ops->hv_dac_flag (+0x230) from ops->otp_rev (+0x234):
              0xA0,0xA1 -> 0 ; 0xA2 -> 1 ; 0xA3,0xA4 -> 2          ; 18000a8f4..18000a914
        - CreateEventW  -> 0x180040db0                             ; 18000a944
        - malloc image buffer  w*h*2                               ; 18000a970
        - malloc nav buffer    nav_w*nav_h*2                       ; 18000a99b
  13  ops+0x128 = 1                                                ; 18000ce26
  14  CreateEventW -> 0x180040fa0                                  ; 18000ce65
  15  malloc image base / nav base / fdt base (0x18 bytes)         ; 18000ced3, 18000cf08, 18000cf37
  16  start the worker thread running device_data_analyze          ; 18000cfa3

  -- the WBF service then drives the sensor through Local_milan_action (0x18000c898):
     action 3  -> ops->Milan_CheckSensor()      ; 18000c940
     action 8  -> Milan_checkbase_isexist()     ; 18000c92c
     action 7  -> Milan_update_allbase()        ; 18000c936
     action 1  -> ops->Milan_SetSleepMode(arg)  ; 18000c957
     action 11 -> ops->arm_finger(arg)          ; 18000ca3c
     action 9  -> set_dac(0); ops->capture()    ; 18000c9af / 18000c9ba
     action 13 -> ops->Milan_SetSleepMode(4)    ; 18000c9e1

Milan_CheckSensor():                                               ; 18000b0a8
  17  v = read16(0x0126) ; write16(0x0124, v) ; read16(0x0126)     ; 18000b105 / 18000b159 / 18000b164
  18  Milan_GetSensorOTP(otp[32])                                  ; 18000b1a3   (§3)
  19  derive gain -> [0x180040d4a], fdtth -> [0x180040d4c]         ; 18000b221 / 18000b250
  20  setup_algo_config(sensorType, fdtth, gain)   host-side only   ; 18000b25d

Milan_update_allbase():   -- the calibration pass                  ; 18000dc38
  21  Milan_checkbase_isexist()                                    ; 18000dcbc  (§8)
      repeat until two consecutive FDT reads agree:
  22    ops->Milan_SetSleepMode(4)  -> Milan_DlCfg(2)              ; 18000dcc9
  23    ops->read_fdt_base(&fdt_a[12])                             ; 18000dcde  (§5.4)
  24    ops->Milan_ReadNavBase(nav_buf)                            ; 18000dcf2
  25    ops->read_fdt_base(&fdt_b[12])                             ; 18000dd07
  26    fdtth = ops->read_fdt_threshold()  = read16(0x82) >> 8     ; 18000dd1c, 18000dd87
  27    if max|fdt_a[i] - fdt_b[i]| > fdtth  -> retry              ; 18000ddc9..18000dde2
  28    ops->capture_image(image_base)                             ; 18000de46
  29    ops->read_fdt_base(&fdt_c[12])                             ; 18000de5b
  30    if max|fdt_c[i] - fdt_b[i]| > fdtth  -> retry              ; 18000de7b..18000de94
  31    ops->post_process_fdt(fdt_c)                               ; 18000dee6
  32    copy fdt_c into the fdt-base global; ops->program_fdt_base() ; 18000def7 / 18000df13
  33  validate the image base and the nav base                     ; 18000df49 / 18000e00d
  34  persist everything to C:\ProgramData\Goodix\goodix.dat

then: arm finger-down (§5.5) and wait for the IRQ.
```

---

## 8. Base persistence — `Milan_checkbase_isexist` @ `0x18000d5f8`

```
18000d625  buf = malloc(0x24 + image_base_len + nav_base_len)      ; sizes 0x180040fc8/0x180040fd8/0x180040fe8
18000d64c  read the whole of "C:\ProgramData\Goodix\goodix.dat"    ; string VA 0x18002efc0, mode "rb" @ 0x18002efb8
18000d672  crc32(buf, len-4)                                       ; 180001798
18000d67d  compare against the trailing 4 bytes (b3<<24|b2<<16|b1<<8|b0)
18000d74b  compare the first 16 bytes with the in-memory fdt base
18000d769  restore fdt base / nav base / image base from the file
18000d7d0  base_is_valid = 1 ; ops->program_fdt_base()             ; 18000d7d7
```

CRC32 is MSB-first poly `0x04C11DB7`, table generated at runtime into `0x180040240` by
`0x180001754`, seeded from `0xFFFFFFFF` (`0x18000d663`), no final inversion (`0x180001798`).
`0x18003e080` holds the running value.

A Linux driver does not need this file at all — it is a host-side cache of the flat-field base
so that re-calibration can be skipped across boots.

## 9. ESD / watchdog re-init — `Milan_ESD_Happend` @ `0x18000d1ac`

An independent confirmation of the cold-start sequence:

```
18000d1b9  reset_pulse()
18000d1c3  Sleep(10)
18000d216  write16(0x0124, 0x0500)
18000d222  write16(0x0204, 0x0000)
18000d229  cmd_byte(0xC0)
18000d233  Sleep(10)
18000d245  b = read(0x0000, 4) ; recompute chipid the same way
18000d2b2  if chipid != saved chipid ([0x180040ff4]):
18000d2f7      reset_pulse() ; Sleep(500) ; write16(0x124,0x0500) ; cmd_byte(0xC0) ; Sleep(10)
               retry, up to 11 times
18000d344  on match: Milan_SetSleepMode(4) ; Milan_checkbase_isexist() ; arm_finger(1)
```

Note the longer 500 ms settle on the retry path — useful if the ~20 ms wake window turns out to
be marginal.

---

## 10. Minimal Linux bring-up recipe

Using only the primitives already in `probe/gx_proto.py` plus the missing 1-byte command frame:

```
gpio_set(reset, 1); udelay(1000)
gpio_set(reset, 0); udelay(1000)
gpio_set(reset, 1); udelay(1000)
msleep(10)
write16(0x0124, 0x0500)
write16(0x0204, 0x0000)
cmd(0xC0)
msleep(10)
b = read(0x0000, 4)
assert (b[2]<<24|b[3]<<16|b[0]<<8|b[1]) >> 8 == 0x2208      # milanG classification

# wake to idle
for _ in range(6):
    cmd(0xC0); msleep(1)
    if read16(0x000E) == 0x0010: break
if read16(0x0126) & 0x0400:
    write_table(DLCFG_TYPE2)                                 # 26 entries, §4
    write_fdt_regs(0x84..0x9A, twelve zeros or a saved base)
write16(0x0124, 0x00FF)

# optional: OTP (§3) — safe to skip; if skipped and you want the vendor default DAC:
#   write16(0x0220, 0x0008)

# arm finger detection
write_fdt_regs(0x84..0x9A, fdt_down[])
write_table(DLCFG_TYPE0)                                     # 13 entries, §4
write16(0x0228, 0x0000)
cmd(0xC1)                                                    # IRQ now signals finger-down
```

---

## 11. Open questions (not resolvable from the binary alone)

1. **Why does an "ASUS milanF" package classify this die as milanG?** The switch is
   unambiguous (`0x180005b48`), and both milanG-only behaviours (`read16(0x0E)==0x0010`,
   `read16(0x126)&0x400`) hold on the live part, so I believe the milanG path is correct.
   But it is worth one hardware check: if the milanG 176×54 geometry produces a garbage image,
   try the milanF 108×88 geometry with the milanF tables in §4. *Confirmation: capture one raw
   frame and see whether 17956 or 14260 bytes gives a coherent image.* This is `CaptureSeq`'s call.
2. **Meaning of `0x0124 = 0x0500` vs `0x00FF`.** Written at every reset (`0x180005ac3`) and at
   every wake (`0x18000c439`) respectively, never read back for a decision. Live value is
   `0x0000`. Hypothesis: a clock/PLL or power-domain enable mask. *Confirm by writing `0x0500`
   and reading `0x0124` and `0x0126` back.*
3. **`register 0x0E == 0x0010` semantics.** Used only as the "awake" handshake
   (`0x18000c3e1`). Live value is already `0x0010` before any `0xC0`. Hypothesis: a status
   register whose bit 4 means "command engine idle". *Confirm by polling `0x0E` immediately
   after `0xC1` (capture armed) and seeing whether it clears.*
4. **`otp_rev` at `ops+0x234`** (values `0xA0`–`0xA4`, `0x18000a8e8`) is read but I found no
   write to it in `gfspi.dll`. It matches `b[1] = 0xa4` from the chip-id read exactly, so the
   most likely explanation is that the WDF device context is populated from the chip-id bytes by
   `EngineAdapter.dll` or by an INF/registry value. *Confirm by checking whether
   `EngineAdapter.dll` writes `+0x234`, or just hard-code `hv_dac_flag = 2` for `0xA4`.*
5. **`ctx+0x128 ∈ {0x10,0x13}`** selects the alternate `Milan_DlCfg` tables, but the only writes
   to that field in this DLL are `1` and `0`, so the alternates look dead. If a future firmware
   or a different SKU sets it, the alternates differ mainly in `0x0056` (`0x2A02` → `0x240C`),
   `0x007C` (`0x4401` → `0x4400`) and an extra `0x0032 = 0x0208`.
6. **The 32-byte OTP-from-file blob** read at `0x180006bd8` — I did not chase the exact file
   name/format for the OTP override path (`"using otp frome file!!!!!!"`, `0x18002ef20`); it is
   irrelevant to a Linux driver, which should just read the chip.
7. **`write16` count field.** The 7-byte frame hard-codes `0x0100` at `0x18000f37b`. Every
   config path in this binary is a loop of single-register writes, so nothing in the DLL proves
   the field is a register count. Do not attempt a burst write on this evidence.
