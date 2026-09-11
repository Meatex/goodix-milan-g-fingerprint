"""Host-side port of the Goodix Milan-G on-chip scrambler's descrambler.

Transcribed instruction-by-instruction from an objdump -d --no-show-raw-insn
-M intel disassembly of vendor/gfspi.dll (image base 0x180000000), saved at
/tmp/gfspi.asm. Every arithmetic op below has a 1:1 correspondence to one
x86-64 instruction; nothing has been algebraically simplified, so this can be
diffed against the disassembly line by line.

Addresses cited (image base 0x180000000):

  0x18000707c  lfsr_xor(ecx=seed, rdx=buf, r8=buf, r9d=word_count)
               - stores `seed` to the global state dword at 0x18003ee64
                 unconditionally, before the loop even starts
               - `mov rbx,r8` / `mov rdi,rdx` then `sub rdi,rbx`: since every
                 known caller passes the SAME pointer in rdx and r8 (in-place
                 descramble), rdi becomes 0 and `[rdi+rbx*1]` is just `[rbx]`
               - loop body (0x1800070a2-0x1800070be): call the keystream
                 function, XOR its 16-bit return value into the current
                 buffer word, advance the pointer by 2 bytes, decrement the
                 word counter, and on every iteration but the last reload
                 ecx from the global state (0x18003ee64) before calling
                 again. Terminates when the counter reaches 0
                 (`sub rsi,0x1` / `je 0x1800070c0`).
  0x1800070d0  the keystream/state-update function itself (through its `ret`
               at 0x180007210). Pure integer bit manipulation on the 32-bit
               state passed in ecx; produces a 16-bit word and writes the
               next state back to 0x18003ee64 before returning.

Seed: confirmed at both call sites of 0x18000707c found in gfspi.dll
(0x180008731 and 0x1800086ac/0x180009cac):

    lea rdx,[rsp+0x68] ; mov ecx,0x72 ; call 0x180005d74   ; read16(0x0072) -> [rsp+0x68]
    lea rdx,[rsp+0x60] ; mov ecx,0x74 ; call 0x180005d74   ; read16(0x0074) -> [rsp+0x60]
    movzx ecx, WORD PTR [rsp+0x60]      ; ecx = read16(0x0074)
    movzx eax, WORD PTR [rsp+0x68]      ; eax = read16(0x0072)
    shl   ecx, 0x10
    add   ecx, eax                      ; ecx = (read16(0x0074) << 16) | read16(0x0072)
    call  0x18000707c

i.e. the seed passed in ecx is the literal 32-bit key formed from registers
0x0072 (low 16 bits) and 0x0074 (high 16 bits) with NO hashing or derivation:
for the vendor's key 0x12345678 (0x0072=0x5678, 0x0074=0x1234) the seed is
exactly 0x12345678, written verbatim into the global state dword at
0x18003ee64 by 0x18000707c before the first keystream call.

UNRESOLVED / could not determine from static disassembly alone:

  The keystream function reads and writes a SECOND, undocumented 32-bit
  scratch value at `DWORD PTR [rsp+0x8]` (0x1800071c8, 0x1800071e5,
  0x180007206) in addition to the global state at 0x18003ee64. This slot is
  not a local of 0x1800070d0 itself (that function performs no `sub rsp`) -
  it resolves to the *first qword of the 0x20-byte shadow-space frame that
  0x18000707c allocates* (`sub rsp,0x20` at 0x180007087), which is never
  initialized by 0x18000707c before entering its loop. Only the upper 16
  bits of this dword are read (`and ecx,0xffff0000` at 0x1800071cc) and it
  is fully overwritten with the bit-network's running accumulator on every
  call (`mov DWORD PTR [rsp+0x8],eax` at 0x1800071e5), so *within* one call
  to 0x18000707c it behaves as fully deterministic extra state that chains
  from keystream call to keystream call. But its value going into the VERY
  FIRST keystream call of a given 0x18000707c invocation is whatever
  garbage already sits in that stack slot - i.e. genuinely uninitialized
  memory from the caller's perspective, not derivable by reading the
  disassembly alone. This module models it explicitly as the second element
  of the `state` tuple (see `keystream_next`) and defaults it to 0 in
  `descramble()`; that default is an assumption, not a confirmed value, and
  the first several `keystream_next()` outputs from a freshly-seeded state
  may not match a real capture until this is checked against hardware.

Resolved: the uninitialised scratch does not matter
---------------------------------------------------
The transcription noted that the upper 16 bits of the scratch word at
[rsp+0x8] are read at 0x1800071c8 before ever being written, and flagged
scratch0 as an unverified assumption. It is inert, for two reasons read
directly from the tail of the function:

  0x1800071c8  ecx = scratch & 0xFFFF0000     ; only the UPPER half is taken
  0x1800071d2  eax |= ecx                     ; merged into eax's upper half
  0x1800071e5  scratch = eax                  ; stored back
  0x1800071ef  eax >>= 8
  0x1800071f8  eax = al                       ; output uses byte 1 of eax
  0x180007206  ecx = scratch & 0xFF           ; and byte 0
  0x18000720e  return (byte0 << 8) | byte1    ; both from the LOW half

The returned word is built only from bytes 0 and 1 of eax, and the state
global at 0x18003ee64 is built from r9d/r10d/r11d (0x1800071fd/0x180007200),
never from the scratch. So those upper bits only ever propagate themselves
and can never reach either the output or the state.

Verified empirically: seeding scratch0 with 0x00000000, 0xFFFF0000,
0xDEAD0000 and 0x12340000 all produce the identical keystream
ba02 d0f5 acc9 c10a 77d1 374f 2f89 326f. The generator depends solely on the
32-bit state seeded from the key.
"""

from __future__ import annotations

M = 0xFFFFFFFF


def keystream_next(state: tuple[int, int]) -> tuple[int, tuple[int, int]]:
    """One call to 0x1800070d0.

    `state` is (val, scratch):
      - val: the 32-bit value read from/written to the global at 0x18003ee64
             (the "ecx" parameter of 0x1800070d0 on entry).
      - scratch: the 32-bit value of the persistent stack scratch dword at
             the callee's [rsp+0x8] (see module docstring "UNRESOLVED").

    Returns (output16, new_state) where output16 is the 16-bit value the
    real function returns in ax, to be XORed into the corresponding
    ciphertext/plaintext word.
    """
    val, scratch = state

    # 0x1800070d0-0x1800070e7
    ecx = val & M
    r10d = ecx                       # 0x1800070d0  mov r10d,ecx
    r11d = ecx                       # 0x1800070d3  mov r11d,ecx
    edx = ecx                        # 0x1800070d6  mov edx,ecx
    r11d = (r11d >> 1) & M           # 0x1800070d8  shr r11d,1
    r8d = ecx                        # 0x1800070db  mov r8d,ecx
    edx = (edx >> 0xF) & M           # 0x1800070de  shr edx,0xf
    eax = 0                          # 0x1800070e1  xor eax,eax
    r8d = (r8d >> 7) & M             # 0x1800070e3  shr r8d,0x7
    scratch = scratch & 0xFFFF0000   # 0x1800070e7  mov WORD PTR [rsp+0x8],ax (ax==0)

    # 0x1800070ec-0x1800070ff
    r9d = r11d                       # 0x1800070ec  mov r9d,r11d
    r9d = (r9d ^ ecx) & M            # 0x1800070ef  xor r9d,ecx
    eax = edx                        # 0x1800070f2  mov eax,edx
    ecx = ecx & 0x1000000            # 0x1800070f4  and ecx,0x1000000
    eax = eax & 0x2000               # 0x1800070fa  and eax,0x2000
    eax = (eax | ecx) & M            # 0x1800070ff  or eax,ecx

    # 0x180007101-0x180007123
    edx = (edx ^ r10d) & M           # 0x180007101  xor edx,r10d
    eax = eax >> 1                   # 0x180007104  shr eax,1
    edx = edx & 0x4000               # 0x180007106  and edx,0x4000
    ecx = r10d                       # 0x18000710c  mov ecx,r10d
    ecx = ecx & 0x20000              # 0x18000710f  and ecx,0x20000
    eax = eax | ecx                  # 0x180007115  or eax,ecx
    ecx = r10d                       # 0x180007117  mov ecx,r10d
    ecx = ecx & 0x1000               # 0x18000711a  and ecx,0x1000
    eax = eax >> 2                   # 0x180007120  shr eax,0x2
    eax = eax | ecx                  # 0x180007123  or eax,ecx

    # 0x180007125-0x180007149
    ecx = r8d                        # 0x180007125  mov ecx,r8d
    ecx = (ecx ^ r10d) & M           # 0x180007128  xor ecx,r10d
    eax = eax >> 3                   # 0x18000712b  shr eax,0x3
    ecx = ecx & 0x80000              # 0x18000712e  and ecx,0x80000
    eax = eax | ecx                  # 0x180007134  or eax,ecx
    ecx = r10d                       # 0x180007136  mov ecx,r10d
    ecx = ecx & 0x2000               # 0x180007139  and ecx,0x2000
    eax = eax >> 1                   # 0x18000713f  shr eax,1
    eax = eax | edx                  # 0x180007141  or eax,edx
    edx = r10d                       # 0x180007143  mov edx,r10d
    eax = eax >> 2                   # 0x180007146  shr eax,0x2
    eax = eax | ecx                  # 0x180007149  or eax,ecx

    # 0x18000714b-0x18000716b
    edx = (edx >> 0x10) & M          # 0x18000714b  shr edx,0x10
    eax = eax >> 1                   # 0x18000714e  shr eax,1
    ecx = r10d                       # 0x180007150  mov ecx,r10d
    ecx = (ecx >> 0xE) & M           # 0x180007153  shr ecx,0xe
    ecx = (ecx ^ r10d) & M           # 0x180007156  xor ecx,r10d
    ecx = ecx & 0x200                # 0x180007159  and ecx,0x200
    eax = eax | ecx                  # 0x18000715f  or eax,ecx
    ecx = r9d                        # 0x180007161  mov ecx,r9d
    ecx = ecx & 0x40                 # 0x180007164  and ecx,0x40
    eax = eax >> 1                   # 0x180007167  shr eax,1
    eax = eax | ecx                  # 0x180007169  or eax,ecx
    ecx = r10d                       # 0x18000716b  mov ecx,r10d

    # 0x18000716e-0x180007197
    ecx = ecx & 0x20                 # 0x18000716e  and ecx,0x20
    eax = eax | ecx                  # 0x180007171  or eax,ecx
    ecx = r10d                       # 0x180007173  mov ecx,r10d
    ecx = (ecx << 3) & M             # 0x180007176  shl ecx,0x3
    edx = (edx ^ ecx) & M            # 0x180007179  xor edx,ecx
    eax = eax >> 1                   # 0x18000717b  shr eax,1
    edx = edx & 0x4000               # 0x18000717d  and edx,0x4000
    ecx = r10d                       # 0x180007183  mov ecx,r10d
    eax = eax | edx                  # 0x180007186  or eax,edx
    ecx = (ecx << 8) & M             # 0x180007188  shl ecx,0x8
    edx = r10d                       # 0x18000718b  mov edx,r10d
    edx = (edx >> 9) & M             # 0x18000718e  shr edx,0x9
    edx = (edx ^ ecx) & M            # 0x180007191  xor edx,ecx

    # 0x180007193-0x1800071bc
    ecx = (r10d + r10d) & M          # 0x180007193  lea ecx,[r10+r10*1]
    edx = edx & 0x800                # 0x180007197  and edx,0x800
    eax = eax | edx                  # 0x18000719d  or eax,edx
    edx = r10d                       # 0x18000719f  mov edx,r10d
    edx = (edx >> 0x14) & M          # 0x1800071a2  shr edx,0x14
    edx = (edx ^ ecx) & M            # 0x1800071a5  xor edx,ecx
    ecx = r10d                       # 0x1800071a7  mov ecx,r10d
    ecx = (ecx << 6) & M             # 0x1800071aa  shl ecx,0x6
    edx = edx & 0x4                  # 0x1800071ad  and edx,0x4
    ecx = (ecx ^ r8d) & M            # 0x1800071b0  xor ecx,r8d
    eax = eax | edx                  # 0x1800071b3  or eax,edx
    edx = 0x100                      # 0x1800071b5  mov edx,0x100
    ecx = ecx & edx                  # 0x1800071ba  and ecx,edx
    eax = eax | ecx                  # 0x1800071bc  or eax,ecx

    # 0x1800071be-0x1800071da
    ecx = r10d                       # 0x1800071be  mov ecx,r10d
    ecx = ecx & edx                  # 0x1800071c1  and ecx,edx  (edx==0x100)
    ecx = (ecx << 7) & M             # 0x1800071c3  shl ecx,0x7
    eax = eax | ecx                  # 0x1800071c6  or eax,ecx
    ecx = scratch                    # 0x1800071c8  mov ecx,DWORD PTR [rsp+0x8]
    ecx = ecx & 0xFFFF0000           # 0x1800071cc  and ecx,0xffff0000
    eax = eax | ecx                  # 0x1800071d2  or eax,ecx
    ecx = r10d                       # 0x1800071d4  mov ecx,r10d
    ecx = ecx & 0x1                  # 0x1800071d7  and ecx,0x1
    eax = eax | ecx                  # 0x1800071da  or eax,ecx

    # 0x1800071dc-0x180007210: new state, scratch write-back, final output
    ecx = r10d                       # 0x1800071dc  mov ecx,r10d
    ecx = (ecx << 0xA) & M           # 0x1800071df  shl ecx,0xa
    ecx = (ecx ^ r10d) & M           # 0x1800071e2  xor ecx,r10d
    scratch = eax                    # 0x1800071e5  mov DWORD PTR [rsp+0x8],eax
    ecx = (ecx << 0x14) & M          # 0x1800071e9  shl ecx,0x14
    ecx = (ecx ^ r9d) & M            # 0x1800071ec  xor ecx,r9d
    eax = eax >> 8                   # 0x1800071ef  shr eax,0x8
    ecx = ecx & 0xC0000000           # 0x1800071f2  and ecx,0xc0000000
    eax = eax & 0xFF                 # 0x1800071f8  movzx eax,al
    ecx = (ecx + ecx) & M            # 0x1800071fb  add ecx,ecx
    ecx = (ecx | r11d) & M           # 0x1800071fd  or ecx,r11d
    new_val = ecx                    # 0x180007200  mov DWORD PTR [0x18003ee64],ecx

    ecx2 = scratch & 0xFF            # 0x180007206  movzx ecx,BYTE PTR [rsp+0x8]
    ecx2 = (ecx2 << 8) & M           # 0x18000720b  shl ecx,0x8
    eax = (eax + ecx2) & M           # 0x18000720e  add eax,ecx
    output16 = eax & 0xFFFF          # ret (only ax is used by the caller)

    return output16, (new_val, scratch)


def descramble(data: bytes, seed: int, scratch0: int = 0) -> bytes:
    """Undo the on-chip scrambler exactly as 0x18000707c/0x1800070a2-0x1800070be do.

    `seed` is the raw 32-bit key value (e.g. 0x12345678) as stored verbatim
    into the global state at 0x18003ee64 before the loop starts -- see the
    module docstring for the call-site evidence that no hashing/derivation
    is applied to the key.

    `scratch0` seeds the second, UNRESOLVED piece of state described in the
    module docstring (real initial value is uninitialized stack memory in
    the vendor binary); it defaults to 0, which is an assumption, not a
    confirmed value.

    The real loop (0x1800070a2-0x1800070be) XORs 16-bit little-endian words
    in increasing address order, in place, starting at the first word of
    the buffer, for exactly `word_count` words (`r9d`, the caller-supplied
    count), then stops (`sub rsi,0x1` / `je 0x1800070c0`). Here `word_count`
    is `len(data) // 2`; a trailing odd byte (never produced by real
    hardware frames) is left untouched, matching the fact that the real
    loop only ever processes whole words.
    """
    out = bytearray(data)
    word_count = len(out) // 2
    state = (seed & M, scratch0 & M)
    for i in range(word_count):
        ks, state = keystream_next(state)
        off = i * 2
        word = out[off] | (out[off + 1] << 8)
        word ^= ks
        out[off] = word & 0xFF
        out[off + 1] = (word >> 8) & 0xFF
    return bytes(out)


if __name__ == "__main__":
    # First 8 keystream words from the real vendor seed (key 0x12345678),
    # scratch defaulted to 0 per the caveat above. Compare against a
    # hardware capture (scrambler on, 0x0072=0x5678/0x0074=0x1234) once one
    # is available; this script performs no hardware access itself.
    state = (0x12345678, 0)
    words = []
    for _ in range(8):
        out16, state = keystream_next(state)
        words.append(out16)
    print("seed 0x12345678, first 8 keystream words:")
    print(" ".join(f"{w:04x}" for w in words))
