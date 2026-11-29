/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* A carried module's init. MHFU_MODULE_INIT(fn) has the boot call fn once, at the point where
 * the framework brings up its modules: after the hook manager, before the poll threads and the
 * mods. 0 = ok, negative = failed. */
#ifndef MHFU_MODULE_H
#define MHFU_MODULE_H

#ifdef __cplusplus
extern "C" {
#endif

typedef int (*mhfu_module_init_fn)(void);

/* A pointer in the `mhfu_module_inits` section, which the linker bounds with
 * __start_mhfu_module_inits and __stop_mhfu_module_inits; called in link order. */
#define MHFU_MODULE_INIT(fn) \
    __attribute__((used, section("mhfu_module_inits"), aligned(4))) \
    static const mhfu_module_init_fn mhfu__module_init_##fn = fn

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* MHFU_MODULE_H */
