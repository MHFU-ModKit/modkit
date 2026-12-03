/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Hook arbitration: every patch belongs to one owner (a mod id), a second owner gets CONFLICT,
 * and the framework restores an owner's patches when that mod shuts down. Events are in
 * events.h. */
#ifndef MHFU_HOOKS_H
#define MHFU_HOOKS_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    MHFU_HOOK_OK           =  0,
    MHFU_HOOK_CONFLICT     = -1,   /* another owner holds or has queued the target */
    MHFU_HOOK_NOSPACE      = -2,   /* a table or the code cave is full */
    MHFU_HOOK_BADARG       = -3,
    MHFU_HOOK_NOT_ORIGINAL = -4,   /* a slot holds neither its row's original nor the row's stub */
} mhfu_hook_rc_t;

/* The registers a wrapper saved; its helper may edit any of them, and the wrapper restores
 * them before the original code runs. A wrapper also keeps the FPU's caller-saved state. */
typedef struct {
    uint32_t at, v0, v1;
    uint32_t a0, a1, a2, a3;
    uint32_t t0, t1, t2, t3, t4, t5, t6, t7, t8, t9;
    uint32_t s0, s1, s2, s3, s4, s5, s6, s7;
    uint32_t hi, lo;
    uint32_t ra;
    uint32_t sp;   /* the caller's, above the wrapper's frame; read only */
    uint32_t pc;   /* the patched address; read only */
} mhfu_regs_t;

typedef void (*mhfu_wrap_fn)(mhfu_regs_t *regs);

/* A row of the hook table, framework/hooks.toml: MHFU_HOOK_<NAME>, from hooks.gen.h. The row
 * decides how and when its words are written. */
typedef int mhfu_hook_id_t;

/* What a site hands mhfu_hook_install: the helpers its row names, never a built stub. The row
 * builds the stub: a wrap shape's wrapper (pre runs before the call or the displaced words and
 * may edit any register it gets, post runs after the call and may edit v0/v1), or what its
 * builder builds. */
typedef struct {
    const char  *owner;
    mhfu_wrap_fn pre;
    mhfu_wrap_fn post;
    uint32_t     call;     /* call_only and function rows: runs in the hooked function's place,
                            * with its ABI */
    uint32_t     base;     /* a struct-field site's value */
    uint32_t    *at;       /* where the stub is built, again on each install (cap words); builder
                            * rows need it, a wrap row without it gets the code cave's */
    int          cap;
    const void  *inputs;   /* builder rows: what the builder reads */
} mhfu_hook_target_t;

/* A row's builder (hooks.toml `stub`, named in hooks.gen.inc): the address of the stub that
 * stands in for original (the slot's old value, else the patched address), built from target;
 * 0 when it does not fit. */
typedef uint32_t mhfu_hook_build_fn(uint32_t original, const mhfu_hook_target_t *target);

/* Installs row id for target->owner: now, queued for the next title or menu screen (where the
 * JIT is cold), or now while the site still holds the row's displaced words, as the row says.
 * OK also when the owner already holds it; BADARG when target does not fit the row, or when a
 * code row written at once finds other words there and no patch of the owner's (logged once);
 * NOT_ORIGINAL when a row that names its original finds the slot holding something else (logged
 * once). */
mhfu_hook_rc_t mhfu_hook_install(mhfu_hook_id_t id, const mhfu_hook_target_t *target);

/* The address row id patches, base being a struct-field site's value (else 0); 0 for no row. */
uint32_t mhfu_hook_address(mhfu_hook_id_t id, uint32_t base);

/* Restore every patch owner holds and drop the ones it has queued; the framework calls it on
 * mod shutdown. */
void mhfu_hook_release(const char *owner);

/* Write back the data cache, then drop the instruction cache: call after writing a stub.
 * mhfu_hook_install already flushes what it patches. */
void mhfu_hook_flush_caches(void);

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* MHFU_HOOKS_H */
