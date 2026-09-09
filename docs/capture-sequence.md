# Goodix Milan SPI image-capture sequence (from gfspi.dll 1.0.20.400)

Scope: everything needed to go from an idle-but-awake chip to one captured image frame.
Source of every claim: instruction addresses in `/tmp/gfspi.asm` (`objdump` of
`vendor/gfspi.dll`, image base `0x180000000`), or file offsets in `vendor/gfspi.dll`.
No hardware was accessed while producing this document.

Owned by other tasks and only referenced here: SPI framing (ProtoAudit), bring-up /
OTP / DAC / config download (InitSeq).

---

## 0. Method note: the log strings are UTF-16LE

The task brief said the `Milan_*` strings are in `gfspi.dll`. They are, but as
**UTF-16LE**, which is why an ASCII search finds nothing. Example: `Milan_ReadImg`
lives at file offset `0x2f590` = VA `0x180030190`, referenced by
`lea r9,[rip+0x22d68]` at `18000d421`.

The logging helper is `0x1800024f0`, called as

```
LOG(rcx = log ctx (0x18003e700), edx = level,
    r8  = source file name,          r9  = function name,
    [rsp+0x20] = source line,        [rsp+0x30] = format string)
```

so every log site yields the enclosing C function's **name, file and line**. That gave
a symbol map for 70 functions. The names used below are the driver's own.

Imports resolved from the PE import table (all `api-ms-win-core-synch-l1-2-0.dll`):
`0x18002d348` `EnterCriticalSection`, `0x18002d350` `LeaveCriticalSection`,
`0x18002d360` **`Sleep`** (so every `call [0x18002d360]` in the sequences below is
`Sleep(ecx)` in **milliseconds**), `0x18002d368` **`SetEvent`**,
`0x18002d370` **`WaitForSingleObject`**, `0x18002d380` `CreateEventW`.
`0x18001bcf0` = malloc, `0x18001af58` = free, `0x180014190` = memcpy.

---

## 1. FIRST, A CORRECTION: this chip is Milan **G**, not Milan **F**

`device_enable` (`hal/gf_hal.c`, `0x180005a2c`) identifies the part and picks one of
three code families:

```
180005aef  loop (up to 6 attempts)
180005af4    edx = 4
180005af9    ecx = 0
180005afb    reg_read(addr=0x0000, len=4, buf)          ; HAL 0x180005d54
180005b04-b25  chipid = (b[2]<<24)|(b[3]<<16)|(b[0]<<8)|b[1]
180005b29    [0x18003ee24] = chipid
180005b2f    eax = chipid >> 8
180005b32    if eax == 0x2202 -> sensorType 0   (180005bf6)
180005b3d    if eax == 0x2207 -> sensorType 1   (edi preset 1 @180005aea)
180005b48    if eax == 0x2208 -> sensorType 2   (180005bef)
180005c34  [0x18003ee28] = sensorType
180005c56  gf_hal_init(0x18003ee00)                     ; 0x18000ccd4
```

`gf_hal_init` (`0x18000ccd4`) then dispatches on that value (`18000cdb8`-`18000cdf3`):

| sensorType | chipid>>8 | installer | source file | geometry table row |
|---|---|---|---|---|
| 0 | `0x2202` | `GxF_MilanOpen` `0x180008ed8` | `milan/milanF/gf_milanF.c` | row 0 |
| 1 | `0x2207` | (milanE) `0x18000744c` | `milan/milanE/gf_milanE.c` | row 1 |
| 2 | `0x2208` | `GxG_MilanOpen` `0x18000a7c4` | `milan/milanG/gf_milanG.c` | row 2 |

The live chip's `0x0000` read is `08 a4 00 22 ...` (phase0/reg-dump), so
chipid = `0x002208a4`, `chipid>>8` = **`0x2208`** → **sensorType 2 → the Milan **G**
path**. The `milanF` in the PDB path (`.../driver/milanFspi/x64/Release/gfspi.pdb`,
file offset `0x39b1d`) is just the Windows project name; the same binary drives E/F/G.

Both paths are documented below, G first (that is the one that matters), F second
(assigned, and structurally identical).

### Geometry table `0x18002ecd0` (12 bytes/row, read at `18000cd43`, `180008fc2`, `18000a8a8`, `180007536`)

Row layout: `u16 H; u16 W; u16 H2; u16 W2; u32 frame_len;` stored to
`ctx+0x13a`, `ctx+0x138`, `ctx+0x13e`, `ctx+0x13c`, `ctx+0x140`.

| row | H (`+0x13a`) | W (`+0x138`) | H2 | W2 | frame_len (`+0x140`) | raw bytes |
|---|---|---|---|---|---|---|
| 0 (F) | 108 | 88 | 108 | 14 | 14260 = `0x37B4` | `6c 00 58 00 6c 00 0e 00 b4 37 00 00` |
| 1 (E) | 176 | 64 | 16 | 64 | 17956 = `0x4624` | `b0 00 40 00 10 00 40 00 24 46 00 00` |
| 2 (G) | 176 | 54 | 16 | 54 | 17956 = `0x4624` | `b0 00 36 00 10 00 36 00 24 46 00 00` |

Both F and G therefore carry **9504 pixels** (88·108 = 176·54), and both allocate a
`W*H*2` = **19008-byte** 16-bit output image (`180009044` for F, `18000a970` for G).
The task brief's "roughly 88x108 at 500 dpi" matches row 0 exactly; for our
sensorType-2 part the binary says **176 x 54** with the same pixel count.

---

## 2. Primitives, as used by the capture path

HAL wrappers (thin `errno`-style wrappers, see ProtoAudit for the wire framing):

| helper | forwards to | signature |
|---|---|---|
| `0x180005d54` | `0x18000f204` | `reg_read(ecx=addr16, edx=len, r8=buf)` — 2 CS assertions |
| `0x180005d74` | `0x18000f29c` | `reg_read16(ecx=addr16, rdx=u16*)`, big-endian assembly at `18000f2ca`-`18000f2db` |
| `0x180005d94` | `0x18000f2e4` | `spi_cmd1(cl=byte)` — bare 1-byte frame, `ecx` forced to 1 at `180005d9e` |
| `0x180005db8` | `0x18000f320` | `reg_write16(ecx=addr16, dx=val)` |

Command-byte alphabet (41 `spi_cmd1` sites): `0xA1`, `0xC0`, `0xC1`, `0xC2`, `0xC8`, `0xCA`.
Roles established by their use sites:

| byte | meaning | evidence |
|---|---|---|
| `0xC0` | wake / NOP-ping (always followed by `Sleep(1)`) | `180009f3e`, `18000c3be`, `180005ada` |
| `0xC1` | arm finger-detect (FDT) | last write of `Milan_SetWaitFingerDown/Up`: `18000a127`, `18000a22d`, `18000c5fb`, `18000c747` |
| `0xC2` | **start image capture** | `180009acd` (F), `18000bbf4` (G) |
| `0xC8` | enter sleep | `180009fe1`, `18000c4b5`, `180003ca6` |
| `0xCA` | start nav-image capture | `18000bd2c`, `1800084fb` |
| `0xA1` | OTP/analog strobe used by the DAC read | `1800098ff`..`180009923`, `18000b948` |

Register addresses seen in the capture/detect path (all 16-bit big-endian addresses,
values 16-bit big-endian):

| addr | role | evidence |
|---|---|---|
| `0x000E` | chip-ready handshake, must read `0x0010` after `0xC0` | `18000c3d7`-`18000c3e6` |
| `0x0020,0x0022,0x0024` | analog front-end setup | mode tables §3 |
| `0x0050,0x0052` | capture engine config | mode tables (`0x0501`, `0x0008`) |
| **`0x0054`** | **capture trigger**: table sets `0x0100`, then `0x0110` fires it | `180009af8` (F), `18000bc1f` (G) |
| `0x005C` | integration/gain word; OTP-derived override | `180009ac6`, `18000bbed` |
| `0x0066` | `0x0200` written immediately before the trigger (G) | `18000bbd7` |
| `0x0070` | on-chip scrambler enable (`1` in G image mode, `0` elsewhere) | table `0x18003f1f0` |
| `0x0072`,`0x0074` | 32-bit scrambler key, written `0x5678`/`0x1234`, read back as key | table `0x18003f1f0`; read at `18000c158`/`18000c168` |
| `0x007C` | `0x4401`/`0x4400` mode bits (G) | tables |
| `0x0080..0x009A` | 12 FDT channel thresholds | `18000a24c` (F), `18000c764` (G) |
| `0x0082` | FDT gain; high byte replaced by OTP threshold | `18000a0e6`-`18000a114`, `18000c5c1`-`18000c5e8` |
| `0x00A2` | 24-byte FDT sample block (12 x u16, byte-swapped by the host) | `18000a3bb`, `18000b8?`/`18000ba7f` |
| `0x00BA`,`0x00CA`,`0x00D0` | analog/misc | tables, `18000a31c`-`18000a38b` |
| `0x00C8` | "Touch flag" register | `18000e4f5` (`"Touch flag:%x"`) |
| `0x0120`,`0x012A` | interrupt/mode configuration | tables |
| **`0x0124`** | **interrupt clear** — write back the bits read from `0x0126` | `180008cc7`, `18000a540`, `180009f5a` |
| **`0x0126`** | **interrupt status** (read-only use) | `180008c51`, `18000a4ad`, `18000c40d` |
| `0x0204` | cleared during enable/idle | `180005acf`, `18000a37c` |
| `0x0220` | FDT reference level = `base ± (delta<<4)` from `ctx+0x1c8/+0x1cc` | `180009e68` (F), `18000c2cc` (G) |
| `0x0228`,`0x022A` | cleared right before arming FDT | `18000a11b`, `18000c5ef` |
| **`0xAAAA`** | **image FIFO** — burst-read `frame_len` bytes | `180009bce` (F), `18000c0b4` (G) |

---

## 3. Mode register tables (static, in `.data`)

`Milan_DlCfg`-style helper writes an `{u16 addr, u16 val}` array with `reg_write16`,
one register at a time (no bulk write exists anywhere in the binary).

* Milan **F**: `0x1800094fc`, table select `18000950b`-`1800095d2`, write loop `1800095db`-`1800095f3`.
* Milan **G**: `0x18000b410` (logs `"dlgcfg type:0x%x e_sensormode:0x%x"` as `Milan_DlCfg`),
  table select `18000b46f`-`18000b538`, write loop `18000b543`-`18000b55b`.
  `mode 0/1` have "alt" variants chosen when `ctx+0x128` (e_sensormode) is `0x10` or `0x13`.

The two tables the capture path uses:

```
G mode 5  (image)  @0x18003f1f0, 10 entries      <- used by the image capture
    012A=0008  005C=0080  0052=0008  0054=0100  0066=0200
    007C=4401  0228=0000  0070=0001  0072=5678  0074=1234

F mode 5  (image)  @0x18003f070, 4 entries
    005C=0080  0120=0408  0052=0008  0050=0501
```

For reference (same encoding, same helper):

```
G mode 0 (wait-finger-down) @0x18003f260, 13: 00BA=8001 012A=0082 0022=2001 0024=0014
    00CA=0006 0080=0001 005C=0100 0056=2A02 0058=0005 0082=1580 0066=0200 007C=4401 0020=4010
G mode 1 (wait-finger-up)   @0x18003f298, 12: 00BA=8001 012A=0200 0022=2001 0024=0014
    0080=0003 005C=0100 0056=2A02 0058=0005 0066=0200 0082=1380 007C=4401 0020=4010
G mode 6 (nav)              @0x18003f218, 12: 012A=0008 005C=0080 0054=0100 0062=0438
    0064=0010 0066=0200 007C=4401 0228=0000 0022=2000 0070=0000 0072=5678 0074=1234
G mode 2 (calibration)      @0x18003f2d0, 26: 00BA=8001 00CA=0000 0084..0096=<thresholds>
    0098=0000 009A=0000 00D2..00D8=0000 0050=0501 00D0=0000 0070=0000 0072=5678 0074=1234
    0026=1200 0012=0403 0020=4010
G mode 3 @0x18003f338 (11), G mode 4 @0x18003f368 (4), G mode 7 @0x18003f248 (5)
F mode 0 @0x18003f0a8 (9): 0120=0482 0020=4010 0022=2001 0024=0014 005C=0100 0228=0000
    022A=0000 0082=1580 0080=0001
F mode 1 @0x18003f0d0 (9): same but 0082=1380 0080=0003
F mode 2 @0x18003f100 (20), F mode 3 @0x18003f150 (9), F mode 4 @0x18003f178 (7),
F mode 6 @0x18003f080 (4), F mode 7 @0x18003f090 (5)
F alt tables: mode0 @0x18003f1c0 (10), mode1 @0x18003f198 (10)
```

---

## 4. Frame format

### 4.1 Length and CRC

`frame_len` = `ctx+0x140` from the geometry table: **17956** (G) / **14260** (F).
The last 4 bytes are a CRC32 over the preceding payload.

`frame_crc_check(rcx=buf, edx=flag, r8b=sensorType)` = `0x1800016a0`:

```
1800016f1  sensorType == 0 (F)              -> payload = 0x37B0 = 14256
1800016dd  sensorType == 1 or 2, flag == 1  -> payload = 0x0660 =  1632
1800016e6  sensorType == 1 or 2, flag == 0  -> payload = 0x4620 = 17952   <- G image
1800016f6  crc state [0x18003e080] = 0xFFFFFFFF
180001705  crc32(buf, payload)              ; table-driven, 0x180001798, table 0x180040240
18000170f-180001744
           expected = (b[n+2]<<24)|(b[n+3]<<16)|(b[n+0]<<8)|b[n+1], n = payload
           al = (computed == expected)
```

CRC is **CRC-32/MPEG-2**: poly `0x04C11DB7` (`180001773`), init `0xFFFFFFFF`, MSB-first,
no reflection, no final XOR. Note the trailing 4 bytes are stored as *two big-endian
16-bit halves, low half first* — the same 32-bit convention as the chip-id read.
The capture path always passes `edx = 0` (`18000c0f8`, `180009c1d`).

### 4.2 Pixel packing — Milan G (17952 payload)

`17952 / H(176) = 102` bytes per line. The unpacker `0x18000a9fc`
(called from `18000c202` with `r8d = frame_len`, `r9d = H = 176`, arg5 = 1, arg6 = 0,
arg7 = `ctx+0x230`) does:

```
18000aa52  row_stride = (frame_len - 4) / H            = 17952/176 = 102
18000aa55  compact_len = H * 0x52                      = 176*82   = 14432
18000aa68  arg6 == 0 -> take this path
18000aa7c-18000aabb  for each of 176 lines: copy the FIRST 82 bytes
                     (5 x movups + 1 word) and skip the remaining 20
18000aadf-18000abae  6 bytes -> 4 pixels, little groups:
      p0 = ((b0 & 0x0F) << 8) | b1
      p1 = (b3 << 4)          | (b0 >> 4)
      p2 = ((b5 & 0x0F) << 8) | b2
      p3 = (b4 << 4)          | (b5 >> 4)
18000ab1f  when (pixel_index % 54) == 52: 4-byte tail -> 2 pixels
      p0 = ((b0 & 0x0F) << 8) | b1
      p1 = (b3 << 4)          | (b0 >> 4)      ; b2 of the tail is unused
```

82 bytes = 13 x 6-byte groups (52 px) + one 4-byte tail (2 px) = **54 pixels per line**,
x 176 lines = 9504 px. So the G wire frame is

```
[ line 0: 82 bytes of 12-bit pixels | 20 bytes padding ] x 176   then   4 bytes CRC32
```

Then `Milan_ReadRawData` transposes (`18000c242`-`18000c26f`):
`out[x*176 + y] = img16[y*54 + x]`, `y<176`, `x<54`, i.e. the delivered image is
**54 rows of 176 pixels**, 19008 bytes, 12-bit values in u16 (0..4095).

### 4.3 Pixel packing — Milan F (14256 payload)

`14256 / H(108) = 132` bytes per line = exactly 88 pixels at 12 bits, **no padding**.
Unpacker `0x18000999c` (`180009cbf`, `r8d = frame_len - 4`) is the same 6-byte/4-pixel
code without any row compaction, and the F path does **not** transpose
(`180009b42` just memcpies `W*H*2` = 19008 bytes), so the F image is delivered as
**108 rows of 88 pixels** in wire order.

### 4.4 Scrambling

`0x18000707c` XOR-descrambles the raw payload in place, 16-bit at a time, with an LFSR
(`0x1800070d0`, state in `0x18003ee64`) seeded from the chip:

```
key = (reg_read16(0x0074) << 16) | reg_read16(0x0072)
words = (frame_len - 4) / 2
```

* **G: enabled.** Gate is `[0x18003f3e8]`, loaded in `GxG_MilanOpen` at `18000a927`
  from config byte `cfg[0x429]`; `cfg` = `0x18003e2d0` (`0x180001848`), and the
  initialised value at file offset `250064+0x429` is **`0x01`**. The G image mode table
  writes the key itself (`0x0072=0x5678`, `0x0074=0x1234`) and sets `0x0070=0x0001`,
  so the expected key is **`0x12345678`** and the log line is `"decrypt key:0x%x"`
  (`18000c194`).
* **F: disabled.** Gate is `[0x180040d10]`, which is in BSS and is never written
  anywhere in `.text` (only compared, at `180009c6d`), and the F mode-5 table does not
  touch `0x0070/0x0072/0x0074` at all.

---

## 5. Who calls what (capture plumbing)

```
WDF EvtInterruptIsr  0x180003a90
   EnterCriticalSection, then 0x180005cb0 -> 0x18000d128 -> ctx+0x118
                                                  = GxG_InterruptIrq 0x18000a470
                                                  ( GxF_InterruptIrq 0x180008c14 )
WDF EvtInterruptDpc  0x180003b10
   0x180005cf8 -> Local_milan_register_item 0x18000d14c -> ctx+0x120
                                                  = 0x18000bc7c (G) / 0x180009b54 (F)
worker thread (CreateThread @18000cfa3)
   device_data_analyze 0x18000e29c
      WaitForSingleObject(ctx+0x1e0 event, INFINITE)   @18000e359
      switch (ctx+0x14c)                               @18000e36c
         9  -> rd16(0x00C8) "Touch flag"  @18000e4f5 ; Milan_ReadImg @18000e551
         A  -> re-arm, base maintenance
         0x40/0x80 -> ESD handling (Milan_ESD_Happend 0x18000d1ac)
Milan_ReadImg 0x18000d3d8
      malloc(2 * [0x180040fc8])  @18000d3ff
      ctx+0x40  (image op)       @18000d47c      = 0x18000bba0 (G) / 0x180009a88 (F)
      classify  0x180006b80      @18000d496      -> log "-------> imageret:%d"
```

Two events are involved and they are different objects:

* `ctx+0x1e0` (G: `0x180040fa0`) — signalled by the ISR at `18000a756` / `180008e78`;
  wakes `device_data_analyze`.
* the image event (G: `0x180040db0`, created `18000a944`; F: `0x180040d08`, created
  `180009018`) — signalled by the DPC after the frame has been read
  (`18000c278` / `180009ccb`); wakes the thread blocked inside the image op.

---

## 6. Ordered register-level sequence: awake chip -> one frame (Milan G, sensorType 2)

Preconditions owned by InitSeq: reset released, `device_enable` done, config
downloaded, `Milan_CheckSensor` has filled `ctx+0x1c8/0x1cc` (`0x0220` reference),
`[0x180040d4a]` (the `0x005C` override) and `[0x180040d4c]` (FDT threshold) from OTP
(`18000b221`-`18000b250`), FDT threshold table `0x180040d80` populated.

```c
/* ---- A. arm finger detection: Milan_SetWaitFingerDown  0x18000c518 --------- */
wake();                                              /* 18000c527, see D below  */
write_fdt_thresholds(&tbl_down /*0x180040d80*/);     /* 18000c542 -> 0x18000c764 */
    reg_write16(0x0084, tbl[0]);   /* 18000c775 */
    reg_write16(0x0086, tbl[1]);   /* 18000c783 */
    reg_write16(0x0088, tbl[2]);   /* 18000c791 */
    reg_write16(0x008A, tbl[3]);   /* 18000c79f */
    reg_write16(0x008C, tbl[4]);   /* 18000c7ad */
    reg_write16(0x008E, tbl[5]);   /* 18000c7bb */
    reg_write16(0x0090, tbl[6]);   /* 18000c7c9 */
    reg_write16(0x0092, tbl[7]);   /* 18000c7d7 */
    reg_write16(0x0094, tbl[8]);   /* 18000c7e5 */
    reg_write16(0x0096, tbl[9]);   /* 18000c7f3 */
    reg_write16(0x0098, tbl[10]);  /* 18000c801 */
    reg_write16(0x009A, tbl[11]);  /* 18000c80f */
Milan_DlCfg(0);                                      /* 18000c5a2 -> table 0x18003f260 */
if ([0x180040d4c] != 0) {                            /* 18000c5a7 */
    v = reg_read16(0x0082);                          /* 18000c5c1 */
    v = (v & 0x00FF) | ([0x180040d4c] << 8);         /* 18000c5cf-18000c5e0 */
    reg_write16(0x0082, v);                          /* 18000c5e8 */
}
reg_write16(0x0228, 0x0000);                         /* 18000c5f4 */
spi_cmd1(0xC1);                                      /* 18000c5fb  <- FDT armed  */

/* ---- B. finger lands: GPIO edge -> GxG_InterruptIrq 0x18000a470 ------------ */
if ([0x180040d50] == 1) return -1;                   /* 18000a49a busy guard    */
st = reg_read16(0x0126);                             /* 18000a4ad "interrupt_status:0x%x" */
s  = st & 0x07FF;                                    /* 18000a521 (F uses 0x01FF) */
if (s == 0x0002) {                    /* FDT down */ /* 18000a561 */
    reg_write16(0x0124, st);                         /* 18000a570  write-1-to-clear */
    if (ctx->fdt_dir /*+0x148*/ == 0xF0)             /* 18000a57c */
        ctx->state /*+0x14c*/ = 9;                   /* 18000a588  log "receive fdt:down" */
}
SetEvent(ctx+0x1e0);                                 /* 18000a756 -> worker wakes */

/* ---- C. worker: device_data_analyze 0x18000e29c, state 9 ------------------- */
touch = reg_read16(0x00C8);                          /* 18000e4f5 "Touch flag:%x" */
Milan_ReadImg(dev, &ret);                            /* 18000e551 -> 0x18000d3d8 */
  -> ctx+0x40 = Milan_ReadImage 0x18000bba0:

/* ---- D. trigger one frame: 0x18000bba0 ------------------------------------ */
wake();                                              /* 18000bbbc -> 0x18000c39c:
        for (i=0; i<6; i++) { spi_cmd1(0xC0);              18000c3be
                              Sleep(1);                    18000c3cc
                              if (reg_read16(0x000E) == 0x0010) break; }  18000c3dc-e6
        st = reg_read16(0x0126);                           18000c40d
        if (st & 0x0400) { Milan_DlCfg(2); write_fdt_thresholds(0x180040d68); } 18000c41e-2c
        reg_write16(0x0124, 0x00FF);                       18000c439  (clear all IRQ)
        ctx->state = 0x10;                                 18000c445 */
Milan_DlCfg(5);                                      /* 18000bbc8 -> table 0x18003f1f0:
        012A=0008 005C=0080 0052=0008 0054=0100 0066=0200
        007C=4401 0228=0000 0070=0001 0072=5678 0074=1234 */
reg_write16(0x0066, 0x0200);                         /* 18000bbd7 */
if ([0x180040d4a] != 0)                              /* 18000bbdc */
    reg_write16(0x005C, [0x180040d4a]);              /* 18000bbed  OTP-derived */
spi_cmd1(0xC2);                                      /* 18000bbf4  START CAPTURE */
ctx->state = 4;                                      /* 18000bc05 */
Sleep(1);                                            /* 18000bc0f */
reg_write16(0x0054, 0x0110);                         /* 18000bc1f  FIRE           */
if (WaitForSingleObject(img_event, 2000) == 0x102)   /* 18000bc30  WAIT_TIMEOUT   */
    return -1;                                       /* 18000bc3d  "read image timeout" */
memcpy(dst, [0x180040d58], H*W*2 /*19008*/);         /* 18000bc62 */

/* ---- E. frame-ready interrupt: GxG_InterruptIrq 0x18000a470 --------------- */
st = reg_read16(0x0126);                             /* 18000a4ad */
if ((st & 0x07FF) == 0x0008) {          /* image */  /* 18000a52c */
    [0x180040d50] = 1;                               /* 18000a536  busy           */
    reg_write16(0x0124, st);                         /* 18000a540  clear          */
    WdfInterruptQueueDpcForIsr(irq);                 /* 18000a556 ([wdf+0x250])   */
    return;                          /* no SetEvent on this branch: 18000a55c   */
}

/* ---- F. DPC reads the frame: 0x18000bc7c -> Milan_ReadRawData 0x18000c000 -- */
if (ctx->state == 4)  Milan_ReadRawData();           /* 18000bc89-92 */
if (ctx->state == 0x20) Milan_ReadNavData();         /* 18000bc9e-a7 */
[0x180040d50] = 0;                                   /* 18000bcac  busy clear     */

Milan_ReadRawData 0x18000c000:
  img16 = malloc(H*W*2 = 19008);                     /* 18000c031 */
  raw   = malloc(frame_len = 17956);                  /* 18000c057 */
  reg_read(0xAAAA, 17956, raw);                       /* 18000c0b4  ONE burst      */
  if (!frame_crc_check(raw, 0, sensorType))           /* 18000c104 -> 0x1800016a0  */
      goto crc_failed;                                /* 18000c280  "crc failed"   */
  if ([0x18003f3e8] == 1) {                           /* 18000c144 */
      key = (reg_read16(0x0074) << 16)                /* 18000c168 */
          |  reg_read16(0x0072);                      /* 18000c158 "decrypt key"   */
      lfsr_xor(key, raw, raw, (17956-4)/2 = 8976);    /* 18000c1c5 -> 0x18000707c  */
  }
  unpack12(raw, img16, 17956, H=176, 1, 0, ctx+0x230);/* 18000c202 -> 0x18000a9fc  */
  for (x=0; x<W(54); x++)                             /* 18000c231 */
      for (y=0; y<H(176); y++)                        /* 18000c242 */
          out16[i++] = img16[y*54 + x];               /* 18000c257-5c -> 0x180040d58 */
  SetEvent(img_event /*0x180040db0*/);                /* 18000c278  wakes step D    */
  free(raw); free(img16);                             /* 18000c2a4, 18000c2ac */
```

Minimum host-side sequence, with everything optional stripped (this is what a
libfprint driver has to do per frame once configured):

```
spi_cmd1(0xC0); msleep(1); while (reg_read16(0x000E) != 0x0010) retry(max 6)
reg_write16(0x0124, 0x00FF)                 /* clear stale interrupts */
write mode-5 table (10 registers)           /* 0x18003f1f0 */
reg_write16(0x0066, 0x0200)
spi_cmd1(0xC2); msleep(1)
reg_write16(0x0054, 0x0110)                 /* frame starts here */
wait for IRQ line (<= 2000 ms)
st = reg_read16(0x0126); expect st & 0x7FF == 0x0008
reg_write16(0x0124, st)                     /* ack */
reg_read(0xAAAA, 17956, buf)                /* single burst, 2-CS read */
verify CRC-32/MPEG-2 over buf[0..17951] against buf[17952..17955]
if scrambling left enabled: XOR-descramble with key 0x12345678
de-pad 102 -> 82 bytes/line, unpack 12-bit, 176 lines x 54 px
```

Host-side constraint (from ProtoAudit): the 17956-byte read must stay **one**
`SPI_IOC_MESSAGE` so that CS stays asserted for the whole burst. That needs
`/sys/module/spidev/parameters/bufsiz` >= 17956; this box currently reports 65536, but
the spidev default is 4096, at which the ioctl fails with `EMSGSIZE`. Load spidev with
`bufsiz=65536` (or use a driver that does its own `spi_sync`) rather than chunking —
chunking would break the single-CS property that the `F1` read frame relies on.

### Cross-checks against the live register dump

These are the only places where the recovered code makes a prediction that the
existing `phase0/reg-dump.txt` can already confirm, and both hold:

* Wake handshake: `0x18000c3dc` requires `reg_read16(0x000E) == 0x0010`. The dump's
  `0x0000` read is `08 a4 00 22 00 00 00 00 10 10 00 00 00 00 00 10`, so bytes
  `0x0E,0x0F` = `00 10` -> `reg16(0x000E) = 0x0010`. Matches. The Milan **F** wake path
  (`0x180009f38`) contains no such handshake, so the hardware agrees with the
  milanG code specifically.
* InitSeq additionally reports `reg16(0x0126) = 0x0400` on the live part, which is
  exactly the bit `0x18000c417` tests to decide that a recalibration
  (`Milan_DlCfg(2)` + FDT threshold rewrite, `18000c41e`-`18000c42c`) is due after
  wake. [Not independently verified here — the value is not in `phase0/reg-dump.txt`.]

## 6b. Same sequence for Milan F (sensorType 0, 88x108) — as assigned

```c
/* Milan_SetWaitFingerDown 0x18000a044 */
wake();                                        /* 18000a053 -> 0x180009f38:
        spi_cmd1(0xC0);            180009f3e
        Sleep(1);                  180009f4c
        reg_write16(0x0124,0x00FF);180009f5a   (ecx = 0xFF+0x25 = 0x124)
        ctx->state = 0x10;         180009f66 */
write_fdt_thresholds(0x180040cd8);             /* 18000a06e -> 0x18000a24c, 0x0084..0x009A
        then 00CA=0007 0020=4010 0024=0014 0056=2808 0058=0048 00BA=0001
             0082=1580 00D0=0000 0070=0000 0204=0000 00D0=0002
        (18000a311 .. 18000a38b) */
Milan_DlCfg(0);                                /* 18000a0ce -> table 0x18003f0a8 */
if ([0x180040cac]) { v = reg_read16(0x0082);   /* 18000a0ed */
                     reg_write16(0x0082, (v & 0xFF) | ([0x180040cac]<<8)); } /* 18000a114 */
reg_write16(0x0228, 0x0000);                   /* 18000a120 */
spi_cmd1(0xC1);                                /* 18000a127 */
/* Milan_SetWaitFingerUp 0x18000a140 is identical with table 0x180040cf0,
   Milan_DlCfg(1) @18000a1d1 and threshold ([0x180040cac] - 2) @18000a209 */

/* GxF_InterruptIrq 0x180008c14 */
st = reg_read16(0x0126);                       /* 180008c51 */
s  = st & 0x01FF;                              /* 180008ca8-b0 */
s == 0x0008 -> image ready: [0x180040cb0]=1;   /* 180008cbd */
               reg_write16(0x0124, st);        /* 180008cc7 */
               QueueDpcForIsr                  /* 180008cdd */
s == 0x0002 -> FDT: reg_write16(0x0124, st);   /* 180008cf7 */
               state = 9 (dir 0xF0) / 0xA (0xF1) /* 180008d10 / 180008d23 */
st & 0x0010 -> ESD,  state 0x80                /* 180008d96, 180008db1 */
s == 0x0080|0x0082 -> state 0x0F               /* 180008e54, 180008e60 */
st & 0x0100 -> ctx+0x244 = 0x100, state 0x40   /* 180008e26, 180008e32 */
finally SetEvent(ctx+0x1e0)                    /* 180008e78 */

/* Milan_ReadImage (ctx+0x40) 0x180009a88 */
wake();                                        /* 180009aa4 */
Milan_DlCfg(5);                                /* 180009ab0 -> 0x18003f070:
                                                  005C=0080 0120=0408 0052=0008 0050=0501 */
if ([0x180040caa]) reg_write16(0x005C, [0x180040caa]); /* 180009ac6 */
spi_cmd1(0xC2);                                /* 180009acd  START CAPTURE */
ctx->state = 4;                                /* 180009ade */
Sleep(1);                                      /* 180009ae8 */
reg_write16(0x0054, 0x0110);                   /* 180009af8  FIRE */
if (WaitForSingleObject(0x180040d08, 2000) == 0x102) return -1;  /* 180009b09-14 */
memcpy(dst, [0x180040cb8], W*H*2 = 19008);     /* 180009b42 */

/* DPC: Milan_ReadImageItem 0x180009b54 (gf_milanF.c:374) */
raw = malloc(frame_len = 14260);               /* 180009b72 */
reg_read(0xAAAA, 14260, raw);                  /* 180009bce  "image length:0x%x" */
frame_crc_check(raw, 0, 0) -> payload 14256;   /* 180009c29 */
if ([0x180040d10] == 1) { /* never true, see 4.4 */
    key = (reg_read16(0x0074)<<16)|reg_read16(0x0072);  /* 180009c7e/8b */
    lfsr_xor(key, raw, raw, (14260-4)/2 = 7128); }      /* 180009cac */
unpack12(raw, [0x180040cb8], 14256);           /* 180009cbf -> 0x18000999c */
SetEvent(0x180040d08);                         /* 180009ccb */
[0x180040cb0] = 0;                             /* 180009cff */
```

Milan F therefore needs **no** row de-padding and **no** descrambling: 14256 bytes
straight into the 6-byte/4-pixel unpacker, 108 lines x 88 px.

---

## 7. Role of the interrupt line

**GPIO edge, not polling** — but the edge carries no information; the cause is always
read from `0x0126`.

1. The interrupt object is a real WDF interrupt: `EvtInterruptIsr` `0x180003a90` takes
   a critical section (`180003ae7`) and calls the family ISR through `ctx+0x118`
   (`0x18000d128` tail-jumps to it at `18000d143`).
2. The ISR's *first* SPI action is `reg_read16(0x0126)` (`18000a4ad` / `180008c51`),
   and it acknowledges by writing the same value back to `0x0124`
   (`18000a540` / `180008cc7`). That is the only place status is consumed.
3. Frame readiness = `0x0126 & 0x7FF == 0x0008`. That branch does **not** signal the
   worker event; it queues the DPC (`18000a556`), and only the DPC performs the
   17956/14260-byte read at passive level. The `[0x180040d50]`/`[0x180040cb0]` busy
   flag makes the ISR ignore further edges until the frame has been consumed
   (`18000a49a`, `180009cff`).
4. The blocking wait in the capture call is `WaitForSingleObject(event, 2000)`
   (`18000bc30` / `180009b09`) on an event signalled by the DPC — i.e. the driver
   never polls a status register in a loop. The only register-poll loop in the whole
   capture path is the wake handshake on `0x000E` (`18000c3bc`-`18000c3ee`, max 6
   attempts, `Sleep(1)` each).
5. Interrupt-status bit map, from the two ISRs:

   | bits (of `0x0126`) | meaning | G evidence | F evidence |
   |---|---|---|---|
   | `0x0002` | FDT / finger event (down when `ctx+0x148 == 0xF0`) | `18000a561` | `180008ce8` |
   | `0x0008` | **image frame ready** | `18000a52c` | `180008cb3` |
   | `0x0010` | ESD event -> reinit | `18000a5f1` | `180008d8c` |
   | `0x0080`, `0x0082` | -> state `0x0F` | `18000a65b` | `180008df6` |
   | `0x0200` | FDT up (G only; F folds up/down into `0x0002`) | `18000a670` | — |
   | `0x0400` (G) / `0x0100` (F) | sensor needs recalibration; `ctx+0x244` latches it | `18000a6e5` | `180008e08` |

   The ~50 Hz free-running edge the parent observed on gpiochip0 line 88 is consistent
   with the chip re-asserting an unacknowledged status: the driver clears `0x0124` on
   every edge, and `Milan_SetSleepMode`/wake clears it with `0x00FF` before arming
   anything (`180009f5a`, `18000c439`).

---

## 8. Open questions and the experiment that settles each

1. **Is the live part really sensorType 2 (G)?** The decision is a single comparison
   (`180005b48`). Experiment: read 4 bytes at `0x0000`, form
   `(b2<<24)|(b3<<16)|(b0<<8)|b1`, take `>>8`. Existing dumps already say `0x2208`,
   but it should be re-read at the start of the driver so that `frame_len` and the
   geometry are picked from `0x18002ecd0` at runtime rather than hard-coded.
2. **Does `0x0070 = 0x0001` really enable the on-chip scrambler?** The G image table
   sets it and writes key `0x5678/0x1234`; `cfg[0x429] = 1` enables the host-side XOR.
   Experiment: capture one frame with the mode-5 table as-is and one with
   `0x0070 = 0x0000` and the `0x0072/0x0074` writes omitted. If the second frame looks
   like a fingerprint and the first is noise, `0x0070` is the scrambler enable and the
   Linux driver should simply leave it at 0. If both are noise, apply the LFSR
   (`0x1800070d0`) with seed `0x12345678` and compare.
3. **Row orientation of the delivered image.** The arithmetic is unambiguous for the
   *wire* frame (G: 176 lines x 102 bytes; F: 108 lines x 132 bytes). What the physical
   fast axis is can only be settled visually: capture a frame with a finger rolled
   along one axis and check whether the ridges run along the 176-px or the 54-px
   direction. Note `Milan_ReadNavBase` for F (`180009e20`-`180009e59`) copies 14 blocks
   of 108 u16 with a 432-px source stride, which only divides evenly if the F buffer
   had 108-px lines; that contradicts the `14256/108 = 132 B` line arithmetic, so I
   treat the nav-base stride as either dead code or evidence that the F "H"/"W" naming
   is swapped. [INFERENCE] The 132-byte/line arithmetic is the stronger evidence.
4. **The 20 padding bytes per G line** (`18000aa7c`-`18000aabb` skips them). Unknown
   content — possibly per-line reference/dark pixels. Experiment: capture a frame and
   dump bytes 82..101 of each 102-byte line; if they are a slowly varying per-line
   value they are dark-reference pixels worth using, if they are constant/zero they are
   filler.
5. **`ctx+0x230`** (arg7 of the unpacker) comes from the chip-id byte `ctx+0x234`
   (`18000a8e6`-`18000a914`: `0xA0/0xA1 -> 0`, `0xA2 -> 1`, `0xA3/0xA4 -> 2`). It is
   only consumed by the *other* unpack path (arg6 != 0, `18000abbc`+, 164-byte rows),
   which the image path never takes (`18000c1f9` passes arg6 = 0). If a real frame does
   not decode with the 102/82 layout, try that second path.
6. **Exact `0x0054` semantics.** The tables pre-load `0x0054 = 0x0100` and the trigger
   writes `0x0110`; bit 4 looks like "go". Experiment: after `0xC2`, write `0x0100`
   instead of `0x0110` and confirm no frame-ready interrupt arrives, then write
   `0x0110` and confirm one does.
7. **Whether `0xC2` alone is enough** (i.e. whether `0x0066 = 0x0200` and the `0x005C`
   override matter). Experiment: omit each and compare frame CRC validity and image
   contrast. `0x005C` is OTP-derived (`[0x180040d4a]`, set at `18000b221`/`18000b23f`)
   and defaults to the table value `0x0080`, so a first capture attempt can skip it.
8. **Timeouts.** The driver allows 2000 ms between `0x0054 = 0x0110` and frame-ready
   (`18000bc2b`). No shorter guarantee is expressed anywhere; a Linux driver should use
   the same 2 s ceiling.

---

## 9. Quick reference: addresses cited

| symbol | address | file:line (from log sites) |
|---|---|---|
| `device_enable` | `0x180005a2c` | `hal/gf_hal.c:74-126` |
| `gf_hal_init` | `0x18000ccd4` | `hal/gf_hal.c:634-722` |
| `GxF_MilanOpen` | `0x180008ed8` | `milan/milanF/gf_milanF.c:245` |
| `GxG_MilanOpen` | `0x18000a7c4` | `milan/milanG/gf_milanG.c:311` |
| `GxF_InterruptIrq` | `0x180008c14` | `gf_milanF.c:475-509` |
| `GxG_InterruptIrq` | `0x18000a470` | `gf_milanG.c:485-535` |
| `Milan_ReadImage` (F, ctx+0x40) | `0x180009a88` | — |
| `Milan_ReadImageItem` (F, ctx+0x120) | `0x180009b54` | `gf_milanF.c:374-414` |
| `Milan_ReadImage` (G, ctx+0x40) | `0x18000bba0` | — |
| G frame DPC entry (ctx+0x120) | `0x18000bc7c` | — |
| `Milan_ReadRawData` (G) | `0x18000c000` | `gf_milanG.c:1507-1562` |
| `Milan_ReadNavBase` (F/G) | `0x180009d18` / `0x18000bcb8` | `:993` / `:1133` |
| `Milan_ReadNavData` (G) | `0x18000be04` | `gf_milanG.c` |
| `Milan_DlCfg` (F/G mode tables) | `0x1800094fc` / `0x18000b410` | `gf_milanG.c:606` |
| FDT threshold write (F/G) | `0x18000a24c` / `0x18000c764` | — |
| `Milan_SetWaitFingerDown` (F/G) | `0x18000a044` / `0x18000c518` | `:866` / `:1018` |
| `Milan_SetWaitFingerUp` (F/G) | `0x18000a140` / `0x18000c614` | `:940` / `:1079` |
| set FDT direction (ctx+0x98) | `0x18000a000` / `0x18000c4d4` | — |
| `Milan_SetSleepMode` wake helper (F/G) | `0x180009f38` / `0x18000c39c` | `:1241` |
| `0x0220` reference write (F/G) | `0x180009e68` / `0x18000c2cc` | — |
| 12-bit unpacker (F/G) | `0x18000999c` / `0x18000a9fc` | — |
| LFSR descramble / step | `0x18000707c` / `0x1800070d0` | — |
| `frame_crc_check` / crc32 | `0x1800016a0` / `0x180001798` | — |
| `Milan_ReadImg` (hal) | `0x18000d3d8` | `milan/milan_local_hal.c:1117` |
| `device_data_analyze` (worker) | `0x18000e29c` | `milan_local_hal.c:59-186` |
| `Local_milan_register_item` (DPC) | `0x18000d14c` | `milan_local_hal.c:933` |
| WDF ISR / DPC | `0x180003a90` / `0x180003b10` | `Device.c` |
