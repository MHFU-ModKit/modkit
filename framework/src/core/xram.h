/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * Private to the framework: files staged from the memory stick into memory that outlives a
 * quest, and whether there is extra RAM at all.
 */
#ifndef MHFU_CORE_XRAM_H
#define MHFU_CORE_XRAM_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Where xram is, picked once by mhfu_xram_init: the emulator's raw window, or none. */
enum { XRAM_UNDECIDED = 0, XRAM_RAW, XRAM_NONE };
extern int mhfu_xram_mode;

/* 1 where extra RAM answers at address; asks the hardware only where PPSSPP's memory=64 is. */
int mhfu_xram_mapped(uint32_t address);

/* path read into a block of its own for good, in the RAW window only: its address and *size, 0
 * when unreadable, out of room or without the window. */
uint32_t mhfu_xram_stage_file(const char *path, uint32_t *size);

/* path read into a block of its own in user-partition memory (partition 2, low), for good: its
 * address and *size, *taken the block's bytes (the file plus 64 for the alignment, to 256). 0 when
 * unreadable, or when the block would pass `budget` bytes; the caller keeps the running total.
 * Works with and without the raw window. */
uint32_t mhfu_xram_stage_part(const char *path, uint32_t budget, uint32_t *size, uint32_t *taken);

/* The first min(length, size) bytes of path into dst: how many, 0 when unreadable or under 0x40 bytes.
 * Stages nothing. */
uint32_t mhfu_xram_peek(const char *path, void *dst, uint32_t length);

/* length bytes of path from offset into dst; 0 unless all of them were read. */
int mhfu_xram_read_at(const char *path, uint32_t offset, void *dst, uint32_t length);

#ifdef __cplusplus
}
#endif

#endif /* MHFU_CORE_XRAM_H */
