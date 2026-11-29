/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* registry_watch.h for the host test, through ctypes. */
#include <string.h>
#include "registry_watch.h"

static registry_watch_t g_watch;

extern "C" {
void reg_host_reset(void) { memset(&g_watch, 0, sizeof(g_watch)); }
void reg_host_forget(void) { watch_forget(&g_watch); }
void reg_host_begin(void) { watch_begin(&g_watch); }
int reg_host_spawned(int slot, uint32_t current) { return watch_spawned(&g_watch, slot, current); }
}
