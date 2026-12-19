// Copyright (c) Microsoft. Licensed under the MIT license.
#ifdef __APPLE__
#define S_(x) _##x
#else
#define S_(x) x
#endif
.text
.macro start name
.p2align 6
.globl \name
\name:
.endm
.macro finish name
.globl \name
\name:
.endm
.macro init
    mov x2, xzr
    mov x3, xzr
    mov x4, xzr
    mov x5, xzr
    mov x6, xzr
    mov x7, xzr
    mov x8, xzr
    mov x9, xzr
.endm
.macro sum
    add x2, x2, x3
    add x4, x4, x5
    add x6, x6, x7
    add x8, x8, x9
    add x2, x2, x4
    add x6, x6, x8
    add x0, x2, x6
    ret
.endm
start S_(independent)
    init
1:
    add x2, x2, #1
    add x3, x3, #1
    add x4, x4, #1
    add x5, x5, #1
    add x6, x6, #1
    add x7, x7, #1
    add x8, x8, #1
    add x9, x9, #1
    subs x0, x0, #1
    b.ne 1b
    sum
finish S_(independent_end)

start S_(dependent)
    init
1:
.rept 8
    add x2, x2, #1
.endr
    subs x0, x0, #1
    b.ne 1b
    sum
finish S_(dependent_end)

start S_(chase)
    mov x2, x1
1:
    ldr x2, [x2]
    subs x0, x0, #1
    b.ne 1b
    mov x0, x2
    ret
finish S_(chase_end)
