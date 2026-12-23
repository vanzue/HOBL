// AArch64, little endian. Aligned leaf functions for Windows ARM64 and macOS arm64.
// x0: nonzero iteration count; x1: state[8] u64; x2: table (ignored for add).
// No C calls, timers, stack accesses, platform register x18, or PMU reads here.
#ifdef __APPLE__
#define FN(s) _##s
#else
#define FN(s) s
#endif
.text
.macro start name
    .p2align 6
    .globl \name
\name:
    ldp x3,x4,[x1]
    ldp x5,x6,[x1,#16]
    ldp x7,x8,[x1,#32]
    ldp x9,x10,[x1,#48]
    .rept 12
        nop
    .endr
.endm
.macro finish name
    ret
    .globl \name\()_end
\name\()_end:
.endm
.macro plus lane
    add x\lane,x\lane,#1
.endm
.macro index lane
    ldr w\lane,[x2,x\lane,lsl #2]
.endm
// 64 data operations + 2 loop instructions. Between lanes, only register numbers change.
.macro chain name, op, lanes
    start \name
1:
    .rept (64 / \lanes)
        \op 3
        .if \lanes >= 2
            \op 4
        .endif
        .if \lanes >= 4
            \op 5
            \op 6
        .endif
        .if \lanes >= 8
            \op 7
            \op 8
            \op 9
            \op 10
        .endif
    .endr
    subs x0,x0,#1
    b.ne 1b
    stp x3,x4,[x1]
    stp x5,x6,[x1,#16]
    stp x7,x8,[x1,#32]
    stp x9,x10,[x1,#48]
    finish \name
.endm
chain FN(add1),plus,1
chain FN(add2),plus,2
chain FN(add4),plus,4
chain FN(add8),plus,8
chain FN(idx1),index,1
chain FN(idx2),index,2
chain FN(idx4),index,4
chain FN(idx8),index,8
// x3=i. Node i has encoded next at +0, tag index j at +4; node j's u16
// at +12 MUST equal i&1. The stream, check sum and final index are unchanged.
// A and B differ only in bit 8 of one CMP. Both consume every tag in x4.
.macro probe name, operand
    start \name
1:
    and w15,w3,#1
    add x5,x2,x3,lsl #4
    ldr w6,[x5]
    ldr w9,[x5,#4]
    add x10,x2,x9,lsl #4
    ldrh w7,[x10,#12]
    eor w8,w6,#1
    add x4,x4,x7
    cmp \operand,#0
    csel w3,w6,w8,eq
    subs x0,x0,#1
    b.ne 1b
    stp x3,x4,[x1]
    finish \name
.endm
probe FN(load_feedback),w7
probe FN(load_duplicate),w7
probe FN(load_bypass),w15
