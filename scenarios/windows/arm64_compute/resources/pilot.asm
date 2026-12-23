; MSVC ARMASM64 version of pilot.S. The binary checks all 11 hashes before capture.
        AREA |.text|, CODE, READONLY, ALIGN=6
        MACRO
        start_fn $fn
        ALIGN 64
        EXPORT $fn
        EXPORT $fn._end
$fn
        ldp x3,x4,[x1]
        ldp x5,x6,[x1,#16]
        ldp x7,x8,[x1,#32]
        ldp x9,x10,[x1,#48]
        LCLA padding
        WHILE padding < 12
        nop
padding SETA padding+1
        WEND
$fn._loop
        MEND
        MACRO
        plus $n
        add x$n,x$n,#1
        MEND
        MACRO
        index_op $n
        ldr w$n,[x2,x$n,lsl #2]
        MEND
        MACRO
        chain $fn,$op,$lanes
        start_fn $fn
        LCLA done
        WHILE done < 64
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
done    SETA done+$lanes
        WEND
        subs x0,x0,#1
        bne $fn._loop
        stp x3,x4,[x1]
        stp x5,x6,[x1,#16]
        stp x7,x8,[x1,#32]
        stp x9,x10,[x1,#48]
        ret
$fn._end
        MEND
        chain add1,plus,1
        chain add2,plus,2
        chain add4,plus,4
        chain add8,plus,8
        chain idx1,index_op,1
        chain idx2,index_op,2
        chain idx4,index_op,4
        chain idx8,index_op,8
        MACRO
        probe $fn,$operand
        start_fn $fn
        and w15,w3,#1
        add x5,x2,x3,lsl #4
        ldr w6,[x5]
        ldr w9,[x5,#4]
        add x10,x2,x9,lsl #4
        ldrh w7,[x10,#12]
        eor w8,w6,#1
        add x4,x4,x7
        cmp $operand,#0
        csel w3,w6,w8,eq
        subs x0,x0,#1
        bne $fn._loop
        stp x3,x4,[x1]
        ret
$fn._end
        MEND
        probe load_feedback,w7
        probe load_duplicate,w7
        probe load_bypass,w15
        END
