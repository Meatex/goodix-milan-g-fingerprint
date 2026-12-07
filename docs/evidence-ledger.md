# Evidence ledger — Goodix Milan-G bring-up and matching failure

Re-grounding pass over every document in `docs/`, every non-obvious constant/table/comment
in `libfprint/libfprint/drivers/goodixspi.{c,h}`, the probe scripts and tool sources they
depend on, and `git log`/`git show` for claims that turned out to be encoded only in commit
history. Every existing doc was treated as a claim to re-verify, not as fact; several rows
below overturn or narrow claims that earlier reports stated with more confidence than the
evidence supports.

Status legend: **CONFIRMED-HW** (measured on this hardware, measurement named) /
**CONFIRMED-BIN** (re-checked personally against the disassembly, address cited) /
**ASSUMED** (believed, never verified, verification path stated) / **CONTRADICTED**
(evidence weighs against it, contradicting evidence given).

---

## 1. Transport / wire framing (`docs/protocol-audit.md`)

This layer is the most solid part of the whole reverse-engineering effort — re-checked
against `/tmp/gfspi.asm` and found accurate.

| Claim | Asserted in | Status | Evidence |
|---|---|---|---|
| Read = two CS assertions (`F0 addr` then `F1`+burst); write16 = one 7-byte `F0` frame; command = bare 1-byte frame; no bulk-write frame exists anywhere in `gfspi.dll` | protocol-audit.md §0-§8 | CONFIRMED-BIN | `0x18000f204`/`0x18000f320`/`0x18000f2e4`, re-read personally; only 3 callers of `0x18000ed10` (len 3/1/7) and 1 caller of `0x18000eedc`, confirmed by the caller enumeration in §8 |
| Bytes 3-4 of the write16 frame (`00 01`) are a big-endian **register count** | protocol-audit.md §5 (H1) marked **UNPROVEN** by its own author | ASSUMED | Single hard-coded `mov WORD [rbx+0x3],0x100` at `0x18000f37b`, never parameterised, no second sample anywhere in the image. Our driver's own 161-call-site inventory (docs/init-sequence.md §4, capture-review.md) never contradicts or confirms this because every real write in the binary writes exactly one register. **Do not build a multi-register write on this assumption** — protocol-audit.md's own minimal-confirmation experiment (write two scratch regs with `count=2`, read back) has never been run |
| SPB `IOCTL_SPB_EXECUTE_SEQUENCE` (`0x41808`) keeps CS asserted across the `F1`+burst pair | protocol-audit.md §2 | CONFIRMED-BIN, with an external dependency | The IOCTL semantics themselves are Microsoft SPB documentation, not something visible in the DLL (protocol-audit.md says this explicitly at its closing line). The single-CS *behavior* is CONFIRMED-HW independently: our own 17956-byte burst reads succeed and pass CRC, which requires the host `spidev` `bufsiz>=17956` single-ioctl path to actually hold CS — this is a de facto confirmation via working captures, not a re-read of Windows internals |

---

## 2. Chip ID, geometry table, dispatch

| Claim | Asserted in | Status | Evidence |
|---|---|---|---|
| `chipid=(b2<<24)|(b3<<16)|(b0<<8)|b1`; `chipid>>8==0x2208` → sensorType 2 (milanG) | init-sequence.md §1, capture-sequence.md §1, geometry-check.md §2 | CONFIRMED-BIN + CONFIRMED-HW | Folding re-derived at `0x180005b04`-`b29` (capture-review.md §1.1); live chip read `08 a4 00 22` measured on hardware (chipid 0x002208A4, matches task framing) |
| Geometry table row 2 = width 176, height 54, nav 16x54, frame_len 17956 | init-sequence.md §1, capture-sequence.md §1, geometry-check.md §1 | CONFIRMED-BIN | Raw bytes re-dumped independently in geometry-check.md §1 (`od -A x -t x1 -j 0x2e0d0`): `b0 00 36 00 10 00 36 00 24 46 00 00` = 176/54/16/54/17956, cross-checked against `GxG_MilanOpen` field stores at `0x18000a8b7`-`ee` |
| Buffer allocations (19008 B image, 1728 B nav) imply 9504 = 176×54 pixels | geometry-check.md §3 | CONFIRMED-BIN | `0x18000a95a`-`70` (`54*176*2=19008`), `0x18000a985`-`9b` (`54*16*2=1728`), both re-read |
| "500 DPI" for this sensor | *(not present in any doc, and correctly absent)* | CONTRADICTED (already established, re-confirmed here) | geometry-check.md §5: `strings -a` over `gfspi.dll`, `gfspi.inf`, `item.txt` contains no `dpi`/`resolution`/`pixel pitch`/`mm` string anywhere; the geometry table's 5 fields (width/height/nav_w/nav_h/frame_len) leave no room for a 6th dpi field. Re-confirmed here by re-reading geometry-check.md §5 rather than taking it on faith — no contradicting evidence found in any other doc either |

---

## 3. Mode-5 image-capture register table

| Claim | Asserted in | Status | Evidence |
|---|---|---|---|
| `goodixspi_mode5_table` (goodixspi.h:176-187) is byte-for-byte the vendor's G image-mode table at `0x18003f1f0`/file offset `0x3dff0` | goodixspi.h:172-173 | CONFIRMED-BIN | capture-review.md "Supporting facts" section re-dumps the file bytes at `0x3dff0` independently (`od -A x -t x1 -j 0x3dff0 -N 40`) and gets `012A=0008 005C=0080 0052=0008 0054=0100 0066=0200 007C=4401 0228=0000 0070=0001 0072=5678 0074=1234` — identical, entry-for-entry, to goodixspi.h's table including the raw `0070=0001` value before our override |
| `0x0070` (scrambler) is forced to `0x0000` at write time, deliberately deviating from the table's own `0x0001` | goodixspi.h:174-175 | CONFIRMED-BIN (our own code) | `goodixspi_wrtable_handler` (goodixspi.c:256-261) zeroes `GOODIXSPI_REG_SCRAMBLE` when `force_scramble_off`; `GX_CAP_ARM_TABLE` calls `goodixspi_wrtable_new(..., goodixspi_mode5_table, ..., TRUE)` (goodixspi.c:1037-1038) — the override is real and wired to the mode-5 table specifically, not silently applied everywhere (the DlCfg-type-2, FDT-down and FDT-base-cfg tables pass `FALSE`, goodixspi.c:822/837/925) |
| "The on-chip scrambler is never turned on and the vendor LFSR is not needed" | goodixspi.h:174-175 (our own comment) | **ASSUMED** | We do write `0x0070=0` (confirmed above), but nothing on this hardware confirms that writing 0 actually disables on-chip scrambling rather than, e.g., the chip ignoring the bit. The circumstantial evidence (captures are CRC-valid and NBIS extracts finger-shaped minutiae, not pure noise) is weak: image-pipeline.md §2 step 4 establishes the vendor's own descramble is a same-buffer, same-size 16-bit LFSR **XOR** — a bit-pattern permutation, not an amplitude change — so a genuinely scrambled-but-undescrambled image is not guaranteed to look like obvious noise at a glance. **Verification:** capture one frame with `0x0070=1` (vendor value) + `0x0072/0x0074=0x5678/0x1234`, apply the vendor LFSR offline (seed `0x12345678`, step function `0x1800070d0`, described exactly in capture-review.md §3), and compare pixel-for-pixel against a frame captured with `0x0070=0`. This experiment has never been run |
| `0x0070=1` is a real difference from the vendor sequence but is not a plausible cause of the low-contrast problem | image-pipeline.md §6 | CONFIRMED-BIN (logical argument) | Same XOR-is-not-amplitude argument as above; this is a sound inference from the descramble code, independent of whether "disabled" is truly proven |

---

## 4. `Milan_DlCfg` / FDT static tables in our driver

All four static tables in goodixspi.h were independently re-checked, entry-by-entry, against
`docs/init-sequence.md` §4's file-offset dumps and `docs/up-path-2.md` §2's cross-check table.

| Table (goodixspi.h) | Vendor source | Status |
|---|---|---|
| `goodixspi_dlcfg_type2_table` (26 entries, lines 192-200) | `0x18003f2d0`/file `0x3e0d0`, "idle/post-reset" | CONFIRMED-BIN — byte-identical to init-sequence.md's type-2 row |
| `goodixspi_fdt_down_table` (13 entries, lines 212-217) | `0x18003f260`/file `0x3e060`, DlCfg type 0 | CONFIRMED-BIN — byte-identical to init-sequence.md's type-0 row and up-path-2.md §2's "down" column |
| `goodixspi_fdt_up_table` (12 entries, lines 221-225) | `0x18003f298`/file `0x3e098`, DlCfg type 1 | CONFIRMED-BIN — byte-identical to init-sequence.md's type-1 row and up-path-2.md §2's "up" column |
| `goodixspi_fdt_base_cfg_table` (17 entries, lines 230-236) | inline sequence inside `0x18000b7dc` (init-sequence.md §5.4) | CONFIRMED-BIN — every `write16` in init-sequence.md's §5.4 listing (`0xBA,0x12A,0x22,0x24,0x80,0x5C,0x56,0x58,0x82,0x66,0x7C,0x20,0xD0,0x70,0x204,0x12A,0x22` — 17 writes) matches the table's 17 rows in order |

No discrepancy found in any of the four. The "alternate" DlCfg tables (`ctx+0x128 ∈ {0x10,0x13}`)
are correctly not transcribed into the driver — three independent docs (init-sequence.md §11.5,
up-path-2.md §2 parenthetical, capture-review.md G4) agree no writer of that field to `0x10`/`0x13`
exists anywhere in `gfspi.dll`, so the alternates are dead code in this build.

---

## 5. FDT threshold transform — down is right, up is silently wrong

This is the single highest-value finding in the whole re-grounding pass, because it gives a
concrete, addressed, software-only explanation for a hardware fact the task lists as unexplained.

| Claim | Asserted in | Status | Evidence |
|---|---|---|---|
| `goodixspi_compute_fdt_thresholds` (goodixspi.c:296-312) reproduces the vendor's **down**-transform `0x18000ae34` exactly: `w=(even*0x80)+(raw>>1)` for channels 0-7, `(even<<7)` for 8-9, `0` for 10-11 | goodixspi.c:290-294 comment | CONFIRMED-BIN | Re-derived independently in both lift-path.md §1.1 (`0x18000ae5e`-`aeaa`) and up-path-2.md §3.1, byte-for-byte identical formula, both cross-checking each other and our C code |
| Down-transform correctness is also confirmed by hardware, not just by binary match | (implicit in "FDT finger-down works" framing) | CONFIRMED-HW | Task's own measurement: "FDT finger-down works after calibrating 0x0084..0x009A from a measured clear-platen baseline" |
| **`goodixspi_compute_fdt_thresholds` is also used, unmodified, to build `fdt_up_thresholds`** (goodixspi.c:880-885 sets `target` to `self->fdt_up_thresholds` when `cal_target_up`; goodixspi.c:908-913 writes whichever table was computed) | *not claimed anywhere — a gap, found by reading the driver, not by any doc* | **CONTRADICTED** | The vendor never does this. The real up-transform is a **different function**, `0x18000aebc`, independently re-derived twice (lift-path.md §1.2, up-path-2.md §3.2) with: an **additive offset** (`+fdtth` from OTP, else `+0x15`) the down path never has; a **×256** scale instead of ×128; and a phase-2 overlay that overwrites the high byte of every channel with a single global coarse value gated on live register `0x00C8`. Reusing the down formula on the up path produces threshold words with neither transform's real shape |
| This substitution is *sufficient by itself* to explain "0x0200 fires ~23ms after any arm regardless of finger state" (the task's confirmed hardware fact) | lift-path.md §4 (mechanism), up-path-2.md §5 item 1 (applying it to our driver specifically) | ASSUMED (well-argued INFERENCE, not measured) | The argument: with the wrong formula, the up-threshold word ends up numerically at/below the down-threshold level, which a finger already exceeds by construction — so the AFE's very first autonomous sample after arming (a fixed ~23ms hardware cadence, independently established from the `0x0056=0x2A02` cadence config) trips immediately, regardless of whether the finger actually lifted. This is a logical deduction from the code, not something re-tested on hardware after the fact — up-path-2.md §6 explicitly flags a competing explanation it cannot rule out (the unit's AFE gain may be too weak for even a byte-correct vendor offset to work, given the measured 1.07× DAC modulation and ~72-count adjacent-pixel contrast) and says its own fix "has not been demonstrated" |
| A corrected up-transform (`postprocess_up`, matching `0x18000aebc` phase 1+2) was written and probed (`probe/fdt_up_fixed.py`, commits `9710a68`/`8d6ed34`) | — (found via `git log`, not present in any doc) | **ASSUMED — recovered but never validated, and never merged** | `probe/fdt_up_fixed.py:47-81` implements the offset+scale+phase-2 formula. `git log --oneline` shows these commits (`9710a68`, `8d6ed34`) land, then the project moves directly on to the minutiae/matching investigation (`fc4630a`, `9391ecb`, …) with no later commit reporting a hold-vs-lift result from this probe. The shipped driver (goodixspi.c) still uses the down-transform for both directions today and does not use the FDT-up interrupt at all in production — it uses spread-based lift detection instead (§6 below). **Verification:** run `probe/fdt_up_fixed.py` and confirm no spurious `0x0200` while holding, exactly one on release, before concluding either "software bug" or "weak AFE" |
| The driver's top-of-file comment "There is no OTP read, no calibration and no finger-detect (FDT) command implemented" | goodixspi.c:29-33 | **CONTRADICTED by the rest of the same file** | The file has a full FDT subsystem: `GOODIXSPI_FDT_CHANNELS`, `GOODIXSPI_REG_FDT_BASE`, `GOODIXSPI_REG_FDT_THRESH0`, `GOODIXSPI_CMD_FDT_BASE_START`, an entire calibration state chain (`GX_CAP_CAL_*`), and down/up arm state groups (`GX_CAP_FDT_DOWN_*`/`GX_CAP_FDT_UP_*`) — goodixspi.h:104-125, goodixspi.c capture-handler states. up-path-2.md §5 item 4 flagged this exact staleness independently; re-confirmed here by reading the current file, not by taking that report's word for it |

### 5a. Resolution (phase12)

| Claim | Status | Evidence |
|---|---|---|
| The vendor-exact down→up sequence with this unit's OTP (`fdtth = 0x39`) detects both press and lift correctly | **CONFIRMED-HW** | `probe/fdt_otp.py`, `phase12/fdt-otp.txt`: 0 idle down events in 16 s; 4/4 presses detected; 0 spurious finger-up events across 4 × 6 s holds; 4/4 lifts reported 428-669 ms after the lift prompt, each confirmed by a following frame at the clear-platen spread (589-594 vs floor 586). Both vendor up-table builders worked (`Milan_GetFdtUpReg` and `Milan_FDTUpBaseCalib`, 2 cycles each). |
| `0x00C8` reads `0x0000` | **CONTRADICTED** (when read as the vendor reads it) | Right after a finger-down it read `0x035A`, `0x038B`, `0x03C9`, `0x03FF`. |
| Which single deviation caused the old 23 ms artifact | OPEN | The probe changed all of them at once (OTP merge, up transform with offset, touch flags, write order, channels 10/11). The driver ports the full vendor sequence, so attribution does not affect it. Full sequence and addresses: `docs/up-path-otp.md`. |

---

## 6. Lift/finger-up detection actually used in production: frame-spread, not FDT

| Claim | Asserted in | Status | Evidence |
|---|---|---|---|
| Clear platen 5-95 percentile spread ≈580-586, finger present ≈900-990/977-991, no overlap across measured samples | goodixspi.h:90-99, goodixspi.c:314-318 comments | CONFIRMED-HW | Comments cite specific measured ranges (585 vs 980, 20 samples; also 977-991 vs 582-587 in the max-min-vs-percentile comparison) — these are stated as measurements, not derivations, and are consistent with each other across both files |
| max-min was tried and rejected in favor of the percentile-spread statistic | goodixspi.c:314-318 | CONFIRMED-HW | "measuring all four candidates on hardware: max-min ... barely moves (2411 held vs 2436 lifted)" — a specific, falsifiable pair of numbers, distinct in kind from a plausibility argument |
| This spread-based mechanism, not the FDT-up interrupt, is what the shipped driver actually relies on for lift detection | goodixspi.c GX_CAP_LIFT_DELAY / GOODIXSPI_LIFT_FLOOR_PCT machinery (lines 1216-1221, 1163-1199) | CONFIRMED-BIN (our own code) | Confirmed by reading the capture state machine directly: after delivering a frame, the ssm jumps to `GX_CAP_LIFT_DELAY` → re-arms and polls frames until spread drops back near the floor (goodixspi.c:1177-1198), independent of any `0x0200`/FDT-up status bit anywhere in that path |

---

## 7. "176×54, transposed" delivered-image claim

| Claim | Asserted in | Status | Evidence |
|---|---|---|---|
| Wire frame: 176 lines × 102 bytes/line, 82 of 102 significant, 12-bit-packed, 54 px/line | capture-sequence.md §4.2, capture-review.md §4.2, geometry-check.md §4.1 | CONFIRMED-BIN | geometry-check.md §4.1 independently re-traced `0x18000a9fc` instruction-by-instruction (row_stride computed as 17952/176=102 at `18000aa5f`; 82-byte immediate hard-coded at `18000aa55`) — a **third**, independent re-derivation agreeing with the first two |
| The unpack stage itself (`0x18000a9fc`) does **not** transpose — it emits `img16[line*54+pixel]` in strict scan order | geometry-check.md §4.1 (this is a correction of an implicit assumption in earlier docs, which conflated unpack+transpose as one step) | CONFIRMED-BIN | Destination is a single flat, never-reset counter (`r14d`), confirmed at `0x18000ae02`/`0x18000aba9` |
| The transpose is a **separate** second loop, `0x18000c242`-`0x18000c26f`, producing `dst[x*176+y] = img16[y*54+x]` — i.e. the delivered image is 54 rows of 176 columns | geometry-check.md §4.2, matches goodixspi.h:146-148's `GOODIXSPI_IMG_WIDTH=176, GOODIXSPI_IMG_HEIGHT=54` | CONFIRMED-BIN | Traced index arithmetic directly: outer loop bound 54 (`ctx+0x138`), inner loop bound 176 (`ctx+0x13a`), destination counter increments once per inner step never reset across outer iterations — this is the *only* possible row-major interpretation consistent with the loop bounds, re-derived without reference to any prior doc's conclusion |
| Our driver's `goodixspi_unpack_frame` (goodixspi.c:526-567) fuses these two vendor stages into one pass and reproduces the same final indexing | goodixspi.h:520-524, geometry-check.md §4.3 | CONFIRMED-BIN | geometry-check.md §4.3 states the comparison was done "instruction-by-instruction"; independently spot-checked the four pixel-unpack formulas (goodixspi.c ~542-559) against the vendor formulas in geometry-check.md §4.1 (`p0=((b0&0x0F)<<8)|b1`, etc.) — identical |
| Verdict: geometry/transpose is **not** the explanation for the minutiae shortfall | geometry-check.md §0 | CONFIRMED-BIN (as a negative claim — ruling something out, not proving the real cause) | Three independent re-derivations (geometry-check.md itself, plus the earlier capture-sequence.md/capture-review.md pair it cross-checks) agree on every index and byte; no discrepancy anywhere in the pipeline that would garble the image |

---

## 8. "One frame per press"

This claim needs to be split by which binary it refers to — it holds for `gfspi.dll` and does
**not** hold, as previously worded, for `EngineAdapter.dll`.

| Claim | Asserted in | Status | Evidence |
|---|---|---|---|
| `gfspi.dll`'s `Milan_ReadImg`/`Milan_ReadImage` captures **exactly one** raw frame per invocation; no averaging, accumulation, or multi-frame register anywhere in the capture path | image-pipeline.md §3.1, §6, §8 answer 4 | CONFIRMED-BIN | Re-read `Milan_ReadImg` (`0x18000d3d8`) end to end: single `malloc`, single call into `Milan_ReadImage` (`0x18000bba0`), single `spi_cmd1(0xC2)`/`write16(0x0054,0x0110)` trigger, single `WaitForSingleObject`, single `memcpy`. No loop, no frame-count register in the mode-5 table or anywhere else in `gfspi.dll`'s capture path |
| Our driver mirrors this: exactly one `GX_CAP_TRIGGER_CMD`→`GX_CAP_READ_FRAME` sequence per capture, no burst | *(driver behavior, not previously stated as a ledger claim)* | CONFIRMED-BIN (our own code) | Directly read goodixspi.c states 1051-1145: one `0xC2`, one `0x0054=0x0110` write, one `0xAAAA` burst read, one CRC check, one unpack — no loop |
| **"The vendor's engine takes a frame STACK per sample, not one frame"** (comment justifying `BURST=4` averaging in `probe/collect_prints.py`, citing `EngineAdapter.dll 0x1800012e3`, "frame_count should not be zero") | `probe/collect_prints.py:59-63` (commit `14ace69`) — **not present in any doc/** file, found only in a probe-script comment | **CONTRADICTED / overstated** | Personally disassembled the cited function in `/tmp/engine.asm`. It is `Gx_sensorCheck`-style parameter validation at VA `0x180001240`-`0x180001381` (ASCII strings recovered directly from `vendor/EngineAdapter.dll` file offset `0xabee0`-`0xabfe8`: `"Gx_sensorCheck sensor_raw: bits = %d channels = %d frame_count = %d"`, `"!!!BAD PARAM ,bits_per_pixels should be 16, channels should be 1, frame_count should not be zero!"`). The actual check at `0x1800012e3` is `cmp WORD PTR [rcx+0x18],0x0 / je 0x180001338` — it rejects **`frame_count==0`**, which a genuine single-frame capture (`frame_count=1`) already satisfies. **Nothing in the disassembled function requires `frame_count>1`.** The probe comment's conclusion ("not one frame") is not supported by the evidence it cites; the only thing actually proven is that `EngineAdapter.dll`'s image struct carries a `frame_count` field at `+0x18` alongside `bits_per_pixel`(`+0xe`, must be 16) and `channels`(`+0xf`, must be 1), applied to **two** buffers (`sensor_raw` and `last_baseRaw`) |
| Whether `EngineAdapter.dll` (or anything upstream of `gfspi.dll`) ever actually calls the capture path with `frame_count>1`, i.e. genuinely stacks multiple sensor frames per enrollment/verify sample | — | **Could not determine** | Could not find any direct-address caller of the `0x180001240` validation function anywhere in `/tmp/engine.asm` (a `bash`/built-in `grep` for `0x180001280`/`0x180001240` call sites returns zero hits in the whole 173k-line disassembly) — it is very likely reached only through a vtable/function-pointer (`WbioQueryEngineInterface`-style indirection), which objdump does not resolve to a literal `call <addr>` text. This is squarely `EngineAdapter.dll`'s internals and is unexamined territory (see "Never examined") |

---

## 9. Base-image "subtraction" (already known wrong — re-confirmed, not re-litigated)

| Claim | Asserted in | Status | Evidence |
|---|---|---|---|
| `gfspi.dll` never subtracts, offsets, or otherwise arithmetically combines the stored base image with a captured frame before delivering pixels | image-pipeline.md §0, §2, §8 answer 1 | CONFIRMED-BIN (re-checked here, not just cited) | Re-read `Milan_ReadRawData` (`0x18000c000`) step by step (image-pipeline.md §2): burst read → CRC32 → conditional LFSR descramble (self-inverse XOR, not base-relative) → 12-bit unpack → transpose → `SetEvent`. No step reads the image-base, nav-base, or FDT-base pointers. The classify function (`0x1800062dc`, wrapped by `0x180006b80`) computes `|raw-base|` **only into its own temporary accumulator arrays**, freed by the caller, never written back into the delivered pixel buffer — re-confirmed by re-reading image-pipeline.md §4's own instruction citations (`0x18000641d` for the diff, `+0x30/+0x38/+0x40` for the private accumulator fields) |
| Base population is pure capture-and-replace (`if classify(base,new) != 1: base := new`), never a blend/average | image-pipeline.md §5.2, §5.4 | CONFIRMED-BIN | `Milan_update_allbase` (`0x18000dc38`) and `OnTimerFunc` (`0x18000e11c`) both end in a plain `memcpy` of the newly captured frame over the base buffer (`0x18000dfae`, `0x18000e0ca`, both → `0x180014190`=memcpy) — no arithmetic op found anywhere in either function |

---

## 10. Physical geometry that cannot be settled by static analysis

| Claim | Asserted in | Status | Evidence |
|---|---|---|---|
| Physical resolution/dpi of this sensor | geometry-check.md §5 | **Could not determine — stated plainly, not guessed** | No dpi/pitch string or field exists anywhere in `gfspi.dll`, `gfspi.inf`, or `item.txt` (checked case-insensitively). Would require a hardware measurement (capture a feature of known physical size) that has never been performed |
| Physical fast-axis orientation of the delivered image (does 176 or 54 run along the finger's long axis / ridge-crossing direction) | capture-sequence.md §8 item 3, capture-review.md §8 closing line | **Could not determine** | Both docs agree this can only be settled by a directional-roll capture, never performed. capture-sequence.md's own §8.3 additionally flags a *contradiction*: `Milan_ReadNavBase`(F)'s 432-px source stride only divides evenly against a 108-px line, which conflicts with the "132 B/line" arithmetic that the rest of that doc treats as solid — flagged there as "either dead code or evidence the F H/W naming is swapped," explicitly marked `[INFERENCE]`, unresolved. (This is the milanF path and does not affect our milanG unit directly, but it means the "which axis is which" naming convention has at least one internal inconsistency even for the family we don't use) |
| Ridge polarity: raw capacitive samples are "bright under a ridge," justifying `FPI_IMAGE_COLORS_INVERTED` (goodixspi.c:1203-1205) | goodixspi.c comment only | **ASSUMED** | No doc and no `git log` message ever reports a visual/known-feature check of this. It reads as a generic capacitive-sensor-physics assumption, not a measurement specific to this part. **Verification:** capture a frame while pressing a feature of known contrast (e.g. a ridge deliberately inked or a metal edge) and confirm the sign empirically, or compare against `phase6/*.bin` visually once fixed-pattern removal is available |

---

## 11. Registers whose meaning was never established

Collected across every doc; none of these should be treated as understood even though they
appear, correctly-valued, in our tables:

| Register | What's known | What's not |
|---|---|---|
| `0x0052` | Written `0x0008` in every G image-mode-5 write; no other write or **any** read site found anywhere in `gfspi.dll` | Role is explicitly "flagged as unresolved rather than guessed" by image-pipeline.md §6 and capture-sequence.md §2 — re-confirmed here, no other doc supplies a read site either |
| `0x00BA` | Written `0x8001` (down/up arm) or `0x8000` (alt tables, unreachable); never read anywhere | Meaning not established in any doc |
| `0x00CA` | Written `0x0006` only by the down-arm table, explicitly `0x0000` by idle, absent (untouched) from the up-arm table; never read anywhere | up-path-2.md §1.3 infers "per-channel comparator/touch-latch enable" but labels it `[INFERENCE]` explicitly — "its purpose can't be confirmed from consumption" since it's write-only |
| `0x0080` bit 1 | Toggles between down-arm (`0x0001`) and up-arm (`0x0003`) consistently across both milanF and milanG tables; never read anywhere | up-path-2.md §2.2 infers "comparator direction/polarity" but explicitly caveats "cannot be elevated past inference from static analysis alone" |
| `0x012A` | Established with more confidence than the above: cross-referencing 5+ tables shows it is a **bitmask of which `0x0126` condition(s) the AFE may autonomously raise** (down=`0x0082`→bits `0x0002\|0x0080`; up=`0x0200`; image=`0x0008`; raw-scan=`0x0000` disarms everything) | up-path-2.md §2.1 — CONFIRMED-BIN in the sense that the cross-table pattern is directly read, not inferred from a single sample, but still not a *read-back*/behavioral confirmation |
| `0x00C8` ("Touch flag") | Read at 5 sites; only one (`Milan_GetFdtUpReg`) actually consumes the value (feeds the up-transform's phase-2 overlay); measured `0x0000` with a finger present on our unit | Never written anywhere in `gfspi.dll` (zero `write16(0xC8,...)` sites found) — up-path-2.md §1.2 infers it's populated autonomously by the AFE's own sample cycle, `[INFERENCE, moderately confident]`, explicitly not proven. Whether the `0x0000` reading reflects "no channel ever fires" vs. "read at the wrong point in the AFE's cycle" is explicitly left open (up-path-2.md §1.4, two competing explanations, neither ruled out) |
| `ctx+0x60`/`ctx+0x68` op-table slots ("FDT-probe helper family") | Called during `Milan_update_allbase`'s two-stage no-finger confirmation | image-pipeline.md §5.2 item 3: "exact role I did not name — labelled as unresolved" |
| classify() (`0x1800062dc`) per-8×8-block numeric thresholds | Function structure (accumulate `|raw-base|` means per block, compare to thresholds, count "good" blocks) fully traced | image-pipeline.md §4: "I was not able to fully resolve the numeric threshold constants... labelling this as unresolved, not inferred" — the constants come from a shared, multiply-reused initializer (`0x180005e7c`) whose selector was not fully enumerated |
| `otp_rev` at `ops+0x234` | Matches the chip-id low byte (`0xA4`) exactly; consumed to set `hv_dac_flag` | init-sequence.md §11 item 4: no write to this field found anywhere in `gfspi.dll` itself — likely populated by `EngineAdapter.dll` or an INF/registry value, **never checked** because `EngineAdapter.dll` was not examined for this at the time (still true — see "Never examined") |
| `0x0124=0x0500` (reset) vs `0x00FF` (wake) | Written at every reset/wake respectively, never read back for a branch decision anywhere | init-sequence.md §11 item 2: explicitly unconfirmed hypothesis ("clock/PLL or power-domain enable mask"), experiment never run |
| `0x000E==0x0010` "awake" handshake bit | Used as the sole gate in the wake retry loop | init-sequence.md §11 item 3: semantics beyond "the poll succeeds" never confirmed (e.g. does it clear once `0xC1` is armed?) — experiment never run |

---

## 12. The 264×264 resample experiment and native-geometry matching

| Claim | Asserted in | Status | Evidence |
|---|---|---|---|
| Resampling native 176×54 to 264×264 (highpass map) raised NBIS from ~3-4 minutiae to ~70, but measured **insecure**: genuine mean 10.8, impostor mean 12.2, 9 false accepts (3 fingers) | Task framing; `git log` `ddbe588`; goodixspi.c:1147-1157 comment | CONFIRMED-HW | `phase6/separation.txt` line 2-20 ("`map=highpass geometry=264x264 frames=averaged`"): genuine 81 pairs mean 10.8, impostor 72 pairs mean 12.2, 9 named false accepts at driver threshold 24 — exact match to the task's stated numbers and to the driver's own reverted-code comment |
| A **second**, distinct 264×264 condition (single-frame, not averaged) was also measured and is *also* insecure | *not previously stated anywhere outside `phase6/separation.txt` itself* | CONFIRMED-HW (previously unremarked) | `phase6/separation.txt` line 33-47 (`frames=single`): genuine mean 10.6, impostor mean 9.8, 5 false accepts — a **different** failure shape (impostor mean is actually *lower* here) but still fully overlapping, still insecure. This shows the insecurity is not an artifact specific to frame-averaging |
| At **native** 176×54 geometry ("stretch" map, i.e. no resampling), bozorth3 never produces a nonzero score at all — genuine mean 0.0 **and** impostor mean 0.0, in both the averaged-frame and single-frame conditions | *not previously stated in any doc — found only by reading `phase6/separation.txt` directly* | CONFIRMED-HW (new finding from this re-grounding pass) | `phase6/separation.txt` lines 22-31 and 49-58: 81 genuine + 72 impostor pairs, **every single one scores 0** in both conditions. This is a stronger and more specific fact than "NBIS extracts ~4 minutiae, 0.08 reliability" — it means the *current, reverted-to-native* configuration produces a bozorth3 output that cannot currently distinguish anything, not merely a low-security one. Restoring native geometry recovers *safety* (no separable false-accept surface) at the cost of the matcher being completely non-discriminating in this test set, not a working-but-weak matcher |
| Minutiae count at native resolution: "~4 minutiae... 0.08 mean reliability" (task framing) vs. "3-minutiae problem" (geometry-check.md §0) | Task framing vs. geometry-check.md | Unreconciled — flagged, not resolved | Both numbers appear in the available material without a shared measurement run tying them together; could not determine whether they come from the same capture, the same finger, or the same `img_match` invocation. Not a high-stakes discrepancy (both are "far below bozorth3's usable floor") but the exact figure should not be quoted as a single settled number without re-running `tools/img_match` against a specific labelled frame set |

---

## 13. Miscellaneous points re-checked and found solid (kept brief — not the point of this ledger)

- CRC-32/MPEG-2 parameters (poly `0x04C11DB7`, init `0xFFFFFFFF`, MSB-first, no final XOR, trailer
  stored as two big-endian 16-bit halves low-half-first) — re-checked at `0x1800016a0`-`0x1800017d3`
  and matches `goodixspi_check_crc` (goodixspi.c:492-518) exactly. CONFIRMED-BIN.
- The interrupt model (GPIO edge only, cause always read from `0x0126`, no polling loop except the
  6-attempt wake handshake on `0x000E`) — independently re-confirmed by capture-review.md §4 against
  both `GxG_InterruptIrq` and the F equivalent. CONFIRMED-BIN.
- OTP's only effects are the `0x005C` gain override, the `0x0082` high-byte FDT threshold, and a
  host-side struct never sent to the chip — re-confirmed by re-reading `Milan_CheckSensor`
  (`0x18000b0a8`) directly. CONFIRMED-BIN. Skipping it is safe for image transport but **not** for
  finger detection (§5a); the driver now reads it (`goodixspi_fdt.c`, `GX_CAP_OTP_*`).
- `0x0220` (DAC) is confirmed **absent** from the G image-mode table entirely — it is only ever
  touched by FDT arm/calibration code — which is the direct, binary-level explanation for the
  measured fact "sweeping DAC 0x0220 barely changes anything" (image-pipeline.md §6). CONFIRMED-BIN,
  resolves a previously-open question.

---

## Never examined

Parts of the protocol or the two binaries that no report — including this one — has covered:

1. **`vendor/EngineAdapter.dll` as a whole.** No `docs/engine-adapter*.md` file exists in this
   repository as of this pass (checked with `glob`). Everything known about it in any doc or probe
   script is a handful of address/string citations made in passing (init-sequence.md §11 item 4's
   speculation about `otp_rev`; `probe/collect_prints.py`'s `frame_count` comment, shown above to be
   an overstatement of what it actually found). The matching/template/enrollment logic that is the
   actual proximate cause of "matching fails" lives in this DLL and has not been touched.
2. **`WbioQueryEngineInterface` and its vtable.** Referenced only as the current work item of a
   concurrently-running peer investigation; not covered by any doc as of this ledger.
3. **Callers of `Gx_sensorCheck`-style validation (`0x180001240`-`0x180001381` in `EngineAdapter.dll`)
   and of the `frame_count`/`bits_per_pixel`/`channels` struct it validates.** No `call <literal
   address>` site exists anywhere in the disassembly text (checked with both the built-in search
   tool and a raw `bash grep` over the full 173k-line file) — it is reached only through indirection
   this pass did not resolve.
4. **NBIS's own minutiae-detection parameters** (`mindtct`'s internal quality/contrast thresholds) as
   linked into `tools/img_match` — never profiled against this sensor's specific pixel statistics
   (mean ~1666, adjacent-pixel contrast ~72 counts per up-path-2.md §6) to see whether a different
   `mindtct` configuration (not a different image geometry) could raise minutiae count without the
   264×264 resample's identity-destroying interpolation.
5. **The `enhance` and `MAP_BASE` modes in `tools/img_match.c`** (destripe + local-contrast
   normalization at native geometry, and real clear-platen background subtraction) are implemented in
   the tool (img_match.c:160-220, 278-289) but **`phase6/separation.txt` only ever exercises `highpass`
   and `stretch`** — the two modes most directly relevant to the fixed-pattern/contrast theories were
   never run through the genuine-vs-impostor separation test.
6. **milanE (sensorType 1, chipid `0x2207`).** Geometry row 1 exists and is well-documented
   structurally, but this hardware is milanG — nothing about the milanE code path has ever been
   exercised or cross-checked against a live part, unlike milanF (which at least got a structural,
   if unused, walkthrough in capture-sequence.md §6b).
7. **The `"using otp frome file!!!!!!"` override path** (`Milan_GetSensorOTP`, reading a 32-byte blob
   next to `C:\ProgramData\Goodix\goodix.dat`-style storage) — init-sequence.md §11 item 6 explicitly
   declined to chase the exact file name/format, correctly judging it irrelevant to a Linux driver,
   but that means it has literally never been read.
8. **Whether `probe/fdt_up_fixed.py`'s corrected up-transform actually fixes finger-lift** (§5 above)
   — written, never run to a documented conclusion, never merged.
9. **A physical, known-geometry capture** (ruler, printed grid, or single inked ridge) to settle the
   three physical unknowns that recur throughout this ledger: pixel pitch/dpi (§10), fast-axis
   orientation (§10), and ridge polarity/`COLORS_INVERTED` correctness (§10). All three are currently
   assumptions inherited from generic capacitive-sensor expectations, not measurements of this part.
10. **`enrolAddImage`** and neighboring exported/internal `EngineAdapter.dll` entry points (string
    fragment recovered incidentally at file offset `0xabfe8` while checking the `frame_count` claim in
    §8: `"enrolAddImage : bits=%d channels=%d frame_count=%d"`) — an obvious next anchor for a real
    `EngineAdapter.dll` audit, not chased further here because it is outside this ledger's scope
    (cataloguing existing claims, not opening new lines of primary research).
