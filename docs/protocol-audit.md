# Goodix Milan-F SPI transport audit (gfspi.dll)

Independent audit by ProtoAudit. Static analysis only.
**No hardware was accessed.** No file under `probe/` was modified.

Sources of evidence:

* `/tmp/gfspi.asm` — `objdump -d --no-show-raw-insn -M intel vendor/gfspi.dll`, image base `0x180000000`.
* `objdump -x vendor/gfspi.dll` import directory (used to name the `EnterCriticalSection` /
  `LeaveCriticalSection` / `Sleep` thunks).
* `/usr/include/linux/spi/spidev.h` on this machine (for the `gx_proto.py` comparison).
* Microsoft SPB documentation for `IOCTL_SPB_EXECUTE_SEQUENCE` and `SPB_TRANSFER_LIST`.

Every address below is a virtual address as printed by objdump.

---

## 0. Summary of verdicts

| # | Claim under audit | Verdict |
|---|---|---|
| 1 | Read (`0x18000f204`) uses **two separate CS assertions** | **CONFIRMED** |
| 2 | The address is **16-bit big endian** inside an `F0` frame | **CONFIRMED** |
| 3 | The address frame is 3 bytes and carries **no count** | **CONFIRMED** |
| 4 | Read frame is a bare `F1` followed by an N-byte burst, `F1`+burst inside **one** CS | **CONFIRMED** |
| 5 | `write16` (`0x18000f320`) emits **one 7-byte `F0` frame**, one CS | **CONFIRMED** |
| 6 | Bytes 3-4 of the write frame are `00 01` | **CONFIRMED** (literal store) |
| 7 | Bytes 3-4 are a **big-endian count of 16-bit registers** | **UNPROVEN** — single hard-coded sample, see §5 |
| 8 | `0x18000ed10` = `spi_write(ecx=len, rdx=buf)` | **CONFIRMED** |
| 9 | `0x18000eedc` = `spi_read(rcx=tx, edx=txlen, r8=rx, r9=rxlen)` | **CONFIRMED**, plus an undocumented 5th argument (§2) |
| 10 | HAL forwarders `0x180005d54 -> 0x18000f204`, `0x180005d74 -> 0x18000f29c` | **CONFIRMED** |
| 11 | `gx_proto.write_regs()` reflects driver behaviour | **REFUTED** — no such code path exists in the DLL (§5, D1) |

`gx_proto.py`'s `read`, `read16`, `write16`, `set_addr`, `spi_message` and `read_combined` all match the
binary. `write_regs` does not, and is the one primitive that can plausibly damage or wedge the part.

---

## 1. `0x18000ed10` — `spi_write(ULONG cbBuffer /*ecx*/, PVOID pBuffer /*rdx*/)`

MSVC x64 fastcall, returns `NTSTATUS` in `eax`.

```
18000ed31  mov  eax,[0x180041028]      ; g_initialised
18000ed3a  dec  eax / neg eax / sbb ebx,ebx / and ebx,0xc0000001
18000ed48  jl   0x18000eeb5            ; not initialised -> STATUS_UNSUCCESSFUL
18000ed4e  test rdx,rdx / je  ...      ; NULL buffer  -> 0xC000000D
18000ed57  test ecx,ecx / je  ...      ; zero length  -> 0xC000000D
18000ed5f  mov  ebx,0x38
18000ed64  lea  rcx,[rsp+0x30] / xor edx,edx / mov r8d,ebx / call memset   ; zero a 0x38 struct
18000ed87  mov  DWORD PTR [rsp+0x30],ebx        ; .Size            = 0x38
18000ed8b  mov  DWORD PTR [rsp+0x48],0x1        ; .ExecutionLevel  = 1
18000ed93  mov  DWORD PTR [rsp+0x4c],0x1        ; .SynchronizationScope = 1
18000edac  mov  QWORD PTR [rsp+0x50],rax        ; .ParentObject    = [0x180041018]
```

The 0x38-byte structure is `WDF_OBJECT_ATTRIBUTES` (x64 `sizeof` = 0x38; `Size` +0x00,
`ExecutionLevel` +0x18, `SynchronizationScope` +0x1c, `ParentObject` +0x20). The two fields "set to 1"
are `WdfExecutionLevelInheritFromParent` and `WdfSynchronizationScopeInheritFromParent` — they are WDF
object bookkeeping and have **no wire meaning**.

Then:

```
18000edc4  call [rax+0x3b0]   ; WdfMemoryCreatePreallocated(globals, &attrs, pBuffer, cb, &g_mem)
18000eddd  call [rax+0x3c0]   ; WdfMemoryAssignBuffer(globals, g_mem, pBuffer, cb)   (re-use path)
18000ee1c  call [rax+0x390]   ; WdfIoTargetFormatRequestForWrite(globals, g_target, g_request,
                              ;                                  g_mem, NULL, NULL)
18000ee59  mov  DWORD PTR [rsp+0x68],0x10       ; WDF_REQUEST_SEND_OPTIONS.Size  = 0x10
18000ee61  mov  DWORD PTR [rsp+0x6c],0x2        ; .Flags = WDF_REQUEST_SEND_OPTION_SYNCHRONOUS
18000ee69  call [rax+0x4c0]   ; WdfRequestSend(globals, g_request, g_target, &options)
18000eec8  call [rax+0x4c8]   ; WdfRequestGetStatus  (failure path only)
```

Globals: `0x1800414f0` = `WdfFunctions`, `0x1800414f8` = `WdfDriverGlobals`, `0x180041010` = the SPB
`WDFIOTARGET`, `0x180041018` = a pre-allocated `WDFREQUEST`, `0x180041020` = the reusable `WDFMEMORY`.

**This is a plain `IRP_MJ_WRITE` to the SPB target.** There is no `IOCTL_SPB_LOCK_CONTROLLER`
(`0x4180c`) anywhere in the image — grepping the whole disassembly for `0x4180x`/`0x4181x` constants
yields exactly one hit, `0x41808` at `18000ef8b`. Under SpbCx a write request that is not inside a
lock/unlock bracket is one bus transaction: **CS asserted, `len` bytes clocked, CS deasserted.**

> **Claim 8: CONFIRMED.** `ecx` = byte count, `rdx` = buffer, exactly one CS assertion per call.

## 2. `0x18000eedc` — `spi_write_then_read(rcx=tx, edx=txlen, r8=rx, r9=rxlen, [rsp+0x28]=delay_us)`

`rbp` is set to `rsp_entry - 0x57` at `18000eef0`, so `[rbp+0x7f]` (read at `18000ef97`) is
`rsp_entry+0x28` — the **fifth** argument. All four pointer/length arguments are NULL/zero-checked at
`18000ef2c`-`18000ef4a`.

A 0x50-byte buffer at `[rbp-0x11]` is zeroed (`18000ef52`, `r8d = 0x50`) and filled:

```
18000efc2  mov DWORD PTR [rbp-0x11],0x30   ; SPB_TRANSFER_LIST.Size          = 0x30
18000ef94  mov DWORD PTR [rbp-0x9],eax     ; SPB_TRANSFER_LIST.TransferCount = 2   (eax = 2)
```

`0x30` is `sizeof(SPB_TRANSFER_LIST)` with `ANYSIZE_ARRAY == 1` (0x10 header + one 0x20 entry), which
is what the WDK `SPB_TRANSFER_LIST_INIT` macro stores. The two entries are staged in
`[rbp-0x41 .. rbp-0x22]` and blitted with `movups`/`movaps` to `[rbp-0x1]` (entry 0) and `[rbp+0x1f]`
(entry 1):

| entry | offset | value | field |
|---|---|---|---|
| 0 | +0x00 | `2` (`18000ef73`) | `Direction = SpbTransferDirectionToDevice` |
| 0 | +0x04 | `0` (`18000ef5f`) | `DelayInUs = 0` |
| 0 | +0x08 | `1` (`18000ef6c`) | `Buffer.Format = SpbTransferBufferFormatSimple` |
| 0 | +0x10 | `r14` = arg1 (`18000ef7e`) | `Buffer.Simple.Buffer  = tx` |
| 0 | +0x18 | `esi` = arg2 (`18000ef88`) | `Buffer.Simple.BufferCb = txlen` |
| 1 | +0x00 | `1` (`18000efa5`) | `Direction = SpbTransferDirectionFromDevice` |
| 1 | +0x04 | arg5 (`18000efa2`) | `DelayInUs` |
| 1 | +0x08 | `1` (`18000efac`) | `Buffer.Format = Simple` |
| 1 | +0x10 | `rdi` = arg3 (`18000efb7`) | `Buffer.Simple.Buffer  = rx` |
| 1 | +0x18 | `ebx` = arg4 (`18000efbb`) | `Buffer.Simple.BufferCb = rxlen` |

0x10 + 2 * 0x20 = 0x50, matching the memset and the input length. Two independent constraints agree on
this layout (direction 2 goes with the caller's tx pointer, direction 1 with the rx pointer), so the
mapping is not a guess.

```
18000ef8b  mov  ecx,0x41808               ; IOCTL_SPB_EXECUTE_SEQUENCE
18000ef76  lea  rdx,[rbp-0x11]            ; input buffer = the SPB_TRANSFER_LIST
18000ef82  mov  r8d,0x50                  ; input length
18000efd1  call 0x18000eb30
```

`0x18000eb30` is the same WDF plumbing as `0x18000ed10` except it calls `[rax+0x3a0]` =
`WdfIoTargetFormatRequestForIoctl(globals, target, request, ioctl /*r9d*/, mem, 0, 0, 0)` at
`18000ec4e`, then the same synchronous `WdfRequestSend`.

`0x41808 = CTL_CODE(FILE_DEVICE_CONTROLLER /*4*/, 0x602, METHOD_BUFFERED, FILE_ANY_ACCESS)` =
`IOCTL_SPB_EXECUTE_SEQUENCE`, documented as "a sequence of transfers (reads and writes) as a single,
atomic operation with one I/O request". On SPI that means **CS stays asserted across both entries**.

> **Claim 9: CONFIRMED**, with the correction that the function takes **five** arguments; the fifth is
> `DelayInUs` applied to the *read* entry only. `0x18000f204` passes 0, and `0x18000f204` is the only
> caller, so the delay is always 0 in practice.

## 3. `0x18000f204` — `gx_read(ecx=addr, edx=len, r8=buf)`

```
18000f21a  test r8,r8 / je  -> 0xC0000001            ; NULL buffer rejected
18000f226  lea  rcx,[0x180041030] / call [0x18002d348]   ; EnterCriticalSection
18000f235  mov  BYTE PTR [rsp+0x50],0xf0             ; buf[0] = 0xF0
18000f233  mov  eax,edi                              ; edi = addr
18000f23a  shr  eax,0x8
18000f247  mov  BYTE PTR [rsp+0x51],al               ; buf[1] = addr >> 8
18000f24b  mov  BYTE PTR [rsp+0x52],dil              ; buf[2] = addr & 0xFF
18000f242  mov  ecx,0x3 / lea rdx,[rsp+0x50]
18000f250  call 0x18000ed10                          ; ---- CS #1: write 3 bytes ----
18000f257  test eax,eax / js -> release lock, return
18000f25b  and  DWORD PTR [rsp+0x20],0x0             ; arg5 (DelayInUs) = 0
18000f268  mov  BYTE PTR [rsp+0x50],0xf1             ; buf[0] = 0xF1
18000f260  lea  rcx,[rsp+0x50] / mov edx,0x1         ; tx = &0xF1, txlen = 1
18000f26d  mov  r8,rbx / mov r9,rsi                  ; rx = caller buf, rxlen = len
18000f275  call 0x18000eedc                          ; ---- CS #2: seq{write 1, read N} ----
18000f27a  lea  rcx,[0x180041030] / call [0x18002d350]   ; LeaveCriticalSection
```

`0x180041030` is a `CRITICAL_SECTION` — `0x18002d348/0x18002d350/0x18002d358` resolve to
`EnterCriticalSection` / `LeaveCriticalSection` / `DeleteCriticalSection` in
`api-ms-win-core-synch-l1-2-0.dll` per the import directory. It is a *software* mutex only; the SPB
controller is **not** locked between the two CS assertions.

Wire picture, exactly:

```
  CS |‾‾‾‾‾‾‾‾‾‾|______     MOSI: F0 <addr_hi> <addr_lo>
  CS |‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾|  MOSI: F1 <N dummy bytes>   MISO: xx * N
```

> **Claims 1, 2, 3, 4: CONFIRMED.** Two CS assertions; 16-bit big-endian address in the `F0` frame; the
> `F0` address frame is 3 bytes with no length/count field; `F1` and the burst share one CS because they
> are two entries of one `IOCTL_SPB_EXECUTE_SEQUENCE`.

Note that `ecx` is a 32-bit argument but only the low 16 bits reach the wire — addresses >= 0x10000
silently alias. Every constant address in the image is <= `0x228`, so this is by design.

## 4. `0x18000f29c` — `gx_read16(ecx=addr, rdx=out_u16)`

```
18000f2a2  and  WORD PTR [rsp+0x38],0x0
18000f2ab  test rdx,rdx / je -> 0xC0000001
18000f2b7  lea  r8,[rsp+0x38] / mov edx,0x2 / call 0x18000f204   ; read(addr, 2, tmp)
18000f2ca  movzx edx,BYTE PTR [rsp+0x38]
18000f2cf  movzx ecx,BYTE PTR [rsp+0x39]
18000f2d4  shl  dx,0x8 / or dx,cx / mov WORD PTR [rbx],dx        ; (b0 << 8) | b1
```

Big-endian combination, and `ecx` is passed through untouched. Corroborated by the OTP path at
`180009945`-`18000995c`, which byte-swaps 12 consecutive 16-bit words of a 0x18-byte read result before
use — the sensor returns big-endian words.

> **CONFIRMED**, and `gx_proto.read16` matches.

## 5. `0x18000f320` — `gx_write16(ecx=addr, dx=value)`

```
18000f341  mov  ecx,0x7 / call 0x18001bcf0     ; allocate 7 bytes
18000f351  jne ... else return 0xC0000017      ; STATUS_INSUFFICIENT_RESOURCES
18000f35a  mov  BYTE PTR [rax],0xf0            ; [0] = 0xF0
18000f36e  mov  BYTE PTR [rbx+0x1],al          ; [1] = addr >> 8      (eax = esi >> 8)
18000f362  mov  BYTE PTR [rbx+0x2],sil         ; [2] = addr & 0xFF
18000f37b  mov  WORD PTR [rbx+0x3],0x100       ; [3] = 0x00, [4] = 0x01   (LE store of 0x0100)
18000f378  mov  BYTE PTR [rbx+0x5],al          ; [5] = value >> 8     (ax = di >> 8)
18000f381  mov  BYTE PTR [rbx+0x6],dil         ; [6] = value & 0xFF
18000f369  mov  ecx,0x7 / mov rdx,rbx
18000f385  call 0x18000ed10                    ; ---- one CS: write 7 bytes ----
18000f38f  call 0x18001af58                    ; free
```

> **Claims 5 and 6: CONFIRMED.** One 7-byte frame, one CS assertion, bytes 3-4 are literally `00 01`.

**Claim 7 (bytes 3-4 are a big-endian register count) is UNPROVEN.** `0x18000f37b` is a single
hard-coded `mov WORD PTR [rbx+0x3],0x100`. The field is never computed, never parameterised, and the
image contains no second sample. What the binary *does* prove is only that the field is **not a byte
count of the payload** (the payload is 2 bytes, the field holds 1). Consistent hypotheses:

* H1 — big-endian count of 16-bit registers (what the parent assumed);
* H2 — big-endian count of following data *words* of some other width;
* H3 — an opaque two-byte sub-opcode that happens to read `00 01`.

Only a hardware experiment distinguishes them. **Minimal confirmation:** write two known-safe scratch
locations with `count = 2` (e.g. `F0 01 24 00 02 vh vl vh vl`, addresses `0x0124`/`0x0126`, which the
driver itself writes and reads back at `1800098xx` and via `read16(0x124)`/`read16(0x126)`), then read
both back with the verified read path. If both took the values, H1 holds; if only the first changed or
neither did, H1 is dead.

## 6. `0x18000f2e4` — `gx_write_cmd(ecx=len, dl=byte)` — a transport primitive missing from `gx_proto.py`

```
18000f2e4  mov  BYTE PTR [rsp+0x10],dl     ; stash the byte in arg2's home slot
18000f2ed  mov  ebx,ecx                    ; ebx = len
18000f2f6  call [0x18002d348]              ; EnterCriticalSection
18000f2fc  lea  rdx,[rsp+0x38]             ; = rsp_entry+0x10, i.e. the stashed byte
18000f301  mov  ecx,ebx
18000f303  call 0x18000ed10                ; ---- one CS: write len bytes ----
```

Its only caller is the HAL forwarder `0x180005d94`, which hard-codes `len = 1`
(`180005d9e  lea ecx,[rbx+0x1]` with `ebx = 0`) and passes the caller's `cl` as the byte.

Taking the nearest preceding `mov cl,0xNN` for each of the 41 calls to `0x180005d94`, the complete
command-byte alphabet is:

| byte | call sites |
|---|---|
| `0xC0` | 18 |
| `0xC1` | 9 |
| `0xC8` | 5 |
| `0xC2` | 4 |
| `0xA1` | 3 |
| `0xCA` | 2 |

Example (OTP read, `1800098fd`-`180009940`): `write16(0x0204,..)`, `write16(0x0120,0x0400)`,
`write16(0x0022,0x2010)`, cmd `0xC1`, `Sleep(1)`, cmd `0xA1`, `Sleep(6)`, cmd `0xC0`, `Sleep(1)`,
`read(0x00A2, 0x18)`. `0x18002d360` is `Sleep` per the import directory. Semantics of the individual
command bytes belong to InitSeq/CaptureSeq; the transport fact is that a **bare 1-byte frame with no
`F0`/`F1` prefix, in its own CS assertion**, is a legal and heavily used frame type.

## 7. HAL forwarders

```
180005d54  -> 0x18000f204   read(addr, len, buf)            (confirmed at 180005d5c)
180005d74  -> 0x18000f29c   read16(addr, &val)              (confirmed at 180005d7c)
180005d94  -> 0x18000f2e4   write_cmd(byte), len forced 1   (confirmed at 180005da1)
180005db8  -> 0x18000f320   write16(addr, val)              (confirmed at 180005dc0)
```

All four convert a negative `NTSTATUS` to `-1` and success to `0`
(`or ecx,0xffffffff / test eax,eax / cmovs ebx,ecx`).

> **Claim 10: CONFIRMED.**

## 8. Complete transport inventory

`0xF0` is stored to a wire buffer at exactly two sites in the whole image (`18000f235`, `18000f35a`);
`0xF1` at exactly one (`18000f268`). `0x18000ed10` has exactly three callers (`18000f250` len 3,
`18000f303` len 1, `18000f385` len 7) and `0x18000eedc` exactly one. Therefore gfspi.dll can emit only
four frames:

1. `[cmd]` — 1 byte, one CS. `cmd` in {`A1`,`C0`,`C1`,`C2`,`C8`,`CA`}.
2. `F0 ah al` — 3 bytes, one CS. Sets the address pointer.
3. `F1` + N read bytes — one CS (SPB sequence).
4. `F0 ah al 00 01 vh vl` — 7 bytes, one CS. Single 16-bit register write.

There is **no bulk-write frame** and **no multi-register write frame** anywhere in the driver. Register
programming — including every configuration sequence in the image — is done one `write16` at a time;
`0x180005db8` has 161 call sites, `0x180005d74` (read16) 57, `0x180005d94` (command byte) 41 and
`0x180005d54` (burst read) 21.

The config-download path settles this beyond doubt. `0x18000b410` selects one of several static tables
in `.rdata` (`0x18003f218`, `0x18003f248`, `0x18003f260`, `0x18003f378`, `0x18003f3b0`; element counts
5, 0xC, 0xD, 0xE loaded into `al` at `18000b4a5`, `18000b4b3`, `18000b52d`, `18000b538`) and writes it
with a per-entry loop:

```
18000b543  movzx ecx,WORD PTR [rbx+rdi*4]        ; reg
18000b547  movzx edx,WORD PTR [rbx+rdi*4+0x2]    ; val
18000b54c  call  0x180005db8                     ; write16 -> one 7-byte F0 frame, one CS
18000b555  inc   rdi / cmp rdi,rsi / jl 0x18000b543
```

A 4-byte-stride `(u16 reg, u16 val)` table pushed one register at a time. If the count field at frame
offset 3-4 supported bursts, this is precisely the loop that would have used it. Independently decoded
and agreed by InitSeq, who found no call site anywhere that varies the literal `0x0100`.

Read lengths at all 21 `0x180005d54` call sites: `0x4` (chip id, address 0, at `180005af4`), `0x8`,
`0x18` (OTP), `0x664`, and three register-derived lengths. The register-derived ones are the image
reads and they all use address **`0xAAAA`**: `1800086bc  mov ecx,0xaaaa` with `edx = esi =
[rax+0x140]` (a device-context field, buffer freshly malloc'd at `1800086aa`), and `18000c0af  mov
ecx,0xaaaa` with `edx = ebp`. The candidate payload sizes live at `1800016e1`-`1800016f1`: `0x660`,
`0x4620`, `0x37b0`, selected by sensor family. `0x660 + 4 = 0x664`, the one image-sized constant that
does appear at a read call site (`1800085c1`, `18000be6d`), so the transferred length is payload + 4.
Transport consequence: **a whole frame is fetched in a single burst inside one CS assertion** — up to
`0x4624` = 17956 bytes for the largest family. `gx_proto.read()` handles that unchanged because
`/sys/module/spidev/parameters/bufsiz` is 65536 on this machine; at the 4096 default it would fail
with `EMSGSIZE` and would have to be split, which would break the single-CS property. Geometry and
family selection are CaptureSeq's; the addresses and the single-burst property are transport facts. Write16 addresses observed as immediates (9 further call sites load the address dynamically, e.g.
`movzx ecx,WORD PTR [rbx+0x12]` at `180010137`, so this list is not exhaustive): `0x0020, 0x0022, 0x0054, 0x0056, 0x005c, 0x0066, 0x007c,
0x0082-0x009a (even), 0x00ba, 0x00ca, 0x00d0, 0x0120, 0x0124, 0x012a, 0x0130, 0x0140, 0x0204, 0x0220,
0x0228`. All fit in 16 bits and all are even, consistent with byte-addressed 16-bit registers.

---

## 9. `probe/gx_proto.py` review

### Verified correct

* **`spi_ioc_transfer` layout (lines 39-53)** — byte-for-byte identical to
  `/usr/include/linux/spi/spidev.h` on this machine: `u64 tx_buf; u64 rx_buf; u32 len; u32 speed_hz;
  u16 delay_usecs; u8 bits_per_word; u8 cs_change; u8 tx_nbits; u8 rx_nbits; u8 word_delay_usecs;
  u8 pad;` = 32 bytes, natural alignment 8, `ctypes.sizeof` = 32. Unset fields are zeroed by ctypes,
  which the header explicitly requires.
* **ioctl encoding (lines 31-32, 71)** — `_IOW(SPI_IOC_MAGIC, 0, char[32*n])` matches
  `SPI_IOC_MESSAGE(N)`. `32*n` stays under the 14-bit `_IOC_SIZEBITS` limit for n <= 511.
  `fcntl.ioctl` with a ctypes array mutates in place (`mutate_flag` defaults true), so `rx.raw` is
  valid after the call.
* **`cs_change = 0` on every transfer (line 70)** — correct. spidev keeps CS asserted between
  transfers of one message and deasserts at the end of the message, so
  `spi_message([...])` == one CS assertion, matching one SPB request.
* **`read()` (lines 81-86)** — one message for `F0 ah al`, a second message for `{F1}` + `{rx N}`.
  That is exactly `0x18000f204`: two CS assertions, `F1` and the burst inside the second.
* **`set_addr` / `write16` byte order (lines 77, 103-113)** — matches `18000f247`/`18000f24b` and
  `18000f36e`/`18000f362`/`18000f378`/`18000f381`.
* **`read16` big-endian combination (line 91)** — matches `18000f2d4`-`18000f2db`.
* **`read_combined` (lines 127-134)** — correctly labelled a variant; it is *not* what the driver does,
  and the observed all-zero result is the expected consequence.
* Read length is unbounded in `read()`, but `/sys/module/spidev/parameters/bufsiz` is 65536 here, so
  image-sized bursts are fine. Not a defect on this machine; it would be one at the 4096 default.

### Defects, ordered by severity

**D1 (high) — `write_regs()` is an unverified extrapolation and is the one primitive that can wedge or
damage the part.** Lines 117-124. The driver never emits a count other than `0x0001`; the value is a
literal `mov WORD PTR [rbx+0x3],0x100` at `0x18000f37b`, and no code path parameterises it. The
docstring "Same frame with a count > 1, writing consecutive 16-bit registers" states as fact something
the binary does not show. If hypothesis H3 in §5 is right, every payload word after the first is
consumed as something other than register data, and a call such as
`write_regs(fd, 0x0080, [...])` walks arbitrary values into the analog-front-end/bias island at
`0x0080-0x009a` that the driver programs one register at a time. There is no read-back, no allow-list
and no dry-run in the function. Recommended: delete it, or gate it behind an explicit
`allow_unverified=True` argument plus a read-back verification, until the H1 experiment in §5 has been
run on a scratch register.

**D2 (medium) — the 1-byte command frame is missing.** `gx_proto.py` claims in its module docstring to
be "primitives, as implemented by gfspi.dll", but omits `0x18000f2e4`, one of the four frames the
driver can emit and the one that actually sequences the sensor (`0xA1`, `0xC0`, `0xC1`, `0xC2`, `0xC8`,
`0xCA`; 41 call sites). InitSeq and CaptureSeq cannot reproduce any driver sequence without it. It is a
one-line `spi_message(fd, [(bytes([cmd]), 0)], speed_hz)`.

**D3 (low) — `spi_message()` cannot express a full-duplex segment.** Line 61:
`length = len(tx) if tx is not None else rx_len`, so a segment with both `tx` and a non-zero `rx_len`
silently sizes the rx buffer from the tx length and ignores `rx_len`. Nothing calls it that way today,
and the driver never needs full duplex (it uses `IOCTL_SPB_EXECUTE_SEQUENCE`, not
`IOCTL_SPB_FULL_DUPLEX` — `0x41814` appears nowhere in the image), but the parameter is a trap.

**D4 (informational) — no inter-frame delay knob.** `0x18000eedc` takes a fifth argument that becomes
`SPB_TRANSFER_LIST_ENTRY.DelayInUs` on the read entry (`18000efa2`). `0x18000f204` always passes 0
(`18000f25b`), so `gx_proto.read()` is faithful; recording this only so nobody later "discovers" the
field and assumes the driver used it.

**D5 (informational) — no equivalent of the driver's critical section.** `0x18000f204` holds
`0x180041030` across both CS assertions (`18000f22d` / `18000f281`). `gx_proto.read()` performs two
independent `ioctl()` calls with nothing preventing another thread or process from interleaving a
frame between the address set and the burst, which would silently corrupt the result. Single-threaded
probes are unaffected; a future daemon is not.

### Hardware-safety assessment

Nothing in `gx_proto.py` drives reset, power or GPIO, so the transport itself cannot brick the part.
The concrete hazards are:

1. `write_regs()` — see D1. Unverified frame shape aimed at unknown registers. This is the only call
   in the file that can plausibly leave the sensor in a bad state (or, if the `0x0080` island is the
   analog bias/TX-drive block, do worse than that).
2. `write16()` to any address not in the §8 observed list — the function is safe, the address choice
   is the risk. The driver only ever writes the 20 addresses listed in §8; anything outside that set is
   an experiment, not a reproduction.
3. `read()`/`read16()`/`set_addr()`/`read_combined()` at any address — harmless. Reads only clock out
   `F0`/`F1` headers and dummy bytes.

---

## 10. Assumptions declared to peers

* Register *semantics* (what `0x0120`, `0x0204`, `0x0228`, the command bytes, etc. mean) are owned by
  InitSeq and CaptureSeq. This audit only establishes which frames carry them.
* The live-hardware observation that a single-CS read returns all zeros is taken as given from the
  shared context; it is consistent with, and independently predicted by, the two-request structure of
  `0x18000f204`.
* SpbCx CS semantics (one write request = one CS assertion; one `IOCTL_SPB_EXECUTE_SEQUENCE` = one CS
  assertion spanning all entries) come from Microsoft's SPB documentation, not from the DLL.
