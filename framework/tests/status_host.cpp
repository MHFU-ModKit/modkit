/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Host access to the status block (src/core/internal.h): where it is, how big, and its writers. */
#include "internal.h"

extern "C" {
const volatile uint32_t *host_status(void) { return mhfu_status_block; }
unsigned host_status_size(void) { return (unsigned)sizeof(mhfu_status_block); }
void host_status_add(uint32_t offset) { mhfu_status_add(offset); }
void host_status_beat(int thread) { mhfu_status_beat(thread); }
void host_status_event(int id) { mhfu_status_event((mhfu_event_id_t)id); }
}
