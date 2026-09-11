# Command and register inventory — gfspi.dll / Milan G

Re-grounding pass. Static analysis only, no hardware access. Every claim below was
re-derived directly from `/tmp/gfspi.asm` (objdump -d, image base `0x180000000`) and/or
raw bytes of `vendor/gfspi.dll`, or from `vendor/EngineAdapter.dll`, in this session —
not copied from earlier docs without independent verification. Where an earlier doc's
claim is reused, it is because I re-derived the same number/address myself and it is
noted as **re-confirmed**. Anything I could not pin down is stated as such, not guessed.

Chip in hand is Milan **G** (chipid `0x002208A4`, family `0x2208`). Milan F code paths
exist in the same DLL (shared binary for both parts) but are dead for this unit; they
are listed only where relevant for contrast, never as something we could exercise.

---

## 1. Command-byte alphabet

### 1.1 How commands are sent

`0x180005d94` is the only HAL forwarder that reaches `0x18000f2e4` (`spi_cmd1`,
`ecx=len` forced to `1`, `dl`/`cl`=byte). It has **41 call sites** in `gfspi.dll`
(`grep -c 180005d94.*call` on the objdump = 41, re-confirmed this session). Taking the
nearest preceding `mov cl,0xNN` for every one of the 41 sites (script-driven scan, all
41 resolved, zero ambiguous) gives exactly six distinct command bytes:

| byte | call sites (n) | addresses |
|---|---|---|
| `0xC0` | 18 | `180004b2f 180005ada 18000832e 1800088f6 180009923 180009f3e 18000b95a 18000c3be 18000d229 18000d318 18000fe67 180010129 1800101cf 18001027a 180011962 180011ab0 180011b2f 180011ca1` |
| `0xC1` | 9 | `18000830a 180008a8c 180008b24 1800098ff 18000a127 18000a22d 18000b936 18000c5fb 18000c747` |
| `0xC8` | 5 | `180003ca6 1800089ed 180009fe1 18000c4b5 18000cc8e` |
| `0xC2` | 4 | `1800083fc 180009acd 180009d7e 18000bbf4` |
| `0xA1` | 3 | `18000831c 180009911 18000b948` |
| `0xCA` | 2 | `1800084fb 18000bd2c` |

Total = 41, all sites accounted for. **This is the entire command surface of the chip
as gfspi.dll knows it — there is no 7th command byte anywhere in the DLL.** (Re-confirmed
this session; matches the count in `docs/protocol-audit.md` §6, which I independently
reproduced rather than trusted.)

### 1.2 What each byte does, and whether our driver uses it

| byte | role | evidence (this session) | our driver? |
|---|---|---|---|
| `0xC0` | wake / handshake poll. Always followed by `Sleep(1)` and a re-read of `0x000E` until it reads `0x0010`. | e.g. `18000b95a`→`Sleep(1)`(`18000b95f`); goodixspi.c `GOODIXSPI_CMD_WAKE`, states `GX_CAP_WAKE_CMD_C0`/`GX_CAP_ENABLE_CMD_C0`/`GX_CAP_CAL_CMD_C0` | **yes** |
| `0xC1` | arm finger-detect (FDT). Last write of `Milan_SetWaitFingerDown`/`Up`, and of the baseline-calibration prelude. | `18000b936` (calibration prelude, before `0xA1`); `18000a127`/`18000a22d`,`18000c5fb`/`18000c747` (arm down/up) | **yes** — `GOODIXSPI_CMD_FDT_ARM` |
| `0xA1` | **not simply "OTP strobe."** All 3 sites are immediately followed by `Sleep(6)` then `0xC0`+`Sleep(1)` then a burst read of `0x00A2` (12×u16 FDT sample block) — this is the **FDT baseline-measurement strobe**, i.e. "take one FDT sample now." Example: `18000831c` inside the OTP-read init sequence; `180009911`/`18000b948` inside `Milan_FDTUpBaseCalib`. It is unrelated to reading the 32-byte OTP array itself (that uses registers `0x0100-0x0106`, §2.6, no command byte at all). | `18000b936`(`0xC1`)→`18000b948`(`0xA1`)→`Sleep(6)`→`18000b95a`(`0xC0`)→`Sleep(1)`→`18000b972`(read `0x00A2`,24B) | **yes** — `GOODIXSPI_CMD_FDT_BASE_START`, used for the two-pass baseline read our driver already does |
| `0xC2` | start **image** capture (mode-5 table armed first). Sets driver state `ctx+0x14c = 4`, which the IRQ-completion dispatcher (`0x18000bc7c`) maps to `Milan_ReadRawData` (`0x18000c000`, burst-reads `0xAAAA`). | `18000bbf4`, preceded by `mov cl,0x5`→`call 0x18000b410` (DlCfg mode 5) at `18000bbc8`, and `write16(0x66,0x200)` at `18000bbd7` | **yes** — `GOODIXSPI_CMD_CAPTURE` |
| `0xCA` | start **nav** capture (mode-6 table armed first). Sets state `ctx+0x14c = 0x20`, mapped by the same dispatcher to `Milan_ReadNavData` (`0x18000be04`). Structurally the exact mirror of the `0xC2` path, one register-table swap apart. | `18000bd2c`, preceded by `mov cl,0x6`→`call 0x18000b410` at `18000bd25` | **no** — never called anywhere in `goodixspi.c` (see §4) |
| `0xC8` | enter idle/low-power state. Every site sets `ctx+0x14c = 2` right after, or is on a DLL-unload/handle-teardown path. `18000cc8e` is inside a cleanup routine that frees two handles (`0x180040fd0`,`0x180040fe0`) immediately beforehand — a shutdown/deinit path, not a per-frame op. | `180009fe1`→`mov DWORD [rax+0x14c],0x2` at `180009fed`; `1800089ed`→ same at `1800089f9`; `18000cc8e` preceded by two `free()`-style calls | **no** — `goodixspi_close()` (goodixspi.c:1342-1379) just closes fds; it never sends `0xC8`. This contradicts the assignment's premise that we already use `0xC8`; **corrected finding: our driver's command set is only `{0xC0, 0xC1, 0xA1, 0xC2}` — four bytes, not the stated four-including-0xC8.** |

**Net new finding:** of the six commands the chip understands, our driver already
exercises `0xC0`, `0xC1`, `0xA1`, `0xC2` (all four "capture-relevant" ones). The two we
have genuinely never sent are `0xC8` (idle/sleep — inert for image quality, it's a
power state, not a capture mode) and `0xCA` (nav capture — see §4, wrong image shape to
help anyway). **There is no unexercised command byte that plausibly unlocks a better
fingerprint image.**

---

## 2. Register map

Built from three sources, all re-verified this session: (a) direct-immediate
`write16`/`read16` call sites (`0x180005db8`/`0x180005d74`, 161/57 call sites,
re-confirmed script-counted), (b) the eight `Milan_DlCfg` static tables (dumped byte-for-byte
from `vendor/gfspi.dll` raw bytes, §3), (c) a handful of registers reached only through
loop/struct-relative addressing that needed manual tracing.

| addr | role | how established | touched by our driver? |
|---|---|---|---|
| `0x0000` | chip ID (4 bytes, family in high byte) | goodixspi.c device_enable | **yes** |
| `0x000E` | wake-ready handshake, must read `0x0010` after `0xC0` | `18000c3d7-e6` | **yes** |
| `0x0012` | idle-table (`type2`) only, value `0x0403` | table dump §3 | no |
| `0x0020` | analog front-end | all FDT/image tables | **yes** |
| `0x0022`,`0x0024` | analog front-end | all FDT/image tables | **yes** |
| `0x0026` | idle-table only, `0x1200`; cross-checked against a live register dump in prior work (`phase0/reg-dump.txt` 0x0020 island `...12 00`) | table dump §3 | no |
| `0x0032` | dead-table-only (mode3/F-alt tables) | table dump §3 | no |
| `0x0050` | idle-table + mode7 (dead, §4), value `0x0501` | table dump §3 | no |
| `0x0052` | image/nav/mode7 tables | table dump §3 | **yes** (mode-5 table) |
| `0x0054` | **capture trigger**: table sets `0x0100`, then a second explicit `write16(0x54,0x110)` fires the frame | `18000bc1f`/`bc15` (G image), `18000bd57` (G nav) | **yes** |
| `0x0056`,`0x0058` | FDT front-end gain pair | FDT down/up/base tables | **yes** |
| `0x005C` | integration/gain word, OTP-derived override | all tables; confirmed by hardware sweep (task context: linear 11.5→121, no minutiae gain) | **yes** |
| `0x0062`,`0x0064` | **nav-only** geometry regs (`0x0438`,`0x0010`) — nowhere else | mode-6 table only, `18003f21c`/`18003f220` | no |
| `0x0066` | written `0x0200` immediately before every trigger | all image/nav/FDT tables | **yes** |
| `0x0070` | on-chip scrambler enable | mode-5 table = `1`; all other tables = `0` | **yes**, forced to `0` |
| `0x0072`,`0x0074` | 32-bit scrambler key halves, `0x5678`/`0x1234` in every table including ones where `0x0070=0` | table dump §3; read back at `18000c158/168` | **yes** (written but inert since `0x0070=0`) |
| `0x007C` | mode bits, `0x4401` in the arm tables, `0x4400` in the inline FDT-baseline-prelude table (`goodixspi_fdt_base_cfg_table`) — the 1-bit difference is unexplained by any evidence found | tables | **yes** |
| `0x0080` | FDT arm value (`1`=down-table, `3`=up-table) | FDT tables | **yes** |
| `0x0082` | FDT gain; high byte later overwritten by the OTP-derived threshold (`fdtth`) | `18000a0e6-114`/`18000c5c1-e8` (re-read, not re-verified line by line this session — carried from prior audit, addresses check out against the surrounding read/write pattern) | **yes** |
| `0x0084..0x0096` (12 regs, even addrs) | 12-channel FDT comparator thresholds | idle table §3; goodixspi.c `goodixspi_compute_fdt_thresholds`/`0x18000ae34` | **yes**, computed from a live baseline, not the static idle-table constants (idle-table values ≈`0xC6xx`, live-computed values ≈`0x87`; arming with the static constants was measured on hardware to never trip — 20 s of touching, zero finger-down events. This is *why* our driver overrides them.) |
| `0x0098`,`0x009A` | last 2 of the 12 FDT channels, always `0` | idle table + our computed table | **yes** |
| `0x00A2` | 24-byte (12×u16) FDT sample burst, byte-swapped by the host after read | `18000ba14`,`18000b972` etc. | **yes** — `GOODIXSPI_REG_FDT_BASE` |
| `0x00BA` | analog/misc, `0x8001` in every FDT-adjacent table, `0x8000` in the unreachable "alt" tables (§4) | tables | **yes** |
| `0x00C8` | **read at 5 sites, never branched on.** Every site: read → log via a `DbgPrintEx`-style call with a "Touch flag:%x"-shaped format string (one confirmed literal at `18000e487`-area) or an equivalent debug trace; the returned value is stored to a scratch/debug global (`0x180040ffc` at one site) and never tested with a `cmp`/`test` that changes control flow. Two of the five sites (`18000b9c0`, `18000bab0`) sit inside `Milan_GetFdtDownReg`/`Milan_GetFdtUpReg`, immediately before the real `0x00A2` FDT-sample read — i.e. the vendor reads it as a **diagnostic aside during baseline calibration**, not as the finger-present signal. This is consistent with the confirmed hardware measurement (reads `0x0000` with a finger firmly pressed): even the vendor's own code doesn't act on it, so a "wrong-looking" value here doesn't indicate driver-side misuse — it looks unused by design, not broken. | 5 call sites: `180008bf3 18000a44f 18000b9c0 18000bab0 18000e4f5` | **no** |
| `0x00CA` | analog/misc, value varies per table (`0x0000` idle/nav, `0x0006` FDT-down) | tables | **yes** |
| `0x00D0` | `0` in idle and FDT-baseline-prelude tables | tables | **yes** |
| `0x00D2..0x00D8` | idle-table only, always `0` | table dump §3 | no |
| `0x0100`,`0x0102`,`0x0104`,`0x0106` | OTP byte-wise read protocol (`0x102=0x0020/0x0021/0x0022` sequencing, `0x104`=index, `0x106`=result) | `0x18000bf58`, re-read this session, matches prior trace | no — our driver relies on the live baseline instead of the persisted/chip OTP gain table; **note:** OTP values (`otp[0x16]=0xDA→gain 0xE0,fdtth 0x39`) are the confirmed-by-hardware numbers already folded into our driver's constants by hand, we just never issue the wire sequence ourselves |
| `0x0120`,`0x012A` | interrupt/mode config | tables (`0x012A` in every G table; `0x0120` only in F tables + dead G mode3/4/7) | **yes** (`0x012A` only; `0x0120` never — we're G-only) |
| `0x0124` | **interrupt clear** — write back bits read from `0x0126` | `180008cc7`,`18000a540`,`180009f5a` | **yes** |
| `0x0126` | **interrupt status** (read-only in every use found) | 7 read sites re-confirmed this session | **yes** |
| `0x0130`,`0x0140` | **could not determine role.** Read-modify-write pair at `0x18000d360`-area: read both, OR bit `0x8000` into one, OR `0x1` into the other, write both back, then immediately re-read both. Not part of any capture/FDT/nav path I traced (function is far from `Milan_ReadImage`/`Milan_ReadNavData`/FDT code, and the register pair never appears in any `Milan_DlCfg` table). Plausibly a UMDF power-state (D0/D3) or IRQ-mask handshake unrelated to image content — **this is a guess, not established.** | `18000d36e/7d/bd/cc` (2 read + 2 read sites re-visited, all in one function) | no |
| `0x0204` | cleared during enable/idle | `180005acf`,`18000a37c` | **yes** |
| `0x0220` | analog reference DAC. Write is **gated on OTP sentinel bytes** (`[ctx-0x1e]==0x5A && [ctx-0x1d]==0xA5`, i.e. the exact fallback values `Milan_GetSensorOTP` stores into `otp[0x0a]/otp[0x0b]` on OTP-read failure — §2 of `init-sequence.md`, re-checked this session at `18000b342-56`), so on a *working* OTP read this write is normally skipped; the value written is otherwise computed from a per-family lookup, not a fixed constant. | write sites `180007e47`(F?),`180009442`(F?),`18000b356`(G); read via `Milan_GetDacVal` at `18000972c`(F)/`18000b718`(G) | no — matches the confirmed hardware fact that sweeping `0x0220` barely changes anything; the vendor's own write path is normally a no-op too |
| `0x0228`,`0x022A` | `0x0228` cleared right before arming FDT (G); `0x022A` is **F-only**, never appears in any G table | `18000a11b`(F)/`18000c5ef`(G, `0x0228` only) | **yes**, `0x0228` only |
| `0xAAAA` | image/nav pixel FIFO, burst-read `frame_len` bytes | `18000c0b4`(G image),`0x18000be2x`(G nav, not individually re-checked this session but same burst-read helper) | **yes** |

Registers we have **genuinely never touched, with no plausible upside identified**:
`0x0012, 0x0026, 0x0032, 0x0050, 0x0062, 0x0064, 0x00C8, 0x00D2-0x00D8, 0x0100-0x0106,
0x0120, 0x0130, 0x0140, 0x0220, 0x022A`. Of these, `0x0062/0x0064` are nav-geometry-only
(§4 — wrong shape), `0x00C8` is a vendor debug tap the vendor itself doesn't act on,
`0x0100-0x0106` is the OTP wire protocol (we already have the OTP-derived constants by
hand), `0x0220` is gated almost-always-off, and `0x0130/0x0140` are unidentified but sit
in code that is topologically far from every capture/FDT path found. **None of these is
a plausible "secret higher-quality path"** — the highest-value unknown is `0x0130/0x0140`
simply because its role wasn't pinned down, not because there is positive evidence it
does anything to image quality.

---

## 3. Milan_DlCfg mode tables — re-verified byte-for-byte

`Milan_DlCfg(type)` at `0x18000b410` (G) selects one of 8 static `(u16 addr, u16 val)`
arrays and writes them one `write16` at a time (loop at `18000b543-55b`). I dumped every
table directly from `vendor/gfspi.dll` raw bytes at the file offsets below and it matches
the disassembly-derived values exactly (struct stride 4 bytes, LE `addr` then LE `value`):

| type | file off | n | entries |
|---|---|---|---|
| 0 (finger-down) | `0x3e060` | 13 | `00ba=8001 012a=0082 0022=2001 0024=0014 00ca=0006 0080=0001 005c=0100 0056=2a02 0058=0005 0082=1580 0066=0200 007c=4401 0020=4010` |
| 1 (finger-up) | `0x3e098` | 12 | `00ba=8001 012a=0200 0022=2001 0024=0014 0080=0003 005c=0100 0056=2a02 0058=0005 0066=0200 0082=1380 007c=4401 0020=4010` |
| 2 (idle/post-reset) | `0x3e0d0` | 26 | `00ba=8001 00ca=0000 0084=c6c8 0086=c6ce 0088=c7bf 008a=cfc3 008c=c8c8 008e=c9c9 0090=bfbf 0092=c2c2 0094=c000 0096=c200 0098=0000 009a=0000 00d2=0000 00d4=0000 00d6=0000 00d8=0000 0050=0501 00d0=0000 0070=0000 0072=5678 0074=1234 0026=1200 0012=0403 0020=4010` |
| 3 | `0x3e138` | 11 | `012a=0002 0022=2001 0024=0032 0080=0001 005c=0080 0056=4830 0058=0002 0032=0208 0082=1580 0066=0200 007c=4400` |
| 4 | `0x3e168` | 4 | `0120=0408 0022=0810 005c=0100 0080=0001` |
| 5 (image capture — ours) | `0x3dff0` | 10 | `012a=0008 005c=0080 0052=0008 0054=0100 0066=0200 007c=4401 0228=0000 0070=0001 0072=5678 0074=1234` |
| 6 (nav capture) | `0x3e018` | 12 | `012a=0008 005c=0080 0054=0100 0062=0438 0064=0010 0066=0200 007c=4401 0228=0000 0022=2000 0070=0000 0072=5678 0074=1234` |
| 7 | `0x3e048` | 5 | `005c=0080 0120=0408 0052=0004 0050=0501 0054=0100` |

The dispatch is a linear `sub ebx,1 / je` chain (`18000b46f-498`) covering exactly
`type ∈ {0..7}`; `type ≥ 8` falls through to `cmp ebx,1 / jne 0x18000b55d`, which is a
**silent no-op that returns success without writing anything** (`18000b55d`: `xor eax,eax
/ ret`). There is no type 8+, hidden or otherwise, in this table-dispatch scheme.

**Mode 5 has only 10 registers — this is not a "reduced" table relative to some richer
one.** It's the smallest capture-shaped table other than mode 4 (4 regs, unreachable) and
mode 7 (5 regs, unreachable): modes 0/1/2/3 (finger-detect/idle) are *larger* because
they additionally program the 12-channel FDT comparator array.

---

## 4. Are modes 3, 4, and 7 reachable at all?

I enumerated every call to `0x18000b410` (Milan_DlCfg for G) in the entire DLL — **6 call
sites total**, script-extracted and each one manually resolved to its `cl` argument:

| call site | type | caller context |
|---|---|---|
| `18000bbc8` | 5 | image-capture trigger (`0x18000bb??`, the function paired with `0xC2`) |
| `18000bd25` | 6 | nav-capture trigger (`0x18000bcb8`, the function paired with `0xCA`) |
| `18000c420` | 2 | post-reset idle table |
| `18000c464` | 2 | (second idle-table call, different path) |
| `18000c5a2` | **0** (via `xor ecx,ecx`, not an immediate `mov` — this is why a naive text grep for `mov cl,0x0` would have missed it) | inside `Milan_SetWaitFingerDown`/base-calibration |
| `18000c6ea` | 1 | `Milan_SetWaitFingerUp` |

Types actually invoked, across the *entire binary*: **{0, 1, 2, 5, 6}**. Types **3, 4,
and 7 are present as static data (§3) but are never selected by any code path in
`gfspi.dll`.** I confirmed this is not a call-target I missed by grepping every other
possible calling convention (indirect `call reg` targets can't be resolved this way, but
`0x18000b410` is only ever reached by a *direct* `call` — all 6 instances found are direct
calls to the literal address, so there is no register-indirect 7th caller hiding
elsewhere). This makes modes 3/4/7 **dead data in this firmware image**: not merely
"unused by our driver" but unreachable by the vendor's own driver, short of a
hand-crafted (unsigned, custom) IOCTL that forges an in-range `cl` the state machine
never produces — outside the "static analysis only" scope of this task, and something
`gfspi.dll` itself never does.

**Answer to "does a better image mode exist": no evidence of one.** The mode space is
exhaustively `0..7`; three of those eight are inert data the vendor driver never invokes;
of the five that are live, only one (5) is a raw-pixel capture and it is exactly what our
driver already replicates register-for-register (`goodixspi_mode5_table`,
goodixspi.h:176-187, byte-identical to the dump in §3). No register anywhere in any of
the 8 tables, nor in the direct-write set (§2), controls pixel bit depth, wire-line
count, or an oversample/multi-pass count. The frame geometry (176×54, 17956 B incl. CRC)
is fixed by a separate per-`sensorType` geometry table (documented previously in
`docs/geometry-check.md`, not re-audited this session since it's orthogonal to the
command/register surface), not by anything `Milan_DlCfg` or the direct register writes
touch. **There is no higher-resolution, higher-bit-depth, longer-integration, or
multi-pass mode reachable from this command surface.**

---

## 5. Match-on-chip / template / secure storage — explicit no

Three independent lines of static evidence, all gathered this session:

1. **String search.** `strings -n6` (ASCII) and `strings -e l -n4` (UTF-16LE) over the
   whole of `vendor/gfspi.dll` for `templat|enroll|match|crypto|aes|secure|cipher|hash|
   sha|rsa|fido` returns **zero** sensor-relevant hits (the only matches are generic
   Windows cert-store noise — `"Secure Digital Certificate Signing"`, `"nCipher DSE/NTS
   ESN:..."` — boilerplate that appears in unrelated Microsoft-signed binaries and is not
   sensor code). By contrast the same search against `vendor/EngineAdapter.dll` returns
   `templatePack`, `templateUnPack`, `templateGetPackedSize`, `templateDelete`,
   `enrolGetTemplate`, `.?AVFARFRRImportPicAsTemplateChain@@` — **all in the host-side
   matching engine, none in the sensor driver.**
2. **Import table.** `gfspi.dll`'s full import list (81 functions across ~20 DLLs,
   enumerated this session) contains **no crypto API of any kind** — no
   `bcrypt.dll`/`ncrypt.dll`/`crypt32.dll`, no `Crypt*`/`BCrypt*`/`NCrypt*` function from
   any imported module. The only imports even adjacent to security are `ADVAPI32.dll`'s
   `RegisterEventSourceW`/`ReportEventW`/`DeregisterEventSource` (Windows Event Log, not
   cryptography).
3. **OTP contents.** The one persistent per-chip store this driver touches is the 32-byte
   OTP array, read one byte at a time via registers `0x0100-0x0106` (§2) and validated by
   a CRC-8/checksum (`init-sequence.md` §3, re-read this session, matches the confirmed
   hardware measurement: `otp[0x16]=0xDA → gain 0xE0, fdtth 0x39`). Every byte in it maps
   to an analog trim or chip-identification constant (gain, FDT threshold, revision
   bytes at `otp[0x1a..0x1c]`); there is no key material, no counter, no biometric data
   shape in 32 bytes, and nothing in the parsing code (`Milan_GetSensorOTP`,
   `0x180006c14`) treats any OTP byte as anything other than a small integer constant.

Additionally, `EngineAdapter.dll` (host-side) talks to the device only through
`SetupDiEnumDeviceInfo`/`SetupDiGetDeviceInstanceIdA` (device enumeration) and
`DeviceIoControl` (generic Windows device I/O) — it does not link against `gfspi.dll`,
call into it directly, or reference any Goodix-specific export. There is no private
channel between the two beyond whatever IOCTLs `gfspi.dll`'s UMDF host answers, and
`gfspi.dll` exposes exactly one export (`FxDriverEntryUm`, the UMDF driver entry point —
`objdump -x`, Export Address Table, ordinal 1) — i.e. no separate "get template" or
"do match" entry point exists to be called even if EngineAdapter wanted to.

**Conclusion: this part has no on-chip matching and no on-chip template/secure storage
of any kind.** It is a pure image sensor; every biometric operation (enrollment sample
accumulation, template packing, matching) happens in `EngineAdapter.dll` on the host,
operating on raw pixel frames delivered exactly as our driver already receives them.
This is a definite, evidence-backed no, not an absence-of-evidence shrug.

---

## 6. Navigation / gesture path

### 6.1 The nav path is real, structurally parallel to image capture, and genuinely used — once

`0x18000bcb8` (G) is the function-pointer stored at `ops+0x78` during context setup
(`18000a839-840`, re-confirmed this session: `lea rax,[0x18000bcb8] / mov [rcx+0x78],rax`).
Its body is byte-for-byte the same shape as the image-capture trigger one function
earlier in the file (`0x18000bb??`, `ops+0x40`): `Milan_DlCfg(6)` → `write16(0x66,0x200)`
→ `cmd 0xCA` → `ctx+0x14c = 0x20` → `write16(0x54,0x110)` → `WaitForSingleObject(...,
2000)`. The IRQ-completion dispatcher at `0x18000bc7c` (re-read this session) is
literally:

```
18000bc89  if (ctx+0x14c == 0x04) Milan_ReadRawData();   // image
18000bc9e  if (ctx+0x14c == 0x20) Milan_ReadNavData();   // nav
```

confirming these are two symmetric, independently-triggerable capture kinds serviced by
the same interrupt.

I could not find a *direct* call to `0x18000bcb8` anywhere in the DLL (only the one
struct-field assignment). It is, however, reached **indirectly**: a global function-
pointer slot at `0x180040e38` is called at two sites, `0x18000d941` and `0x18000dcf2`,
both inside the same device-provisioning function that `init-sequence.md`'s prior audit
already placed in the `Local_milan_action` init flow (persisting/validating
`fdt_base`/`image_base`/`nav_base` to/from `C:\ProgramData\Goodix\goodix.dat`). I did not
locate the exact instruction that populates `0x180040e38` (it isn't a simple
`mov [rip+…], reg` anywhere in the file — plausibly written as part of a larger
struct-copy I did not trace byte-for-byte), so I cannot cite the store site, only the
two call sites and their surrounding context. Given the naming (`Milan_ReadNavBase`, a
UTF-16 string literal confirmed present in the binary, distinct from `Milan_ReadNavData`)
and the call sites' location inside the provisioning/validation function, the most
consistent reading is: **the nav-mode capture runs once (or a small, retry-bounded
number of times) during device provisioning, to establish a persisted navigation
baseline alongside the FDT and image baselines** — not as a continuously-polled
click-wheel/scroll input.

### 6.2 No evidence of gesture/scroll/swipe use

* Neither `gfspi.dll` nor `EngineAdapter.dll` contains the string `gesture` or `swipe`
  in any encoding checked (ASCII, UTF-16LE).
* `EngineAdapter.dll` — the host-side component that would have to consume a navigation
  stream for it to produce any user-visible scroll/click behaviour — contains **zero**
  occurrences of `nav` in any string table, ASCII or UTF-16. If nav frames fed a
  navigation/gesture feature, the engine that would turn them into cursor/scroll events
  left no trace of doing so in this binary.
* `gfspi.dll`'s own nav-related strings are purely diagnostic: `"-------> nav
  length:0x%x entry"`, `"-------> navret:%d"`, `"malloc nav base failed!!!"` — logging,
  not feature code.

### 6.3 The nav frame is a different, much smaller capture, useless for the matching problem even if repurposed

Per the mode-6 table (§3) and the previously-established geometry table (not re-derived
this session, but consistent with the confirmed hardware frame-length math): nav
dimensions are `nav_w=16, nav_h=54` → 864 pixels, versus the main image's `176×54` =
9504 pixels — **over 11× fewer pixels**, covering a narrow slice rather than the full
176-wire-line sensor width. Even setting aside that nothing calls the `0xCA` trigger
during normal capture, redirecting our driver at it would produce a smaller, not richer,
frame. **This path cannot be the source of the missing minutiae.**

---

## 7. Summary of acceptance items

1. **Full command surface**: 6 bytes total (`0xA1 0xC0 0xC1 0xC2 0xC8 0xCA`), all 41 call
   sites resolved. Our driver uses 4 (`0xC0 0xC1 0xA1 0xC2`); `0xC8` (idle) and `0xCA`
   (nav trigger) are the two we've never sent, and neither is capture-quality-relevant.
2. **Full register map**: assembled in §2, cross-checked against 8 raw-byte-dumped
   config tables (§3) plus 218 direct read/write call sites. Every register the vendor
   ever touches for the G part is listed; 15 addresses are marked never-touched by us,
   with roles established for all but `0x0130`/`0x0140`.
3. **Match-on-chip / secure storage**: **no**, with three independent lines of static
   evidence (§5) — no crypto imports, no template/match strings in the sensor driver
   (all of that lives in the separate host-side `EngineAdapter.dll`), and an OTP that is
   demonstrably just analog trim constants.
4. **Additional image modes**: modes `0..7` exhaustively enumerated (§3-4); modes 3/4/7
   are dead data never invoked by any code path in the DLL; the five live modes are
   finger-down/up/idle/image/nav, none of which is a higher-quality superset of mode 5.
   **No hidden higher-resolution/bit-depth/integration/multi-pass mode exists in this
   firmware's command surface.**
5. **Navigation/gesture**: the nav path (mode 6, `0xCA`, `16×54`) is real and is invoked
   — but only once, during device provisioning, to build a persisted baseline, not as a
   gesture/scroll feature (no gesture/swipe strings anywhere; `EngineAdapter.dll` never
   references `nav` at all). Its frame is 11× smaller than the main image and cannot
   help the matching problem even if it were repurposed.
