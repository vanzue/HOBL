        AREA |.text|, CODE, READONLY, ALIGN=6
        EXPORT counted_sum
        EXPORT counted_sum_end
counted_sum
        mov     x1, #0
        cbz     x0, counted_done
counted_loop
        add     x1, x1, x0
        subs    x0, x0, #1
        b.ne    counted_loop
counted_done
        mov     x0, x1
        ret
counted_sum_end
        END
