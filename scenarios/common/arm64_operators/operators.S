// Only this translation unit contains timed code. No platform-specific instruction selection.
#ifdef __APPLE__
#define FN(x) _##x
#define lookup_ref _lookup_ref
#define lookup_ref_end _lookup_ref_end
#else
#define FN(x) x
#endif
.text
.p2align 6
.globl lookup_ref
.globl lookup_ref_end
#include "reference.inc"

.macro begin_op name
    .p2align 6
    .globl \name
\name:
.endm
.macro end_op name
    .globl \name\()_end
\name\()_end:
.endm

// x0: arena, x1: 16 queries, w2: count, w3: passes. Only for the verified misses.
// x14 and x15 agree at +56. w15 and w7 give identical NZCV at +72.
.macro probe name, pointer, comparison
    .p2align 12
    begin_op \name
    mov x4, #0
1:  mov x5, x1
    mov w6, w2
2:  ldp w7, w8, [x5]
    ldp w9, w17, [x5, #8]
    add x10, x0, x7, lsl #2
    mov w11, #0
    sub w12, w8, #1
3:  add w13, w11, w12
    lsr w13, w13, #1
    ldr w14, [x10, x13, lsl #2]
    add w7, w17, w13, lsl #1
    sub w15, w14, #3
    ldr w14, [x0, x14, lsl #2]
    add x14, x0, \pointer, lsl #2
    ldp w15, w16, [x14]
    add w15, w15, w16
    ldr w15, [x0, x15, lsl #2]
    cmp \comparison, w9
    b.eq 4f
    add w16, w13, #1
    sub w15, w13, #1
    csel w11, w16, w11, lo
    csel w12, w15, w12, hi
    cmp w11, w12
    b.le 3b
    add x4, x4, x11
    b 5f
4:  mov x0, #-1
    ret
5:  add x5, x5, #32
    subs w6, w6, #1
    b.ne 2b
    subs w3, w3, #1
    b.ne 1b
    mov x0, x4
    ret
    end_op \name
.endm
probe FN(probe_a),  x14, w15
probe FN(probe_b),  x15, w15
probe FN(probe_c),  x14, w7
probe FN(probe_d),  x15, w7
probe FN(probe_aa), x14, w15

.macro step_ptr lane
    ldr x\lane, [x\lane]
.endm
.macro step_idx lane
    ldr w\lane, [x2, x\lane, lsl #2]
.endm
.macro step_add lane
    add x\lane, x\lane, #1
.endm
.macro step_sel lane
    cmp x\lane, #1
    csel x\lane, x11, x12, eq
.endm

// x0: groups of eight, x1: all eight initial/final registers, x2: indexed base.
.macro stream name, op, lanes
    begin_op \name
    ldp x3, x4, [x1]
    ldp x5, x6, [x1, #16]
    ldp x7, x8, [x1, #32]
    ldp x9, x10, [x1, #48]
    mov x11, #2
    mov x12, #1
1:
    .rept (8 / \lanes)
        \op 3
        .if \lanes >= 2
        \op 4
        .endif
        .if \lanes >= 4
        \op 5
        \op 6
        .endif
        .if \lanes == 8
        \op 7
        \op 8
        \op 9
        \op 10
        .endif
    .endr
    subs x0, x0, #1
    b.ne 1b
    stp x3, x4, [x1]
    stp x5, x6, [x1, #16]
    stp x7, x8, [x1, #32]
    stp x9, x10, [x1, #48]
    ret
    end_op \name
.endm
stream FN(add1), step_add, 1
stream FN(add8), step_add, 8
stream FN(sel1), step_sel, 1
stream FN(sel8), step_sel, 8
stream FN(ptr1), step_ptr, 1
stream FN(ptr2), step_ptr, 2
stream FN(ptr4), step_ptr, 4
stream FN(ptr8), step_ptr, 8
stream FN(idx1), step_idx, 1
stream FN(idx2), step_idx, 2
stream FN(idx4), step_idx, 4
stream FN(idx8), step_idx, 8

// x0: passes, x1: bytes, x2: length. Either outcome executes eight instructions.
.macro decisions name, branch
    begin_op \name
    mov x3, #0
    mov w7, #1
    mov w8, #3
1:  mov x4, x1
    mov x5, x2
2:  ldrb w6, [x4], #1
    cmp w6, #0
    .if \branch
    b.ne 3f
    mov w9, w8
    b 4f
3:  mov w9, w7
    nop
    .else
    csel w9, w7, w8, ne
    nop
    nop
    .endif
4:  add x3, x3, x9
    subs x5, x5, #1
    b.ne 2b
    subs x0, x0, #1
    b.ne 1b
    mov x0, x3
    ret
    end_op \name
.endm
decisions FN(branch_op), 1
decisions FN(select_op), 0

.macro eight_adds
    add x3, x3, #1
    add x4, x4, #1
    add x5, x5, #1
    add x6, x6, #1
    add x7, x7, #1
    add x8, x8, #1
    add x9, x9, #1
    add x10, x10, #1
.endm
.macro tile target
    .rept 127
        eight_adds
    .endr
    add x3, x3, #1
    add x4, x4, #1
    add x5, x5, #1
    add x6, x6, #1
    add x7, x7, #1
    subs x0, x0, #1
    b.ne \target
    b 3f
.endm

// x0 counts dynamic tiles. Each 4096-byte tile has 1021 ADDs and the same exit test.
.macro footprint name, copies
    .p2align 12
    .space 4032, 0
    begin_op \name
    mov x3, #0
    mov x4, #0
    mov x5, #0
    mov x6, #0
    mov x7, #0
    mov x8, #0
    mov x9, #0
    mov x10, #0
    .rept 8
        nop
    .endr
1:
    .rept (\copies - 1)
        tile 2f
2:
    .endr
    tile 1b
3:  add x3, x3, x4
    add x5, x5, x6
    add x7, x7, x8
    add x9, x9, x10
    add x3, x3, x5
    add x7, x7, x9
    add x0, x3, x7
    ret
    end_op \name
.endm
footprint FN(code4), 1
footprint FN(code32), 8
footprint FN(code64), 16
footprint FN(code128), 32
footprint FN(code256), 64
footprint FN(code512), 128
