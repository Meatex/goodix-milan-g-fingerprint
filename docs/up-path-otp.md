# Vendor finger-down → finger-up SPI sequence, re-verified against raw disassembly

Static analysis only, `vendor/gfspi.dll`, image base `0x180000000`, disassembled with
`objdump -d -M intel --no-show-raw-insn vendor/gfspi.dll > /tmp/gfspi.asm`. Every claim
cites an instruction address. Existing docs (`docs/up-path-2.md`, `docs/lift-path.md`,
`docs/init-sequence.md`, `docs/evidence-ledger.md`) were treated as claims and
re-derived from the raw bytes, not trusted. **One real correction was found** — see
"Deviations found" at the end — everything else re-checked true.

OTP for this unit: `fdtth = 0x39`, `gain = 0xE0` (re-derive below, §recipe, to confirm
these fall out of the given OTP bytes).

---

## 1. `Milan_GetFdtDownReg` (`0x18000b9a0`) / `Milan_GetFdtUpReg` (`0x18000ba4c`)

**Neither function re-runs a base scan or any config write.** Both are exactly: one
raw register read, a byte-swap, and a call into the post-processor. No `C1`/`A1`/`C0`
command byte and no `write16` of any kind appears in either function body.

`Milan_GetFdtDownReg` (`0x18000b9a0`–`0x18000ba4b`):
```
18000b9a9  null-check rcx (buffer ptr); bail (-1) if null
18000b9bb  read16(0x00C8)                       -- call 0x180005d74, logged only (fmt
                                                    0x18002f850, line 0x37c), value never
                                                    reused
18000ba0f  read(addr=0x00A2, len=0x18)           -- call 0x180005d54 (24 bytes = 12 words)
18000ba19  bail (-1) if the read failed (eax==-1)
18000ba27  byte-swap each of the 12 words in place (swap byte0/byte1 per word, loop r8=0xc)
18000ba3e  call 0x18000ae34(rcx=buffer)          -- down-transform, ONE argument
18000ba43  return 0
```

`Milan_GetFdtUpReg` (`0x18000ba4c`–`0x18000bb6b`):
```
18000ba65  null-check rcx; bail (-1) if null
18000ba7a  read(addr=0x00A2, len=0x18)           -- call 0x180005d54
18000ba84  bail (-1) if read failed
18000ba92  byte-swap each of the 12 words in place
18000baab  read16(0x00C8)                        -- call 0x180005d74, value KEPT this time
18000baf9  (loop, 12 iterations) debug-log each channel's byte-swapped value
                                                    -- no device effect, diagnostic only
18000bb4d  edx = the 0xC8 value just read
18000bb52  rcx = buffer
18000bb55  call 0x18000aebc(rcx=buffer, rdx=0xC8 snapshot)  -- up-transform, TWO args
18000bb5a  return 0
```

**What's passed into the transform:** down gets `rcx=buffer` only (down-transform never
reads `rdx`, confirmed in §3 — the register is never loaded in its body at all). Up gets
`rcx=buffer, rdx=`the just-read `0x00C8` snapshot, used as the `touchflags` bitmap
(§2d below).

This fully confirms `docs/up-path-2.md` §1.1 and `docs/lift-path.md` §2 — no new base
scan, no `0x82` touch, nothing beyond `read(0xA2,24)` (+`read16(0xC8)` for the up side).

---

## 2. Up-transform `0x18000aebc`

### (a) Offset when `fdtth != 0`

`18000af4e: cmp WORD[0x180040d4c],0 ; je 0x18000af93` / `18000af58: add r9w,[0x180040d4c]`.
The offset added is **`fdtth` itself** (not `fdtth`-anything) when non-zero; the literal
`0x15` (21) only on the `fdtth==0` fallback path (`18000af93`).

### (b) Phase-2 high byte when `fdtth != 0`

`18000affd`-`18000b011`:
```
eax = fdtth                       ; 18000aff6
cx  = low byte of phase1_result[i] ; 18000affd  (BYTE[rbp+rdx*2-0x1f] = phase1 word's high byte)
ax  = fdtth - 2                   ; 18000b002  sub ax,0x2
ax  = ax << 8                     ; 18000b006
result[i] = (fdtth-2)<<8 | lowbyte ; 18000b00a/18000b011
```
Confirmed: **`fdtth - 2`**, not plain `fdtth` (that's reserved for `0x13` on the
`fdtth==0` branch, `18000b024`-`18000b031`).

### (c) Channels 8..11

Phase 1 (`18000af67`-`18000afca`, index `r8`):
- 0–7: `result[i] = scaled | v` (`cmovbe` NOT taken)
- 8–9: `result[i] = scaled` only — `or cx,r9w` result discarded, `cmovbe cx,dx` replaces it
  with the plain `scaled` value whenever `(i-8)<=1`
- 10–11: `result[i] = 0`, unconditional overwrite at `18000afca`/`18000b09b`-guarded path

Phase 2 (`18000b00d`/`18000b036` + `18000b01c`/`18000b040`) runs the **same** hi/lo
recombination for channels 0–9 (8/9 get no special case in phase 2 — they're treated
like any other channel, using whatever phase-1 left as their "high byte"), then for
channels 10–11 the computed hi/lo value is thrown away and the word is force-zeroed
again (`18000b046`/`18000b0a1`-guarded), **regardless of the touchflags bit**. So 10/11
are always `0x0000` out of this function no matter what.

### (d) Touchflags bit meaning

`18000afe5`-`18000afea`: `bit = (touchflags >> i) & 1; if bit==1: skip (leave phase-1
result alone, jump past the hi/lo overwrite)`. So:
- **bit = 1** ("this channel already tripped/touched" per its live `0x00C8` bitmap) →
  phase-1's full `scaled|v` value stands unmodified, i.e. the live, per-channel,
  offset-included reading is kept.
- **bit = 0** (not currently touched) → the standard coarse/fine overwrite fires: low
  byte = phase-1's own high byte, high byte = global `fdtth-2`/`0x13`.
  `[INFERENCE]` on the *meaning* (code behaviour above is read directly, not inferred).

### Worked example

Inputs: raw words `0x010E 0x0109 0x00EA 0x00D6 0x00DF 0x00C7 0x00DD 0x00CC 0x00B4 0x00BC
0x0000 0x0000`, `fdtth=0x39`, `touchflags=0`.

Phase 1 (`off=fdtth=0x39=57`, `v=(raw>>1)+57`, `scaled=(v<<8)&0xFFFF`):

| ch | raw | raw>>1 | v | phase1 result |
|---|---|---|---|---|
| 0 | 0x010E | 135 | 192=0xC0 | `scaled\|v` = 0xC000\|0xC0 = **0xC0C0** |
| 1 | 0x0109 | 132 | 189=0xBD | **0xBDBD** |
| 2 | 0x00EA | 117 | 174=0xAE | **0xAEAE** |
| 3 | 0x00D6 | 107 | 164=0xA4 | **0xA4A4** |
| 4 | 0x00DF | 111 | 168=0xA8 | **0xA8A8** |
| 5 | 0x00C7 | 99 | 156=0x9C | **0x9C9C** |
| 6 | 0x00DD | 110 | 167=0xA7 | **0xA7A7** |
| 7 | 0x00CC | 102 | 159=0x9F | **0x9F9F** |
| 8 | 0x00B4 | 90 | 147=0x93 | `scaled` only = **0x9300** |
| 9 | 0x00BC | 94 | 151=0x97 | **0x9700** |
| 10 | 0x0000 | — | — | forced **0x0000** |
| 11 | 0x0000 | — | — | forced **0x0000** |

Phase 2 (`touchflags=0` → every bit clear → every channel overwritten;
`new_hi = fdtth-2 = 0x37`, `new_lo = high_byte(phase1[i])`):

| ch | phase1 hi byte | final word |
|---|---|---|
| 0 | 0xC0 | **0x37C0** |
| 1 | 0xBD | **0x37BD** |
| 2 | 0xAE | **0x37AE** |
| 3 | 0xA4 | **0x37A4** |
| 4 | 0xA8 | **0x37A8** |
| 5 | 0x9C | **0x379C** |
| 6 | 0xA7 | **0x37A7** |
| 7 | 0x9F | **0x379F** |
| 8 | 0x93 | **0x3793** |
| 9 | 0x97 | **0x3797** |
| 10 | — | **0x0000** (channel-10/11 force-zero wins) |
| 11 | — | **0x0000** |

**Final up table: `0x37C0 0x37BD 0x37AE 0x37A4 0x37A8 0x379C 0x37A7 0x379F 0x3793 0x3797
0x0000 0x0000`.**

---

## 3. Down-transform `0x18000ae34`

Confirmed by exhaustive read of the function body (`18000ae34`-`18000aeb8`, 37
instructions): the OTP global `0x180040d4c` is **never loaded anywhere in this
function** — confirmed by absence, not merely "not obviously used."

Per channel `i` (`r8d`), `raw = buf[i]`, `even = raw & 0xFFFE`:
```
i in 0..7:   w = even*128 + (raw>>1)     ; 18000ae6e-18000ae81 (imul ecx,0x80; add cx,dx)
i in 8..9:   w = even*128                ; 18000ae8b-18000ae90 (shl r10w,7; r10w=even)
i in 10..11: w = 0                       ; 18000ae9e
```
No fdtth, no offset, no phase-2 overlay — a single pass, same arithmetic shape as up
phase 1 but with ×128 scale and zero additive offset.

---

## 4. `Milan_FDTUpBaseCalib` (`0x18000b574`)

Full ordered SPI sequence (`18000b574`–`18000b717`):

```
18000b5a8  read(addr=0x00A2, len=0x18)            -- FIRST raw scan, inline, no prior re-arm
18000b5e9  byte-swap 12 words                       -> local buffer A (rbp-0x38)
18000b602  read16(0x00C8) -> val1                    (logged, "Milan_FDTUpBaseCalib" line 0x4f5)
18000b651  call 0x18000b7dc(&buffer B)              -- FULL base-scan+re-arm (see §5.4/§recipe):
                                                        wake(); program fdt_down regs; writes
                                                        0xBA/0x12A/0x22/0x24/0x80/0x5C/0x56/0x58/
                                                        0x82/0x66/0x7C/0x20; optional fdtth merge
                                                        into 0x82 (PLAIN fdtth, not -2); 0xD0/0x70/
                                                        0x204/0x12A/0x22 zero/reset; cmd 0xC1+
                                                        Sleep(1); cmd 0xA1+Sleep(6); cmd 0xC0+
                                                        Sleep(1); read(0xA2,24); byte-swap
                                                        -> SECOND raw scan, buffer B (rbp-0x20)
18000b65c  read16(0x00C8) -> val2                    (logged, line 0x4fc)
18000b6a3  edx(touchflags) = val1 | val2             -- combined bitmap, kept live in edx
18000b6af  for each of 12 channels: if B[i] < A[i]: A[i] = B[i]   -- per-channel running MIN
18000b6ce  call 0x18000aebc(rcx=&A, rdx=touchflags)  -- up-transform on the min-of-two-scans
                                                        baseline, with the OR'd 0xC8 bitmap
18000b6d3  memcpy(dst=&0x180040d98, src=&A, len=ctx+0x228)  -- stores into the UP TABLE GLOBAL
                                                                only. No write16(0x84..0x9A)
                                                                anywhere in this function — the
                                                                hardware registers are only
                                                                actually programmed later, when
                                                                Milan_SetWaitFingerUp runs
                                                                program_fdt_regs() on this global.
```
**Not previously documented**: `touchflags` for *this* invocation is the **OR of two
separate `0x00C8` reads** (one before any re-arm, one after the full re-arm+scan cycle
inside `0x18000b7dc`) — a different, richer touchflags source than
`Milan_GetFdtUpReg`'s single post-scan `0x00C8` read.

---

## 5. Press-to-lift SPI op order, `GxG_InterruptIrq` + `device_data_analyze`

### ISR (`0x18000a470`–`0x18000a772`) — single `0x0126` read per edge, zero polling

```
18000a4a3  st = read16(0x0126)                    -- the ONLY register read in the ISR
18000a521  cx = st & 0x07FF
cx == 0x0008 (image ready):
   18000a540  write16(0x0124, st)                 -- ack
   18000a556  [0x180040d50]=1 (reentrancy guard); call vtable[ctx+0x250] directly, SKIP
              the common SetEvent tail entirely
cx == 0x0002 (FDT-down):
   18000a570  write16(0x0124, st)                 -- ack
   18000a57c  if marker(ctx+0x148)==0xF0: state(ctx+0x14c)=9
   18000a748  SetEvent(ctx+0x1e0)                 -- common tail
(dl & 0x10) (ESD):
   18000a5fb  write16(0x0124, st) ; state=0x80 ; SetEvent
cx in {0x0080,0x0082} ("0x0F group", tested as (cx-0x80)&0xFFFD==0):
   18000a732  write16(0x0124, st) ; state=0xF ; SetEvent
cx == 0x0200 (FDT-up):
   18000a67a  write16(0x0124, st)                 -- ack
   18000a686  if marker(ctx+0x148)==0xF1: state(ctx+0x14c)=0xA
   18000a748  SetEvent                            -- common tail
dl & 0x400 (recal):
   18000a704  write16(0x0124, st) ; state=0x40 ; SetEvent
cx == 0x0000, no other bit matched:
   18000a726  write16(0x0124, st)                 -- ack, but NO SetEvent (jmp a75c, bails)
cx != 0, totally unmatched:
   -- NOTHING at all: no ack, no SetEvent (test cx,cx; jne a75c)
```
No `Sleep`/`GetTickCount` call exists anywhere in this function — zero polling, zero
timing logic.

### `device_data_analyze` dispatch (`0x18000e29c`), reads the state at `[0x180040f0c]`

```
state==9    -> 0x18000e487
state==0xA  -> 0x18000e441
state==0xF  -> 0x18000e437
state==0x40 -> 0x18000e428
state==0x80 -> 0x18000e39f  (Milan_ESD_Happend)
```

### State 9 — finger-down IRQ (two sub-paths gated by host flag `[0x180040ee8]` = `ops+0x128`)

```
18000e4c8  if [0x180040ee8] != 0  OR  [0x180040f93] != 1:  -- "touch-detect only" path
   18000e5df    call ops+0xf0(cl=1) = Milan_GetFdtUpReg(&fdt_up_table)   -- reads 0xC8 HERE
   18000e5e7    call ops+0x98(cl=0) = Milan_SetWaitFingerUp              -- ARM UP, no capture
else:  -- "capture mode" path
   18000e4e2  if [0x180040f84] <= 2:
      18000e4f5    read16(0x00C8) -> logged, stored to [0x180040ffc] ("Touch flag")
   18000e551  call 0x18000d3d8 = Milan_ReadImg()  -- full capture (§8)
   result == 2 (retry):   call ops+0x98(cl=1) directly = Milan_SetWaitFingerDown
   result == 0 (success):  NO re-arm call of any kind, log only
   result == other (error): call ops+0xf8() = Milan_FDTUpBaseCalib (§4)
                             call ops+0x98(cl=0) = Milan_SetWaitFingerUp
```
**`0x00C8` is always read after the `0x0124` ack, never before** — the ack happens
synchronously inside the ISR (`0x18000a570`) before `SetEvent` wakes the worker thread;
every `0x00C8` read (`0x18000b9bb`/`0x18000baab`/`0x18000e4f5`/`0x18000b602`/
`0x18000b65c`) happens later, from worker-thread code that only runs after the ISR has
already returned.

### State 0xA — finger-up IRQ follow-up (`0x18000e441`–`0x18000e485`, tail at `0x18000e430`/`0x18000e5e9`)

```
18000e441  release a held WinBio-style interface pointer at [0x180040fa8], if non-null
            (vtable[+0x640] call) — host-side cleanup, not a chip op
18000e46b  if [0x180040fb0] == 1 ("done" flag): SKIP everything below, go straight to the
            generic exit (no FDT op, no re-arm)
18000e478  call ops+0xf0(cl=0) = Milan_GetFdtDownReg(&fdt_down_table)  -- refresh DOWN
            table in memory only (no register write, per §1)
18000e480  call 0x18000d7e4  -- aux: captures ANOTHER image via ops+0x40(Milan_ReadImage),
            classifies it against the stored base, conditionally updates the base /
            sets [0x180040f93]=1, [0x180040ff8]=1 — host-side base maintenance,
            not a lift-signal validation (see §7)
18000e485  jmp 0x18000e430  -- shared tail (also used by states 0xF and 0x40)
18000e430  mov cl,0x1              -- DEAD: immediately clobbered, see §"Deviations"
18000e432  jmp 0x18000e5e9
18000e5e9  xor ecx,ecx ; call ops+0x98(cl=0) = Milan_SetWaitFingerUp  -- RE-ARMS UP AGAIN
```
See "Deviations found" — this directly contradicts `docs/up-path-2.md`'s pseudocode,
which claimed this tail re-arms DOWN.

---

## 6. `Milan_SetWaitFingerDown` (`0x18000c518`) / `Milan_SetWaitFingerUp` (`0x18000c614`)

Both, full ordered op lists; `wake()` = `0x18000c39c`:

```
Milan_SetWaitFingerDown (0x18000c518-0x18000c611):          Milan_SetWaitFingerUp (0x18000c614-0x18000c763):
18000c527 call wake()                                       18000c629 call wake()
  wake() body (0x18000c39c-0x18000c44d):
    loop up to 6x: cmd_byte(0xC0); Sleep(1); read16(0x0E);
      if ==0x0010: break                                    (identical, shared code, one call site each)
    on 6-failure: return -1
    read16(0x0126); if & 0x0400:
        Milan_DlCfg(2) [idle table, cl=2]
        program_fdt_regs(&0x180040d68) [nav-base global]
    write16(0x0124, 0x00FF)
    ctx+0x14c = 0x10 (IDLE)
    return 0
18000c542 program_fdt_regs(&0x180040d80)  [down table]      18000c644 program_fdt_regs(&0x180040d98)  [up table]
  (= 0x18000c764, writes 0x84,0x86,...,0x9A from the 12 words, in order)
18000c54c (loop x12) debug-log each channel value — no      18000c652 (same loop) debug-log — no device effect
  device effect
18000c5a2 cl=0; call Milan_DlCfg(0) [13 entries]             18000c6ea cl=1; call Milan_DlCfg(1) [12 entries]
   00ba=8001 012a=0082 0022=2001 0024=0014 00ca=0006            00ba=8001 012a=0200 0022=2001 0024=0014
   0080=0001 005c=0100 0056=2a02 0058=0005 0082=1580              0080=0003 005c=0100 0056=2a02 0058=0005
   0066=0200 007c=4401 0020=4010                                   0082=1380 0066=0200 007c=4401 0020=4010
18000c5a7 if fdtth([0x180040d4c]) != 0:                      18000c6ef if fdtth != 0:
   v = read16(0x0082)                                            v = read16(0x0082)
   write16(0x0082, (fdtth<<8) | (v & 0xFF))                      write16(0x0082, ((fdtth-2)<<8) | (v & 0xFF))
   -- else: skip, leave DlCfg's 0x1580 default                   -- else: skip, leave DlCfg's 0x1380 default
18000c5ef write16(0x0228, 0x0000)                            18000c73b write16(0x0228, 0x0000)
18000c5fb cmd_byte(0xC1)  -- NO Sleep after this               18000c747 cmd_byte(0xC1)  -- NO Sleep after this
18000c611 return 0 (marker 0xF0 set by caller 0x18000c4d4)    18000c763 return 0 (marker 0xF1 set by caller)
```
Marker write (`ctx+0x148 = 0xF0` / `0xF1`) happens in the dispatcher `0x18000c4d4`
immediately *after* these functions return (`18000c4e9`/`18000c505`), not inside them.

No delay (`Sleep`/`Sleep`-equivalent) exists between `write16(0x0228,0)` and
`cmd_byte(0xC1)`, or after `0xC1`, in either function — the only sleeps in the whole arm
path are the up-to-6× `Sleep(1)` retries inside `wake()`'s `0xC0` handshake loop.

---

## 7. Validation before an up/0x80/0x0000 event is acted on

**None, for any of the three.** Re-reading the ISR body (§5) line by line:

- **`0x0200` (up):** the only gate is `cmp DWORD[ctx+0x148],0xf1` (`0x18000a686`) — a
  *software consistency check* ("were we actually armed for up"), not a signal
  validation. No minimum-time-since-arm check, no re-read of `0xA2`, no threshold
  comparison, no debounce counter, no "ignore the first N ms" logic exists anywhere in
  the ISR or in state 0xA's handler. State 0xA's own body (§5) does capture-and-classify
  *another* frame via `0x18000d7e4`, but that call happens *after* the lift has already
  been accepted and `SetEvent` already fired for this edge — it is host-side base
  bookkeeping for the *next* cycle, not a precondition for this one.
- **`0x0080`/`0x0082` group:** identical shape — `write16(0x0124,st); ctx+0x14c=0xF;
  SetEvent`, no comparison of any kind (`0x18000a64e`-`0x18000a748`).
- **`0x0000` (no recognized bit set):** the ISR still **acks** (`write16(0x0124,st)` at
  `0x18000a721`-`0x18000a726`, writing back the *raw*, unmasked status value) but does
  **not** call `SetEvent` — `jmp 0x18000a75c` skips the common tail, so the worker
  thread is never woken for this case. An entirely unmatched *nonzero* `cx` skips even
  the ack (`jne 0x18000a75c` at `0x18000a71f`, zero ops performed).

---

## 8. Image capture — `Milan_ReadImg`/`Milan_ReadImage`, gain write at `0x18000bbdc`

`Milan_ReadImg` (`0x18000d3d8`) allocates buffers, calls `ops+0x40` =
`Milan_ReadImage` (`0x18000bba0`), then classifies the frame against the stored base
(`0x180006b80`) to produce the 0/1/2/error result code consumed in §5.

`Milan_ReadImage` (`0x18000bba0`–`0x18000bc7a`), full ordered SPI sequence:
```
18000bbbc  call wake()
18000bbc8  cl=5; call Milan_DlCfg(5)   -- image-mode table (10 entries): 012a=0008
             005c=0080 0052=0008 0054=0100 0066=0200 007c=4401 0228=0000 0070=0001
             0072=5678 0074=1234
18000bbd2  write16(0x0066, 0x0200)    -- explicit extra write, redundant with the table's
             own 0x0066 entry
18000bbdc  gain = [0x180040d4a]       -- the SOLE OTP-derived register write in this
18000bbe3    if gain != 0:              function (and in the whole image's G capture
18000bbed      write16(0x005C, gain)    path): gain is written to 0x005C only when
                                         non-zero, overriding DlCfg(5)'s own 0x005C=0x0080
18000bbf4  cmd_byte(0xC2)             -- trigger capture
18000bc05  ctx+0x14c = 4 (state = capturing)
18000bc0f  Sleep(1)
18000bc1a  write16(0x0054, 0x0110)
18000bc2b  WaitForSingleObject([0x180040db0], 2000ms)
18000bc36    if timeout (ret==0x102): return -1
18000bc5f  memcpy(dst, src=[0x180040d58], len = width*height*2)   -- raw frame payload
18000bc7a  return 0
```
`0x0220` (DAC) is **absent** from the mode-5 table and never written inside
`Milan_ReadImage`. Nothing besides `0x005C` is OTP-derived in the capture path — the
one `write16(0x0220, 8)` in the whole image is an unrelated, hardcoded fallback fired
*only* when the OTP read itself failed (`Milan_CheckSensor`, `0x18000b342`-`0x356`), and
uses a fixed constant `8`, not `gain`/`fdtth`.

---

## 9. Every xref to `fdtth` (`0x180040d4c`) and `gain` (`0x180040d4a`)

**`fdtth` — 13 total references, 1 write + 12 reads, no others exist anywhere in the image:**

| addr | function | role |
|---|---|---|
| `0x18000b250` | `Milan_CheckSensor` | **WRITE** — `fdtth = ((otp[0x16]&0xF)+2)*0x6400/gain/24` |
| `0x18000b2a8` | `Milan_CheckSensor` | read, log only |
| `0x18000af4e`/`0x18000af58` | up-transform phase 1 | offset check/add (§2a) |
| `0x18000afec`/`0x18000aff6` | up-transform phase 2 | branch check / value read (§2b) |
| `0x18000b8af`/`0x18000b8d7` | inline base-scan `0x18000b7dc` | `0x0082` merge (plain `fdtth`) |
| `0x18000c5a7`/`0x18000c5cf` | `Milan_SetWaitFingerDown` | `0x0082` merge (plain `fdtth`) |
| `0x18000c6a5` | `Milan_SetWaitFingerUp` | read, log only (before the merge) |
| `0x18000c6ef`/`0x18000c717` | `Milan_SetWaitFingerUp` | `0x0082` merge (`fdtth-2`) |

**`gain` — 4 total references, 2 writes + 2 reads, no others exist anywhere in the image:**

| addr | function | role |
|---|---|---|
| `0x18000b221` | `Milan_CheckSensor` | **WRITE** — `gain=((otp[0x16]>>4)+1)<<4` (non-zero branch) |
| `0x18000b23f` | `Milan_CheckSensor` | **WRITE** — `gain=0` (zero branch) |
| `0x18000b2af` | `Milan_CheckSensor` | read, log only |
| `0x18000bbdc` | `Milan_ReadImage` | read, gates the `0x005C` write (§8) |

Both globals are exhaustively enumerated above (`grep -n "0x180040d4c\|0x180040d4a"` over
the full 48k-line disassembly); `docs/init-sequence.md` §3's "exactly three uses"
framing is confirmed with addresses, not just trusted.

---

## 10. Does anything write register `0x00C8` or `0x00CA`?

**`0x00C8`: zero write sites anywhere in the image.** Every `call 0x180005db8`
(`write16`) site was scanned for an immediately-preceding `mov ecx,0xc8`; none exist.

**`0x00CA`: exactly one *inline* `write16(0xCA,...)` site in the whole binary, and it is
milanF, not milanG** — `0x180009822` (`mov ecx,0xca; call 0x180005db8`, value `0x0007`),
inside milanF's `program_fdt_regs`-equivalent `0x18000a24c`. **No inline
`write16(0xCA,...)` exists anywhere in the milanG code path.** The only milanG writes of
register `0x00CA` are the three static `Milan_DlCfg` table entries already catalogued in
`docs/init-sequence.md` §4: type 0 (down-arm, `00ca=0006`), type 0-alt (`00ca=0000`,
unreachable), type 2/idle (`00ca=0000`). Type 1 (up-arm) has **no** `0xCA` entry at all —
confirmed by re-reading the raw table bytes, not just the transcription.

**One real wrinkle, not in any prior doc:** `Milan_ReadNavData` (`0x18000bcb8`) issues
`cmd_byte(0xCA)` at `0x18000bd2c` (`mov cl,0xca; call 0x180005d94`) as the **nav-capture
trigger command**. This is the bare 1-byte SPI *command* `0xCA` (same alphabet as
`0xC0`/`0xC1`/`0xC2`/`0xC8`/`0xA1`, via `0x18000f2e4`), numerically coincident with
*register address* `0x00CA` but semantically unrelated — it never goes through the
`write16` path (`0x180005db8`/`0x18000f320`) at all. `docs/up-path-2.md` §1.3's claim
("`0x00CA` is never a command") is about the *register*; it does not need correcting,
but a reader cross-referencing `KNOWN_COMMANDS` in `probe/gx_proto.py` (which includes
`0xCA`) against the register-table dumps could conflate the two, so flagging it
explicitly. **Confirms `docs/up-path-2.md` §1.3's claim: `0x00CA` the *register* is
written only by the static down-arm table, never written inline, never touched by the
up-arm table, never read anywhere.**

---

## Deviations found

### `docs/up-path-2.md` §4 step 6 is WRONG — state 0xA re-arms UP, not DOWN

`docs/up-path-2.md`'s full press-to-lift pseudocode (its §4, step 6) states:

> ```
> if not "done" ([0x180040fb0] != 1):
>     call ops+0xf0(0) = Milan_GetFdtDownReg(&fdt_down_table)
>     call 0x18000d7e4
>     call ops+0x98(1) = Milan_SetWaitFingerDown                <- back to step 1
> ```

Byte-for-byte re-tracing `device_data_analyze`'s state-0xA handler (§5 above,
`0x18000e441`-`0x18000e485`, tail at `0x18000e430`/`0x18000e5e9`) shows the final call is
`xor ecx,ecx ; call [0x180040e58]` — **`ecx=0`**, not `1`. Cross-checked against the
`ops+0x98` wrapper itself (`0x18000c4d4`, `0x18000c4d8`-`0x18000c505`, confirmed `cl==1`→
`Milan_SetWaitFingerDown`/marker `0xF0`, `cl==0`→`Milan_SetWaitFingerUp`/marker `0xF1`),
`ecx=0` means **the vendor re-arms UP again**, not down. Verified down to the raw
machine code (`b1 01` `mov cl,0x1` at `0x18000e430` is immediately, unconditionally
clobbered two instructions later by `33 c9` `xor ecx,ecx` at `0x18000e5e9` — confirmed
byte-identical in a fresh raw disassembly dump, not an objdump mis-sync; this `mov cl,1`
is dead code, likely a tail-merge artifact shared with the (also arm-UP) state-0xF and
state-0x40 handlers). Corrected sequence for state 0xA:
```
refresh DOWN table in memory (Milan_GetFdtDownReg, no register write)
call 0x18000d7e4 (image capture + base-classify maintenance)
call ops+0x98(0) = Milan_SetWaitFingerUp   -- RE-ARM UP AGAIN, not down
```
Practical effect: the vendor's own low-level state machine does **not** automatically
return to down-arm after a lift is detected — it keeps waiting for another up tick. A
real driver that wants a down→up→down cycle has to issue that transition itself (e.g.
via the same `action 11`/`arm_finger` IOCTL path the WBF/WinBio layer uses), exactly as
`docs/up-path-2.md` §4's own closing bullet ("arm down → event → capture → arm up is a
*host-side policy choice*, not something the disassembly mandates") already argued for
the down→up direction — this correction extends the same conclusion to the up→? side,
which the earlier pass got backwards.

This correction does **not** touch anything in §1–§3 of `docs/up-path-2.md`/
`docs/lift-path.md` (the table formulas, the `Milan_DlCfg` tables, the `0x0082` merge,
the `0x012A`/`0x0080` register roles) — all independently re-verified true above.

### `probe/fdt_up_fixed.py` and `probe/fdt_calib.py`: no OTP, plus one stale assumption

- Both scripts hard-code `fdtth`-absent defaults (`FDT_UP_OFFSET = 0x15`,
  down-transform with no OTP path) — correct *for a no-OTP driver*, but this unit's
  real OTP gives `fdtth=0x39`, which changes the offset (`+0x39` not `+0x15`), the
  phase-2 coarse byte (`0x37` not `0x13`), and the `0x0082` merge (now non-skipped:
  down arm `0x82=(fdtth<<8)|0x80=0x3980`, up arm `0x82=((fdtth-2)<<8)|0x80=0x3780` —
  both scripts currently never touch `0x0082` at all, matching only the `fdtth==0`
  branch).
- `fdt_up_fixed.py`'s own file comment ("Success here means: no event while you hold,
  one event when you lift") implicitly assumes a single arm-and-wait; it does not
  implement the state-0xA auto-rearm-UP behaviour documented above, nor the
  `Milan_GetFdtDownReg` refresh that precedes it — irrelevant to a one-shot probe, but
  relevant if the probe is extended into a down→up→down loop matching the vendor's own
  per-event behavior.
- Neither probe calls `Milan_FDTUpBaseCalib`'s two-scan/running-min/OR'd-touchflags
  construction (§4) — both build the up table from a single raw scan with
  `touchflags=0` fixed, which is exactly `Milan_GetFdtUpReg`'s construction (§1), not
  `Milan_FDTUpBaseCalib`'s. That is the *correct* choice for replicating the
  steady-state down→up transition (§recipe uses `Milan_GetFdtUpReg`'s simpler,
  single-scan construction too, since that's what state 9's touch-detect path and the
  `ops+0xf0(1)` call actually use) — flagged only so it's not mistaken for an oversight.

---

## Exact replication recipe (this unit, `fdtth=0x39`, `gain=0xE0`)

OTP byte 0x16 (0-indexed into the given 32-byte dump `CA A6 26 27 50 50 15 06 22 25
A0 2B 02 04 92 1B 84 00 B0 6A 0A 39 DA 25 0A 00 00 00 C0 6E 61 2F`) is `0xDA`, byte
0x17 is `0x25`. `Milan_CheckSensor`'s formula (`0x18000b1ef`-`0x18000b250`, §9 table):
`t=otp[0x16]=0xDA`; check `t + otp[0x17] == 0xFF`: `0xDA+0x25=0xFF` ✓.
`gain = ((t>>4)+1)<<4 = ((0xD)+1)<<4 = 0xE0` — **matches the given `gain=0xE0` exactly.**
`fdtth = ((t&0xF)+2)*0x6400/gain/24 = (0xA+2)*25600/224/24 = 307200/224/24 = 1371/24 = 57
= 0x39` (integer division at each `/`, matching the compiled instruction order
`imul`→`div`→`mul`/`shr`/`sar` at `0x18000b1fd`-`0x18000b237`) — **matches the given
`fdtth=0x39` exactly.** Both OTP-derived constants independently re-derived from the
raw bytes and the disassembled formula, not merely asserted.

```
# --- clear-platen calibration (one-time / per-boot, 0x18000dc38 Milan_update_allbase) ---
loop until two consecutive scans agree (max|a-b| <= fdtth):
    SetSleepMode(4) -> Milan_DlCfg(2)              # idle table, 26 entries
    read_fdt_base()  -> fdt_a[12]                  # = inline 0x18000b7dc sequence below
    read_fdt_base()  -> fdt_b[12]
capture one image -> image_base
read_fdt_base() -> fdt_c[12]; verify vs fdt_b
fdt_c = down-transform(fdt_c)                       # 0x18000ae34, §3
fdt-base global := fdt_c ; program_fdt_regs(fdt_c)   # 0x18000c764, writes 0x84..0x9A

# --- read_fdt_base() = inline Milan_ReadFdtBase (0x18000b7dc) ---
wake()                                               # cmd 0xC0;Sleep(1);read16(0xE)==0x10,
                                                      #   up to 6x; if read16(0x126)&0x400:
                                                      #   Milan_DlCfg(2); program nav regs;
                                                      #   write16(0x124,0xFF); state=0x10
program_fdt_regs(fdt_down_global)                    # 0x84..0x9A from 0x180040d80
write16(0x00BA, 0x8001)
write16(0x012A, 0x0000)
write16(0x0022, 0x2010)            # NOTE: differs from DlCfg(0)'s 0x2001 — this inline
                                    #   sequence uses 0x2010, not the table value
write16(0x0024, 0x0014)
write16(0x0080, 0x0001)
write16(0x005C, 0x0100)
write16(0x0056, 0x2A02)
write16(0x0058, 0x0005)
write16(0x0082, 0x1580)
write16(0x0066, 0x0200)
write16(0x007C, 0x4400)
write16(0x0020, 0x4010)
v = read16(0x0082); write16(0x0082, (0x39<<8) | (v & 0xFF))   # = 0x3980  (fdtth!=0, PLAIN fdtth)
write16(0x00D0, 0x0000)
write16(0x0070, 0x0000)
write16(0x0204, 0x0000)
write16(0x012A, 0x0000)
write16(0x0022, 0x2010)
cmd(0xC1); Sleep(1)
cmd(0xA1); Sleep(6)
cmd(0xC0); Sleep(1)
raw[12] = read(0x00A2, 24); byte-swap each word       # <- the measured baseline

# --- arm finger-down (0x18000c518) ---
wake()
program_fdt_regs(fdt_down_global)                     # down-transform already applied above
Milan_DlCfg(0):                                        # 13 entries
   00ba=8001 012a=0082 0022=2001 0024=0014 00ca=0006
   0080=0001 005c=0100 0056=2a02 0058=0005 0082=1580
   0066=0200 007c=4401 0020=4010
v = read16(0x0082); write16(0x0082, (0x39<<8) | (v & 0xFF))   # = 0x3980
write16(0x0228, 0x0000)
cmd(0xC1)                                              # no Sleep after this
marker := 0xF0 ; state := wait-for-down-IRQ

# --- finger-down IRQ fires (0x0126 & 0x7FF == 0x0002) ---
st = read16(0x0126)
write16(0x0124, st)                                    # ack FIRST, always
if marker == 0xF0: state := 9
SetEvent(worker)                                       # wakes worker; NO validation at all

# --- worker, state 9, capture-mode path (normal case) ---
if [touch-detect-only flag] == 0:
    if [capture-count] <= 2: read16(0x00C8)            # logged only, "Touch flag"
    ret = Milan_ReadImg():
        wake()
        Milan_DlCfg(5):                                 # image-mode table, 10 entries
           012a=0008 005c=0080 0052=0008 0054=0100 0066=0200
           007c=4401 0228=0000 0070=0001 0072=5678 0074=1234
        write16(0x0066, 0x0200)
        if gain(0xE0) != 0: write16(0x005C, 0xE0)       # OTP gain overrides DlCfg's 0x0080
        cmd(0xC2) ; state := 4 ; Sleep(1)
        write16(0x0054, 0x0110)
        WaitForSingleObject(image-ready-event, 2000ms)
        frame = read(0xAAAA, 17956) ; CRC32 check ; descramble ; unpack ; transpose
        classify(frame, base) -> ret in {0 success, 1/2 retry, other error}
    ret == 2: call arm_finger(1) = Milan_SetWaitFingerDown  # re-arm DOWN, loop
    ret == 0: NO re-arm — idle, wait for next host command
    ret == other: Milan_FDTUpBaseCalib() ; call arm_finger(0) = Milan_SetWaitFingerUp

# --- arm finger-up (0x18000c614), e.g. after Milan_FDTUpBaseCalib or touch-detect path ---
wake()
program_fdt_regs(fdt_up_global)                        # e.g. the worked-example table in §2
Milan_DlCfg(1):                                         # 12 entries
   00ba=8001 012a=0200 0022=2001 0024=0014 0080=0003
   005c=0100 0056=2a02 0058=0005 0082=1380 0066=0200
   007c=4401 0020=4010
v = read16(0x0082); write16(0x0082, ((0x39-2)<<8) | (v & 0xFF))  # = 0x3780
write16(0x0228, 0x0000)
cmd(0xC1)                                              # no Sleep after this
marker := 0xF1 ; state := wait-for-up-IRQ

# --- finger-up IRQ fires (0x0126 & 0x7FF == 0x0200) ---
st = read16(0x0126)
write16(0x0124, st)                                    # ack FIRST, always — zero validation
if marker == 0xF1: state := 0xA
SetEvent(worker)

# --- worker, state 0xA ---
release any held host interface pointer (not a chip op)
if [done flag] == 1: stop here, no further chip ops
else:
    Milan_GetFdtDownReg(&fdt_down_global)               # refresh in-memory DOWN table only,
                                                         #   read(0xA2,24)+read16(0xC8)(log only)
                                                         #   — NO register write
    0x18000d7e4()                                       # capture + classify-vs-base maintenance
    call arm_finger(0) = Milan_SetWaitFingerUp           # RE-ARM UP AGAIN (see "Deviations")
                                                         #   — NOT down; a Linux driver that
                                                         #   wants the next down-arm must issue
                                                         #   it itself (host policy), same as
                                                         #   the down→up direction already is
```

**Net correction for a Linux driver attempting byte-exact replication:** implement the
up-transform (`§2`, not the down-transform reused for both directions — the pre-existing
gap `docs/up-path-2.md` §5 already identified and which this pass reconfirms), feed it
`fdtth=0x39` (not 0, since OTP is now known) so the real offset/phase-2/`0x0082` merge
paths all activate, and do not expect the vendor's own state machine to auto-arm down
after a lift — that transition is host policy on both sides of the cycle, confirmed now
for both directions rather than assumed for one.
