# EngineAdapter.dll — matching engine characterisation

Re-grounded from scratch against `/tmp/engine.asm` (objdump of `vendor/EngineAdapter.dll`,
image base `0x180000000`). Every claim below cites an instruction address or a file
offset/string I actually read. Anything not directly observed is marked **[INFERENCE]**.
Sections the previous partial doc apparently never reached are covered fully; where I ran
out of budget to fully characterise a routine I say so explicitly rather than guessing.

Method note: EngineAdapter.dll embeds two independent logging conventions that turned out to
be the single most useful evidence source in the whole binary:
- A wide-char ETW-style trace helper at `0x180030110`, called with `(module, level, category="EngineAdapter.cpp", format, __FUNCTION__, ...)`. The `__FUNCTION__` argument (5th arg, `r9`) is a literal UTF‑16 string baked into `.rdata` and, for nearly every routine, is the routine's **real internal name** (e.g. `EngineAdapterVerifyFeatureSet`, `_AdapterMergeFeatureSetWithEnrollment`). I resolved these programmatically by reading the `lea r9,[rip+X]` operand next to each `call 0x180030110` and decoding the referenced string as UTF‑16LE.
- A plain ANSI `printf`-style helper at `0x180038f50`, used by the legacy C algorithm layer (`enrolStart`, `enrolAddImage`, `printImage`, PPLIB, etc.), whose format strings are plain ASCII in `.rdata` (readable directly with `strings -t x`).

Both convert what would otherwise be anonymous stripped functions into named, load-bearing evidence, so most identifications below are string-backed, not guessed from control flow alone.

## 1. The exported surface vs. the real API

`objdump`/manual PE export-table parsing (export directory at file offset `0xd9f60`, RVA `0xdad60`) shows **exactly three named exports**, ordinal base 1:

| Export | RVA | VA |
|---|---|---|
| `GetLivenssVersion` | `0x1d120` | `0x18001d120` |
| `LivenssDetection` | `0x1cb30` | `0x18001cb30` |
| `WbioQueryEngineInterface` | `0x38fc0` | `0x180038fc0` |

There is no ordinal-only export table entry hiding anything else (name-pointer table and ordinal table both report exactly 3 entries). **`enrolGetTemplate`, `fingerFeatureRegister`, `fingerFeatureRecognition`, `templatePack`, `templateUnpack` are not exported at the PE level at all.** They exist as internal, unexported functions (see §4) reachable only through calls made from inside the DLL.

### `WbioQueryEngineInterface` returns a Microsoft WBIO vtable, not a custom API

`WbioQueryEngineInterface` (`0x180038fc0`) is trivial: if its out-pointer argument (`rcx`) is non-null it writes a pointer literal, `mov QWORD PTR [rbx],rax` at `engine.asm:180039021`, into `*ppInterface`, else returns `E_POINTER` (`0x80004003`, `engine.asm:1800390a`). The literal is `0x1800dcc60` — a static struct in `.data` (file offset `0xdbc60`, computed from section table: `.data` raw pointer `0x0da200`/897024 + (`0xdcc60`−`0xdc000`)).

I dumped that struct (42 QWORDs, `Size` field says `0x150` = 336 bytes = 42×8):

```
[0]  0x200000003         # Version (major.minor packed)
[1]  0x150               # Size = 336 bytes = 42 qwords
[2]  0x4921daf592fe1e15  # EngineInterfaceId (GUID, low half)
[3]  0x97d29a2c68b7e596  # EngineInterfaceId (GUID, high half)
[4..41]                  # 38 function pointers
```

This is Microsoft's `WINBIO_ENGINE_INTERFACE` (Windows Biometric Framework "engine adapter" ABI) — a COM-flavoured, versioned struct with an interface GUID, meant to be queried and consumed exclusively by the Windows Biometric Service (`winbio.dll`/`wbiosrvc.exe`), not by an arbitrary caller. I did **not** independently verify the GUID value against a Microsoft header (no internet access), so calling this "the standard WBIO interface" beyond structural shape is **[INFERENCE]**, but the shape (versioned header + GUID + flat function-pointer table) and the naming of every one of the 38 functions (below) is Microsoft's public `winbio_adapter.h` engine-adapter naming convention almost verbatim, which is strong corroborating evidence.

I resolved every one of the 38 function-pointer slots by disassembling each target and decoding its `__FUNCTION__` trace string (method in the header above). Full, addressed table:

| Slot | VA | Resolved name (trace string) |
|---|---|---|
| 4 | `0x180031080` | `EngineAdapterAttach` |
| 5 | `0x180031640` | `EngineAdapterDetach` |
| 6 | `0x180031900` | `EngineAdapterClearContext` |
| 7 | `0x180031d80` | `EngineAdapterQueryPreferredFormat` |
| 8 | `0x180031ee0` | `EngineAdapterQueryIndexVectorSize` |
| 9 | `0x180031fe0` | `EngineAdapterQueryHashAlgorithms` |
| 10 | `0x180032030` | `EngineAdapterSetHashAlgorithm` |
| 11 | `0x180032080` | `EngineAdapterAcceptSampleHint` |
| 12 | `0x180032170` | `EngineAdapterAcceptSampleData` |
| 13 | `0x180032d30` | `EngineAdapterExportEngineData` |
| 14 | `0x180032f90` | `EngineAdapterVerifyFeatureSet` |
| 15 | `0x1800333c0` | `EngineAdapterIdentifyFeatureSet` |
| 16 | `0x180033b40` | `EngineAdapterCreateEnrollment` |
| 17 | `0x180033f30` | `EngineAdapterUpdateEnrollment` |
| 18 | `0x1800340e0` | `EngineAdapterGetEnrollmentStatus` |
| 19 | `0x180034250` | `EngineAdapterGetEnrollmentHash` |
| 20 | `0x1800342a0` | `EngineAdapterCheckForDuplicate` |
| 21 | `0x180034860` | `EngineAdapterCommitEnrollment` |
| 22 | `0x180034be0` | `EngineAdapterDiscardEnrollment` |
| 23 | `0x180034d30` | `EngineAdapterControlUnit` |
| 24 | `0x180034e80` | `EngineAdapterControlUnitPrivileged` |
| 25 | `0x180034ed0` | `EngineAdapterNotifyPowerChange` |
| 26 | `0x0` (null) | — unimplemented slot |
| 27 | `0x1800350a0` | `EngineAdapterPipelineInit` |
| 28 | `0x180035180` | `EngineAdapterPipelineCleanup` |
| 29 | `0x180035250` | `EngineAdapterActivate` |
| 30 | `0x180035360` | `EngineAdapterDeactivate` |
| 31 | `0x180035440` | `EngineAdapterQueryExtendedInfo` |
| 32 | `0x1800355b0` | `EngineAdapterIdentifyAll` |
| 33 | `0x180035650` | `EngineAdapterSetEnrollmentSelector` |
| 34 | `0x180035760` | `EngineAdapterSetEnrollmentParameters` |
| 35 | `0x1800358f0` | `EngineAdapterQueryExtendedEnrollmentStatus` |
| 36 | `0x180035b00` | `EngineAdapterRefreshCache` |
| 37 | `0x180035b90` | `EngineAdapterSelectCalibrationFormat` |
| 38 | `0x180035ca0` | `EngineAdapterQueryCalibrationData` |
| 39 | `0x180035cf0` | `EngineAdapterSetAccountPolicy` |
| 40,41 | `0x0`,`0x0` | unimplemented |

Three of the 38 slots that sound performance-relevant are **hard stubs**: `EngineAdapterQueryHashAlgorithms` (`0x180031fe0`) and `EngineAdapterSetHashAlgorithm` (`0x180032030`) both unconditionally log an entry trace and then `mov eax,0x80004001; ret` (`E_NOTIMPL`, `engine.asm:180031fb7-fd2` and `180032020-029`) — the hashing/indexing extension used by WinBio for large-database 1:N acceleration is simply not implemented here. `EngineAdapterQueryIndexVectorSize` (`0x180031ee0`) always answers "0 vector elements" (`engine.asm:180031f34-f80` — stores 0 into the out-pointer, no real indexing). **Practical consequence: identification is a linear scan, not a hashed/indexed lookup** — confirmed independently in §3.

**Bottom line for "callable in isolation": no.** The only three ordinary, stdcall-style exports are `GetLivenssVersion` (a trivial memcpy of two `.rdata` literals into a global, `engine.asm:180001d120-d150` — genuinely standalone), `LivenssDetection` (a self-contained anti-spoof classifier over one raw image buffer, see §4 — also plausibly standalone), and `WbioQueryEngineInterface` (returns a vtable). Every actually interesting function (`AcceptSampleData`, `CreateEnrollment`, `VerifyFeatureSet`, `IdentifyFeatureSet`, ...) is reached only by first calling `WbioQueryEngineInterface`, then indirecting through the returned struct, and each of those functions expects an opaque **context object** produced by `EngineAdapterAttach` (see below) plus, for verify/identify, an opaque **enrollment/template object** whose internal layout is only implicitly documented by how the code touches it. There is no public documentation of those object layouts in this binary; reconstructing them well enough to drive the adapter correctly from outside the real WinBio service is exactly the kind of struct-layout reverse engineering that got partially done here and would need to be finished.

### `EngineAdapterAttach` — no licensing/HWID/SGX gate found

I read `EngineAdapterAttach` (`0x180031080`–`0x1800315d3` ish, `engine.asm:54516-54653+`) in full for the initial validation/setup path: it null-checks its input object (`engine.asm:180031154-15e`, an odd double condition — `[rsi+0x38]==0` **and** `[rsi+8]==0xFFFFFFFFFFFFFFFF`, `engine.asm:180031154-163`, i.e. "this attach call is only valid on a freshly-constructed object"), calls two internal init routines (`0x18002ea20`, `0x1800392d0`, `0x1800391a0`), allocates a `0x110`-byte (272-byte) context (`engine.asm:1800311bc-1d0`), zero-initializes ~30 fields, and calls a config/log-init routine (`0x180038b80`). **No registry read, no CPUID, no license/serial-number string, no crypto/signature verification appears anywhere in this path.** I also grepped every decoded ANSI and UTF‑16 string in the DLL for `licens|activ|serial|hwid` — zero hits.

The task brief flagged that **the installer** references `sgx_capable.dll`. I confirmed this is real but external to the algorithm code: `strings -a vendor/1.0.20.400.exe` surfaces an embedded XML driver-config blob:
```
<driverConfigration currentKey="usb_milanF">
  <config key="usb_milanF">
    <driverVersion value="1.0.20.400"/>
    <driverInf value="gfspi.inf"/>
    <platform value="x64"/>
    <supportSGX value="no" downloadUrl="http://www.dell.com/support"/>
    <deviceIds><item><prefix><![CDATA[ACPI\GXFP3200]]></prefix>...
```
This is the exact device (`ACPI\GXFP3200`) and the exact INF (`gfspi.inf`) we have, and it explicitly sets `supportSGX="no"`. `EngineAdapter.dll`'s own import table is `KERNEL32.dll, ADVAPI32.dll, ole32.dll, OLEAUT32.dll, SETUPAPI.dll` only (via `objdump -p`) — **no import of `sgx_capable.dll` or any SGX symbol, and no SGX/enclave string anywhere in the DLL.** For this specific device/driver package, SGX is an optional installer feature that is turned off, not a gate the matching engine goes through. **Confirmed, not inferred: no licensing, hardware-binding, or SGX gate blocks calling this engine's functions once you have a valid `EngineAdapterAttach` context.**

## 2. The preprocessor: `0x18000300b` and what feeds it

Anchor `0x18000300b` sits inside a function at `0x180002f00` (`engine.asm:2443`–`~3081`). Tracing it end-to-end:

- `0x180002f00` takes `(rcx=some counter object, rdx=image struct, r8=candidate-liveness struct)`. If a global liveness-enable flag matches (`cmp DWORD[0x1800e0840], r12d` at `engine.asm:180002f36`), and if a "liveness required this call" byte matches (`cmp r9b,r12b`, `engine.asm:180002fc9`), it calls the exported `LivenssDetection` (`0x18001cb30`) at `engine.asm:180002fde` and folds its verdict into a running counter.
- It then unconditionally calls `0x18001ec80` (`engine.asm:180003003`) — this is the actual PPLIB entry point — and immediately after, at the anchor, logs `"preprocessor: quality %d, coverage %d"` (string at VA `0x1800ce5e0`) with `rdx = DWORD[rbx]` and `r8 = DWORD[r15]`, where `rbx = r15+4` (`engine.asm:180002fe9`) — i.e. quality and coverage are two adjacent output ints written by `0x18001ec80` into a small caller-supplied struct, not computed at the log site itself.
- `0x180002f00` is called from `EngineAdapterAcceptSampleData` (`0x180032170`) at `engine.asm:1800327af`, and its return value (0 = pass) gates whether the sample is fed to feature extraction at all (`engine.asm:180032805-80f`, `test edi,edi; je <continue>`). **So quality/coverage is a per-sample accept/reject gate on the capture path, run once per `AcceptSampleData` call, before any minutiae work.**

### The PPLIB core (`0x18001ec80`) — shape, not full bit-exact reproduction

This routine and its callees are collectively identified as **"PPLIB"** by their own log strings: `"PPLIB : preprocessor_init"` (`0x1800ce450`, function `0x180002d20`), `"PPLIB : col %d row %d, buffer %p"` (`0x1800ce490`), `"PPLIB : GOODIX_ISFLOATING %d, GOODIX_PIXEL_CANCEL %d, GOODIX_IS_COATING %d"` (`0x1800ce4e0`), `"PPLIB : GOODIX_THRESHOLD_SELECT_BMP %d"` (`0x1800ce530`), `"PPLIB : SENSOR_ROW %d, SENSOR_COL %d"` (`0x1800ce558`), `"PPLIB : cali B result %d, framenum=%d, kr[256]=%d, kr[2048]=%d, b[256]=%d, b[2048]=%d"` (`0x1800ce2c0`, logged from `preprocessor_init`, `engine.asm:180002e99`), and `"preprocessor_exit"` (`0x1800ce580`). This reads as a distinct static library statically linked into EngineAdapter.dll, likely shared with Goodix's other-OS drivers **[INFERENCE — I have no second binary to confirm sharing]**.

`preprocessor_init` (`0x180002d20`) requires a prior "calibrated" global flag (`[0x1800e0840]==1`, else logs `"preprocessor is not calibrated"` and returns `0x80` — `engine.asm:180002d55-d79`) before it will touch pixels, and reports a **two-point piecewise-linear per-pixel correction model**: gain/offset pairs `kr[256]`, `kr[2048]`, `b[256]`, `b[2048]` (four `short` globals at VAs `0x1800efbc4`, `0x1800eedc4`, `0x1800e62a4`, `0x1800e54a4`) computed against raw ADC breakpoints 256 and 2048, derived from a multi-frame calibration pass (`framenum` in the same trace). `preprocessor_exit` (`0x180002ec0`) `memset`s a `0x26488`-byte (155,784-byte) table at VA `0x1800e52a0` to zero (`engine.asm:180002ee2-e9`, size literal `0x26488`) — almost certainly a per-pixel or per-region lookup table sized for the largest sensor this DLL supports, not a single scalar gain like our OTP `gain`/`fdtth` pair. **This is a materially richer calibration model than our driver's single global-gain OTP calibration ("Confirmed by hardware measurement" gain 0x00E0/fdtth 0x39) — worth flagging as a plausible [INFERENCE] contributor to our own poor image quality, though I have no measurement tying the two together.**

`0x18001ec80` itself (339 disassembled lines, `engine.asm:34013`–`34351`) does, in order, as far as I traced:
1. Unpacks a bit-packed `row/col/orientation/flags` word (`sar edx,0xe; and 0x1ff` → cols; `shr edx,0x17` → rows; several 1-bit flags at bits 0–3) — the same packing scheme is reused by `LivenssDetection` (`engine.asm:31639-31646`), so this is a shared "sensor geometry descriptor" convention across the DLL, not local to PPLIB.
2. Edge-mirror/pad loops that copy border rows/columns outward (`engine.asm:34061-34122`) — classic convolution border handling.
3. Branches on the calibrated-flag global: if set, applies the calibration table via `call 0x180019200` (`engine.asm:34132`); if not set, does a 4-tap horizontal box-average instead (`engine.asm:34144-34166`) as a fallback.
4. Allocates a working buffer sized `2×width×height` (`engine.asm:34169-34183`) and calls a chain of further routines I did **not** fully characterise given time budget: `0x18001ad40`, `0x180020ee0` (looks like a filter/blur pass given the surrounding buffer shapes), `0x18001e020`, and `0x1800295e0` (called with literal constants `r9d=0x64` (100) and `edx=0xff` (255) — consistent with a percentage-based threshold/quantization step, i.e. where "coverage" as a percentage is plausibly finalized).

**Honest limit:** I can describe PPLIB's *shape* — calibrate (two-point piecewise-linear per-pixel, computed from several frames) → border-pad → filter → threshold/quantize → emit quality+coverage — with addresses for every stage boundary, but I did **not** fully disassemble routines `0x180019200`, `0x18001ad40`, `0x180020ee0`, `0x18001e020`, `0x1800295e0`, `0x180016600` byte-for-byte, so I cannot give a bit-exact reimplementable spec of the filter kernel or the exact quality/coverage formula. Reaching that would need substantially more of the time budget than this task had; flagging it rather than guessing coefficients.

## 3. What `frame_count` is for — partially answered, one clear negative result

The struct given in the assignment (`buffer/width/height/ppi/bits_per_pixel/channels/.../capacity/frame_count`) is confirmed field-for-field by `printImage` (`0x180002c00`, `engine.asm:2265-2290`), which dumps, in order: `width` (`[rcx+8]`, `"printImage: formate width %d"`), `height` (`[rcx+0xa]`), `ppi` (`[rcx+0xc]`), `bits_per_pixels` (`[rcx+0xe]`), `channels` (`[rcx+0xf]`), **`frame_count` (`[rbx+0x18]`, read as a `WORD`)**, and `capacity` (`[rbx+0x14]`, `DWORD`). This struct shape recurs identically in the input-validation code at the given anchor `0x1800012d4` (function `0x180001280`, `engine.asm:230-242`): `bits_per_pixel==0x10(16)` at `[rcx+0xe]`, `channels==1` at `[rcx+0xf]`, `frame_count!=0` at `[rcx+0x18]` — and again in `enrolAddImage` (`0x180001390`, `engine.asm:325-331`) and in the low-level `fingerFeatureRecognition` (`0x1800017c0`, `engine.asm:650-656`).

**Correction to my own first read:** `0x180001280` does **not** compare `frame_count` for equality between two structs, as I initially assumed — it checks `frame_count != 0` independently on each of its two struct arguments (`engine.asm:235` and `241`); the only cross-struct equality check it does is on `bits_per_pixel` (`engine.asm:237`, `cmp [rbx+0xe],dl`). Re-stating so this doesn't get carried forward as fact.

**Confirmed negative result:** everywhere `frame_count` is read in this DLL, it is only ever compared against zero (a "the sample isn't empty" sanity check). I never found it loaded into a register subsequently used as a loop trip count, an array-stride multiplier, or an accumulator divisor. I additionally did a raw byte-pattern search of the whole binary for the 8-byte pointer `0x0000000180001280` (the "input validation" function) and found **zero references anywhere — code or data** (`grep` over the disassembly for calls, plus a `struct.pack('<Q', 0x180001280)` search over the raw file). **`0x180001280` is dead code in this specific binary: it validates two structs and calls a compare helper (`0x180012150`) but is never itself called.** This is either legacy code shared from a static library also linked into `gfspi.dll` where it *is* used **[INFERENCE — plausible given the struct describes exactly the sensor "raw"/"baseline" pair, but I have not read gfspi.asm to confirm]**, or genuinely orphaned.

What **is** confirmed as the real multi-sample consumption mechanism in this DLL — found by following the call chain instead of the field:
- `enrolStart` (`0x180001110`, called from the WBIO shim `_AdapterCreateEnrollment` at `engine.asm:60564` → `0x180001240` → `0x180001110`) clamps its caller-supplied `nMaxTemp` to **40** (`engine.asm:136-140`, `cmp DWORD[rsi],0x28; jle ...; mov DWORD[rsi],0x28`).
- Each subsequent accepted capture is fed through `enrolAddImage` (`0x180001390`), called from an internal wrapper I named by its trace string `_AdapterMergeFeatureSetWithEnrollment` (VA `0x18009d4e0`, `engine.asm:60893` `call 0x180001390`, logging `"nOverlay:%d nPreOverlay:%d"` at VA `0x18009d530`). On success the sample's extracted minutiae are merged into the growing enrollment object; on a specific failure code (`eax==0x83`, the same code `fingerFeatureRegister`'s extraction core reports on a bad frame) the wrapper calls `EngineAdapterDiscardEnrollment` (`0x180034be0`, `engine.asm:60900`).
- **So the real "many-frames" behaviour in this engine is: the caller (WinBio service) invokes `AcceptSampleData`/`UpdateEnrollment` once per physically-separate capture, and the engine incrementally overlays/merges each accepted capture's minutiae into one growing template, up to 40 merges** — a mosaic-by-overlay model across *separate capture events*, not an internal average/best-pick loop over frames packed inside one buffer.
- Separately, `fingerFeatureRecognition` (`0x1800017c0`, `engine.asm:601-803`) — the low-level 1:N compare routine — contains a genuine loop (`engine.asm:711-745`): for `ebx = 0..r12d` (candidate count) it dereferences `rsi[ebx]` (an array of enrolled-template pointers), calls a per-candidate matcher `0x180017070`, and **exits early the first time a candidate scores `>0`** (`jg 0x180001a32`, `engine.asm:741`). This is the identify-all loop over *enrolled fingers*, not over raw frames — but it directly confirms linear-scan 1:N search (consistent with the hashing/index vtable slots being stubbed E_NOTIMPL, §1).

**What I could not determine:** whether a single `AcceptSampleData` call can ever be handed a buffer with `frame_count > 1` and, if so, what consumes the extra frames. I did not find that loop in the routines I traced (`AcceptSampleData`, `enrolAddImage`, `fingerFeatureRecognition`, the PPLIB entry point). It may live in one of the PPLIB sub-routines I ran out of budget to fully read (`0x180019200`, `0x18001ad40`, `0x180020ee0`, `0x18001e020`, `0x1800295e0`), in the nested C++ matcher object reached through the vtable calls described in §4, or — most likely given the struct's provenance — entirely on the capture side in `gfspi.dll`, which this task did not cover. This is a genuine unknown, not a confident zero.

## 4. Minutiae-based, not correlation/learned-model — evidence

Multiple independent lines of evidence, all address-cited:

- **Naming.** The unexported legacy API embeds its own function names as ASCII log strings, all in the `0x180001000`–`0x180002400` range: `enrolStart` (`0x180001110`), `enrolAddImage` (`0x180001390`), `enrolGetTemplate` (`0x1800016f0`, string `"enrolGetTemplate"` at VA `0x1800acf80`, `engine.asm:542`), `templatePack` (`0x1800021b0`, string at VA `0x1800ad138`, `engine.asm:1401`), `templateGetPackedSize` (string at VA `0x1800ad170`, `engine.asm:1449`), `templateUnPack` (string `"templateUnPack : length = %d"` at VA `0x1800ad1a8`, `engine.asm:1491`), `templateDelete` (VA `0x1800ad1e0`, `engine.asm:1549`), `fingerFeatureRegister` (referenced via the shared extraction core `0x1800096c0`'s error string `"fingerFeatureRegister retures 0x%x"`, called from `enrolAddImage` at `engine.asm:60893`/`180038064`), and `fingerFeatureRecognition` (`0x1800017c0`, own string `"fingerFeatureRecognition retures 0x%x"` at VA `0x1800ad088`, `engine.asm:780`). A minutiae-based algorithm SDK naming convention ("register"/"recognition" as verbs on discrete templates, explicit "pack"/"unpack" for a *compact serialisable* template) is inconsistent with a correlation matcher (which would work on raw images, not serialisable feature blobs) or an opaque learned embedding model (which wouldn't need pack/unpack or per-candidate C structs at all).
- **Templates are compact serialisable blobs, not images.** `templateGetPackedSize`/`templatePack`/`templateUnPack` exist specifically to convert an in-memory template object to/from a flat byte buffer for storage — the standard pattern for a minutiae template (coordinates + angle + type per minutia, plus a header), not for an image or a large floating-point embedding vector.
- **Per-candidate compare takes small integer thresholds, not pixel buffers.** The per-candidate matcher `0x180017070` (called from the `fingerFeatureRecognition` loop, `engine.asm:25048-25147`) loads/derives small integer parameters — `0xda` (218), `0x5`, `0x5dc` (1500), `0x24` (36) — into a parameter block passed to `0x180015240`. These are the right order of magnitude for classic minutiae-matcher tunables (distance tolerance, angle tolerance, minimum common-minutiae count, table size) — not for anything resembling FFT/phase-correlation coefficients or neural-network weights (which would be large constant tables, not literal immediates in the matcher call site).
- **The same magic/bounds check (`dec eax; cmp eax,0x3d08ff; ja …` → reject) appears both in the raw single-frame extractor (`0x1800096c0`, `engine.asm:9745-9750`) and in the per-candidate matcher (`0x180017070`, `engine.asm:25068-25073`)** — consistent with both consuming/producing the same kind of compact per-finger context object, reused across enrol and verify, again the minutiae-template pattern rather than raw-image correlation.
- **No FFT, no obvious convolutional/GEMM kernel signature, no large embedded weight tensors found.** I grepped for `neural|CNN|correlat` in every decoded string and found nothing (only unrelated STL diagnostic strings and the C++-mangled `FARFRRImportPicAsTemplateChain` internal test-tool name). This is negative evidence, not proof, but combined with the above it is consistent.

**Conclusion: minutiae-based**, essentially the same algorithmic family as NBIS/bozorth3 (extract discrete minutiae → pack into a compact template → compare templates with tunable distance/angle/count thresholds), not a correlation- or learned-embedding-based matcher. This does **not** mean it produces more minutiae from the same raw pixels than NBIS does — see judgement below.

## 5. Judgement

**Reimplementing this engine from the binary: not realistic in the time available, and not clearly worth it even with more time.** Evidence for both halves of that claim:
- The pipeline is at least three nested layers deep: a Microsoft-reference-derived WBIO/COM shim (`EngineAdapterXxx`, §1) → an internal C++ object reached through indirect vtable calls whose own method table I only partially probed (e.g. `EngineAdapterVerifyFeatureSet` calls through `[[rdi+0x28]+0x78]` and `[[rdi+0x28]+0xa0]`, `engine.asm:180033112-180033181` — two more unresolved virtual methods on an object I never got the class layout for) → the legacy Gx C algorithm library (`enrolStart`/`enrolAddImage`/`fingerFeatureRegister`/`fingerFeatureRecognition`/PPLIB). Each layer would need independent, careful reverse engineering.
- PPLIB alone — the *preprocessing* stage, not even matching — is a ~340-instruction core function fanning out into at least five more unread subroutines (§2), plus a calibration model (two-point piecewise-linear correction driven by a multi-frame pass, plus a ~156 KB lookup table) that is richer than anything our current driver computes from OTP.
- Even a faithful reimplementation of the matcher would not by itself fix the measured problem. Our own confirmed hardware measurements show the raw captured frames themselves are the bottleneck (NBIS extracts ~4 minutiae at 0.08 mean reliability from native 176×54 frames) — that is an image-quality/calibration problem upstream of any matcher choice. Reimplementing Goodix's specific matcher without also reproducing PPLIB's per-pixel calibration table (which needs calibration data we do not currently capture) would very plausibly still start from the same poor minutiae yield.

**Calling the DLL from Linux (bridging, e.g. via Wine): more tractable than reimplementation, but still substantial, and not gated by licensing/SGX for this device.** In favour: import table is ordinary Windows API only (`kernel32/advapi32/ole32/oleaut32/setupapi`, no kernel driver, no `sgx_capable.dll`), `supportSGX` is explicitly `"no"` for this exact device in the installer config, and no license/HWID check was found anywhere in the reachable code (§1) — so there is no artificial gate stopping a `LoadLibrary` + `WbioQueryEngineInterface` + direct vtable calls approach under Wine, bypassing the full WinBio service entirely. Against: doing that correctly requires reconstructing, well enough to not crash or silently corrupt state, (a) the opaque context object `EngineAdapterAttach` allocates (272 bytes, ~30 fields, only some of which I resolved), (b) the sample-image struct (fully resolved, §3), (c) the enrollment/template object touched by `VerifyFeatureSet`/`IdentifyFeatureSet`/`CreateEnrollment`, and (d) the nested C++ matcher object's vtable contract that I did not fully resolve. None of that is impossible — a meaningful fraction of it is already recovered in this document — but it is a genuinely large reverse-engineering task in its own right, on top of the plumbing to marshal frames from a Linux capture pipeline into a Wine-hosted DLL call.

**Recommendation:** neither path is a quick win. If the underlying goal is "get usable minutiae counts," the evidence here suggests the ceiling is set by capture-side calibration quality (PPLIB's much richer per-pixel model vs. our single-scalar OTP gain), not by matcher algorithm choice — bridging or reimplementing this specific engine will not help unless the calibration-frame capture protocol on the `gfspi.dll`/sensor side is understood and reproduced first, which is outside this document's scope (engine.asm only). If bridging is pursued anyway, it is the more promising of the two options given no licensing/SGX/HWID blocker was found, but budget it as a multi-week struct-recovery effort, not a thin shim.
