/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* inject.cpp's PSP side on the host (inject_host.cpp): file calls over files the test sets and
 * the two originals. */
#ifndef MHFU_TESTS_INJECT_HOST_H
#define MHFU_TESTS_INJECT_HOST_H

#include <stdint.h>

typedef int SceUID;
typedef struct { long long st_size; } SceIoStat;
enum { PSP_O_RDONLY = 1, PSP_SEEK_SET = 0, PSP_SEEK_END = 2 };

int    sceIoGetstat(const char *path, SceIoStat *stat);
SceUID sceIoOpen(const char *path, int flags, int mode);
long long sceIoLseek(SceUID file, long long offset, int whence);
int    sceIoRead(SceUID file, void *data, unsigned size);
int    sceIoClose(SceUID file);
void   sceKernelDcacheWritebackRange(const void *start, unsigned size);
void   sceKernelDcacheWritebackInvalidateRange(const void *start, unsigned size);

uint32_t mhfu_host_file_size(uint32_t self, uint32_t file);
uint32_t mhfu_host_load_async(uint32_t self, uint32_t file, uint32_t buffer, uint32_t size,
                              uint32_t notify, uint32_t cancelled, uint32_t flag);

#endif /* MHFU_TESTS_INJECT_HOST_H */
