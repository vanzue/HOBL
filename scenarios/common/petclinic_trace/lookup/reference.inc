lookup_ref:
    mov x4, #0
ref_pass:
    mov x5, x1
    mov w6, w2
ref_query:
    ldp w7, w8, [x5]
    ldp w9, w17, [x5, #8]
    add x10, x0, x7, lsl #2
    mov w11, #0
    sub w12, w8, #1
ref_mid:
    add w13, w11, w12
    lsr w13, w13, #1
    ldr w14, [x10, x13, lsl #2]
    ldr w14, [x0, x14, lsl #2]
    add x14, x0, x14, lsl #2
    ldp w15, w16, [x14]
    add w15, w15, w16
    ldr w15, [x0, x15, lsl #2]
    cmp w15, w9
    b.eq ref_same
    add w16, w13, #1
    sub w15, w13, #1
    csel w11, w16, w11, lo
    csel w12, w15, w12, hi
    cmp w11, w12
    b.le ref_mid
    b ref_next
ref_same:
    mov w12, w13
    mov w11, #-1
ref_sig:
    ldr w15, [x14]
    ldr w16, [x14, #8]
    add w15, w15, w16
    ldr w15, [x0, x15, lsl #2]
    cmp w15, w17
    b.eq ref_found
ref_adjacent:
    add w13, w13, w11
    cmp w13, w8
    b.hs ref_turn
    ldr w14, [x10, x13, lsl #2]
    ldr w14, [x0, x14, lsl #2]
    add x14, x0, x14, lsl #2
    ldp w15, w16, [x14]
    add w15, w15, w16
    ldr w15, [x0, x15, lsl #2]
    cmp w15, w9
    b.eq ref_sig
ref_turn:
    cmp w11, #1
    b.eq ref_next
    mov w13, w12
    mov w11, #1
    b ref_adjacent
ref_found:
    add x4, x4, x13
    add x4, x4, #1
ref_next:
    add x5, x5, #32
    subs w6, w6, #1
    b.ne ref_query
    subs w3, w3, #1
    b.ne ref_pass
    mov x0, x4
    ret
lookup_ref_end:
