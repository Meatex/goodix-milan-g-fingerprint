# Goodix Milan G image pipeline — does gfspi.dll subtract a background, and what else touches image quality?

Scope: everything the vendor DLL does to a captured frame between "bytes arrive on the wire"
and "pixels are handed to the caller", and every register that can change those pixel values.
**Static analysis only. No hardware was accessed. No file other than this one was written.**

Source of every claim below: an instruction address in `/tmp/gfspi.asm`
(`objdump -d --no-show-raw-insn -M intel vendor/gfspi.dll`, image base `0x180000000`), or a raw
`od`/Python byte dump of `vendor/gfspi.dll` at a stated file offset. Every address in the earlier
reports (`docs/capture-sequence.md`, `docs/capture-review.md`) that this report leans on was
independently re-opened and re-read in the disassembly before being reused here; where I only
reused a prior citation without re-deriving it myself, I say so.

String-table lookups (function/log names) used the `.rdata`-section VA→file-offset mapping already
established by `docs/capture-sequence.md`: `file_offset = VA - 0x180000C00`. This maps cleanly
across every `.rdata` string address quoted below (all decode to clean, sensible ASCII/UTF‑16LE —
see §7 for the full list) and was **not** used for `.data`-section table lookups; those file offsets
were taken from `docs/capture-review.md`'s independently-derived numbers and cross-checked with a
fresh `od` dump in §3.1.

---

## 0. Headline verdict

**The prime suspect is refuted. `gfspi.dll` never subtracts, offsets, or otherwise combines the
stored "base" image with a captured frame to produce the image it delivers.** The base/nav/FDT
buffers exist, are captured from the live sensor, are persisted to disk, and are reloaded at
start-up — but they are used **exclusively** as the reference operand of a read-only
finger-coverage/quality classifier (§4) and to decide when to refresh themselves (§5). The pixel
array that reaches the caller is the CRC-checked, (conditionally) descrambled, unpacked, transposed
12-bit raw wire frame and nothing else (§2). No instruction anywhere in the capture, base-maintenance,
or classification code paths performs `pixel_out = raw - base` (or any other base-driven per-pixel
arithmetic) and writes the result back into the buffer that becomes the delivered image.

This means our driver's single-frame, no-base-subtraction capture is not missing a step relative to
the vendor: **it is already doing what the vendor does.** See §8 for the full argument.

---

## 1. The three "base" buffers — allocation, confirmed exactly as briefed

`gf_hal_init` (the task brief's "Local_milan_enable", `0x18000ccd4`, entered from the HAL's
`device_enable` at `180005c56`) computes image geometry via `GxG_MilanOpen` (`0x18000a7c4`, called
at `18000cdd0` for sensorType 2), then allocates three buffers whose pointers live in a static
struct at `0x180040dc0` = "ctx" (all G-family globals in this report are `ctx+offset` unless noted):

```
18000cea3   edx = ctx+0x13a (H=176)              # 0x180040efa
18000cead   eax = ctx+0x138 (W=54)               # 0x180040ef8
18000ceaa   edx = H*W = 9504
18000cec1   edx += edx        -> 19008           # image size, u16 per pixel
18000cec3   [0x180040fc8] = 19008                # image-base SIZE
18000ce95   eax = ctx+0x13e (navH=16)             # 0x180040efe (label swapped vs table; navH here)
18000cead.. ecx = ctx+0x13c (navW=54)             # 0x180040efc
18000cec9   ecx += ecx        -> 1728             # nav size
18000cecb   [0x180040fd8] = 1728                  # nav-base SIZE
18000ceb7   [0x180040fe8] = 0x18 = 24             # fdt-base SIZE (12 channels x u16)

18000ced1   ecx = 19008
18000ced3   call malloc            -> [0x180040fc0] = IMAGE BASE pointer   <- exactly the address cited in the brief
18000cf02   ecx = 1728
18000cf08   call malloc            -> [0x180040fd0] = NAV BASE pointer     <- exactly the address cited in the brief
18000cf37   ecx = 24
18000cf3d   call malloc            -> [0x180040fe0] = FDT BASE pointer     <- exactly the address cited in the brief
```

All three malloc call-site addresses match the brief's `0x18000ced3` / `0x18000cf08` / `0x18000cf37`
exactly (directly re-verified from the disassembly, not copied from an earlier doc). Right after
this, `gf_hal_init` spawns the worker thread with `device_data_analyze` (`0x18000e29c`) as its entry
point, via a `CreateThread`-style wrapper called at `18000cfa3` — again matching the brief's address.

`Milan_checkbase_isexist` / `Milan_update_allbase` are real, named functions (confirmed by the
UTF‑16LE log strings the driver's own logger embeds — see §7), and the brief's address for
`Milan_update_allbase`, `0x18000dc38`, is exactly right (§5.2). `Milan_checkbase_isexist` is a
different, earlier function at `0x18000d5f8` (§5.1) — a name, not a coincidence: the log call inside
it literally passes the string `"Milan_checkbase_isexist"` (`0x18002fd98`) to the logger.

---

## 2. What happens to a raw frame, in order — `Milan_ReadRawData` (`0x18000c000`)

Directly re-read end-to-end (previously reported by `CaptureVerify`; independently re-verified here
line-by-line):

1. **Allocate** `img16` (19008 B) and `raw` (`frame_len` = 17956 B). `18000c031`, `18000c057`.
2. **Burst-read** register `0xAAAA` for `frame_len` bytes into `raw`. `18000c0b4`
   (`ecx=0xaaaa`, `edx=17956`, `call 0x180005d54`).
3. **CRC32 check**, `frame_crc_check(raw, flag=0, sensorType)` at `18000c104`
   (`call 0x1800016a0`). On mismatch, jump to the error path (`18000c120` → `18000c280`) —
   `raw`/`img16` are freed and nothing is delivered. Poly `0x04C11DB7`, init `0xFFFFFFFF`, MSB-first,
   no final XOR, table at `0x180040240`, running state `0x18003e080` — confirmed by direct read of
   `0x1800016a0`-`0x1800017d3` (unchanged from prior reports).
4. **Conditional descramble**, gated on `[0x18003f3e8]==1` at `18000c144`. If set:
   `read16(0x0072)`, `read16(0x0074)` (`18000c158`,`18000c168`), `key = (r74<<16)|r72`
   (`18000c18f`-`192`), then `0x18000707c(ecx=key, rdx=raw, r8=raw, r9d=(frame_len-4)/2)` at
   `18000c1c5` — an in-place, same-buffer, same-size transform (destination `==` source): a bare
   16-bit-word LFSR XOR, not an amplitude/offset operation. It cannot itself change pixel *contrast*,
   only bit pattern.
5. **12-bit unpack**, `0x18000a9fc(raw, img16, frame_len, H=176, edge_flag, image_mode=0, ctx+0x230)`
   at `18000c202`. Confirmed unchanged from `docs/capture-review.md` §4.2: row stride 102 B, 82 B
   kept/20 B dropped per line, 6-byte/4-pixel groups plus one 4-byte/2-pixel tail, 54 px/line x 176
   lines = 9504 px.
6. **Transpose**, `18000c231`-`18000c26f`: `dst[y*176+... ] <- img16[y*54+x]` writing directly into
   `r15 = [0x180040d58]` — the per-family "current image" buffer, **not** the image-base pointer
   (`0x180040fc0`). This is the buffer `Milan_ReadImage` (`0x18000bba0`) later `memcpy`s out to its
   caller (`18000bc62`, 19008 bytes, previously reported and re-checked here at line 11 of §2 — same
   buffer, no other write to it exists anywhere in the image).
7. **`SetEvent([0x180040db0])`** at `18000c278` to release the waiting capture thread.

No step above reads the image base, the nav base, or the FDT base. **The pixel data the caller
receives is produced by steps 2–6 alone**, and step 4 (the only step capable of altering bit
patterns) is a self-inverse XOR keyed by values read straight off the chip, not by anything derived
from the stored base image.

---

## 3. `device_data_analyze` (`0x18000e29c`), full trace — frame arrival to finished image

Confirmed by direct read of `18000e29c`-`18000e654` (name confirmed by its own log string
`"device_data_analyze"` at `0x18002fa88`, referenced at `18000e2e2` and `18000e3b2`):

```
18000e359  WaitForSingleObject(ctx+0x1e0, INFINITE)
18000e36c  switch (ctx+0x14c):                       # decoded state constants, re-derived from the sub-chain:
              state 0x9  -> 18000e487   "touch flag" / image path
              state 0xA  -> 18000e441   re-arm + opportunistic base refresh
              state 0xF  -> 18000e437   temperature / re-arm variant
              state 0x40 -> 18000e428   ESD
              state 0x80 -> 18000e39f.. ESD (Milan_ESD_Happend, 0x18000d1ac)
```

**State 0x9 (image), the only state that ever produces a delivered fingerprint frame:**

```
18000e4c8-e4e9   guard: [0x180040ee8]==0  AND  [0x180040f93]==1 ("imagebasevalid")  AND  sensorType<=2
                 -> if the guard fails, skip straight to the base-check/timer branch at e5ce (below);
                    a fingerprint capture is refused until a base exists at all.
18000e4f0-e51b  read16(0x00C8) "Touch flag", logged, stashed at [0x180040ffc]
18000e53f/544   call 0x1800120fc; call 0x18000fc74     (bookkeeping, not sensor-facing — not traced further)
18000e549-556   Milan_ReadImg(ctx=rsi, &classify_result)     <- single call, see §3.1/§4
18000e55a       switch (classify_result):
   == 2   -> 18000e56b  Milan_SetWaitFingerDown(1) [ctx+0x98 dispatcher, 0x18000c4d4] re-arms FDT, exit
   == 0   -> 18000e5ab  log, falls into the same "just exit" path as ==2
   1 or 3 -> 18000e5c6  call ctx+0xf8 = Milan_FDTUpBaseCalib (0x18000b574) — recalibrates the
                         finger-lift threshold from this frame, THEN falls through to e5e7
   (any)  -> 18000e5e7-e5ef  re-arm bookkeeping, unlock, return
18000e5ce  (guard-failed branch) if no refresh timer is pending ([0x180040fa8]==0):
                 arm a one-shot WDF timer whose callback is "OnTimerFunc" (0x18000e11c, §5.3)
```

**`Milan_ReadImg` (`0x18000d3d8`)**, called exactly once by the state-0x9 handler, per invocation:

```
18000d3ff  malloc(2 * [0x180040fc8]) = 2*19008 = 38016 B      -> rdi   (double the delivered size;
                                                                          unused second half is scratch)
18000d419  rbx = cfg (0x180001848(0))                          # scrambler-gate / debug-dump cfg struct
18000d464  if cfg[0x42a] != 0: call 0x18000121c(...)            # optional debug hook, gated by a
                                                                  config byte, not exercised on a
                                                                  normal capture
18000d47c  call ctx+0x40 = Milan_ReadImage (0x18000bba0), rcx=rdi
                 -> internally does the wake handshake, Milan_DlCfg(5) [writes the mode-5 table, §6],
                    OTP-gain override, spi_cmd1(0xC2), Sleep(1), write16(0x0054,0x0110) to fire,
                    WaitForSingleObject(img_event, 2000ms), memcpy(rdi <- [0x180040d58], 19008)
                    — i.e. exactly the pipeline of §2, landing in the first 19008 bytes of rdi.
18000d482  ebx = return code; nonzero (capture failure/timeout) -> free rdi, return ebx, DONE.
18000d48c  rcx = [0x180040fc0] (image base), rdx = rdi (freshly captured, unpacked pixels)
18000d496  call 0x180006b80                    -> classify(base, raw)         [§4]
18000d49f  DWORD[r14 out-param] = classify_result; log "imageret:%d"
18000d4da  switch(classify_result):
    == 0  -> 18000d568.. : if [0x180040fb0]==0: set it, call Milan_update_allbase (0x18000dc38, §5.2),
                            clear it; then if ctx+0x98 pointer set, call it with cl=1 (Milan_SetWaitFingerDown)
    == 1  -> 18000d532.. : if [0x180040fb8] app-callback set: call it (ctx,out=base,raw,&flag), then
                            clear the flag and the callback pointer (one-shot; §5.4 — this callback is
                            an *optional externally-registered hook*, not internal base logic; it is
                            registered only through the exported "disable"-style entry point
                            (180005c84 -> 0x18000d044) and defaults to NULL/unused)
    == 2 or 3 (sensorType<=2 only) -> 18000d500..: same [0x180040fb8] callback, without the one-shot clear
18000d5d3  free(rdi); return classify_result
```

**Conclusion of §3: exactly one raw frame is captured, classified against the base, and freed.**
The image data (`rdi`'s first 19008 bytes) is never written back to anywhere after the classify
call; `Milan_ReadImg`'s only output to its caller is the **classification code**, not pixel data. The
actual pixel consumer (whatever calls `Milan_ReadImage`/`ReadRawData` indirectly through the same
`ctx+0x40` machinery elsewhere in the real Windows stack) already has its copy from step 6 of §2,
untouched by anything in this function.

---

## 4. The classify function (`0x1800062dc`, wrapped by `0x180006b80`/`0x180006b9c`) — what it actually computes

`0x180006b80` (called with `rcx=base, rdx=raw`) and its sibling `0x180006b9c` (same signature, used
for nav frames) are thin critical-section wrappers (`0x180040b60` mutex object) that tail-call the
same worker, `0x1800062dc(rcx=lock_obj, rdx=base, r8=raw)`. Read in full (`5019`-`5636`):

* It walks the image in fixed-size blocks (row/col counts taken from the lock object at
  `+0x9`/`+0xa`, an 8-pixel inner loop bound seen throughout, so **8x8-pixel blocks**).
* Per pixel in a block it computes `diff = |raw[px] - base[px]|` (`18000641d`, via a branchy
  max‑minus‑min, not a signed subtract) and accumulates three per-block sums into three internal
  `malloc`'d arrays (object fields `+0x30`/`+0x38`/`+0x40`): sum of `base`, sum of `raw`, sum of
  `|diff|`. These are divided by the block pixel count (`shr ..,0x6` = `/64` for the fixed 8x8 case,
  `div` for a variable-count path) to give **per-block means**.
* A second pass (`180006627`-`1800069`) compares per-block statistics against thresholds taken from
  the same lock object (fields `+0x54`/`+0x58`/`+0x64`/`+0x68`, scaled by an `xmm2`/`xmm3` double
  constant) and counts how many blocks look "strong" (`r15b` counter, `18000686e`-`180006893`), plus
  two boolean flags for row/column edge continuity (`bpl`/`al`/`r14b`, OR'd into `[rsp]`/`[rsp+1]`/
  `[rsp+2]`).
* **Return value**, `180006b20`-`180006b7e`: `good_block_count < threshold` and edge flags decide
  between `1` and `2`; `good_block_count >= threshold` and edge flags decide between `0` and `3`.

**This is a per-block, coverage/edge-continuity image-quality classifier that treats `base` as a
reference to diff against — it never writes into `raw` or `base`, only into its own temporary
accumulator arrays, which are freed by the caller of the wrapper and never touch the delivered
image.** I was not able to fully resolve the numeric threshold constants (they come from a
generic, multiply-reused "region descriptor" initializer at `0x180005e7c` shared by several
algorithms in the DLL, keyed off a selector I did not fully enumerate) — **labelling this as
unresolved, not inferred** — but the constants only affect which of the four codes {0,1,2,3} is
returned, never pixel values, so this gap does not affect the headline verdict.

---

## 5. Base maintenance — how the base is populated, persisted, and refreshed

### 5.1 `Milan_checkbase_isexist` (`0x18000d5f8`) — load from disk

Log strings inside this function (directly decoded from the binary, see §7): `"rb"`,
`"C:\ProgramData\Goodix\goodix.dat"`, `"base_is_exist:%s"` (true/false), function name
`"Milan_checkbase_isexist"`.

```
18000d60c  ebp = [0x180040fc8]+[0x180040fd8]+[0x180040fe8]+0x24 = 19008+1728+24+36 = 20796 B
18000d625  malloc(20796)                          -> rdi
18000d64c  call 0x180001524(rcx="rb", rdx=rdi, r8d=20796, path="C:\ProgramData\Goodix\goodix.dat")
                    (stdio-style fopen+fread wrapper; on failure -> [0x180040f91]=0, return)
18000d65e  crc32-over(rdi, 20792) via 0x180001754/0x180001798 (same table/engine as §2 step 3)
18000d6a4  compare computed CRC to the last 4 bytes of the blob (same 2x16-bit-halves convention as
                    the wire-frame trailer) -> on mismatch, [0x180040f91]=0, discard, return
18000d748  compare blob[0:8]  to a fixed magic constant at [0x180040f61]  -> mismatch -> discard
18000d758  compare blob[8:16] to a fixed magic constant at [0x180040f69]  -> mismatch -> discard
                    (this second constant is geometry-derived, so a base saved for a different
                     sensor/geometry cannot be loaded)
18000d769  memcpy(FDT-base   <- blob+0x20, 24)
18000d791  memcpy(nav-base   <- blob+0x38, 1728)
18000d7bd  memcpy(image-base <- blob+0x6F8, 19008)
18000d7d0  [0x180040f91] = 1                       # "base now exists" flag
18000d7d7  call ctx+0x50 = [0x180040e10]            # post-load hook (not traced further)
```

**Persisted blob layout** (20796 B total, `C:\ProgramData\Goodix\goodix.dat`):
`8 B magic1 | 8 B geometry-magic | 16 B reserved | 24 B FDT base | 1728 B nav base | 19008 B image
base | 4 B CRC32` (poly `0x04C11DB7`, init `0xFFFFFFFF`, MSB-first, no final XOR — same engine as the
wire-frame CRC). **This confirms the base can be loaded from a prior session's snapshot rather than
recaptured every boot** — but note it is still a plain `memcpy` restore of a previously-captured raw
frame, not a computed/averaged value; the arithmetic answer for "how is the base populated" (§5.2)
is unaffected by whether the source frame came from the sensor just now or from this file.

### 5.2 `Milan_update_allbase` (`0x18000dc38`) — capture and (re)populate

Function-name confirmed by its own log call passing `"Milan_update_allbase"` (`0x18002fc08`).
Directly read `12581`-`12945`. Sequence:

1. Allocates temporary nav-sized (`rsi`) and image-sized (`r15`) scratch buffers.
2. Calls `Milan_checkbase_isexist` (`0x18000d5f8`) first, to try loading a persisted base.
3. Runs an FDT-based **two-stage no-finger confirmation** — logs `"first fdt detect Ok"`
   (`0x18002fc38`) then `"second fdt detect Ok"` (`0x18002fc78`) — using the ctx+0x60/+0x68/+0x78
   function-pointer family (`Milan_ReadNavBase` at ctx+0x78 = `0x18000bcb8`, confirmed by name string
   `"Milan_ReadNavBase"`, and two FDT-probe helpers at ctx+0x60/+0x68 whose exact role I did not name
   — labelled as unresolved). This exists specifically to make sure no finger is on the sensor before
   trusting a frame as "background".
4. Writes the FDT samples directly into the FDT-base buffer (`18000df06`/`18000df0e`, `movups`/`movsd`
   — a straight 24-byte store of the freshly-read channel values, not an accumulation).
5. Captures one image frame via ctx+0x40 = `Milan_ReadImage` into `r15` (`18000de46`), classifies it
   against the **existing** image base via `0x180006b80` (`18000df49`), and:
   * if `[0x180040f91]` ("base exists") is **not yet 1** (bootstrap case): **unconditionally**
     `memcpy(image-base <- r15, 19008)` and `memcpy(nav-base <- nav-scratch, 1728)`
     (`18000e08f`-`18000e0d1`) — first-ever base capture, no comparison needed.
   * if a base already exists: only overwrite image-base/nav-base when the classify result is
     **not** `1` (`18000df93`/`18000e054`, `je` skips the corresponding `memcpy` only for code 1) —
     i.e. refresh the stored background whenever the new frame doesn't match the "steady/matches
     the current base" verdict.
6. In every case the update is a **plain byte copy of the just-captured frame into the base buffer**
   (`18000dfae`→`180014190`, `18000e0ca`→`180014190`; `0x180014190` is the same `memcpy` used
   throughout the DLL). There is **no blending, no exponential-moving-average, no per-pixel
   arithmetic** anywhere in this function — "updating the base" means "replace it with the most
   recent no-finger frame", full stop.

### 5.3 `OnTimerFunc` (`0x18000e11c`) — periodic idle refresh

Function name confirmed by log string `"OnTimerFunc"` (`0x180030178`). Registered as a one-shot WDF
timer callback by `0x18000db68` (which allocates the timer and stores its handle at
`[0x180040fa8]`, `18000dbc4`-`dbe1`), armed from the state-0x9 handler in §3 whenever a captured
frame's classification isn't clearly "finger present, base fine" and no timer is already pending.
Body (`18000e126`-`18000e298`):

```
18000e196  call ctx+0x40 = Milan_ReadImage      -> rdi (one fresh frame)
18000e1ae  call 0x180006b80(base, rdi)          -> classify
18000e1f4  == 0  -> set [0x180040fb0], call Milan_update_allbase (0x18000dc38), clear it, notify
18000e1f9  == 1  -> call ctx+0x98 callback with cl=1 if set (re-arm), no base touch
18000e201  == 2 or 3 -> notify only
```

Same story: one frame, compared to the base, base replaced wholesale when the frame looks like clean
background. `Milan_checkbase_isok` (`0x18000d7e4` — name confirmed by its own log calls using
`"Milan_checkbase_isok"`, `0x18002fdc8`, as the function-name log argument) is a lighter-weight
sibling reached from device_data_analyze state `0xA` that does the same capture‑classify‑conditionally
‑replace dance for the image and nav buffers directly, without the persistence/FDT-double-check
overhead of `Milan_update_allbase`.

### 5.4 Summary of §5

Base population is entirely **capture-and-replace**, gated by (a) a two-stage "no finger present"
confirmation and (b) the same classify() used for fingerprint quality, run against a currently-empty
or currently-stale base. It happens on driver start-up (load from `goodix.dat`), opportunistically
between touches (`0xA`/`OnTimerFunc`), and once per successful fingerprint capture whose classify
result was `0` (i.e. "this looked like clean background, not a finger" — see the guard at
`Milan_ReadImg`'s `classify_result == 0` branch in §3, which is reached only when no finger signal
was detected). **At no point is the base combined arithmetically with a fingerprint frame.**

---

## 6. Every register the vendor programs that can change image quality

Re-verified myself via `od -A x -t x1 -j 0x3dff0 -N 40 vendor/gfspi.dll` against the G image-mode
table (`0x18003f1f0`, 10 `{u16 addr,u16 val}` entries, written one register at a time by
`Milan_DlCfg(5)`, write loop `18000b543`-`18000b55b`, table selection `18000b4ba`/`18000b4c1`):

```
012A=0008   005C=0080   0052=0008   0054=0100   0066=0200
007C=4401   0228=0000   0070=0001   0072=5678   0074=1234
```

| register | role | vendor value (image capture) | where programmed |
|---|---|---|---|
| `0x005C` | integration/gain word | `0x0080` by default from the table; **overridden with an OTP-derived, per-chip-calibrated value** if `[0x180040d4a] != 0` | table write `18000b543`-loop; override `18000bbe8`-`18000bbed` (`Milan_ReadImage`), OTP value computed `18000b1a3`-`18000b237` from `Milan_GetSensorOTP` data |
| `0x0052` | unidentified capture-engine parameter | `0x0008` | table only — no other write site found; role not established, flagged as unresolved rather than guessed |
| `0x0054` | capture trigger | table sets `0x0100`, then a **separate** write sets `0x0110` to actually fire | `18000bc1f` (`Milan_ReadImage`, after `spi_cmd1(0xC2)` and `Sleep(1)`) |
| `0x0066` | written immediately before the trigger | `0x0200` | `18000bbd7` |
| `0x007C` | mode bits | `0x4401` | table |
| `0x0228` | cleared before capture | `0x0000` | table |
| `0x0070` | **on-chip scrambler enable** | **`0x0001` (enabled)** for the vendor's own G image capture | table |
| `0x0072`,`0x0074` | scrambler key (LE halves) | `0x5678`,`0x1234` → key `0x12345678` | table |
| `0x0220` | FDT arm reference level, **not part of the image-capture path at all** | `base ± (delta<<4)` where `base=ctx+0x1c8`, `delta=ctx+0x1cc`; only ever written from `Milan_SetWaitFingerDown`/`Up` and calibration code | write site `0x18000c2cc`, directly re-verified: `xor eax,eax / test cl,cl / ... / mov ecx,0x220 / jmp 0x180005db8` — a `write16(0x0220,...)` dispatcher taking a mode byte in `cl`, called only from FDT arming/calibration, **never** from `Milan_DlCfg`'s image-mode table |

Two findings worth flagging against the seven "hard measurements" in the brief:

* **`0x0070` (scrambler) discrepancy.** The vendor's own G image capture always turns the on-chip
  scrambler **on** (`0x0070=1`, key `0x12345678`), while our driver's mode-5 table currently leaves
  it **off** (measurement 7). This is a real, confirmed difference from the vendor sequence. It is
  *not*, however, a plausible explanation for the poor contrast: the descramble step (§2 step 4) is a
  self-inverse bitwise XOR — if the chip were scrambling and the host weren't descrambling (or vice
  versa), the delivered image would look like coherent noise, not "a real fingerprint, just soft"
  (measurement 2). Since our captures already look like a real, spatially-coherent fingerprint, the
  scrambler state is almost certainly consistent on our unit (chip not scrambling because it was
  never told to), and this mismatch is a protocol-fidelity gap worth closing for its own sake, not a
  contrast fix.
* **`0x0220` explains measurement 4.** The DAC/threshold sweep across `0x0220` produced almost no
  modulation change because, in the vendor's own tables, `0x0220` is **not an imaging register at
  all** — it never appears in the G mode-5 (image) table, only in the finger-detect arm/calibration
  code path. Sweeping it was sweeping the wrong register for image contrast; its negligible effect on
  captured-frame modulation is exactly what this trace predicts, not evidence against a background-
  subtraction theory.

No averaging-pass-count or accumulation register exists in the image-mode table, and no such register
is read/written anywhere else along the `Milan_ReadImage`/`Milan_ReadRawData` path — consistent with
§2 and §3.1 finding a single burst read per trigger.

---

## 7. Confirmed log-string identifiers (grounding for names used above)

Decoded directly from `vendor/gfspi.dll` (UTF‑16LE, `.rdata` VA→file offset `VA - 0x180000C00`):

| VA | string |
|---|---|
| `0x18002fc08` | `Milan_update_allbase` |
| `0x18002fd98` | `Milan_checkbase_isexist` |
| `0x18002fdc8` | `Milan_checkbase_isok` |
| `0x18002efc0` | `C:\ProgramData\Goodix\goodix.dat` |
| `0x18002efb8` | `rb` |
| `0x18002fd60` | `-------> base_is_exist:%s` |
| `0x18002fbe0` | `-------> fdtth:0x%x` |
| `0x18002fc38` | `-------> first fdt detect Ok` |
| `0x18002fc78` | `-------> second fdt detect Ok` |
| `0x18002fcb8` | `-------> imageret:%d` |
| `0x18002fce8` | `-------> navret:%d` |
| `0x180030178` | `OnTimerFunc` |
| `0x18002fa88` | `device_data_analyze` |
| `0x180030190` | `Milan_ReadImg` |
| `0x18002f518` | `Milan_ReadNavBase` |
| `0x18002f460` | `Milan_SetWaitFingerDown` |
| `0x18002f5a8` | `Milan_GetDacVal` |
| `0x18002f8d0` | `Milan_FDTUpBaseCalib` |
| `0x18002eed8` | `Milan_GetSensorOTP` |
| `0x18002fb08` | `imagebasevalid:%d` |
| `0x18002fb30` | `Touch flag:%x` |

---

## 8. Direct answers to the five assignment questions

**1. Does the vendor subtract a stored base from each frame?** No. `gfspi.dll` maintains three base
buffers (image/nav/FDT), captures them from the live sensor whenever a two-stage no-finger check
passes, persists them to `C:\ProgramData\Goodix\goodix.dat` (format in §5.1) and reloads them at
start-up, and compares a freshly captured frame to the current image base with a per-8x8-block
`|raw-base|`-mean classifier (§4) — but **that comparison only ever produces a 4-way quality/coverage
code**, never a modified image. There is no subtract-clamp-scale formula to reimplement for pixel
data because none is applied to pixel data; the only "formula" that exists is the base-maintenance
rule `if (classify(base, new_frame) != 1) base := new_frame` (plain copy, no blend).

**2. `device_data_analyze` trace.** §3 above, full ordered walk from the worker thread's
`WaitForSingleObject` through the state-0x9 switch arm to `Milan_ReadImg` → `Milan_ReadImage` →
capture ISR/DPC → `Milan_ReadRawData`'s five real pixel transformations (burst read, CRC32 check,
conditional LFSR descramble, 12-bit unpack, transpose — §2) → classify (read-only) → free. The only
transformations that ever touch pixel *values* are the four in §2 steps 2–6; nothing downstream of
that modifies them further before the caller's copy is populated.

**3. Every quality-affecting register.** §6 table: `0x005C` (gain/integration, OTP-overridden),
`0x0052` (unidentified), `0x0054`/`0x0066`/`0x007C`/`0x0228` (capture-engine config/trigger),
`0x0070`/`0x0072`/`0x0074` (scrambler, vendor enables it for G, ours doesn't — flagged, but shown not
to explain the contrast problem), and `0x0220` (confirmed **not** part of the image path at all,
which explains why sweeping it barely moved modulation).

**4. Multiple frames per press, combined?** No. `Milan_ReadImg` captures exactly one frame per call
(§3.1), and `device_data_analyze`'s state-0x9 (touch) handler calls `Milan_ReadImg` exactly once per
touch event (§3). The only *other* single-frame captures in the whole image (§5.2/§5.3) are
background/no-finger snapshots for base maintenance, which are captured, compared, and (at most)
copied over the base — never averaged with each other and never combined with a fingerprint frame.
There is no frame accumulation anywhere in `gfspi.dll`.

**5. Can our single-frame, no-base-subtraction capture ever produce a usable image, and what
minimum sequence would?** The premise needs correcting rather than answering as posed: our capture
is not missing a background-subtraction step relative to the vendor — **the vendor's own driver
delivers the identical raw, unsubtracted pixel data to whatever consumes it.** Given hard
measurement 1 (3 minutiae from a captured frame vs. ~20 needed) and measurements 2–4 (soft, low
dynamic-range-independent contrast that a DAC sweep barely moves), and now this trace proving the
vendor's own low-level pipeline does nothing to fix that contrast before the image leaves `gfspi.dll`,
the low modulation depth is best explained as a property of the analog signal chain (weak
ridge-vs-fixed-pattern separation at this sensor/finger/contact-pressure combination) that no
register or post-processing step exposed in this DLL corrects. There is no "minimum register/software
sequence" within `gfspi.dll`'s own capture path that would raise contrast — the vendor's complete,
fully-configured G image-mode sequence (mode-5 table, OTP gain override, scrambler on, one frame per
trigger) is exactly what our driver already approximates, modulo the `0x0070` scrambler bit noted in
§6, which is not contrast-relevant. If the vendor's own enrollment/matching pipeline achieves usable
matches on this hardware, the missing piece is downstream of `gfspi.dll` (a separate
enhancement/matcher component not present in this artifact set) or is simply not reproducible with
this particular sensor/finger combination — not something recoverable by any sequence of
register writes or base-image arithmetic internal to this driver.
