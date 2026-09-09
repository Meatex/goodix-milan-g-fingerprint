# How `gfspi.dll` (Milan-G) concludes a finger has left the sensor

Static analysis of `/home/skinny/Projects/fingerprint/vendor/gfspi.dll` via
`/tmp/gfspi.asm` (objdump, image base `0x180000000`). No hardware was accessed for
this report. Every claim below cites an instruction address; anything not directly
readable off the disassembly is marked **[INFERENCE]**.

The short answer: the chip's own analog front end (AFE) evaluates a 12-word
per-channel threshold table autonomously, on a fixed internal cadence, and raises
GPIO IRQ + status bit `0x0200` in register `0x0126` when the "up" condition is met.
The host's only job is to compute and load that table correctly before arming. The
earlier finger-up write-ups got the *table math* wrong (or omitted it); the
interrupt plumbing itself was already correct.

---

## 1. The down-transform (`0x18000ae34`) vs. the up-transform (`0x18000aebc`)

Both operate on a 12-entry `uint16` array (one entry per AFE channel, indices
0–11), which is later written verbatim into device registers `0x0084..0x009A`
by `0x18000c764` (see §2). Function boundaries: down-transform runs
`0x18000ae34`–`0x18000aeb8` (`ret`); up-transform runs `0x18000aebc`–`0x18000b08e`
(`ret`).

### 1.1 Down transform `0x18000ae34` — no OTP offset, ×128 scale

Loop bound `r11 = 0xc` (12 iterations) at `0x18000ae50`/`0x18000aeaa`. Per channel
`i` (`r8d`, incremented at `0x18000aea3`):

```
raw   = buf[i]                                   ; 0x18000ae5e
even  = raw & 0xFFFE                             ; 0x18000ae63-0x18000ae6a
if i in {8,9}:      buf[i] = (even << 7)         ; 0x18000ae86-0x18000ae90 (eax=i-8; ja skip; shl r10w,7)
elif i in {10,11}:  buf[i] = 0                   ; 0x18000ae95-0x18000ae9e (eax=i-0xa; ja skip; mov word,di=0)
else:                buf[i] = even*128 + (raw>>1) ; 0x18000ae6e-0x18000ae81 (imul ecx,0x80; add cx,dx)
```

No reference to the OTP `fdtth` global (`0x180040d4c`) anywhere in this function —
**confirmed by absence**: it is never loaded in `0x18000ae34`–`0x18000aeb8`.

### 1.2 Up transform `0x18000aebc` — OTP/default offset, ×256 scale, two phases

**Phase 1 — per-channel scaled value**, loop bound 12 at `0x18000afd1`/`0x18000afd5`,
body `0x18000af24`–`0x18000afce`. Source bytes are read as a packed little-endian
16-bit half-value per channel (`0x18000af35`-`0x18000af4a`, `shr r9w,1`).

Offset selection (exactly the two addresses named in the assignment):
```
cmp WORD[0x180040d4c], 0        ; 0x18000af4e  (fdtth)
je  0x18000af93
add r9w, WORD[0x180040d4c]      ; 0x18000af58  -- fdtth != 0: off = fdtth
jmp <continue>
0x18000af93: add r9w, 0x15      ; 0x18000af93  -- fdtth == 0: off = 0x15 (21)
```
So `v = (raw>>1) + off`, `off = fdtth` if the OTP field at `0x180040d4c` is
non-zero, else the literal `0x15`.

```
scaled = (v * 256) & 0xFFFF                       ; 0x18000af60-0x18000af64 (eax=0x100 loaded @0x18000af28)
if i in {8,9}:      result[i] = scaled            ; 0x18000af72-0x18000af7a (cmovbe cx,dx on (i-8)<=1)
elif i in {10,11}:  result[i] = 0                 ; 0x18000af82-0x18000afca ((i-0xa)<=1 -> mov word,r12w=0)
else:                result[i] = scaled | v        ; 0x18000af6e (or cx,r9w)
```

This mirrors the down-transform's channel classes exactly (0–7 full formula,
8–9 "scaled-only", 10–11 hard zero) but (a) always carries an additive offset
the down path never has, and (b) multiplies by `0x100` instead of `0x80` — a
full extra bit of scale versus the down table.

**Phase 2 — live-touch-gated overlay**, loop bound 12 at `0x18000b051`/`0x18000b055`,
body `0x18000afde`–`0x18000b04c`. The function's second argument (`rdx` →
`r15w`, a caller-supplied bitmap) is tested one bit per channel:
```
bit = (touchflags >> i) & 1        ; 0x18000afe5-0x18000afe8 (shr ax,cl; test al,1)
if bit == 1: leave result[i] alone  ; 0x18000afea (jne -> skip to next i)
else:
    hi = high_byte(result[i])        ; 0x18000afec/0x18000af f6/0x18000b024 (BYTE [rbp+i*2-0x1f])
    if fdtth == 0:  result[i] = (0x13   << 8) | hi   ; 0x18000b024-0x18000b031
    else:           result[i] = ((fdtth-2) << 8) | hi ; 0x18000afec-0x18000b011
```
The transformed 12 words are copied from the local staging buffer back into the
caller's buffer in place at `0x18000b057`-`0x18000b064` (`movups`/`movsd`).

**Why phase 2 matters for the finger-lift bug:** the caller that builds the live
"up" table (`0x18000ba4c`, see §2) passes the *current* register `0x00C8` value
as `touchflags` (read at `0x18000baab`-`0x18000bab0`, consumed at
`0x18000bb4d`/`0x18000bb52`/`0x18000bb55`). Per the hardware measurement in this
task, **`0x00C8` reads `0x0000` while a finger is present** — i.e. every bit is
0 — so phase 2's `else` branch fires for **every channel**, discarding the
phase-1 low byte and forcing every channel's high byte to `fdtth-2` (or `0x13`
by default). In the common case, the per-channel fine value from phase 1 is
almost entirely overwritten by this coarse, offset-derived byte. This is a
second, independent reason the additive offset in phase 1 is not cosmetic: it
also flows into the byte that phase 2 stamps across the whole table.

---

## 2. The runtime threshold tables `0x180040d80` (down) and `0x180040d98` (up)

Both are 12×`uint16` (24 bytes): `0x180040d80..0x180040d97` (down),
`0x180040d98..0x180040daf` (up). A third, adjacent table `0x180040d68..0x180040d7f`
holds the "nav/idle" FDT base and is seeded identically (see below).

**Seeding (compiled-in default, all three tables at once):** function
`0x18000c334` (reached from the `ctx+0x050` vtable slot — "store + program FDT
base" per `init-sequence.md`) copies the same 16-byte (`movups`+`movsd`, 12
words) caller-supplied blob into all three tables:
```
0x18000c342-0x18000c351   -> 0x180040d68 (nav)
0x18000c359-0x18000c368   -> 0x180040d80 (down)
0x18000c370-0x18000c386   -> 0x180040d98 (up)
0x18000c38e  call 0x18000c764  -- immediately programs 0x0084..0x009A from the nav copy
```

**Live recompute, down (`0x180040d80`):** a two-mode dispatcher `0x18000c81c`
selects by `cl`: `cl==0` tail-jumps (`0x18000c831`) into `0x18000b9a0` with
`rcx = &0x180040d80` (`lea` at `0x18000c826`). `0x18000b9a0`:
* null-checks the pointer (`0x18000b9a9`);
* writes the table's **current raw** bytes to the chip via SPI command `0xA2`,
  length `0x18` (`0x18000ba07`-`0x18000ba14`, `call 0x180005d54`);
* byte-swaps the 12 words in place (`0x18000ba1e`-`0x18000ba39`);
* applies the down-transform **in place** — `call 0x18000ae34` at `0x18000ba3e`.

**Live recompute, up (`0x180040d98`)**, two distinct call paths found in the
binary:
1. Inline, from the OTP/baseline routine at `0x18000b574`: it takes two raw
   12-word FDT-base scans (one via an inlined `0xA2` read at `0x18000b5da`,
   one via a call to the sibling reader `0x18000b7dc` at `0x18000b651`),
   builds a per-channel running minimum "measured baseline" in a local buffer
   (`0x18000b6af`-`0x18000b6c8`), then calls the up-transform directly —
   `call 0x18000aebc` at `0x18000b6ce` — and `memcpy`s the 12-word (24-byte,
   length taken from `ctx+0x228`) result straight into `0x180040d98`
   (`0x18000b6d3`-`0x18000b6ec`, `call 0x180014190` = memcpy). This is the path
   that ties the up-table to "finger-down works after calibrating
   `0x0084..0x009A` from a measured baseline" — the same baseline feeds both.
2. Via the same dispatcher as the down side: `0x18000c81c` with `cl==1` calls
   `0x18000ba4c` (`0x18000c83b`-`0x18000c842`) with `rcx = &0x180040d98`.
   `0x18000ba4c` mirrors `0x18000b9a0` (raw `0xA2` write of the table's current
   contents, byte-swap) but additionally reads register `0x00C8`
   (`0x18000baab`-`0x18000bab0`) and passes that snapshot as the up-transform's
   second argument at the final call — `call 0x18000aebc` at `0x18000bb55`,
   `rdx` loaded from the `0x00C8` snapshot at `0x18000bb4d`.

Both tables are physically committed to the device by the same writer,
`0x18000c764` (§ below), which is called separately by the "arm" functions in
§3 — the transform functions above only prepare the in-memory table.

---

## 3. `Milan_SetWaitFingerUp` (`0x18000c614`) end to end

Prologue `0x18000c614`; body ends `ret` at `0x18000c763`.

```
0x18000c629  call 0x18000c39c                 ; wake-from-sleep handshake; bail (-1) if it fails
0x18000c63a  rbx = &0x180040d98               ; the UP table (already computed per §2)
0x18000c644  call 0x18000c764(rbx)            ; program 0x0084,0x0086,...,0x009A from rbx (12 regs)
0x18000c652..0x18000c6a3  debug-log each of the 12 channel values (no device effect)
0x18000c6e8  mov cl,1 ; call 0x18000b410      ; Milan_DlCfg(1)  <- "the DlCfg argument"
0x18000c6a5  cmp WORD[0x180040d4c], 0         ; fdtth
0x18000c6f6  je 0x18000c739                   ; fdtth == 0: skip the 0x0082 merge entirely
   -- fdtth != 0 --
0x18000c704  v = read16(0x0082)
0x18000c717  edx = WORD[0x180040d4c]          ; fdtth
0x18000c722  sub dx, r14w                      ; r14w == 2 (set at 0x18000c64e) -> dx = fdtth-2
0x18000c728  shl dx,8                          ; (fdtth-2) << 8
0x18000c72c  or  dx, (v & 0x00FF)              ; keep v's low byte, replace high byte
0x18000c734  write16(0x0082, dx)
0x18000c739  write16(0x0228, 0)                ; clear the FDT-arm status latch
0x18000c745  spi_cmd1(0xC1)                    ; ARM
0x18000c74c  return 0
```

`Milan_DlCfg(1)` (`0x18000b410`) is a table dispatcher: `cl==1` selects register
table `0x18003f298` (12 entries, or the 14-entry "alt" `0x18003f378` when
`ctx+0x128 ∈ {0x10,0x13}`) and writes each `(addr,val)` pair via `0x180005db8`
in the loop at `0x18000b543`-`0x18000b55b`. That table includes
`0082 = 0x1380` — the compiled-in default for register `0x0082`, whose high
byte `0x13` is exactly the phase-2 default constant from §1.2. So the
`0x0082` sequence for an up-arm is: DlCfg(1) sets `0x0082 = 0x1380`, then (only
if OTP `fdtth != 0`) the code above overwrites just the high byte with
`fdtth-2`, leaving `0x0082 = ((fdtth-2)<<8) | 0x80`.

For comparison, the sibling function `Milan_SetWaitFingerDown` (`0x18000c518`,
not asked for in detail but needed as a control) performs the same shape of
merge at `0x18000c5a7`-`0x18000c5e8` but **without the `-2`**: it ORs the *plain*
`fdtth` into `0x0082`'s high byte. The `-2` is unique to the up arm and is the
same "arm the trip point slightly earlier/later than the down threshold"
hysteresis idea reflected in the per-channel table math (§1.2's `fdtth-2`
phase-2 overlay).

---

## 4. Why an up-arm fires ~23 ms later regardless of finger state when the offset is omitted

The chip's AFE compares live channel readings against the loaded threshold
words in `0x0084..0x009A` (plus the coarse byte in `0x0082`) **autonomously**;
the host only loads the table, clears `0x0228`, issues `spi_cmd1(0xC1)`
(`0x18000c747`), and then blocks on an event (see §5 — there is no polling of
this condition). The DlCfg(1) table loaded moments earlier programs the chip's
own sniff/report cadence (`0x0056=0x2A02`, `0x0058=0x0005`, etc., written by
`0x18000b410`); that cadence is fixed at arm time and is **not** a function of
the threshold values. The measured ~23 ms is therefore the chip's own first
autonomous FDT-up sample tick — independent of finger state.

If the additive offset (`+0x15` default, or `+fdtth` from OTP, `0x18000af58`/
`0x18000af93`) is dropped when building the up table, the per-channel words
end up numerically at (or below) the *down* threshold — the same signal level
that is, by construction, already exceeded while a finger sits on the sensor
(that is what "finger-down" detection means). The up comparator is then being
asked "is the signal still above a threshold it never had to rise past,"
which is trivially true from the first sample onward. So at the very first
autonomous evaluation — the fixed ~23 ms tick — the chip immediately raises
`0x0126` bit `0x0200` and the host's ISR (§5) fires, regardless of whether the
finger actually lifted. This reproduces exactly the measured symptom ("reports
`0x0200` at ~23 ms after every arm regardless of finger state"): the timing is
real hardware cadence; the *event* is spurious because the threshold was never
moved.

**Is adding the offset alone sufficient? No — [INFERENCE argued from the code,
not measured].** Three more pieces of the same table-build path have to be
replicated together, or the register content the vendor driver would have
produced is still not reproduced:

1. **Scale factor.** The up path multiplies by `0x100` (`0x18000af64`), the
   down path by `0x80` (`0x18000ae77`) — a different fixed-point scale, not
   just an additive shift. Adding `+0x15` but keeping the down path's ×128
   scale produces the wrong absolute register value.
2. **The `0x00C8`-gated phase-2 overlay** (§1.2). Since `0x00C8` reads `0x0000`
   with a finger present (measured fact #5 in this task), this overlay fires
   for every channel in the common case and substitutes `fdtth-2`/`0x13` into
   every channel's high byte — a homebrew transform that only adds the offset
   in phase 1 and skips phase 2 will still diverge from the vendor's table.
3. **The `0x0082` merge uses `fdtth-2` for the up arm**, not the plain `fdtth`
   used for the down arm (`0x18000c722` vs. `0x18000c5cf`-`0x18000c5da`). Using
   the down arm's merge for the up arm reintroduces the same "trip point not
   actually raised" problem at the register-0x0082 coarse level even if the
   per-channel table is fixed.

---

## 5. Interrupt-driven, not polled

The finger-lift signal is delivered exclusively through the GPIO/WDF interrupt
line; there is no register-polling loop anywhere in this path.

* ISR `0x18000a470` is installed at `ctx+0x118` (`0x18000a82b`-`0x18000a832`)
  and reached from the WDF interrupt callback chain
  (`0x180003a90`→`EnterCriticalSection` `0x180003ae7`→`0x180005cb0`).
* On entry it reads `0x0126` exactly once per edge:
  `mov ecx,0x126; call 0x180005d74` at `0x18000a4a8`-`0x18000a4ad`, masks with
  `0x07FF` (`0x18000a521`-`0x18000a529`), and decodes the result:
  * `== 0x0008` (image ready) → `0x18000a52c`
  * `== 0x0002` (FDT-down) → `0x18000a561`
  * `& 0x0010` (ESD) → `0x18000a5f1`
  * `∈ {0x0080,0x0082}` → `0x18000a64e`-`0x18000a665`
  * `== 0x0200` (**FDT-up**) → `0x18000a670`
  * `& 0x0400` (recal) → `0x18000a6df`
* The FDT-up branch (`0x18000a675`-`0x18000a6a3`): writes the same bits back to
  `0x0124` to acknowledge/clear the cause (`0x18000a67a`), and — only if the
  driver's own "armed for up" marker `ctx+0x148 == 0xF1` is set (that marker is
  written at `0x18000c505`, immediately after `Milan_SetWaitFingerUp` returns
  successfully) — advances `ctx+0x14c` to state `0xA`.
* Every recognized branch falls through to the common tail at `0x18000a748`,
  which calls `SetEvent` (import thunk `0x18002d368`) on `ctx+0x1e0`
  (`0x18000a74f`-`0x18000a756`), waking the worker thread that is parked in
  `WaitForSingleObject(ctx+0x1e0, INFINITE)`.
* There is no loop anywhere in this function, or in the arm sequence in §3,
  that re-reads `0x0126` waiting for `0x0200` to appear. The **only**
  register-polling loop near this code is the unrelated wake-from-sleep
  handshake in `0x18000c39c` (`read16(0x000E) == 0x0010`, max 6 tries,
  `Sleep(1)` between tries, `0x18000c3bc`-`0x18000c3ee`), which runs once
  before *arming* (waking the chip out of low-power sleep) and has nothing to
  do with detecting the lift itself.

**Conclusion:** the vendor driver's finger-lift path is entirely
interrupt/event driven. It never polls a status register waiting for the "up"
condition; the chip's AFE decides the condition autonomously against the
loaded threshold table and signals it once via GPIO IRQ + `0x0126` bit
`0x0200`.

---

## 6. Concrete recipe for correct finger-up detection

To reproduce the vendor's finger-up arm/detect sequence in a from-scratch
driver:

1. Obtain a fresh 12-word raw baseline the same way the vendor does — read the
   raw FDT scan (SPI cmd `0xA2`, 0x18 bytes) at least once (down calibration
   already needs this per this task's item 3), byte-swap to host order.
2. Build the down table with `D(raw)` from §1.1 (no offset, ×128 scale,
   channels 8/9 scaled-only, 10/11 zero) and program it via the same
   register writer semantics as `0x18000c764` (`write16(0x0084 + 2*i, val[i])`
   for `i = 0..11`).
3. Build the up table with `U(raw, off, touch)` from §1.2:
   * `off = fdtth` (OTP, `0x180040d4c`) if non-zero, else `0x15`.
   * per-channel: `v = (raw[i]>>1) + off`; scale by `256`; classes 0–7 / 8–9 /
     10–11 exactly as in §1.2 phase 1.
   * phase 2: read register `0x00C8` right before finishing the table; for
     every channel whose bit is 0 in that snapshot (in practice: every
     channel, since `0x00C8` reads `0x0000` with a finger present), replace
     the channel's high byte with `fdtth-2` (or `0x13` if `fdtth==0`),
     keeping phase 1's high byte as the new low byte.
   * program the result to `0x0084..0x009A`, same writer as step 2.
4. Load `Milan_DlCfg(1)` register set (table `0x18003f298`/`0x18003f378`,
   §3) — this sets the chip's autonomous sniff cadence (~23 ms first tick)
   and the default `0x0082 = 0x1380`.
5. If OTP `fdtth != 0`: `write16(0x0082, ((fdtth-2)<<8) | (read16(0x0082) &
   0xFF))`. If `fdtth == 0`, leave `0x0082` at the DlCfg(1) default.
6. `write16(0x0228, 0)`; `spi_cmd1(0xC1)` to arm.
7. Do **not** poll. Wait for the GPIO interrupt; on it, `read16(0x0126)`,
   check `& 0x07FF == 0x0200`, `write16(0x0124, <value just read>)` to
   acknowledge, and treat that as the finger-up event.

Skipping step 3's offset (or its scale/overlay siblings) collapses the up
threshold onto the already-exceeded down threshold, so step 7's condition is
satisfied on the very first autonomous chip sample after step 6 — reproducing
the measured "`0x0200` at ~23 ms after every arm regardless of finger state."
