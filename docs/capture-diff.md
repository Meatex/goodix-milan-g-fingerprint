# Capture-configuration diff: `gfspi.dll` `Milan_ReadImage`/`Milan_ReadRawData` vs. our driver

Static analysis only. No hardware was accessed while producing this document. Every claim
cites an instruction address in `/tmp/gfspi.asm` (`objdump -d --no-show-raw-insn -M intel`
of `vendor/gfspi.dll`, image base `0x180000000`), a file offset in `vendor/gfspi.dll`, or a
`file:line` in this repo. Every prior document under `docs/` was re-verified rather than
trusted, per the re-grounding brief; where a prior document's claim is reused unchanged it
is cited, and every new claim below was independently re-derived against the disassembly in
this session, not copied.

Chip on this unit, confirmed by hardware measurement (context, not re-derived here):
chipid `0x002208a4` → sensorType 2 → Milan **G**, OTP crc8-valid, `otp[0x16]=0xDA`.

---

## 1. Complete trace: `Milan_ReadImage` (G, `0x18000bba0`) and `Milan_ReadRawData`
(G, `0x18000c000`), from an idle-but-awake chip through the burst read

This reproduces and re-verifies `docs/capture-sequence.md` §6.D/F and
`docs/capture-review.md` §2.D/F (both independently re-opened at every address below), and
adds the two upstream call paths (`wake()`'s internals, and the D0-entry "already enabled"
fast path) that neither prior document traced to their own instructions in full.

```
Milan_ReadImage  0x18000bba0                       (sensorType 2 / G only; F is 0x180009a88,
                                                      structurally simpler, see §1.4)
──────────────────────────────────────────────────────────────────────────────────────────
1. wake()  0x18000c39c                              call site 18000bbbc
   1a. for i in 0..5:                                18000c3b4-ee
         spi_cmd1(0xC0)                              18000c3be  (mov cl,0xc0; call 180005d94)
         Sleep(1)                                    18000c3cc
         if reg_read16(0x000E) == 0x0010: break      18000c3dc-e6
       (max 6 attempts; log "wake retry" on failure — not re-verified here, immaterial)
   1b. st = reg_read16(0x0126)                       18000c40d
   1c. if (st & 0x0400):                             18000c417-1c
         Milan_DlCfg(2)   [26 reg writes, table       18000c420 -> 0x18003f2d0, file 0x3e0d0
           0x18003f2d0, byte-verified in               (byte contents in §2 table T2 below)
           docs/capture-review.md §"Supporting facts"]
         write_fdt_thresholds(0x180040d68)           18000c42c -> 0x18000c764
           [12 reg writes 0x0084..0x009A; the SAME     confirmed identical to the down/up
            12-word calibration blob as the down       calibration blob by init-sequence.md
            (0x180040d80) and up (0x180040d98)          :385-386 (0x18000c334 copies one
            tables — see §4]                            12-word buffer into all three)
   1d. reg_write16(0x0124, 0x00FF)                   18000c439   (blanket IRQ clear)
   1e. ctx->state (+0x14c) = 0x10                    18000c445

2. Milan_DlCfg(5)  0x18000b410 (type=5)               call site 18000bbc8
   writes 10 registers, ONE write16 per register,     table 0x18003f1f0, file offset 0x3dff0,
   in this exact order (byte-verified §2):             byte-verified in capture-review.md §2
       0x012A = 0x0008
       0x005C = 0x0080
       0x0052 = 0x0008
       0x0054 = 0x0100
       0x0066 = 0x0200
       0x007C = 0x4401
       0x0228 = 0x0000
       0x0070 = 0x0001        <- on-chip scrambler ENABLE (see §5)
       0x0072 = 0x5678        <- scrambler key, low 16 bits
       0x0074 = 0x1234        <- scrambler key, high 16 bits (key = 0x12345678)

3. reg_write16(0x0066, 0x0200)                       18000bbd7   (duplicate of the table's
                                                                   own 0x0066 write, immediately
                                                                   re-asserted — no other register
                                                                   is ever re-asserted this way)

4. if ([0x180040d4a] != 0):                          18000bbdc   OTP-derived gain, computed once
     reg_write16(0x005C, [0x180040d4a])              18000bbed   at Milan_CheckSensor (§3)
   [OVERRIDES the table's 0x0080 with the per-part
    calibrated gain — 0x00E0 on THIS unit, since
    otp[0x16]=0xDA gives gain=((0xD)+1)<<4=0x00E0]

5. spi_cmd1(0xC2)          — START CAPTURE           18000bbf4
6. ctx->state (+0x14c) = 4                            18000bc05
7. Sleep(1)                                           18000bc0f
8. reg_write16(0x0054, 0x0110)  — FIRE                18000bc1f
9. WaitForSingleObject(img_event, 2000ms)             18000bc30
   -> WAIT_TIMEOUT (0x102): return -1                 18000bc36-3d
10. memcpy(dst, [0x180040d58], 19008)                 18000bc62  (copies the buffer the DPC
                                                                   below already filled)

────────────── interrupt fires (0x0126 & 0x7FF == 0x0008), DPC runs Milan_ReadRawData ──────

11. img16 = malloc(19008)                             18000c031
12. raw   = malloc(17956)                             18000c057
13. reg_read(0xAAAA, 17956, raw)   — ONE burst        18000c0b4
14. frame_crc_check(raw, 0, sensorType=2)             18000c104 -> 0x1800016a0
    payload = 17952; CRC-32/MPEG-2, poly 0x04C11DB7,
    init 0xFFFFFFFF, no final xor, trailer stored as
    two big-endian 16-bit halves (low half first)
    -> fail: log + return -1, no retry, no re-read    18000c11d-20, 18000c280, 18000c29e
15. if ([0x18003f3e8] == 1):        <- G-only gate,   18000c144
      key = (read16(0x0074)<<16)                       18000c158/168
          | read16(0x0072)
      lfsr_xor(key, raw, raw, 8976)  in place,         18000c1c5 -> 0x18000707c/0x1800070d0
        16-bit words, SAME array index in and out       (position-preserving XOR stream
        (rdx==r8==raw; no permutation of indices)        cipher — see §5)
16. unpack12(raw, img16, 17956, H=176, arg5=1,         18000c202 -> 0x18000a9fc
        arg6=0, arg7=ctx+0x230 /* hv_dac_flag */)
    row_stride=102, keep first 82 B/line, drop 20 B;
    6B->4px / 4B-tail->2px (see docs/capture-sequence
    .md §4.2, re-confirmed byte-for-byte in
    capture-review.md §3, not re-derived again here).
    arg7 (hv_dac_flag, ctx+0x230, derived from a           18000a8e6-914 (derivation),
    silicon-revision byte at ctx+0x234, values             18000abbc+ (only consumer)
    0xA0/0xA1->0, 0xA2->1, 0xA3/0xA4->2) is ONLY
    consumed by the OTHER unpack branch (arg6!=0,
    164-byte rows) — the G image call always passes
    arg6=0 (18000c1f9), so hv_dac_flag has NO effect
    on this path. **hv_dac_flag conditionality is
    real but dead for 176x54 image capture.**
17. transpose: out[x*176+y] = img16[y*54+x]           18000c231-5c
18. SetEvent(img_event)                               18000c278
19. free(raw); free(img16)                            18000c2a4/ac
```

### 1.1 What is genuinely conditional on sensorType / OTP / hv_dac_flag

| conditional on | where | effect on the G 176x54 image path |
|---|---|---|
| sensorType (chipid>>8) | `device_enable` `180005b32/3d/48` picks F/E/G open function | on this unit, fixed at G (sensorType 2) for the life of the process; not re-evaluated per capture |
| sensorType, inside `frame_crc_check` | `1800016c8`-`1800016d0` | selects payload length (14256 F / 17952 E,G); fixed for G |
| OTP byte `otp[0x16]`/`otp[0x17]` (checksum `t+otp[0x17]==0xFF`) | `Milan_CheckSensor` `18000b1ef`-`fd` | gates whether `gain` (`[0x180040d4a]`) and `fdtth` (`[0x180040d4c]`) are non-zero; on this unit the checksum holds (context: OTP crc8-valid) so gain=0x00E0, fdtth=0x39 are both non-zero and DO override step 4 above and the FDT-arm high byte (not part of the image path) |
| `hv_dac_flag` (ctx+0x230, from OTP-rev byte ctx+0x234) | `18000a8e6`-`914` | **dead for G image capture** — only read by the 164-byte-row unpack variant, never reached (arg6 always 0 at `18000c1f9`) |

### 1.2 Milan F, for completeness (not our chip, structurally simpler, no re-derivation
beyond what `docs/capture-sequence.md` §6b already established): F's `wake()`
(`0x180009f38`) has no `0x000E` poll and no `0x0126&0x0400` recalibration branch at all;
F's image table (`0x18003f070`, 4 entries: `005C=0080 0120=0408 0052=0008 0050=0501`)
never touches `0x0070`, so F's descrambler gate `[0x180040d10]` — checked once at
`180009c6d` — is provably dead (BSS, never written anywhere in `.text`,
`docs/capture-review.md` §4.5, re-confirmed by grep here: zero write sites to
`0x180040d10`).

### 1.3 The "already enabled" fast path — new to this report

Neither `docs/capture-sequence.md` nor `docs/capture-review.md` traced what happens when the
chip is re-powered from an OS-driven idle suspend rather than opened cold. It matters because
the vendor's `.inf` enables exactly that:

```
vendor/gfspi.inf:75-78
  DeviceIdleEnabled=1, UserSetDeviceIdleEnabled=1, DefaultIdleState=1, DefaultIdleTimeout=5000
```

i.e. the vendor device selectively suspends (WDF D0→D3, then D3→D0 on the next access) after
**5 seconds** of inactivity — plausible between an enrollment prompt and the user's finger
landing. The D0-entry callback is `gfspiEvtDeviceD0Entry` (name/file decoded from its own log
site: `0x18002e5a0`="gfspiEvtDeviceD0Entry", `0x18002e290`="Device.c", function body
`0x180003b60`-`180003cf0`):

```
gfspiEvtDeviceD0Entry  0x180003b60
  if (![rdi+0x15ba8]):                    180003c33-36   <- "device_enable already run" sticky flag
      rcx = ctx; call device_enable(rcx)  180003c8c/8f -> 0x180005a2c  (RST pulse + 6x chipid read)
      spi_cmd1(0xC8)                      180003ca4-a6   (enter sleep, immediately after enable)
  else:                                                    <- FAST PATH, every subsequent D0-entry
      Sleep(10)                           180003c3d-42
      reg_write16(0x0124, 0x0500)         180003c48-52
      reg_write16(0x0204, 0x0000)         180003c57-60
      dispatch(0x0D); dispatch(0x08); dispatch(0x0B)   180003c69-85 -> 0x1800059c0
        (0x1800059c0 forwards to a per-sensorType function-pointer table via 0x18000c898
         when the code isn't 5 — a mode/power-state dispatch, not a direct register write;
         not traced further here, out of scope for image-capture registers)
```

**`device_enable()` (the physical RST-line pulse plus the up-to-6-attempt chip-id read) runs
at most ONCE for the life of a `gfspi.dll` device object.** Every later power-up — including
every idle/wake cycle the 5-second selective-suspend timeout produces during normal use —
takes the fast path: a 10 ms sleep and two register writes, no GPIO toggle, no chip-id
re-read. This is a new finding: it was not previously documented, is proven by a
single-call-site grep (`call 0x180005a2c` occurs exactly once in the whole binary, at
`180003c8f`, inside this function), and is diffed against our driver in §6.

---

## 2. Register-level diff table

Columns: vendor value during `Milan_ReadImage`/`Milan_ReadRawData` (G), our value/action in
`libfprint/libfprint/drivers/goodixspi.c` + `.h`, verdict.

| addr | vendor writes | vendor evidence | we write | our evidence | verdict |
|---|---|---|---|---|---|
| `0x000E` | poll (read) until `0x0010`, max 6× `0xC0` | `18000c3dc`-`ee` | poll until `0x0010`, max 6, `GOODIXSPI_WAKE_MAX_ATTEMPTS` | `goodixspi.c` `GX_CAP_WAKE_READ_0E`/`WAKE_CHECK_0E` (~l.779-800) | **match**, but only run ONCE per capture_ssm (see §6), not re-run right before the trigger |
| `0x0126` | read, test `&0x0400` | `18000c40d`/`417` | read, test `GOODIXSPI_IRQ_RECALIBRATE` | `goodixspi.c` `GX_CAP_WAKE_READ_0126`/`CHECK_0126` (~l.802-818) | **match**, same caveat |
| `0x0124` | write `0x00FF` (blanket clear, wake) | `18000c439` | write `0x00FF` | `GX_CAP_WAKE_CLEAR_IRQ` (~l.826-828) | match |
| `0x0500`→`0x0124` | write `0x0500` (D0-entry fast path only) | `180003c48`-`52` | write `0x0500` | `GX_CAP_WRITE_ENABLE_0124` (~l.716-718) | present, but on the WRONG cadence — see §6 |
| `0x0204` | write `0x0000` (D0-entry fast path only) | `180003c57`-`60` | write `0x0000` | `GX_CAP_WRITE_ENABLE_0204` (~l.720-722) | present, wrong cadence — see §6 |
| **`0x012A`** | `0x0008` | table, `18000b4c1`-loop | `0x0008` | `goodixspi_mode5_table[0]` | **match** |
| **`0x005C`** | `0x0080` (table), then **overridden to OTP gain (0x00E0 on this unit)** | table + `18000bbdc`-`ed` | `0x0080` **only**, never overridden | `goodixspi_mode5_table[1]`; no OTP read anywhere in `goodixspi.c` (confirmed by grep for `otp`/`OTP`/`0x5[cC]`, only hit is the header comment at l.28-33) | **DIFFERS** — see ranking §7.4 |
| **`0x0052`** | `0x0008` | table | `0x0008` | `goodixspi_mode5_table[2]` | match in value; role unresolved either way (§3) |
| **`0x0054`** | `0x0100` (table) then `0x0110` (fire) | table + `18000bc1f` | `0x0100` then `0x0110` | `goodixspi_mode5_table[3]`; `GX_CAP_TRIGGER_FIRE` (~l.1059-1062) | match |
| **`0x0066`** | `0x0200` (table), then re-written `0x0200` again | table + `18000bbd7` | `0x0200` (table), then re-written `0x0200` again | `goodixspi_mode5_table[4]`; `GX_CAP_ARM_0066` (~l.1042-1044) | match, including the duplicate write |
| **`0x007C`** | `0x4401` | table | `0x4401` | `goodixspi_mode5_table[5]` | match |
| **`0x0228`** | `0x0000` | table | `0x0000` | `goodixspi_mode5_table[6]` | match |
| **`0x0070`** | `0x0001` (scrambler ON) | table | **`0x0000`** (forced off at write time) | `goodixspi_wrtable_handler` `force_scramble_off` (~l.259-260); `GX_CAP_ARM_TABLE` calls `goodixspi_wrtable_new(..., TRUE)` (~l.1037-1038) | **DIFFERS** — see §5, §7.1 |
| **`0x0072`,`0x0074`** | `0x5678`,`0x1234` (key, unused if `0x0070=0`) | table | `0x5678`,`0x1234` written verbatim (harmless, chip ignores them with scrambler off) | `goodixspi_mode5_table[8,9]` | value-identical, functionally inert on our side |
| `0xAAAA` | burst-read 17956 B, single CS assertion | `18000c0b4` | burst-read 17956 B, single transfer | `GX_CAP_READ_FRAME` (~l.1111-1114), `GOODIXSPI_FRAME_LEN` | match |
| descramble | LFSR XOR, key `0x12345678`, gated on `[0x18003f3e8]==1` | `18000c144`-`1c5` | **not applied** (consistent with `0x0070` forced to 0 — see §5) | no LFSR/XOR code exists in `goodixspi.c`, confirmed by the same grep as above | consistent given (a), but see §5 for what this means for content |
| `0x0084`..`0x009A` (12 regs) | rewritten from `0x180040d68` inside the `0x126&0x400` recal branch, in addition to the 26-entry `DlCfg(2)` table's own `0x0084`-`0x0096` values | `18000c41e`-`2c` | **not** rewritten inside the equivalent `GX_CAP_WAKE_WRITE_DLCFG2` state | `goodixspi.c` ~l.820-828 (no threshold-write call there) | differs in *timing* only — see §7.5, verified inconsequential to image content (these registers are FDT-only, never read by the mode-5 table or the image unpack path) |
| RST GPIO pulse + chip-id read | **at most once per device lifetime** (§1.3) | `180003c8f` single call site | **every single capture attempt** (every `AWAIT_FINGER_ON`) | `GX_CAP_RESET_SET1`/`SET0`/`SET1B`/`READ_CHIPID`/`CHECK_CHIPID`, entered fresh at `goodixspi_change_state` l.1460-1461 every time | **DIFFERS**, new finding — see §6, §7.2 |

Registers we write that the vendor's `Milan_ReadImage`/`Milan_ReadRawData` never touches:
**none found.** Every register in `goodixspi_mode5_table` has a 1:1 byte-exact counterpart
in the vendor's `0x18003f1f0` table (verified independently again by `od` in this session,
matches `docs/capture-review.md`'s prior byte dump). `0x0500`/`0x0124` and `0x0204` are
vendor registers too (D0-entry fast path, §1.3) — not invented, just applied at a different
point in the sequence than the vendor uses them.

---

## 3. Registers `0x0052`, `0x0056`, `0x0058`, `0x0066`, `0x007C`, `0x0228`

Method: `0x0052` and the other table-only entries are written exclusively through the
generic `Milan_DlCfg` loop (`18000b543`-`18000b55b`), which loads `{addr,val}` pairs out of
a `.data` array and calls the same `reg_write16` for every entry — so a register that is
**only** ever a table entry produces no distinctive `mov ecx,0x52`-style immediate anywhere
in `.text`. Absence of such a standalone site is itself informative: it means the register is
never read back, never conditionally rewritten, and never branched on by the host driver.

| addr | appears in (mode tables) | standalone (non-table) use sites | conclusion |
|---|---|---|---|
| **`0x0052`** | G mode 5 (image) only: `0x0008`. **Not** in mode 0/1/2/3/4/6/7. | **none** — no `mov e?cx,0x52` immediate anywhere in `/tmp/gfspi.asm` | **Role not established.** Write-only, image-capture-specific (only table that touches it), single constant value `0x0008` on every observed build. Flagged as unresolved rather than guessed, matching `docs/image-pipeline.md`:336's independent conclusion. |
| **`0x0056`** | G mode 0 (FDT-down) `0x2A02`, mode 1 (FDT-up) `0x2A02`, F mode 0/1 `0x2808`; a structurally-identical inline milanE FDT config block (`0x18000822e`, value `0x240C`). **Not** in G mode 5 (image) or mode 6 (nav). | Only ever written through the generic table loop or the one inline milanE block — no read site found. | Part of the same analog front-end bank as `0x0058`/`0x0082` (gain/threshold), used **only** while arming finger-detect, never during an actual image trigger. Exact function (AFE bias? comparator trim?) not determinable from the binary; **not part of the image-capture register set**, so it cannot explain the minutiae/reliability problem regardless of its role. |
| **`0x0058`** | Same tables as `0x0056` (G mode 0/1 `0x0005`, milanE inline block `0x0005`). **Not** in G mode 5 or 6. | none | Same conclusion as `0x0056`: FDT-arm-only, out of scope for image quality. |
| **`0x0066`** | Present with the identical value `0x0200` in **every** active-mode table observed: G mode 0, mode 1, mode 5 (image), mode 6 (nav). | Explicit standalone writes at `180008259` (milanE FDT), `1800083da` (milanE image, `0x0200`), `18000b885` (G table-loop internals — not a distinct use), and the capture-specific re-assert at `18000bbd7`. | Read as a generic "sensor active / scanning enabled" bit that every mode needs and the image-capture path additionally re-asserts once, defensively, immediately before the trigger (step 3, §1). Not capture-specific by itself. |
| **`0x007C`** | `0x4401` in G mode 0, mode 1, mode 5 (image), mode 6 (nav); **`0x4400`** (bit 0 clear) in the pre-baseline-measurement inline block (`0x18000b7dc` family, our `goodixspi_fdt_base_cfg_table`); **absent** from G mode 2 (calibration/idle table, `0x18003f2d0`) — that table leaves whatever value was already there. | none beyond table writes | Low bit (`0x0001`) reads as an "armed/scanning" enable that's set for every mode that actually samples pixels (FDT threshold sampling, image capture, nav) and cleared only for the one-shot baseline measurement before FDT thresholds are known. Exact meaning of the fixed `0x4400` upper bits not determinable. |
| **`0x0228`** | `0x0000` in G mode 5 (image) and mode 6 (nav) tables; **also** written standalone as `0x0000` immediately before every `spi_cmd1(0xC1)` FDT-arm, in F, E and G alike (`180008a80`, `180008b18`, `18000a11b`, `18000a221`, `18000c5ef`, `18000c73b` — six sites, one per F/G-down/G-up/E-down/E-up). One further site, `18002540e`, calls a *different* helper (`0x18001d58c`, not `reg_write16`/`reg_read16`) with `ecx=0x228` — that is a different subsystem reusing the numeric literal `0x228` as an ordinary parameter, not a chip-register access; excluded. | Never read back anywhere. | Cleared immediately before every arm/trigger command across all three sensor families and both FDT directions — reads as a latched finger/frame-event counter or edge flag that must be zeroed before issuing the next `0xC1`/(image table's own clear before `0xC2`). Exact bit semantics not determinable, but the "clear-before-arm" pattern is unambiguous and, per the diff table in §2, identically reproduced by our driver. |

---

## 4. Per-capture calibration, warm-up frames, repeats, averaging, integration time

**No repeated capture, no discarded/warm-up frame, no averaging, anywhere in the G image
path.** `Milan_ReadImage` issues exactly one `spi_cmd1(0xC2)` + one `0x0054=0x0110` fire per
call (§1, steps 5-8), and `Milan_ReadRawData` performs exactly one `0xAAAA` burst read per
frame-ready interrupt (§1, step 13) with **no retry on CRC failure** (`18000c29e`, confirmed
again in this session — `frame_crc_check` failing just logs and returns `-1`; there is no
loop back to step 5). This matches `docs/image-pipeline.md`:364-366's independent finding
("no averaging-pass-count or accumulation register exists... consistent with a single burst
read per trigger") and `docs/capture-review.md`'s open-item G3 (no retry, no re-read),
re-verified here rather than assumed.

What *does* happen once per **wake**, not once per frame, is the conditional
`Milan_DlCfg(2)` + FDT-threshold rewrite (§1, step 1c) — this is chip-requested
recalibration (analog trim registers, gated on live status bit `0x126&0x0400`), not a
discarded image frame; no pixel data is read or thrown away during it.

**Integration time / averaging are not separately configurable registers that this analysis
found.** `0x005C` is confirmed by hardware sweep (context) to behave as a *gain* control
(linear modulation scaling, 11.5→121); no distinct "integration time" or "frame count"
register exists in the G mode-5 table, and `docs/image-pipeline.md`:364-366 independently
confirms no accumulation register is read/written anywhere on the `Milan_ReadRawData` path.
If integration time is adjustable at all, it is folded into `0x005C` alongside gain, or it is
fixed in analog hardware; the binary gives no register that isolates it.

The one *background* frame concept — `Milan_update_allbase` (`0x18000dc38`) and
`Milan_checkbase_isok` (`0x18000d7e4`) — captures single frames via the same `Milan_ReadImage`
(re-confirmed here at `18000de46`/`18000e196`, matching `docs/image-pipeline.md` §5.2/5.3) and
**replaces** the stored base wholesale (`memcpy`, `18000e08f`-`d1`) when a frame classifies as
clean background; it never blends or averages multiple frames together
(`docs/image-pipeline.md`:283-285, re-confirmed: only `memcpy`, no per-pixel arithmetic
anywhere in that function). This buffer is a read-only classifier input, not part of the
delivered image (`docs/image-pipeline.md` §0, independently re-confirmed and not
re-litigated here).

---

## 5. The scrambler question, settled as far as the binaries allow

**Register roles (established):**
* `0x0070` — on-chip scrambler enable, single bit observed (`0`/`1`). Written `0x0001` by
  the G *image* table (`0x18003f1f0`) and the G *calibration* table (`0x18003f2d0`, value
  `0x0000`), but **`0x0000`** by the G *nav-image* table (`0x18003f218` — freshly re-dumped
  this session: `od -A x -t x1 -j 0x3e018 -N 48 vendor/gfspi.dll` → bytes `70 00 00 00` at
  offset `0x3e03c` (the 10th of 12 `{addr,val}` entries, each 4 bytes, starting at
  `0x3e018`), i.e. `0x0070=0x0000`, confirmed byte-exact) despite that table writing
  the identical key registers `0x0072=0x5678`/`0x0074=0x1234` right after it. **New finding:**
  scrambling correlates with capture *purpose* (full 176×54 fingerprint image, whether the
  frame is later classified as a finger or as clean background — both go through the same
  scrambled `Milan_ReadImage`, `docs/image-pipeline.md` §5.2-5.3) and not with finger
  presence, sensor state, or geometry alone, since the same-geometry-class nav path
  explicitly turns it off.
* `0x0072`,`0x0074` — 32-bit key, low half at `0x0072`, high half at `0x0074`
  (`18000c158`/`168`/`18f`-`92`: `key = (read16(0x0074)<<16) | read16(0x0072)`), value
  `0x12345678` for the image table.

**What the descramble does to pixel data (re-verified against the actual instructions at
`0x18000707c`/`0x1800070d0`, not re-quoted from a prior doc's prose):** an in-place,
same-index, 16-bit-word XOR stream cipher. `dst[i] = src[i] XOR lfsr_step()`, `i` running
over all `(17956-4)/2 = 8976` words of the raw wire payload, `dst==src==raw` — there is
**no index permutation, no row/column reordering, no cross-word mixing**. The LFSR state is
seeded once from the 32-bit key and stepped once per word (`1800070b8`-onward reloads state
from the same global `0x18003ee64` between calls, i.e. deterministic and stateless across
frames). This is a pure decoding/encoding transform applied to whatever bytes the sensor put
on the wire; nothing in the descramble code inspects or depends on pixel values, row
boundaries, or the CRC.

**Can turning the scrambler off at the chip change image CONTENT, not just its encoding?**
This is where static analysis of `gfspi.dll` (and `EngineAdapter.dll`, which never touches
`0x0070`/`0x0072`/`0x0074` at all — those addresses do not appear in `/tmp/engine.asm`)
**reaches a hard limit that must be stated plainly rather than guessed past:**

* The vendor **never issues a real G fingerprint capture with the scrambler disabled.** The
  only G table that captures a full 176×54 frame *and* leaves `0x0070=0` is the nav table,
  which is a different capture mode (`0x0062=0x0438`, `0x0064=0x0010` — parameters absent
  from the image table entirely, `docs/capture-sequence.md`:174). So the exact combination
  our driver runs on real hardware — mode-5 image-capture register set, `0x0070` forced to
  `0` — **is a combination the vendor binary never exercises**, and its on-chip behavior is
  therefore not observable in either DLL by construction, not merely by omission.
* Register `0x0070` is a control input to an ASIC whose internal implementation (readout
  multiplexer order, ADC timing, any interaction between the "scramble" bit and analog
  scan-out) is not present in either host binary. The host-side code proves only that the
  *host's own* descrambling step is a value cipher (above); it cannot prove — or disprove —
  that the *chip's* internal scan sequencing is identical between `0x0070=0` and `0x0070=1`
  during acquisition itself (e.g., whether the scramble bit also reorders which column is
  read out on which SPI byte, which the host would silently absorb correctly as long as it
  also descrambles, but which would visibly change pixel *positions*, not just visibly
  "look encrypted," if the host does not descramble).
* Weak circumstantial evidence points toward "encoding only": the bit is toggled per-*mode*
  regardless of finger presence (background frames get scrambled exactly like finger frames,
  §above), the key is a fixed constant rather than derived from anything frame-specific, and
  the transform the host applies is a plain same-position XOR — all consistent with a
  transport-obfuscation feature (keeping raw fingerprint bytes off the wire in the clear,
  plausible for WBF/BioAPI certification) layered on top of otherwise-unchanged acquisition.
  This is circumstantial, not proof.

**Explicit unknown:** whether `0x0070=0` changes the CONTENT of the frame the ASIC produces
(as opposed to only whether the host needs to XOR-undo it) **cannot be determined from
`gfspi.dll` or `EngineAdapter.dll`.** The only way to settle it is the experiment already
named in `docs/capture-review.md` open item 2 and repeated here because it is still untried
and is the highest-value remaining experiment in this whole investigation: capture one frame
with the mode-5 table exactly as the vendor writes it (`0x0070=0x0001`, `0x0072=0x5678`,
`0x0074=0x1234`, i.e. **do not** force-zero `0x0070`), apply the confirmed LFSR
(`0x18000707c`/`0x1800070d0`, key `0x12345678`, same-index word XOR) on the host, and compare
minutiae count/reliability against the current all-zeros-scrambler capture. If the two are
statistically indistinguishable, `0x0070` is conclusively encoding-only. If they differ, the
chip's own scan changes with the bit and this driver has been reconstructing every frame
incorrectly (unpacking bytes the ASIC produced under a different-from-assumed acquisition
mode) since the scrambler question was first raised.

---

## 6. The two new sequencing gaps (not previously documented)

### 6.1 `wake()` is not re-issued immediately before the trigger

Vendor: `Milan_ReadImage`'s *first* action, every single time it is called (including from
the interrupt-driven worker after a finger has already landed — `device_data_analyze` state
9 → `Milan_ReadImg` → `Milan_ReadImage`, `docs/capture-sequence.md` §6.C), is the full
`wake()` from §1 step 1: up to 6× `0xC0`/poll `0x000E`, then re-check `0x0126&0x0400` and
redo the recalibration table if the chip has flagged it since the last wake.

Ours: the `GX_CAP_WAKE_*` states run exactly once per `capture_ssm`, **before** the
open-ended `GX_CAP_FDT_WAIT_DOWN` (no timeout — `goodixspi.c` l.949-955, "the user may take
an arbitrary amount of time to place a finger"). `GX_CAP_FDT_DOWN_DECIDE` jumps straight to
`GX_CAP_ARM_TABLE` (l.999) on a confirmed finger-down; there is no state between finger
detection and the mode-5 table write that repeats the `0x0126` recheck.

Effect on the *registers written* is most likely nil in the common case, because our
`WAKE_WRITE_DLCFG2` already writes the full 26-entry recal table (including `0x0050=0x0501`,
matched entry-for-entry against the vendor's `0x18003f2d0` — see `goodixspi.h`:192-200)
whenever the bit is set at session start, and it is confirmed set at rest on this unit
(context; live `0x0126=0x0400`). The gap is a **timing** window: if the chip re-raises the
recalibration flag while the driver is parked waiting for a finger (a wait that is explicitly
unbounded), the vendor would catch and reapply it immediately before the capture that
matters; ours would not learn about it until the *next* activation. Whether this ever
actually happens (i.e. whether `0x0126&0x0400` reasserts itself spontaneously after the
initial post-reset clear) is a hardware fact this analysis cannot establish.

### 6.2 A full GPIO reset + chip-id re-read runs on every capture attempt; the vendor runs it at most once

From §1.3: the vendor's `device_enable()` (RST-line pulse, up to 6× chip-id read) is gated
by a sticky "already enabled" flag and provably executes **once** per device object
(`call 0x180005a2c` has exactly one call site in the whole binary, `180003c8f`, guarded by
`cmp BYTE PTR [rdi+0x15ba8],0x1` at `180003c2f`-`36`). Every subsequent power transition —
and the vendor `.inf` enables a 5-second selective-suspend idle timeout
(`vendor/gfspi.inf`:75-78) that makes such transitions routine during normal use — takes a
fast path with **no GPIO toggle and no chip-id read**: `Sleep(10)` +
`write16(0x0124,0x0500)` + `write16(0x0204,0x0000)` + three mode-dispatch calls.

Ours: every `AWAIT_FINGER_ON` (i.e. every enrollment stage, every verification attempt)
starts a brand-new `capture_ssm` at `GX_CAP_RESET_SET1`, which toggles the physical reset
GPIO (`GOODIXSPI_RESET_LINE`, `goodixspi.h`:42) through a full 1/0/1 pulse plus a 10 ms
settle, then re-reads and re-verifies the chip id (`GX_CAP_READ_CHIPID`/`CHECK_CHIPID`)
before ever reaching `GX_CAP_WAKE_CMD_C0`. The driver's own comment at `goodixspi.c`:1384-1387
("device_enable + wake are re-run for every frame, matching Milan_ReadImage... which calls
wake() per capture") **is not accurate**: `Milan_ReadImage` calls `wake()` per capture, yes —
but `device_enable` (the RST pulse) is a *different*, one-time-only function in the vendor
binary, never called from `Milan_ReadImage`, `Milan_SetWaitFingerDown`, or anywhere in the
per-frame path traced in §1. Re-running it every attempt is something our driver does that
the vendor driver structurally cannot do (the sticky flag makes a second `device_enable()`
call unreachable for the life of the device object).

Whether a full electrical reset before every frame leaves the ASIC's internal analog state
(bias settling, any self-calibrating DAC, charge on the comparator inputs) different from the
vendor's continuously-powered-with-lightweight-wake operation is, again, a hardware question
neither `gfspi.dll` nor `EngineAdapter.dll` can answer — there is no "config blob" beyond the
`write16` tables already accounted for (`docs/init-sequence.md`:330: "There is no bulk
'download config' blob. Everything is `write16` loops over these arrays," independently
re-confirmed by the single-call-site grep for `device_enable` above), so every *register*
the vendor sets is also set by our reset-then-wake-then-arm sequence, in a superset of the
vendor's writes. The divergence is purely behavioral cadence, not a missing register.

---

## 7. Ranked list: everything the vendor does during capture that we do not (or do
differently), by likely effect on image quality

1. **On-chip scrambler forced off (`0x0070=0x0000` vs. vendor's `0x0001`), host LFSR
   descramble never applied.** Established difference (§2, §5). Effect on pixel *content* is
   genuinely **unknown** — the vendor never captures a real G image with the scrambler off,
   so neither binary can settle whether the bit is acquisition-affecting or purely an
   encoding cipher. This is the single highest-value untried experiment (§5, closing
   paragraph): try the vendor's exact register set (`0x0070=1`, key `0x12345678`) plus the
   confirmed host-side LFSR, and compare minutiae/reliability against the current capture.

2. **Full GPIO reset + chip-id re-read on every capture attempt, vs. the vendor's at-most-once
   `device_enable()`.** New finding (§1.3, §6.2). Every register the vendor sets is still set
   by our longer sequence, so this is not a missing-register gap — but it is the most
   invasive behavioral difference found (repeated electrical reset vs. a single power-up plus
   lightweight D0-entry wakes), and its effect on any non-register-driven analog settling is
   outside what static analysis can confirm or rule out.

3. **`wake()`'s `0xC0`/`0x000E`/`0x126&0x0400` recheck not re-run immediately before the
   trigger**, only once before an unbounded finger-wait. New finding (§6.1). Functionally
   likely inert in the common case (our driver already applies the full recal table at
   session start, and the live part is confirmed to need it at rest), with a residual,
   unquantifiable timing risk if the chip re-flags recalibration mid-wait.

4. **`0x005C` OTP-derived gain override (0x00E0 on this unit) never applied; we always use
   the table default `0x0080`.** Established difference (§1 step 4, §2). Already
   **empirically ruled out** as the cause of the minutiae/reliability shortfall by the
   existing hardware sweep of `0x005C` (context: modulation scales 11.5→121 across the gain
   range without improving minutiae) — included here for completeness of the diff, ranked
   last because it is the one item with direct contradicting hardware evidence rather than
   an open question.

Not ranked (no divergence, or out of scope for image content): `0x0052`'s unresolved role
(§3, both drivers write the same `0x0008`); the FDT-threshold rewrite inside the recal branch
(§2 table, §7 note — verified inconsequential, those registers are never read by the image
path); `hv_dac_flag` (§1.1 — confirmed dead code for 176×54 image capture); the host-only
`GX_CAP_DRAIN_STALE_IRQ`/`FDT_DOWN_DRAIN` GPIO-queue drains (no SPI register access, per
`goodixspi.c`:417-421).
