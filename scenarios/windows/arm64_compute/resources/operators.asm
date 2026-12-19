; ARMASM64 spelling of operators.S for DUTs with MSVC but no LLVM.
; The loaded bytes of every function must match the shared operators.json.
        AREA |.text|, CODE, READONLY, ALIGN=12
        EXPORT lookup_ref
        EXPORT lookup_ref_end
        GET lookup.inc

        MACRO
        begin_op $fn
        ALIGN 64
        EXPORT $fn
        EXPORT $fn._end
$fn
        MEND

        MACRO
        probe $fn, $pointer, $comparison
        ALIGN 4096
        begin_op $fn
        mov x4, #0
$fn._pass
        mov x5, x1
        mov w6, w2
$fn._query
        ldp w7, w8, [x5]
        ldp w9, w17, [x5, #8]
        add x10, x0, x7, lsl #2
        mov w11, #0
        sub w12, w8, #1
$fn._mid
        add w13, w11, w12
        lsr w13, w13, #1
        ldr w14, [x10, x13, lsl #2]
        add w7, w17, w13, lsl #1
        sub w15, w14, #3
        ldr w14, [x0, x14, lsl #2]
        add x14, x0, $pointer, lsl #2
        ldp w15, w16, [x14]
        add w15, w15, w16
        ldr w15, [x0, x15, lsl #2]
        cmp $comparison, w9
        beq $fn._same
        add w16, w13, #1
        sub w15, w13, #1
        csel w11, w16, w11, lo
        csel w12, w15, w12, hi
        cmp w11, w12
        ble $fn._mid
        add x4, x4, x11
        b $fn._next
$fn._same
        mov x0, #-1
        ret
$fn._next
        add x5, x5, #32
        subs w6, w6, #1
        bne $fn._query
        subs w3, w3, #1
        bne $fn._pass
        mov x0, x4
        ret
$fn._end
        MEND
        probe probe_a, x14, w15
        probe probe_b, x15, w15
        probe probe_c, x14, w7
        probe probe_d, x15, w7
        probe probe_aa, x14, w15

        MACRO
        step_ptr $n
        ldr x$n, [x$n]
        MEND
        MACRO
        step_idx $n
        ldr w$n, [x2, x$n, lsl #2]
        MEND
        MACRO
        step_add $n
        add x$n, x$n, #1
        MEND
        MACRO
        step_sel $n
        cmp x$n, #1
        csel x$n, x11, x12, eq
        MEND

        MACRO
        stream $fn, $op, $lanes
        begin_op $fn
        ldp x3, x4, [x1]
        ldp x5, x6, [x1, #16]
        ldp x7, x8, [x1, #32]
        ldp x9, x10, [x1, #48]
        mov x11, #2
        mov x12, #1
$fn._loop
        LCLA done
        WHILE done < 8
        $op 3
        IF $lanes >= 2
        $op 4
        ENDIF
        IF $lanes >= 4
        $op 5
        $op 6
        ENDIF
        IF $lanes = 8
        $op 7
        $op 8
        $op 9
        $op 10
        ENDIF
done    SETA done + $lanes
        WEND
        subs x0, x0, #1
        bne $fn._loop
        stp x3, x4, [x1]
        stp x5, x6, [x1, #16]
        stp x7, x8, [x1, #32]
        stp x9, x10, [x1, #48]
        ret
$fn._end
        MEND
        stream add1, step_add, 1
        stream add8, step_add, 8
        stream sel1, step_sel, 1
        stream sel8, step_sel, 8
        stream ptr1, step_ptr, 1
        stream ptr2, step_ptr, 2
        stream ptr4, step_ptr, 4
        stream ptr8, step_ptr, 8
        stream idx1, step_idx, 1
        stream idx2, step_idx, 2
        stream idx4, step_idx, 4
        stream idx8, step_idx, 8

        MACRO
        decisions $fn, $branch
        begin_op $fn
        mov x3, #0
        mov w7, #1
        mov w8, #3
$fn._pass
        mov x4, x1
        mov x5, x2
$fn._loop
        ldrb w6, [x4], #1
        cmp w6, #0
        IF $branch = 1
        bne $fn._taken
        mov w9, w8
        b $fn._next
$fn._taken
        mov w9, w7
        nop
        ELSE
        csel w9, w7, w8, ne
        nop
        nop
        ENDIF
$fn._next
        add x3, x3, x9
        subs x5, x5, #1
        bne $fn._loop
        subs x0, x0, #1
        bne $fn._pass
        mov x0, x3
        ret
$fn._end
        MEND
        decisions branch_op, 1
        decisions select_op, 0

        MACRO
        footprint $fn, $tiles
        ALIGN 4096
        SPACE 4032
        begin_op $fn
        mov x3, #0
        mov x4, #0
        mov x5, #0
        mov x6, #0
        mov x7, #0
        mov x8, #0
        mov x9, #0
        mov x10, #0
        LCLA i
        WHILE i < 8
        nop
i       SETA i + 1
        WEND
$fn._loop
        LCLA tile
        WHILE tile < $tiles
1
i       SETA 0
        WHILE i < 127
        add x3, x3, #1
        add x4, x4, #1
        add x5, x5, #1
        add x6, x6, #1
        add x7, x7, #1
        add x8, x8, #1
        add x9, x9, #1
        add x10, x10, #1
i       SETA i + 1
        WEND
        add x3, x3, #1
        add x4, x4, #1
        add x5, x5, #1
        add x6, x6, #1
        add x7, x7, #1
        subs x0, x0, #1
tile    SETA tile + 1
        IF tile < $tiles
        bne %F1
        ELSE
        bne $fn._loop
        ENDIF
        b $fn._stop
        WEND
$fn._stop
        add x3, x3, x4
        add x5, x5, x6
        add x7, x7, x8
        add x9, x9, x10
        add x3, x3, x5
        add x7, x7, x9
        add x0, x3, x7
        ret
$fn._end
        MEND
        footprint code4, 1
        footprint code32, 8
        footprint code64, 16
        footprint code128, 32
        footprint code256, 64
        footprint code512, 128
        END
