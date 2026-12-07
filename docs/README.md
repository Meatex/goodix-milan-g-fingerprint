# Protocol notes

These document the Goodix Milan-G protocol as recovered from `gfspi.dll` and
`EngineAdapter.dll`. They were written at different points during the reverse
engineering, and **several of their conclusions were later overturned by
measurement on the hardware.** Read the status below before trusting any of
them; `evidence-ledger.md` is the authority on what is actually established.

| Document | Status |
|---|---|
| `evidence-ledger.md` | **Authoritative.** Classifies every substantive claim as confirmed by hardware, confirmed by disassembly, assumed, or contradicted. Start here. |
| `init-sequence.md` | Sound. Bring-up, OTP, register configuration and calibration; the driver follows it and it works. |
| `capture-sequence.md` | Sound. Frame capture, framing and CRC. |
| `capture-diff.md` | Sound. Register-level diff of the vendor's capture against ours; found our capture matches byte-for-byte apart from the scrambler. |
| `geometry-check.md` | Sound. Confirms 176x54 and that our unpack and transpose match the vendor's exactly. |
| `command-inventory.md` | Sound. Full command and register inventory. Establishes that this part has **no match-on-chip** and no higher-quality image mode. |
| `protocol-audit.md` | Sound, early. Wire-level primitives. |
| `capture-review.md` | Early notes, largely superseded by `capture-diff.md`. |
| `image-pipeline.md` | **Partly overturned.** Its central claim - that the vendor subtracts a stored base image from each frame - is wrong; those buffers feed a read-only quality classifier. Its register inventory is still good, and it correctly identified that `0x0220` is not in the capture path. |
| `lift-path.md` | **Overturned.** The finger-up recipe here does not work on hardware: it trips ~23 ms after arming regardless of finger state. Superseded by `up-path-2.md`. |
| `up-path-2.md` | Accurate about the vendor's transforms and tables, but its recipe ran with OTP unread (`fdtth = 0` branches) and its §4 step 6 is wrong: after a lift the vendor re-arms *up*, not down. Superseded by `up-path-otp.md`. |
| `up-path-otp.md` | Sound. Exact vendor down→up sequence re-traced from the disassembly, including every `fdtth`/`gain` use; this unit's OTP gives `fdtth = 0x39`, `gain = 0xE0`. Ends with a replication recipe and every place our probes deviated. Hardware test: `research/RUN-FDT-OTP.sh`. |
| `engine-adapter.md` | Sound. The vendor's matching engine: preprocessing, template handling, and the judgement that reimplementing or bridging it is impractical. |

## Things that were believed and are not true

Recorded because each cost real time, and because a reader coming to these
documents fresh would otherwise repeat them:

- **"The sensor is 500 DPI."** No DPI value exists anywhere in either binary.
  It was inferred, then quoted as fact.
- **"The vendor subtracts a base image."** It does not; the base buffers are
  the reference operand of a quality classifier.
- **"The vendor sends a frame stack per capture."** The `frame_count` field is
  only ever checked non-zero, and the function containing that check is dead
  code with no callers.
- **"Disabling the scrambler is safe because the descramble is a self-inverse
  XOR."** Plausible, and true as it happens, but it was only settled by
  testing on hardware: with `0x0070 = 1` the chip still returned plain data.
- **"Upscaling the image to help NBIS is harmless."** It produced impostor
  scores higher than genuine ones. Measured, reverted.
- **"OTP is safe to skip."** True for raw image transport, false for finger
  detection: the vendor merges the OTP `fdtth` into `0x0082` on every arm and
  base scan and uses it as the up-table offset. Every finger-up experiment
  ran on the `fdtth = 0` fallback branches and failed; the vendor-exact
  sequence with `fdtth = 0x39` caught 4/4 lifts with no spurious events
  (`phase12/fdt-otp.txt`).
- **"The FDT up-arm fires ~23 ms after arming regardless of finger state, so
  the part cannot detect a lift."** It was our sequence, not the part. The
  driver now uses the interrupt; image-statistics lift polling is gone.
- **"`0x00C8` reads 0, so touch flags never matter."** Read cold it does.
  Read right after a finger-down, as the vendor does, it reads `0x035A` to
  `0x03FF` on this unit, and those bits select which channels keep their own
  threshold in the up table.
