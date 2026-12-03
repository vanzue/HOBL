.text
.p2align 6
#ifdef __APPLE__
#define lookup_ref _lookup_ref
#define lookup_ref_end _lookup_ref_end
#endif
.globl lookup_ref
.globl lookup_ref_end
#include "reference.inc"
