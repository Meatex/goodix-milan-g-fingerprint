# Finger-up re-verification (Milan-G, `gfspi.dll`)

Static analysis only, from scratch. No hardware was touched to produce this document.
Every claim cites an instruction address in `/tmp/gfspi.asm` (objdump, image base
`0x180000000`) or a `file:line` in our own driver; anything not directly readable off
the disassembly is marked **[INFERENCE]**. `docs/lift-path.md`'s conclusions are treated
as claims, re-derived independently below, and either confirmed or corrected — never
assumed.

**Short answer up front:** the vendor low-level driver's up-path plumbing (transform,
tables, arm sequence, ISR routing) is materially as `lift-path.md` described it, and my
own re-derivation of the transform arithmetic and the table diffs agrees with it byte
for byte. What is *not* as `lift-path.md` assumed is what happens on our side: our own
driver (`libfprint/libfprint/drivers/goodixspi.c`) never actually implements the
vendor's up-transform (`0x18000aebc`) — it reuses the *down*-transform
(`goodixspi_compute_fdt_thresholds`, `goodixspi.c:296-312`) for both directions, just
fed a different raw baseline. That is sufficient by itself to produce exactly the
measured symptom ("`0x0200` fires ~23 ms after arming regardless of finger state") per
`lift-path.md`'s own §4 argument, with no need to invoke damaged hardware. §5 gives the
concrete, addressed fix and what to test before concluding the part is undetectable.

---

## 1. Register `0x00C8` — what populates it, and when it is meaningful

### 1.1 Every site that reads it, and what each does with the value

`0x00C8` is read at exactly five sites in the whole image via `reg_read16`
(`0x180005d74`); grep for `mov ecx,0xc8` immediately preceding a call to
`0x180005d74` finds all of them:

| site | function | what happens to the value |
|---|---|---|
| `0x18000b9bb` | `Milan_GetFdtDownReg` (`0x18000b9a0`) | **logged only** (`0x18002f850` format), never passed to the down-transform call at `0x18000ba3e` (`call 0x18000ae34` takes one argument, the buffer — confirmed by re-reading the call site, `rcx=rbx` only, no `rdx`) |
| `0x18000baab` | `Milan_GetFdtUpReg` (`0x18000ba4c`) | reloaded at `0x18000bb4d` (`movzx edx,[rsp+0x60]`) and passed as the **second argument** to the up-transform, `call 0x18000aebc` at `0x18000bb55` (`rcx=rbx` buffer, `rdx=`touchflags) |
| `0x18000e4f5` | `device_data_analyze`, state 9 (`0x18000e487`) | logged as `"Touch flag:%x"`, stored to `[0x180040ffc]`; **not otherwise consumed** in this function |
| `0x180008bee`, `0x18000a44a` | milanF-family code (`GxF_*`, near `0x180008be9`/`0x18000a445`, both store into `0x180040c58`/`0x180040cf0` which are milanF context fields) | milanF only — this unit takes the milanG path (`chipid>>8==0x2208`, `init-sequence.md` §1), so these are not exercised |

So on this chip there are only three live readers, and **only one of them — `Milan_GetFdtUpReg` — actually *uses* the value**; the other two read it purely for diagnostic logging. This confirms `lift-path.md`'s §1.2/§2 claim that `0x00C8` feeds the up-transform's phase-2 overlay, and additionally shows it is *not* unique to the up path — the down-table refresh (`Milan_GetFdtDownReg`) reads the same register on every pass and throws the value away. That is direct evidence the register is cheap/always-available to read, not something gated behind a mode the down path avoids.

### 1.2 No write, no strobe, no enable bit exists for it

Grepping every `write16` (`ecx=0xC8` immediately before `call 0x180005db8`) in the
entire image returns **zero hits**. `0x00C8` is never written by the driver. Nothing in
either `Milan_GetFdtDownReg` or `Milan_GetFdtUpReg` issues a command byte, a different
register write, or any delay between "acknowledge the interrupt" and "read `0x00C8`" —
it is read with the same bare `read16` used for every other status register, no
different in kind from reading `0x0126`.

**[INFERENCE, moderately confident]** The value must therefore be populated
autonomously by the chip's own AFE, as a byproduct of its free-running FDT sample
cycle (the same cycle `lift-path.md` §4 already established runs on its own ~23 ms
cadence, independent of host action).

### 1.3 The one register that plausibly gates it: `0x00CA`

Searching every `write16(0xCA, …)` (`ecx=0xca` before `call 0x180005db8`) in the milanG
code path finds it written in exactly one place: the static table
`Milan_DlCfg(0)` (`0x18003f260`, entry `00ca=0006`) — i.e. **only as part of arming
finger-*down***. It is:

* **not** written by `Milan_DlCfg(1)` (finger-up arm, `0x18003f298` — no `0xCA` entry at
  all, confirmed against the raw table dump in §2);
* explicitly **zeroed** by `Milan_DlCfg(2)` (idle/post-reset, `0x18003f2d0`,
  `00ca=0000`);
* left untouched by the inline calibration/baseline-scan sequence `0x18000b7dc` (12
  writes, `0xBA,0x12A,0x22,0x24,0x80,0x5C,0x56,0x58,0x82,0x66,0x7C,0x20` — no `0xCA`).

So `0x00CA` is a **one-shot enable that is set to `0x0006` only when arming for
finger-down, and is never re-asserted or cleared by anything else in the down→up
cycle** (up-arm's own table doesn't touch it, and the fresh-baseline scan before it
doesn't either). It never appears anywhere as a *read*, so its purpose can't be
confirmed from consumption — but the fact that it is written to a non-zero value
exclusively in the one config (`down`-arm) that is documented to have a genuinely
working comparator (down detection works on this hardware per the task's own framing),
and zeroed exactly in the idle table, makes it **[INFERENCE]** the most likely
"enable the per-channel comparator/touch-latch logic" bit on this part. If it is that,
then as long as an up-arm is reached *by first arming down* (the normal cycle — see
§4), `0x00CA` is still `0x0006` by the time `0x00C8` is read, because nothing in
between clears it.

### 1.4 Why our own hardware read `0x0000` — and why that is not necessarily wrong

`lift-path.md` §1.2 already anticipated a `0x0000` reading and built it into the
formula (phase-2's `else` branch, taken for every channel when the bitmap is all
zero). Re-reading `0x18000aebc` byte-for-byte (§3 below) confirms that code path is a
normal, handled case, not a fallback for an error condition — Goodix's own driver is
written to tolerate `0x00C8 == 0` and still produce a sane table (coarse byte =
`fdtth-2` or the literal `0x13` default, applied uniformly).

Two explanations remain open, and static analysis cannot fully separate them:

1. **[INFERENCE]** `0x00C8` is a transient, edge-latched "which channel just tripped
   this sample" bitmap tied to the AFE's own ~23 ms tick (§4 of `lift-path.md`), and is
   only non-zero for a narrow window immediately following a state transition. The
   vendor always reads it as the very next SPI transaction after acking an FDT-down
   IRQ (`Milan_GetFdtUpReg` is called synchronously from the ISR→worker handoff, with
   nothing but a fresh `0xA2` scan in between). A "cold" read — disconnected from a
   just-fired FDT-down edge — could plausibly always read back `0`, which matches
   measurement #6 without implying malfunction: `0x0000` is genuinely how the register
   would read most of the time, by design.
2. `0x00C8 == 0` really is the steady value on this part (weak AFE coupling per
   measurement #2/#4 could mean no channel ever crosses whatever internal threshold
   populates the bitmap) — in which case the phase-2 `else` branch is not a corner
   case here, it is *the* case, and that is fine: it is exactly what the vendor's own
   code is written to handle.

Neither explanation requires "reading it at the wrong time" to be fixed for the
*table math* to be correct — `lift-path.md`'s recipe already uses the all-zero
fallback path. This is a secondary register, not the reason the earlier attempt
misfired; §7 identifies the actual gap.

---

## 2. `DlCfg` tables `0x18003f298` (up) and `0x18003f378` (up, alt) vs. `0x18003f260` (down) and `0x18003f3b0` (down, alt)

Raw entries (already correctly listed in `docs/init-sequence.md` §4 and cross-checked
here against the write loop at `0x18000b543`-`0x18000b55b`, stride 4 bytes, LE
`u16 addr` then LE `u16 value`):

| reg | down (`0x18003f260`) | down-alt (`0x18003f3b0`) | up (`0x18003f298`) | up-alt (`0x18003f378`) |
|---|---|---|---|---|
| `0x00BA` | `0x8001` | `0x8000` | `0x8001` | `0x8000` |
| `0x012A` | **`0x0082`** | `0x0082` | **`0x0200`** | `0x0280` |
| `0x0022` | `0x2001` | `0x2001` | `0x2001` | `0x2001` |
| `0x0024` | `0x0014` | `0x0014` | `0x0014` | `0x0014` |
| `0x00CA` | **`0x0006`** | `0x0000` | *(absent — untouched)* | `0x0000` |
| `0x0080` | **`0x0001`** | `0x0001` | **`0x0003`** | `0x0003` |
| `0x005C` | `0x0100` | `0x0100` | `0x0100` | `0x0100` |
| `0x0056` | `0x2A02` | `0x240C` | `0x2A02` | `0x240C` |
| `0x0058` | `0x0005` | `0x0005` | `0x0005` | `0x0005` |
| `0x0032` | *(absent)* | `0x0208` | *(absent)* | `0x0208` |
| `0x0082` | **`0x1580`** | `0x1580` | **`0x1380`** | `0x1380` |
| `0x0066` | `0x0200` | `0x0200` | `0x0200` | `0x0200` |
| `0x007C` | `0x4401` | `0x4400` | `0x4401` | `0x4400` |
| `0x0020` | `0x4010` | `0x4010` | `0x4010` | `0x4010` |

(The alt tables are gated by `Milan_DlCfg`'s own `cmp DWORD [rax+0x128],0x10` /
`0x13` test at `0x18000b4f3`/`0x18000b4fb`, `rax` there loaded from `0x180040d20`
— the *device*-context pointer. This is a **different** `+0x128` field from the
op-table's `[0x180040dc0+0x128]` = `0x180040ee8` boolean flag that gates
`device_data_analyze`'s state-9 capture-vs-touch-detect branch, §4. `init-sequence.md`
conflated the two; correcting that here since it matters for whether the alt tables are
reachable — I found no writer of the device-context field anywhere in the image, so
by the same "written 0/1 only, never 0x10/0x13" argument the primary tables are what
actually load in this build. Not otherwise load-bearing for finger-up.)

Exactly four registers differ between down-arm and up-arm (ignoring `0x0082`'s
high-byte OTP merge, already fully documented in `lift-path.md` §3): `0x012A`,
`0x00CA`, `0x0080`, and `0x0082`'s low nibble stays `0x80` in both — so really three
distinct control points.

### 2.1 `0x012A` — an interrupt/condition **enable mask**, not a single-value compare

Cross-referencing every table that sets `0x012A` shows its value always equals (or is a
superset of) the exact status-bit pattern the arm is waiting to see reported in
`0x0126`:

| table | `0x012A` | matches `0x0126` bit(s) |
|---|---|---|
| down-arm (mode 0) | `0x0082` | `0x0002` (FDT) `\| 0x0080` (the "state 0x0F" group the ISR also branches on, `0x18000a64e`-`0x18000a665`) |
| up-arm (mode 1) | `0x0200` | `0x0200` (FDT-up) exactly |
| up-arm-alt (mode 1 alt) | `0x0280` | `0x0200 \| 0x0080` |
| image capture (mode 5, `0x18003f1f0`) | `0x0008` | `0x0008` (image ready) exactly |
| nav capture (mode 6, `0x18003f218`) | `0x0008` | `0x0008` exactly |
| mode 3 (`0x18003f338`) | `0x0002` | `0x0002` (FDT-down, without the `0x80` group) |
| inline raw-baseline scan (`0x18000b7dc`, twice: `0x18000b818` and again at `0x18000b91b` right before `cmd 0xC1`) | `0x0000` | *nothing* — explicitly disarms all autonomous reporting while doing a raw sample-only scan |

Five independent instances (down, up, up-alt, image, nav) all agree: **the value
written to `0x012A` is a bitmask of which `0x0126` condition bit(s) the AFE's
autonomous logic is allowed to raise**, and the calibration path proves the point
by writing `0` to explicitly suppress all of them during a raw scan. This is the
answer to "anything that looks like a comparator direction or polarity control" at the
*condition-select* level: it does not encode direction, but it is the register that
determines *which* condition (up vs down vs image-ready) the AFE is currently
evaluating at all.

### 2.2 `0x0080` — the best candidate for comparator *direction*

`0x0080` is written **exactly twice** across the whole image with two values,
`0x0001` and `0x0003` — never anything else, in any of the four tables above, and
(cross-checked in `docs/init-sequence.md` §4) identically in the milanF tables too
(`0x18003f0a8` down `=0x0001`, `0x18003f0d0` up `=0x0003`). It is **never read back**
anywhere in the image (no `read16(0x80)` site exists) — consistent with it being a
write-only mode/config bit for the AFE rather than something the host polls.

Down and up differ by exactly bit 1 (`0x0002`): down leaves it clear, up sets it. Given
`0x012A` already establishes *which* condition is armed, and `0x0080` is the only other
config register that toggles between the two arms, **[INFERENCE]** bit 1 of `0x0080` is
the comparator's polarity/direction select — "trip when the signal falls below
threshold" (up) vs. "trip when it rises above" (down). I found no confirming *read* of
this bit anywhere in the binary, so this cannot be elevated past inference from static
analysis alone, but it is the only register whose write pattern is consistent with
that role across all four tables and both chip families.

---

## 3. Semantics of the two bytes in `0x0084..0x009A`

Re-derived directly from the instructions (not assumed from prior prose).

### 3.1 Down-transform (`0x18000ae34`) — one opaque scalar per channel, no explicit hi/lo split

For channels 0-7 the stored word is (`0x18000ae5e`-`0x18000ae81`):

```
even = raw & 0xFFFE
w    = (even * 128 + (raw >> 1)) mod 65536
```

Working the bit arithmetic through: `even*128 = even<<7`. For `even < 512` this shift
does not overflow 16 bits and lands *entirely in the high byte* (`high_byte(w) =
even>>1`), and since `raw>>1 == even>>1` when `raw` is even, the low byte comes out
equal to the high byte — a genuine "same byte twice" pattern, but **only in that small-
value regime**. For `even >= 512` (i.e. most of a 12-bit ADC's range — the pixel data
alone averages 1666 counts per the task's own measurement #2) the `<<7` overflows past
bit 15 and wraps modulo 65536, so the two bytes generally do **not** match (worked
example: `raw=1666` → `w=0x4441`, bytes `0x44`/`0x41`, not equal). The down-transform
is a single opaque 16-bit scalar computed by one un-decomposed formula; it carries no
code that treats the high and low byte as independently meaningful. This *is* why the
assignment's framing ("the down path writes the same byte twice so the layout is
unobservable there") holds procedurally even though it is not literally true at every
raw value: down never *recombines* two different sources into the two bytes, so nothing
in that path can tell you what each byte independently means.

### 3.2 Up-transform (`0x18000aebc`) — explicit two-source recombination

Phase 1 (`0x18000af24`-`0x18000afce`) computes, per channel, `v = (raw>>1) + off`
(`off = fdtth` from OTP if non-zero else the literal `0x15`, `0x18000af4e`-`0x18000af93`)
then `scaled = (v*256) mod 65536`, `result = scaled | v` — the same "same-byte-when-
small, overlapping-when-large" shape as the down path, for the *same* structural
reason (`v*256 == v<<8`).

Phase 2 (`0x18000afde`-`0x18000b04c`) is where the two bytes get **independently,
explicitly assigned from two different sources** — this is the part that actually
answers the question:

```
bit = (touchflags >> i) & 1
if bit == 0:
    hi = high_byte(phase1_result[i])           ; 0x18000afec/0x18000b024
    new_hi = (fdtth != 0) ? (fdtth - 2) : 0x13  ; GLOBAL, same for every channel
    result[i] = (new_hi << 8) | hi              ; 0x18000b00a / 0x18000b02e
```

That is unambiguous: the **low byte becomes phase-1's own high byte** (a per-channel,
individually-measured fine value), and the **high byte is overwritten with a value that
is identical across all twelve channels** (`fdtth-2` from OTP, or the compiled default
`0x13`). So the register format is **coarse-global-byte (high) + fine-per-channel-byte
(low)**, not a two-sided min/max window (nothing compares the two bytes against each
other or treats one as a ceiling and the other a floor) and not a plain duplicated
single threshold (down's own arithmetic already shows the "duplicate" is a coincidence
of small values, not a designed invariant). It matches the same convention `0x0082`
uses (§ below): `0x0082`'s low byte is a fixed `0x80` written by the static table and
never touched per-channel, and its high byte is the coarse OTP/default level
(`fdtth`/`fdtth-2`/`0x15`/`0x13`) — `0x0082` is effectively the "channel 12"/master
register using the identical hi=coarse/lo=fine split that phase 2 imposes on
`0x0084..0x009A`.

---

## 4. Full press-to-lift order, and where a fresh base read happens

Traced directly from `GxG_InterruptIrq` (`0x18000a470`) and `device_data_analyze`
(`0x18000e29c`), including two op-table slots not previously documented:
`ops+0xf0 = 0x18000c81c` (the `Milan_GetFdtDownReg`/`Milan_GetFdtUpReg` dispatcher,
confirmed by the `GxG_MilanOpen` assignment at `0x18000a88f`-`0x18000a896`) and
`ops+0xf8 = 0x18000b574` (`Milan_FDTUpBaseCalib`, assigned at `0x18000a85a`-`0x18000a861`).

```
1. ARM DOWN — Milan_SetWaitFingerDown (0x18000c518)
     program 0x0084..0x9A from fdt_down table (0x180040d80)
     Milan_DlCfg(0)                      -> 0x012A=0x0082, 0x0080=0x0001, 0x00CA=0x0006, 0x0082=0x1580, ...
     if fdtth != 0: 0x0082 high byte = fdtth
     write16(0x0228, 0); spi_cmd1(0xC1)
     ctx+0x148 = 0xF0                    (0x18000c4e9, AFTER the arm returns)

2. EVENT (finger lands) — GxG_InterruptIrq (0x18000a470)
     st = read16(0x0126); cx = st & 0x07FF
     cx == 0x0002 -> write16(0x0124, st)                       (ack, 0x18000a570)
                   -> if ctx+0x148==0xF0: ctx+0x14c = 9         (0x18000a588)
     SetEvent(ctx+0x1e0) unconditionally -> wakes worker thread

3. WORKER, state 9 (0x18000e487)
   Two distinct behaviors, selected by a *host software* flag
   ([0x180040dc0+0x128], set to 1 by "action 12"/log "Just Set key mode when cancel
   capture", 0x18000ca2b; cleared to 0 by the cancel-capture IOCTL path 0x18000d044;
   both are driven from the WBF/service layer via IOCTLs we do not control, not by the
   chip):

   a) flag != 0 ("touch-detect only", no capture requested yet):
        call ops+0xf0(1) = Milan_GetFdtUpReg(&fdt_up_table)     <- reads 0x00C8 here (§1)
        call ops+0x98(0) = Milan_SetWaitFingerUp                <- ARM UP immediately,
                                                                     no capture at all

   b) flag == 0 ("capture mode", the normal case once a real capture is in flight):
        read16(0x00C8)                    <- logged only, not consumed (§1.1)
        ret = Milan_ReadImg()             -> full frame capture (0xC2 trigger, burst
                                              read 0xAAAA, CRC, unpack, deliver)
        ret == 0 (success)  -> log only, NO automatic re-arm of any kind. The worker
                                returns to idle and waits for the next externally
                                issued command.
        ret == 2 (retry)    -> call ops+0x98(1) = Milan_SetWaitFingerDown (re-arm DOWN)
        ret == other (error)-> call ops+0xf8()  = Milan_FDTUpBaseCalib (fresh 2-pass
                                                   raw baseline, builds fdt_up_table)
                                call ops+0x98(0) = Milan_SetWaitFingerUp (ARM UP)

4. ARM UP — Milan_SetWaitFingerUp (0x18000c614), reached only via 3a or 3b's error leg
     program 0x0084..0x9A from fdt_up table (0x180040d98, just refreshed)
     Milan_DlCfg(1)                      -> 0x012A=0x0200, 0x0080=0x0003, 0x0082=0x1380
                                             (0x00CA NOT written — retains 0x0006 from
                                             step 1, since nothing between steps 1 and 4
                                             ever touches it)
     if fdtth != 0: 0x0082 high byte = fdtth-2
     write16(0x0228, 0); spi_cmd1(0xC1)
     ctx+0x148 = 0xF1

5. EVENT (finger lifts) — GxG_InterruptIrq
     cx == 0x0200 -> write16(0x0124, st) (ack, 0x18000a67a)
                   -> if ctx+0x148==0xF1: ctx+0x14c = 0xA        (0x18000a692)
     SetEvent -> wakes worker

6. WORKER, state 0xA (0x18000e441)
     release a held interface pointer, if any (0x180040fa8, likely a WinBio
     callback handle — not chip state)
     if not "done" ([0x180040fb0] != 1):
         call ops+0xf0(0) = Milan_GetFdtDownReg(&fdt_down_table)  <- FRESH raw scan +
                                                                       down-transform,
                                                                       reads 0x00C8
                                                                       (logged only)
         call 0x18000d7e4        (auxiliary base/nav maintenance, unrelated to FDT regs)
         call ops+0x98(1) = Milan_SetWaitFingerDown                <- back to step 1
```

**Answers to the specific sub-questions:**

* **Does the up-arm happen before or after the capture?** *After*, in the normal
  capture-mode flow — but the low-level driver does **not** automatically chain
  "capture success → arm up". It only auto-arms up (a) when no capture was requested at
  all (touch-detect mode, step 3a) or (b) when a capture attempt hard-failed (step 3b's
  error leg). A **successful** capture leaves the driver idle with nothing armed; a
  higher layer outside `gfspi.dll` (the WinBio engine, not present in this DLL) decides
  whether/when to request an up-arm next. Our driver does not need to replicate that
  host-side policy — we own the whole stack — but it means `lift-path.md`'s implicit
  assumption ("arm down → event → capture → arm up" is the vendor's own automatic
  sequence) is not literally what the low-level code does; it is one reasonable policy
  choice among the ones the vendor's code supports, not something the disassembly
  mandates.
* **Does a fresh base read occur in between?** **Yes, always, in both directions.**
  Every arm, in every path, is preceded by a call through `ops+0xf0` (`Milan_Get-
  FdtDownReg`/`UpReg`, a *fresh* `0xA2` raw scan + the matching transform) or, on the
  capture-error leg, `ops+0xf8` (`Milan_FDTUpBaseCalib`, two fresh raw scans). Nothing
  ever re-arms from a stale table.

---

## 5. What our driver must change

Read `libfprint/libfprint/drivers/goodixspi.c` (not edited, per the assignment) to
compare against the above. Two concrete, addressable gaps, in order of importance:

1. **`goodixspi_compute_fdt_thresholds` (`goodixspi.c:296-312`) implements only the
   *down*-transform (`0x18000ae34`) and is used for *both* `fdt_thresholds` and
   `fdt_up_thresholds`** (`goodixspi.c:878-883`, `908-911`) — the only difference is
   which raw baseline (`fdt_base_raw`) gets fed in. The vendor never does this: the up
   table is always built by the *different* formula at `0x18000aebc` (§3.2) — additive
   offset (`+0x15` absent OTP), ×256 scale (not ×128), and the phase-2 coarse/fine
   byte recombination. Reusing the down formula on a "finger-present" raw scan
   produces a table whose bytes have neither the down path's arithmetic shape nor the
   up path's explicit coarse/fine split, loaded into an AFE that (per §2.1) has been
   told via `0x012A=0x0200`/`0x0080=0x0003` to evaluate a *different condition* than
   the one the down-shaped bytes were ever validated against. This is sufficient by
   itself to explain "trips ~23 ms after arming regardless of finger state" exactly
   per `lift-path.md` §4's own argument (a threshold that isn't actually raised past
   the down-level signal trips on the very first autonomous AFE sample) — **without**
   needing to assume broken hardware. Fix: implement `0x18000aebc` verbatim (§3.2),
   fed the finger-present raw baseline the driver already captures, with `fdtth=0`
   (OTP is not read, so always take the `off=0x15`/`hi=0x13` default legs) and
   `touchflags=0` (matches measured `0x00C8`, and is an explicitly-handled vendor code
   path, not a special case to special-case around).
2. **`0x0082`'s coarse-byte merge is never applied** for either arm — acceptable only
   because `fdtth` is always 0 in our driver (no OTP read), which is exactly the
   condition under which the vendor's own code skips that merge too
   (`cmp WORD[0x180040d4c],0; je skip`, `0x18000c5a7`/`0x18000c6ef`). No change needed
   here as long as OTP stays unread; flagging so a future OTP implementation doesn't
   silently reintroduce this as a real gap.
3. Once (1) is fixed, arm up with `0x012A=0x0200` and `0x0080=0x0003` exactly as the
   static up table already does (`goodixspi_fdt_up_table`, `goodixspi.h:212-216`,
   already byte-correct against `0x18003f298`) and confirm `0x00CA` is not
   inadvertently cleared between the down-arm that sets it and the up-arm — it isn't,
   per the driver's own table set (`goodixspi_fdt_base_cfg_table`,
   `goodixspi_dlcfg_type2_table` neither touch `0xCA`; only `goodixspi_fdt_down_table`
   does), so no code change is required there, only confirmation.
4. Do not carry over the top-of-file comment at `goodixspi.c:29-33` ("no finger-detect
   (FDT) command implemented") — it predates the FDT states that now exist in the same
   file and is misleading to a future reader.

---

## 6. Verdict

**A working interrupt-based recipe is given above (§2-§4) and is not contradicted by
anything in this re-verification** — every piece of `lift-path.md`'s register-level
claims re-checked true against the raw instructions, and the two new register-level
findings here (`0x012A` as a condition-enable mask, `0x0080` bit 1 as the likely
direction control) refine rather than overturn it. The concrete, address-grounded,
*already-identified* reason the previous attempt still measured "trips regardless of
finger state" is that **our own driver's up-threshold table was never actually built
by the vendor's up-transform** — it silently substituted the down-transform, which is
sufficient on its own to reproduce the exact measured failure. That is a fixable
software gap (§5), not evidence the part cannot detect lift.

That said, two hardware measurements from this task are real and unexplained by
software alone: the DAC sweep barely moving modulation (1.07×) and the very low
adjacent-pixel contrast (~72 counts mean absolute difference). **[INFERENCE]** If the
genuine down→up signal swing at the twelve FDT channels is comparably small, it could
still be smaller than the fixed `+0x15`-count (or OTP `fdtth`) offset the vendor's own
formula adds unconditionally — in which case even a byte-perfect reimplementation would
reproduce the same "immediately over threshold" failure, and the honest conclusion
would become "this specific unit's AFE gain is too weak for the vendor's own default
offset to produce a working comparator." That is a real possibility this report cannot
rule out from a decompiled image base and 32 bytes of OTP layout, but it has not been
demonstrated, because the software gap in item 1 above was never controlled for. §5's
fix is a small, precisely-scoped, previously-untried change and should be tried and
measured before concluding the hardware is at fault.
