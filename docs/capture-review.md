# Review of `docs/capture-sequence.md`

Reviewer: `CaptureVerify`. **Static analysis only — no hardware was accessed, no file other
than this one was modified.** Every verdict below cites an instruction address in
`/tmp/gfspi.asm` (image base `0x180000000`) or a file offset in `vendor/gfspi.dll`.

Corroborating documents: `docs/init-sequence.md` (independent sibling),
`docs/protocol-audit.md` (ground truth transport), `phase0/reg-dump.txt` (live chip).

**Bottom line: GO.** The document is substantially correct and is complete enough to
implement a capture attempt against, *after* applying defects **D1** and **D2** below.
Everything load-bearing — chip identification, geometry, the ordered register sequence,
the frame format, the CRC and the interrupt model — is confirmed against the binary. The
defects are two factual errors in supporting prose and seven citation/naming slips; none
of them invalidates the wire sequence.

---

## 1. Milan G identification — **CONFIRMED**

### 1.1 The folding expression

`device_enable` @ `0x180005a2c`, `hal\gf_hal.c` (function-name string `0x18002ed50`
= `device_enable`, file string `0x18002ed70` = `hal\gf_hal.c`, both passed to the logger
at `180005bfc`/`180005c15`).

```
180005aef  lea  r8,[rsp+0x70]
180005af4  mov  edx,0x4
180005af9  xor  ecx,ecx                  ; addr = 0x0000, len = 4
180005afb  call 0x180005d54              ; HAL burst read
180005b04  movzx ecx,BYTE [rsp+0x70]     ; b0
180005b09  movzx eax,BYTE [rsp+0x73]     ; b3
180005b0e  shl  eax,0x10                 ; b3 << 16
180005b11  shl  ecx,0x8                  ; b0 << 8
180005b14  add  ecx,eax
180005b16  movzx eax,BYTE [rsp+0x72]     ; b2
180005b1b  shl  eax,0x18                 ; b2 << 24
180005b1e  add  ecx,eax
180005b20  movzx eax,BYTE [rsp+0x71]     ; b1
180005b25  add  ecx,eax
180005b29  mov  [0x18003ee24],ecx
180005b2f  shr  eax,0x8
180005b32  cmp  eax,0x2202 -> 180005bf6 (xor edi,edi   -> 0)
180005b3d  cmp  eax,0x2207 -> 180005bf8 (edi stays 1, set at 180005aea)
180005b48  cmp  eax,0x2208 -> 180005bef (mov edi,0x2   -> 2)
180005c34  mov  [0x18003ee28],edi
```

So `chipid = (b2<<24)|(b3<<16)|(b0<<8)|b1` exactly as the document states — **CONFIRMED**
at `180005b04`–`180005b25`. The `mov edi,0x2` at `180005bef` is the sensorType-2 arm —
**CONFIRMED**.

`phase0/reg-dump.txt` line `0x0000: 08a40022...` gives `b0=08 b1=a4 b2=00 b3=22`
→ `chipid = 0x002208a4`, `chipid>>8 = 0x2208` → **sensorType 2**. **CONFIRMED.**

Dispatch, `0x18000ccd4` @ `18000cdb8`–`18000cdf3`:
`0 -> 0x180008ed8` (`18000cdf3`), `1 -> 0x18000744c` (`18000cdde`),
`2 -> 0x18000a7c4` (`18000cdd0`, `GxG_MilanOpen`). **CONFIRMED.**
(Naming of `0x18000ccd4` is wrong in the document — see defect **D4**.)

Two independent live-chip corroborations, both from `phase0/reg-dump.txt`:

* milanG-only wake handshake `read16(0x000E) == 0x0010` (`18000c3d7`/`18000c3e1`): the
  `0x0000` burst is `08a40022 00000000 10100000 00000010`, bytes 14/15 = `00 10`
  → `0x0010`. Cross-checked against the independent `0x0008` burst
  (`101000000000001000111303001f0000`), bytes 6/7 = `00 10`. Matches. milanF's wake
  (`0x180009f38`) has no such poll.
* milanG-only `read16(0x0126) & 0x0400` test (`18000c412`/`18000c417`): the dump's
  `0x0120` island is `0400000500000400` → `0x0126 = 0x0400`, bit set.

### 1.2 Geometry table, re-extracted

Table VA `0x18002ecd0`; `.rdata` maps VA `0x18002d000` → file `0x2c400`, so the file
offset is `0x2e0d0` — as the document says. Index arithmetic at `18000cd3f`–`18000cd4e`:
`movsxd rdx,[rcx+0x28]` (sensorType), `lea rcx,[rdx+rdx*2]`, `[r8+rcx*4]`
→ stride `3*4 = 12`. **CONFIRMED.**

Raw bytes, `od -A x -t x1 -j 0x2e0d0 -N 48 vendor/gfspi.dll`:

```
02e0d0  6c 00 58 00 6c 00 0e 00 b4 37 00 00      <- row 0 (milanF, sensorType 0)
02e0dc  b0 00 40 00 10 00 40 00 24 46 00 00      <- row 1 (milanE, sensorType 1)
02e0e8  b0 00 36 00 10 00 36 00 24 46 00 00      <- row 2 (milanG, sensorType 2)
02e0f4  00 00 00 00 00 00 00 00 00 00 00 00      <- (zero padding, no row 3)
```

Field mapping proved by `GxG_MilanOpen` at `18000a8a8`–`18000a8ee`:

| row bytes | LE value | stored to | meaning |
|---|---|---|---|
| `+0x0` `b0 00` | `0x00b0` = 176 | `ctx+0x13a` (`18000a8b7`) | image H (line count) |
| `+0x2` `36 00` | `0x0036` = 54  | `ctx+0x138` (`18000a8c3`) | image W (pixels/line) |
| `+0x4` `10 00` | `0x0010` = 16  | `ctx+0x13e` (`18000a8cf`) | nav H |
| `+0x6` `36 00` | `0x0036` = 54  | `ctx+0x13c` (`18000a8db`) | nav W |
| `+0x8` `24 46 00 00` | `0x00004624` = 17956 | `ctx+0x140` (`18000a8ee`) | raw frame length |

**176 x 54, frame 17956 bytes: CONFIRMED.** Row 0 = 108 x 88 / 14260 and row 1 =
176 x 64 / 17956, matching the document's table byte for byte.

Output buffer `W*H*2 = 54*176*2 = 19008` allocated at `18000a970`
(`18000a95a`–`18000a96d`: `[+0x138] * [+0x13a] * 2`) — **CONFIRMED**; the F counterpart is
at `180009044` — **CONFIRMED**.

`docs/init-sequence.md` §1 reports the identical folding, the identical dispatch and the
identical three geometry rows. **Full corroboration, no disagreement.**

---

## 2. Section 6, step by step

Every cited address was opened and read. **No step is invented and no register address or
immediate is wrong.** Verdicts:

### A. `Milan_SetWaitFingerDown` `0x18000c518`

| claim | address | actual instruction | verdict |
|---|---|---|---|
| `wake()` | `18000c527` | `call 0x18000c39c` | CONFIRMED |
| `write_fdt_thresholds(0x180040d80)` | `18000c542` | `call 0x18000c764`, `rcx` = `0x180040d80` from `18000c538` | CONFIRMED |
| `0x0084 = tbl[0]` | `18000c775` | `mov ecx,0x84` @`18000c770`; `call 0x180005db8` | CONFIRMED |
| `0x0086`,`0x0088`,`0x008A` | `18000c783`,`791`,`79f` | `mov ecx,0x86/0x88/0x8a` | CONFIRMED |
| `0x008C`,`0x008E`,`0x0090` | `18000c7ad`,`7bb`,`7c9` | `mov ecx,0x8c/0x8e/0x90` | CONFIRMED |
| `0x0092`,`0x0094`,`0x0096` | `18000c7d7`,`7e5`,`7f3` | `mov ecx,0x92/0x94/0x96` | CONFIRMED |
| `0x0098`,`0x009A` | `18000c801`,`80f` | `mov ecx,0x98/0x9a` | CONFIRMED |
| `Milan_DlCfg(0)` | `18000c5a2` | `xor ecx,ecx` @`18000c5a0`; `call 0x18000b410` | CONFIRMED |
| `if ([0x180040d4c] != 0)` | `18000c5a7` | `cmp WORD [0x180040d4c],si` (si=0) | CONFIRMED |
| `v = read16(0x0082)` | `18000c5c1` | `mov ecx,0x82` @`18000c5ba` | CONFIRMED |
| `(v & 0x00FF) \| (fdtth<<8)` | `18000c5cf`-`e0` | `lea r8d,[rbx+0x7d]` = `0xFF`; `and ax,r8w`; `shl dx,8`; `or dx,ax` | CONFIRMED |
| `write16(0x0082, v)` | `18000c5e8` | `call 0x180005db8` | CONFIRMED |
| `write16(0x0228, 0)` | `18000c5f4` | `xor edx,edx` @`18000c5ed`, `mov ecx,0x228` | CONFIRMED |
| `spi_cmd1(0xC1)` | `18000c5fb` | `mov cl,0xc1` @`18000c5f9` | CONFIRMED |

### B/E. `GxG_InterruptIrq` `0x18000a470`

| claim | address | actual | verdict |
|---|---|---|---|
| busy guard `[0x180040d50]==1 -> -1` | `18000a49a` | `cmp DWORD [0x180040d50],0x1` / `je 18000a492` | CONFIRMED |
| `st = read16(0x0126)` | `18000a4ad` | `mov ecx,0x126` @`18000a4a8` | CONFIRMED |
| `s = st & 0x07FF` | `18000a521` | `mov eax,0x7ff` / `and cx,ax` | CONFIRMED |
| image branch `s == 0x0008` | `18000a52c` | `cmp cx,bp`, `ebp = 8` (`18000a4cf`) | CONFIRMED |
| `[0x180040d50] = 1` | `18000a536` | literal store | CONFIRMED |
| `write16(0x0124, st)` | `18000a540` | `mov ecx,0x124` @`18000a531`, `edx = st` @`18000a51c` | CONFIRMED |
| `QueueDpcForIsr` | `18000a556` | `call [rax+0x250]`, `rax = [0x1800414f0]` | CONFIRMED |
| image branch does **not** `SetEvent` | `18000a55c` | `jmp 18000a75c`, past `18000a748`/`18000a756` | CONFIRMED |
| FDT branch `s == 0x0002` | `18000a561` | `cmp cx,0x2` | CONFIRMED |
| `write16(0x0124, st)` | `18000a570` | | CONFIRMED |
| `ctx+0x148 == 0xF0` | `18000a57c` | `cmp DWORD [rax+0x148],0xf0` | CONFIRMED |
| `ctx+0x14c = 9` | `18000a588` | `mov DWORD [rax+0x14c],0x9` | CONFIRMED |
| `SetEvent(ctx+0x1e0)` | `18000a756` | `call [0x18002d368]`, `rcx = [ctx+0x1e0]` @`18000a74f` | CONFIRMED |

### C. `device_data_analyze` `0x18000e29c`

| claim | address | actual | verdict |
|---|---|---|---|
| `WaitForSingleObject(ctx+0x1e0, INFINITE)` | `18000e359` | `call [0x18002d370]`, `edx = -1` @`18000e356`, `rcx = [0x180040fa0]` | CONFIRMED |
| `switch (ctx+0x14c)` | `18000e36c` | `mov ecx,[0x180040f0c]`; `0x180040dc0 + 0x14c = 0x180040f0c` | CONFIRMED |
| state 9 arm | `18000e372`/`375` | `sub ecx,0x9; je 18000e487` | CONFIRMED |
| `read16(0x00C8)` "Touch flag" | `18000e4f5` | `mov ecx,0xc8` @`18000e4f0` | CONFIRMED |
| `Milan_ReadImg` | `18000e551` | `call 0x18000d3d8` | CONFIRMED |

*Undocumented but real:* the state-9 arm is gated by three tests before the `0x00C8` read —
`[0x180040ee8] == 0` (`18000e4c8`), `[0x180040f93] == 1` (`18000e4d5`) and
`[0x180040f84] <= 2` (`18000e4e2`). Host-side bookkeeping only; noted for completeness.

### D. `Milan_ReadImage` (G) `0x18000bba0`

| claim | address | actual | verdict |
|---|---|---|---|
| `wake()` | `18000bbbc` | `call 0x18000c39c` | CONFIRMED |
| wake: `spi_cmd1(0xC0)` | `18000c3be` | `mov cl,0xc0` @`18000c3bc` | CONFIRMED |
| wake: `Sleep(1)` | `18000c3cc` | `mov ecx,1` @`18000c3c7`; `call [0x18002d360]` | CONFIRMED |
| wake: `read16(0x000E) == 0x0010` | `18000c3dc`-`e6` | `mov ecx,0xe`; `cmp [rsp+0x30],si`, `esi = 0x10` (`18000c3b9`) | CONFIRMED |
| wake: max 6 attempts | `18000c3e8`-`ee` | `mov al,bl; inc bl; cmp al,0x5; jb` → al = 0..5 | CONFIRMED |
| wake: `st = read16(0x0126)` | `18000c40d` | `mov ecx,0x126` @`18000c408` | CONFIRMED |
| wake: `st & 0x0400 -> DlCfg(2) + fdt rewrite` | `18000c41e`-`2c` | `mov cl,2; call 0x18000b410`; `lea rcx,[0x180040d68]; call 0x18000c764` | CONFIRMED |
| wake: `write16(0x0124, 0x00FF)` | `18000c439` | `mov edx,0xff`; `lea ecx,[rdx+0x25]` = `0x124` | CONFIRMED |
| wake: `ctx+0x14c = 0x10` | `18000c445` | `mov [rax+0x14c],esi`, `esi = 0x10` | CONFIRMED |
| `Milan_DlCfg(5)` | `18000bbc8` | `mov cl,0x5` @`18000bbc6`; `call 0x18000b410` | CONFIRMED |
| table `0x18003f1f0`, 10 entries | `18000b4ba`/`4c1` | `lea rbx,[0x18003f1f0]`; `mov al,0xa` | CONFIRMED |
| `write16(0x0066, 0x0200)` | `18000bbd7` | `mov edx,0x200` @`18000bbcd`, `mov ecx,0x66` @`18000bbd2` | CONFIRMED |
| `if ([0x180040d4a] != 0)` | `18000bbdc` | `movzx edx,WORD [0x180040d4a]`; `test dx,dx` | CONFIRMED |
| `write16(0x005C, [0x180040d4a])` | `18000bbed` | `mov ecx,0x5c` @`18000bbe8` | CONFIRMED |
| `spi_cmd1(0xC2)` — start capture | `18000bbf4` | `mov cl,0xc2` @`18000bbf2`; `call 0x180005d94` | CONFIRMED |
| `ctx+0x14c = 4` | `18000bc05` | `mov DWORD [rax+0x14c],0x4` | CONFIRMED |
| `Sleep(1)` | `18000bc0f` | `mov ecx,1` @`18000bc00`; `call [0x18002d360]` | CONFIRMED |
| `write16(0x0054, 0x0110)` — fire | `18000bc1f` | `mov edx,0x110` @`18000bc15`, `mov ecx,0x54` @`18000bc1a` | CONFIRMED |
| `WaitForSingleObject(img_event, 2000)` | `18000bc30` | `rcx = [0x180040db0]`, `edx = 0x7d0` @`18000bc2b`; `cmp eax,0x102` @`18000bc36` | CONFIRMED |
| `return -1` on timeout | `18000bc3d` | `or ebx,0xffffffff` | CONFIRMED (the *log-string* annotation is REFUTED — see **D5**) |
| `memcpy(dst, [0x180040d58], 19008)` | `18000bc62` | `mov rdx,[0x180040d58]`; `call 0x180014190` @`18000bc69`; size from `[+0x13a]*[+0x138]*2` @`18000bc49`-`5d` | CONFIRMED (address names the source load, the call is one instruction later) |

### F. DPC `0x18000bc7c` → `Milan_ReadRawData` `0x18000c000`

| claim | address | actual | verdict |
|---|---|---|---|
| `state == 4 -> Milan_ReadRawData` | `18000bc89`-`92` | `cmp [rcx+0x14c],0x4` / `call 0x18000c000` | CONFIRMED |
| `state == 0x20 -> Milan_ReadNavData` | `18000bc9e`-`a7` | `cmp [rcx+0x14c],0x20` / `call 0x18000be04` | CONFIRMED |
| `[0x180040d50] = 0` | `18000bcac` | `and DWORD [0x180040d50],0x0` | CONFIRMED |
| `img16 = malloc(19008)` | `18000c031` | size from `[+0x13a]*[+0x138]*2` @`18000c01b`-`2c` | CONFIRMED |
| `raw = malloc(frame_len)` | `18000c057` | `ebp = [rax+0x140]` @`18000c04f` | CONFIRMED |
| `read(0xAAAA, 17956, raw)` | `18000c0b4` | `mov ecx,0xaaaa` @`18000c0af`, `edx = ebp` | CONFIRMED |
| `frame_crc_check(raw, 0, sensorType)` | `18000c104` | `xor edx,edx` @`18000c0f8`, `r8b = [rax+0x134]` | CONFIRMED |
| crc-fail exit | `18000c280` | `cmp al,r12b` (r12=1) / `jne 18000c280` @`18000c11d`-`20` | CONFIRMED |
| scrambler gate `[0x18003f3e8] == 1` | `18000c144` | `cmp DWORD [0x18003f3e8],r12d`, `r12d = 1` | CONFIRMED |
| `read16(0x0072)` / `read16(0x0074)` | `18000c158` / `18000c168` | `lea ecx,[rbx+0x72]` / `[rbx+0x74]`, `ebx = 0` | CONFIRMED |
| `key = (r74<<16) \| r72` | `18000c18f`-`92` | `shl ebx,0x10; add ebx,eax` | CONFIRMED |
| `lfsr_xor(key, raw, raw, 8976)` | `18000c1c5` | `lea r9d,[rbp-0x4]; shr r9d,1` = `(17956-4)/2` | CONFIRMED |
| `unpack12(raw, img16, 17956, 176, 1, 0, ctx+0x230)` | `18000c202` | args: `rcx=raw`, `rdx=img16`, `r8d=ebp`, `r9d=[+0x13a]`, `[rsp+0x20]=1`, `[rsp+0x28]=0`, `[rsp+0x30]=[rcx+0x230]` | CONFIRMED |
| transpose `out[i++] = img16[y*54+x]` | `18000c231`/`242`/`257`-`5c` | outer `dx` < `[+0x138]`(54), inner `r9w` < `[+0x13a]`(176), `eax = y*54 + x`, `out[r10++] = img16[eax]` | CONFIRMED |
| `SetEvent(0x180040db0)` | `18000c278` | `call [0x18002d368]` | CONFIRMED |
| `free(raw); free(img16)` | `18000c2a4`, `18000c2ac` | `call 0x18001af58` twice | CONFIRMED |

### Supporting facts checked while walking section 6

* Mode-5 G table raw bytes at file offset `0x3dff0` (`od -A x -t x1 -j 0x3dff0 -N 40`):
  `2a 01 08 00 | 5c 00 80 00 | 52 00 08 00 | 54 00 00 01 | 66 00 00 02 | 7c 00 01 44 |
  28 02 00 00 | 70 00 01 00 | 72 00 78 56 | 74 00 34 12` →
  `012A=0008 005C=0080 0052=0008 0054=0100 0066=0200 007C=4401 0228=0000 0070=0001
  0072=5678 0074=1234`. Byte-exact match to §3 and §6 of the document, and to
  `init-sequence.md` §4. **CONFIRMED.**
* Every `Milan_DlCfg` entry count matches both documents: type 0 `0xD`(`18000b52d`),
  1 `0xC`(`18000b4b3`), 2 `0x1A`(`18000b4e2`), 3 `0xB`(`18000b4d7`), 4 `4`(`18000b4cc`),
  5 `0xA`(`18000b4c1`), 6 `0xC`(`18000b4b3`), 7 `5`(`18000b4a5`); alternates `0xE`
  (`18000b538`). **CONFIRMED.**
* Imports: `objdump -x` shows `api-ms-win-core-synch-l1-2-0.dll` exporting to RVAs
  `0002d348 EnterCriticalSection`, `0002d350 LeaveCriticalSection`, `0002d360 Sleep`,
  `0002d368 SetEvent`, `0002d370 WaitForSingleObject`, `0002d380 CreateEventW` — the §0
  table is exactly right, so `Sleep(1)` between `0xC2` and `0x0054 = 0x0110` is real.
  **CONFIRMED.**
* `/sys/module/spidev/parameters/bufsiz` on this box reads `65536`, as §6 claims.
  **CONFIRMED.**

---

## 3. Section 4 — frame format

### 4.1 Length, CRC position, polynomial — **CONFIRMED**

`frame_crc_check` `0x1800016a0`:

```
1800016c6  test bl,bl ; bl = sensorType
1800016c8  je   1800016f1        -> edi = 0x37b0 (14256)          [sensorType 0]
1800016ca  sub  r8d,1 ; je 1800016dd                              [sensorType 1]
1800016d0  cmp  r8d,1 ; je 1800016dd                              [sensorType 2]
1800016dd  cmp  sil,1 ; mov edi,0x660 ; mov eax,0x4620 ; cmovne di,ax
           -> flag==1 : 0x0660 (1632) ; flag==0 : 0x4620 (17952)
1800016f6  or   DWORD [0x18003e080],0xffffffff        ; init = 0xFFFFFFFF
180001705  call 0x180001798                           ; crc32(buf, payload)
18000170f-180001742  expected = (b[n+2]<<24)|(b[n+3]<<16)|(b[n+0]<<8)|b[n+1]
180001744  cmp  [0x18003e080],edx ; sete al
```

* Total length 17956 = payload 17952 + 4 CRC bytes: **CONFIRMED** (`0x4620` at
  `1800016e6`, `ctx+0x140 = 0x4624` from the table).
* CRC occupies the **last** 4 bytes: **CONFIRMED** (indices `n`, `n+1`, `n+2`, `n+3` with
  `n = payload`).
* Polynomial `0x04C11DB7`: **CONFIRMED** at `180001773` inside the table generator
  `0x180001754` (table at `0x180040240`).
* MSB-first, no reflection: **CONFIRMED** — `0x180001798` does
  `r8 = (crc >> 24) ^ byte`, `crc = (crc << 8) ^ tbl[r8]`.
* Init `0xFFFFFFFF`, **no final XOR**: **CONFIRMED** (`1800016f6`; `1800017d3` stores the
  raw running value, `180001744` compares it unmodified). This is CRC-32/MPEG-2.
* Stored-CRC byte order "two big-endian 16-bit halves, low half first": **CONFIRMED** —
  the high 16 bits come from bytes `n+2,n+3` and the low 16 from `n+0,n+1`.
* Capture path always passes `flag = 0`: **CONFIRMED** at `18000c0f8` (G) and
  `180009c1d` (F).

`init-sequence.md` §1 independently reports the `0x37b0`/`0x4620` constants at
`1800016dd`–`1800016f1`, and §8 independently reports poly `0x04C11DB7`, table
`0x180040240`, state `0x18003e080`, no final inversion. **Full corroboration.**

### 4.2 12-bit unpacking, Milan G — **CONFIRMED**

Unpacker `0x18000a9fc`. Argument 6 is at `[rbp+0x3818]` (rbp = entry-rsp − `0x37e8`, so
`[rbp+0x3818] = [rsp_entry+0x30]` = arg6); `18000aa68` tests it against 0 and falls through
to the image path — **CONFIRMED**, the image call passes arg6 = 0 at `18000c1f9`.

```
18000aa52  eax = frame_len - 4 = 17952
18000aa55  ecx = H * 0x52 = 176 * 82 = 14432        (compact_len -> rbx)
18000aa5f  idiv r15d -> eax = 17952/176 = 102        (row_stride -> r9)
18000aa7c-18000aabb  x176: 5 x movups (80 B) + 1 word (2 B) = 82 B copied,
                     dest += 0x52, src += 102        (20 B/line discarded)
```

**CONFIRMED**: row stride 102, 82 bytes kept, 20 bytes padding dropped.

Pixel loop `18000aadf`–`18000abb1`, with `r14d` the running pixel index and
`ecx = r14d % 54` (magic-number division by `0x36` at `18000aae4`–`18000aafc`):

```
18000ab08-1b   p0 = ((b0 & 0x0F) << 8) | b1          ; r13w = 0x100
18000ab27-56   p1 = (b3 << 4) | (b0 >> 4)
18000ab63-8b   p2 = ((b5 & 0x0F) << 8) | b2
18000ab77-91   p3 = (b4 << 4) | (b5 >> 4)
18000ab1f      cmp ecx,0x34   ; (pixel_index % 54) == 52 -> 4-byte tail, 2 pixels,
                              ;   tail byte b2 unused, r9 += 4, r14d += 2
               else 6-byte group, 4 pixels, r9 += 6, r14d += 4
```

All four formulas and the `% 54 == 52` tail: **CONFIRMED**, byte-for-byte as documented.

### 4.3 Arithmetic consistency of 176 x 54 — **CONFIRMED, it is consistent**

```
payload                         = 17952 bytes
17952 / 176 lines               = 102 bytes per line          (18000aa5f)
102 - 82                        = 20 padding bytes per line   (18000aa7c-aabb)
82 bytes  = 13 x 6 + 4          = 13 groups (52 px) + 1 tail (2 px) = 54 px per line
54 px x 176 lines               = 9504 px
9504 px x 2 bytes (u16)         = 19008 bytes = ctx+0x138 * ctx+0x13a * 2  (18000c01b-2c)
total wire frame                = 17952 + 4 (CRC32) = 17956 = ctx+0x140
```

No arithmetic error anywhere in §4. Note the packing is *not* a clean 12-bit stream:
`82 * 8 / 12 = 54.67` px would fit, but the 4-byte tail carries only 2 pixels (one byte
wasted per line). The document states this correctly.

Transpose `18000c231`–`18000c26f` emits `out[x*176 + y] = img16[y*54 + x]`, i.e. **54 rows
of 176 pixels**, 19008 bytes. **CONFIRMED.**

### 4.4 Milan F unpacking — **CONFIRMED**

`0x18000999c` starts at `r11 = 3` and steps `r11 += 6` / `edi += 4` with the identical four
formulas (`1800099e0`–`180009a60`), no row compaction, loop bound `(r11-3) < len`
(`180009a64`-`6b`). `14256 / 108 = 132` bytes per line = exactly 88 px at 12 bits, so no
tail case is needed. Called at `180009cbf` with `r8d = frame_len - 4` (`180009cb8`), output
`[0x180040cb8]`. F does not transpose — `180009b42` memcpies `[+0x13a]*[+0x138]*2 = 19008`.
**CONFIRMED.**

### 4.5 Descrambling — **CONFIRMED**

* `0x18000707c` stores the seed to `0x18003ee64` (`18000708b`), then per 16-bit word:
  `ax = lfsr_step()` (`0x1800070d0`), `xor ax,[src]`, `store [dst]`, reload state from
  `0x18003ee64` (`1800070b8`). In-place for the capture call (`rdx == r8 == raw`).
  **CONFIRMED.**
* G gate: `GxG_MilanOpen` does `call 0x180001848` (`18000a91a`, returns `0x18003e2d0` —
  `lea rax,[0x18003e2d0]` at `180001855`), `movzx ecx,BYTE [rax+0x429]` (`18000a927`),
  `mov [0x18003f3e8],ecx` (`18000a935`). File offset of `cfg` = `0x3ce00 + 0x2d0 =
  0x3d0d0` (= 250064 decimal, as documented); `cfg[0x429]` is at file offset `0x3d4f9`.
  `od -A x -t x1 -j 0x3d4f0 -N 16` → `41 55 46 00 00 00 00 01 00 01 ...`, so byte
  `0x3d4f9 = 0x01`. **CONFIRMED — G descrambling is on.**
* Expected key: table writes `0x0072 = 0x5678`, `0x0074 = 0x1234`; the reader forms
  `(r74 << 16) | r72 = 0x12345678`. **CONFIRMED.**
* F gate `[0x180040d10]`: the whole disassembly contains exactly one reference,
  `cmp DWORD [0x180040d10],0x1` at `180009c6d` — **no write anywhere**. The address is in
  BSS (RVA `0x40d10` > `.data` raw end `0x3f000`), so it is always 0.
  **CONFIRMED — F descrambling is dead code.**

---

## 4. Section 7 — the interrupt line

**The document's account is correct: GPIO edge for the notification, register `0x0126`
for the cause. There is no status-register polling loop in the capture path.**

| claim | evidence | verdict |
|---|---|---|
| Real WDF interrupt; ISR `0x180003a90` takes a critical section then calls the family ISR through `ctx+0x118` | `180003ae7` `call [0x18002d348]`; `180003af0` `call 0x180005cb0`; `180005cc7` `call 0x18000d128`; `18000d137` `mov rdx,[0x180040ed8]` (= `0x180040dc0+0x118`), `18000d143` `rex.W jmp rdx` | CONFIRMED |
| DPC `0x180003b10` reaches `ctx+0x120` | `180003b53` `call 0x180005cf8`; `180005d0b` `call 0x18000d14c`; `18000d194`+ `mov rax,[0x180040ee0]` (= `+0x120`) | CONFIRMED |
| ISR's first SPI action is `read16(0x0126)` | `18000a4ad` (G), `180008c51` (F) | CONFIRMED |
| Ack by writing the same value to `0x0124` | `18000a540` (G), `180008cc7` (F) | CONFIRMED |
| Frame ready = `0x0126 & 0x7FF == 0x0008` (G), `& 0x1FF == 0x0008` (F) | `18000a521`/`18000a52c`; `180008ca8`/`180008cb3` | CONFIRMED |
| That branch queues the DPC and does **not** signal the worker event | `18000a556`, `18000a55c` jumps past `18000a748`/`756`; F: `180008cdd`, `180008ce3` | CONFIRMED |
| Busy flag suppresses further edges | `18000a49a` (test), `18000a536` (set), `18000bcac` (clear); F `180008cbd` / `180009cff` | CONFIRMED |
| Capture blocks on `WaitForSingleObject(event, 2000)`, never polls | `18000bc30` / `180009b09` | CONFIRMED |
| Only register-poll loop in the capture path is the `0x000E` wake handshake, max 6, `Sleep(1)` | `18000c3bc`–`18000c3ee` | CONFIRMED |

Bit map spot-checks (G): `0x0002` FDT `18000a561`; `0x0008` image `18000a52c`;
`0x0010` ESD `18000a5f1` (`test dl,0x10`) → state `0x80` at `18000a616`;
`{0x0080,0x0082}` → state `0x0F` via `sub ax,0x80` / `test 0xfffd,ax` at
`18000a654`–`18000a665` → `18000a73e`; `0x0200` FDT-up `18000a670` → state `0x0A`;
`0x0400` recal `18000a6e5`, latched to `ctx+0x244` at `18000a6f7`, state `0x40` at
`18000a710`. **All CONFIRMED.**

**Answer to the question as posed:** capture completion is signalled by a **GPIO edge
only**. The edge itself is not decoded; the cause is read from **`0x0126`** and cleared by
writing the same bits back to **`0x0124`**. A Linux driver may substitute polling of
`0x0126` for the IRQ if it wants to, but the vendor driver does not.

---

## 5. Cross-check against `docs/init-sequence.md`

### Corroborations (independent agreement, both correct)

1. Chip-id folding expression and its address range `180005b04`–`180005b29`.
2. `chipid>>8` switch arms `0x2202/0x2207/0x2208` at `180005b32/3d/48`, sensorType
   0/1/2, and the live value `0x002208a4` → `0x2208` → milanG.
3. Geometry table `0x18002ecd0` / file `0x2e0d0`, stride 12, three rows
   108x88/14260, 176x64/17956, 176x54/17956, and the `ctx+0x13a/0x138/0x13e/0x13c/0x140`
   field mapping.
4. Open-function dispatch `0x180008ed8` / `0x18000744c` / `0x18000a7c4`.
5. Op-table base `0x180040dc0`, `+0x40` = capture, `+0x118` = ISR, `+0x120` = register item,
   `+0x28` = SetSleepMode, `+0xd0`/`+0xd8` = get/set DAC.
6. milanG wake `0x18000c39c`: `0xC0` / `Sleep(1)` / `read16(0x0E)==0x0010` / 6 attempts /
   `read16(0x126) & 0x0400` → `DlCfg(2)` + FDT rewrite / `write16(0x124,0x00FF)` /
   state `0x10`. Both documents describe it identically.
7. FDT register writer `0x18000c764` writing `0x0084`…`0x009A`.
8. `Milan_SetWaitFingerDown/Up` structure, including the `fdtth<<8` / `(fdtth-2)<<8`
   high-byte substitution into `0x0082` and the trailing `0x0228 = 0` + `0xC1`.
9. All eight milanG `Milan_DlCfg` tables: addresses, entry counts and contents.
10. CRC payload constants `0x37b0` / `0x4620` and the CRC-32 parameters.
11. `write16` is always one register per frame; there is no bulk-write path
    (also ground truth in `protocol-audit.md` §8).
12. `[0x180040d4a]` (gain → `0x005C`) and `[0x180040d4c]` (fdtth → `0x0082` high byte) are
    OTP-derived in `Milan_CheckSensor` at `18000b221`–`18000b250`.

### Disagreements

| # | capture-sequence.md | init-sequence.md | Who is right | Evidence |
|---|---|---|---|---|
| 1 | `ctx+0x1c8/0x1cc` are filled by `Milan_CheckSensor` (§6 preconditions) | `ctx+0x1c8 = read16(0x0220)` and `ctx+0x1cc` are filled by `Milan_GetDacVal` `0x18000b718` | **init-sequence.md** | `18000b72d` `add rdx,0x1c8`; `18000b734` `mov ecx,0x220`; `18000b73e` `call read16`; `18000b7c8` `mov [rcx+0x1cc],eax`. `Milan_CheckSensor` `0x18000b0a8` never touches `+0x1c8/+0x1cc`. → defect **D1** |
| 2 | `0x18000ccd4` is `gf_hal_init`, `hal/gf_hal.c:634-722` | `0x18000ccd4` is `Local_milan_enable` | **init-sequence.md** | its own log site passes `r9 = 0x18002fe80` and `r8 = 0x18002fab0` (`18000cd17`/`18000cd1a`); decoded UTF-16LE those are `Local_milan_enable` and `milan\milan_local_hal.c`. → defect **D4** |
| 3 | PDB path string at file offset `0x39b1d` | PDB path string at file offset `0x39ad4` | **init-sequence.md** | the path begins `C:\Users\liruifeng.GOODIX\...` at `0x39ad4`; `0x39b1d` is the offset of the `milanFspi` component inside it. → defect **D9** |
| 4 | "`reg16(0x0126) = 0x0400` … is not in `phase0/reg-dump.txt`" | reports `0x0126 = 0x0400` **from** `phase0/reg-dump.txt` | **init-sequence.md** | the dump line `0400000500000400  <- 0x0120` gives `0x0126 = 0x0400`. → defect **D2** |

No other overlapping claim disagrees. Where the two documents differ only in emphasis
(e.g. capture-sequence.md calls G table 2 "calibration", init-sequence.md calls it
"idle / post-reset"), both descriptions are compatible with `18000c420` (wake recal) and
`18000dcc9` (`Milan_update_allbase`) using it.

---

## 6. Sanity check against `phase0/reg-dump.txt`

| register read by the sequence | code site | live value | consequence |
|---|---|---|---|
| `0x0000` (4 B chip id) | `180005afb` | `08 a4 00 22` | `chipid>>8 = 0x2208`, sensorType 2. **Consistent.** |
| `0x000E` | `18000c3dc` | `0x0010` (bytes 14/15 of the `0x0000` burst; cross-checked in the `0x0008` burst) | wake handshake succeeds on the first `0xC0`. **Consistent.** |
| `0x0126` | `18000c40d`, `18000a4ad` | `0x0400` (`0x0120` island `04 00 00 05 00 00 04 00`) | bit `0x0400` **is set**, so the first `wake()` *will* take the `Milan_DlCfg(2)` + FDT-rewrite branch at `18000c41e`-`2c`. See defect **D2**. |
| `0x0124` | written only | `0x0000` | nothing stale to clear; the `0x00FF` write is harmless. |
| `0x00C8` "Touch flag" | `18000e4f5` | `0x0000` (inside the all-zero `0x0040..0x03E0` group) | no finger present at dump time. **Consistent.** |
| `0x0082` | `18000c5c1` | `0x2880` (`0x0080` island `49 00 28 80 28 28 28 28`) | the `(v & 0x00FF) \| (fdtth<<8)` rewrite would give `0x??80`. **Consistent.** |
| `0x0072` / `0x0074` | `18000c158`/`168` | `0x0000` at rest | key is `0` until the mode-5 table writes `0x5678`/`0x1234`; a read-back after `Milan_DlCfg(5)` is a cheap runtime check that the table landed. **Consistent.** |
| `0x0220` (DAC, used by set-DAC) | `18000b73e` | `0x02F8` | a plausible mid-scale DAC value; corroborates that `0x0220` is a real, non-zero register. |
| `0xAAAA` (image FIFO) | `18000c0b4` | not sampled | untested. |

The dump's "single-CS variant" block returning all zeros for the same addresses
independently corroborates `protocol-audit.md`'s two-CS read framing, on which the
17956-byte burst depends.

---

## 7. Defect list, ordered by severity

### D1 — P2 — §6 preconditions misattribute `ctx+0x1c8/0x1cc` to `Milan_CheckSensor`

*Location:* `docs/capture-sequence.md` lines 316–319.
`Milan_CheckSensor` (`0x18000b0a8`) writes `ctx+0x130`, `ctx+0x144/145/146` and the two
OTP globals, and never touches `+0x1c8` or `+0x1cc`. Those fields come from
`Milan_GetDacVal` `0x18000b718`: `18000b72d` `add rdx,0x1c8`, `18000b734` `mov ecx,0x220`,
`18000b73e` `call 0x180005d74` fills `+0x1c8` with `read16(0x0220)`; `18000b793`
`read16(0x005C)` then `18000b7c8` fills `+0x1cc` with `0x200/v` (mode 0) or `0xF00/v`
(mode 1). *Impact:* an implementer who follows the precondition list will never issue
`read16(0x0220)`, so any later `set_dac` (`0x18000c2cc`) computes from garbage.
*Fix:* change the precondition to "`Milan_GetDacVal` (`0x18000b718`, op `+0xd0`) has filled
`ctx+0x1c8` from `read16(0x0220)` and `ctx+0x1cc`".

### D2 — P2 — §6 wrongly says `reg16(0x0126)` is absent from the live dump, and the "minimum host-side sequence" therefore drops a branch that *will* fire

*Location:* `docs/capture-sequence.md` line 454 (and the code block at lines 418–436).
`phase0/reg-dump.txt` contains `0400000500000400  <- 0x0120`, i.e. `0x0120 = 0x0400`,
`0x0122 = 0x0005`, `0x0124 = 0x0000`, **`0x0126 = 0x0400`**. The bracketed disclaimer
"[Not independently verified here — the value is not in `phase0/reg-dump.txt`.]" is false.
Because bit `0x0400` *is* set on this part, `wake()` takes the branch at `18000c41c`:
`Milan_DlCfg(2)` (26 registers, `18000c420`) followed by
`program_fdt_regs(0x180040d68)` (`18000c42c`). The "Minimum host-side sequence" block omits
that branch entirely, so a driver written from it will diverge from the vendor driver on
the very first wake. *Fix:* delete the disclaimer, record `0x0126 = 0x0400` as a confirmed
live reading, and insert into the minimal sequence:
`if (read16(0x0126) & 0x0400) { write_table(DLCFG_TYPE2); write_fdt_regs(nav_base); }`
immediately before the `write16(0x0124, 0x00FF)` line.

### D3 — P3 — §5 says state `0x40` goes to ESD handling; it does not

*Location:* `docs/capture-sequence.md` line 294.
`18000e38d` `sub ecx,0x31` / `je 18000e428`: state `0x40` calls `[0x180040de8]`
(= op `+0x28`, `Milan_SetSleepMode`) with `cl = 4` at `18000e42a`, then re-arms. Only
state `0x80` reaches `18000e39f` → `call 0x18000d1ac` (`Milan_ESD_Happend`) at `18000e3ed`.
*Fix:* `0x40 -> Milan_SetSleepMode(4) + re-arm; 0x80 -> ESD (0x18000d1ac)`.

### D4 — P3 — `0x18000ccd4` is misnamed `gf_hal_init` / `hal/gf_hal.c`

*Location:* `docs/capture-sequence.md` lines 57, 60 and the §9 table (line 610).
The function's own log site loads `r9 = 0x18002fe80` (`18000cd17`) and `r8 = 0x18002fab0`
(`18000cd1a`); decoded as UTF-16LE these are `Local_milan_enable` and
`milan\milan_local_hal.c`. `hal\gf_hal.c` is `0x18002ed70`, used by `device_enable`
(`0x18002ed50`) at `180005c15`. *Fix:* rename to `Local_milan_enable`,
`milan/milan_local_hal.c`, matching `init-sequence.md`.

### D5 — P3 — the "read image timeout" log line is attributed to an address with no log call

*Location:* `docs/capture-sequence.md` line 379.
`18000bc36 cmp eax,0x102` / `18000bc3b jne` / `18000bc3d or ebx,0xffffffff` /
`18000bc40 jmp 18000bc6e` — there is no `call 0x1800024f0` on that path. The UTF-16LE
string `-------> read image timeout` does exist at file offset `0x2e220`
(VA `0x18002ee20`), but grepping the full disassembly for `0x18002ee20` yields **zero**
references: the string is unreferenced dead data. *Fix:* drop the quoted log text, or note
that the string exists but is not emitted.

### D6 — P3 — §2 lists the FDT threshold block as `0x0080..0x009A`

*Location:* `docs/capture-sequence.md` line 131.
`0x18000c764` writes exactly twelve registers starting at `0x0084`: `0x84` (`18000c775`),
`0x86`, `0x88`, `0x8A`, `0x8C`, `0x8E`, `0x90`, `0x92`, `0x94`, `0x96`, `0x98`,
`0x9A` (`18000c80f`). `0x0080` is a *different* register, written by the `Milan_DlCfg`
tables as `0x0001` (finger-down) / `0x0003` (finger-up). §6 has the range right; §2 does
not. *Fix:* `0x0084..0x009A`.

### D7 — P3 — unresolved placeholder citation `18000b8?`

*Location:* `docs/capture-sequence.md` line 133.
The milanG 24-byte `0x00A2` bursts are at `18000b977` (inside `0x18000b7dc`) and
`18000ba7f` (inside `Milan_GetFdtUpReg`); the milanF one is `18000a3bb`.
*Fix:* replace `18000b8?` with `18000b977`.

### D8 — P3 — §2 mislabels the `0x0124` write at `180009f5a`

*Location:* `docs/capture-sequence.md` line 137.
`180009f5a` (and `18000c439`) write the **constant** `0x00FF`, not the bits read from
`0x0126`. Only the ISR sites `180008cc7` / `18000a540` write back the read value.
*Fix:* split the row, or annotate `180009f5a`/`18000c439` as "blanket clear `0x00FF`".

### D9 — P3 — PDB string file offset

*Location:* `docs/capture-sequence.md` lines 70–71.
The PDB path string starts at file offset `0x39ad4`
(`C:\Users\liruifeng.GOODIX\Documents\project\ASUS-pro\0830-tc\ASUS\driver\milanFspi\x64\Release\gfspi.pdb`);
`0x39b1d` is the offset of the `milanFspi` component within it. Harmless, but it disagrees
with `init-sequence.md` for no reason. *Fix:* cite `0x39ad4` for the string, `0x39b1d` for
the component if the distinction is wanted.

### Completeness gaps (not errors, but worth adding)

* **G1.** The capture op `0x18000bba0` is reachable *without* a finger: `Local_milan_action`
  case 9 calls `set_dac(0)` via `[0x180040e98]` (op `+0xd8`) at `18000c9b1` and then the
  capture op via `[0x180040e00]` (op `+0x40`) at `18000c9ba`. This is the natural first
  bring-up experiment — trigger a frame on demand instead of waiting for `0xC1` + a real
  finger — and the document never says it is possible.
* **G2.** The state-9 worker arm is gated by `[0x180040ee8] == 0` (`18000e4c8`),
  `[0x180040f93] == 1` (`18000e4d5`) and `[0x180040f84] <= 2` (`18000e4e2`) before the
  `0x00C8` read. Host-side only, but the pseudocode reads as unconditional.
* **G3.** On CRC failure the driver logs (`18000c299`, source line `0x61a`) and returns −1
  at `18000c29e` — there is **no retry and no re-read**. Worth stating explicitly, since a
  Linux driver will want to decide its own retry policy.
* **G4.** §3 gives the G "alt" table selection condition (`ctx+0x128 ∈ {0x10,0x13}`,
  `18000b4f3`/`18000b51c`) but not the table addresses; `init-sequence.md` supplies them
  (`0x18003f3b0` 14 entries, `0x18003f378` 14 entries). Both agree the alternates are
  unreachable in this build.

---

## 8. Go / no-go

**GO.** Implement from this document, with these edits applied first:

1. **D1** — read `0x0220` (and `0x005C`) via the `Milan_GetDacVal` sequence if you intend
   to use `set_dac`; do not expect `Milan_CheckSensor` to have done it.
2. **D2** — put the `read16(0x0126) & 0x0400 → DlCfg(2) + FDT rewrite` branch back into the
   minimal per-frame sequence. The live part has that bit set.

Nothing else in the document blocks implementation. Specifically, all of the following are
confirmed against the binary and are sufficient to attempt one capture:

* transport primitives and their HAL entry points (also ground truth in
  `protocol-audit.md`);
* the exact 10-register mode-5 table, verified byte-for-byte in the file image at
  `0x3dff0`;
* the trigger order `0xC2` → `Sleep(1)` → `write16(0x0054, 0x0110)`;
* the 2000 ms completion budget and the `0x0126 & 0x7FF == 0x0008` completion test with
  its `0x0124` acknowledgement;
* the single-CS 17956-byte burst read from `0xAAAA` (host `bufsiz` is 65536 on this box —
  verified);
* CRC-32/MPEG-2 over the first 17952 bytes with the low-half-first stored comparand;
* the `0x12345678` LFSR descramble gated on `0x0070 = 1`;
* the 102 → 82 byte de-pad, the four 12-bit unpack expressions with the `% 54 == 52`
  4-byte tail, and the final 54 x 176 transpose.

The one genuinely unresolved item is the physical orientation of the delivered image
(§8.3 of the document), which no amount of static analysis can settle and which does not
block a first capture.
