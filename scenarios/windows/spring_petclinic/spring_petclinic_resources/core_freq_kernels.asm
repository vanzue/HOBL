        AREA |.text|, CODE, READONLY, ALIGN=6
        EXPORT dependent
        EXPORT independent
        EXPORT chase
        EXPORT mixed_work

        MACRO
        init_regs
        mov x2, xzr
        mov x3, xzr
        mov x4, xzr
        mov x5, xzr
        mov x6, xzr
        mov x7, xzr
        mov x8, xzr
        mov x9, xzr
        MEND

        MACRO
        sum_regs
        add x2, x2, x3
        add x4, x4, x5
        add x6, x6, x7
        add x8, x8, x9
        add x2, x2, x4
        add x6, x6, x8
        add x0, x2, x6
        ret
        MEND

        ALIGN 64
dependent
        init_regs
dloop
        add x2, x2, #1
        add x2, x2, #1
        add x2, x2, #1
        add x2, x2, #1
        add x2, x2, #1
        add x2, x2, #1
        add x2, x2, #1
        add x2, x2, #1
        subs x0, x0, #1
        bne dloop
        sum_regs

        ALIGN 64
independent
        init_regs
iloop
        add x2, x2, #1
        add x3, x3, #1
        add x4, x4, #1
        add x5, x5, #1
        add x6, x6, #1
        add x7, x7, #1
        add x8, x8, #1
        add x9, x9, #1
        subs x0, x0, #1
        bne iloop
        sum_regs

        ALIGN 64
chase
cloop
        ldr x0, [x0]
        ldr x0, [x0]
        ldr x0, [x0]
        ldr x0, [x0]
        ldr x0, [x0]
        ldr x0, [x0]
        ldr x0, [x0]
        ldr x0, [x0]
        subs x1, x1, #1
        bne cloop
        ret

        ALIGN 64
mixed_work
        mov x2, #1
mloop
        ldr x0, [x0]
        add x2, x2, x0
        eor x2, x2, x2, lsr #7
        tst x0, #0x40
        beq mskip1
        add x2, x2, #3
mskip1
        ldr x0, [x0]
        add x2, x2, x0
        eor x2, x2, x2, lsr #11
        tst x0, #0x80
        beq mskip2
        add x2, x2, #5
mskip2
        ldr x0, [x0]
        add x2, x2, x0
        ldr x0, [x0]
        add x2, x2, x0
        subs x1, x1, #1
        bne mloop
        eor x0, x0, x2
        ret

        END
