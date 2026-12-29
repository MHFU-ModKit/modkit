/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Seen first by every third_party source (Makefile.psp). */
#ifndef MHFU_THIRD_PARTY_H
#define MHFU_THIRD_PARTY_H

/* No files, streams or environment: scripts come through sceIo (scripts.cpp), and newlib's stdio
 * is 68 KB of image. */
#include <stdio.h>
#include <stdlib.h>
#undef feof
#undef ferror
#undef getc
#define fopen(path, mode)           ((FILE *)NULL)
#define freopen(path, mode, file)   ((void)(file), (FILE *)NULL)
#define fclose(file)                ((void)(file))
#define fread(to, size, count, file) ((void)(file), (size_t)0)
#define getc(file)                  ((void)(file), EOF)
#define feof(file)                  ((void)(file), 1)
#define ferror(file)                ((void)(file), 1)
#define getenv(name)                ((void)(name), (char *)NULL)
#define printf(...)                 ((void)0)
#define lua_writestring(text, size) ((void)(text), (void)(size))
#define lua_writeline()             ((void)0)
#define lua_writestringerror(text, value) ((void)0)

/* Lua's limit of nested C calls, from the stack that is left (mods/lua_host/stack.cpp). */
#ifdef __cplusplus
extern "C"
#endif
unsigned mhfu_lua_call_limit(unsigned depth);
#define LUAI_MAXCCALLS mhfu_lua_call_limit(getCcalls(L))

#endif /* MHFU_THIRD_PARTY_H */
