/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The exec thread and the hand-over to it (marshal.h). */
#include "mhfu/log.h"
#include "internal.h"
#include "marshal.h"

#ifndef MHFU_HOST
#include <pspthreadman.h>
#else
/* the host test supplies these */
extern "C" {
typedef int SceUID;
typedef unsigned int SceSize;
typedef int (*SceKernelThreadEntry)(SceSize args, void *argp);
SceUID sceKernelCreateSema(const char *name, unsigned int attr, int init, int max, void *opt);
int    sceKernelDeleteSema(SceUID id);
int    sceKernelSignalSema(SceUID id, int count);
int    sceKernelWaitSema(SceUID id, int count, unsigned int *timeout);
SceUID sceKernelCreateThread(const char *name, SceKernelThreadEntry entry, int prio,
                             int stack, unsigned int attr, void *opt);
int    sceKernelStartThread(SceUID id, SceSize len, void *argp);
int    sceKernelGetThreadId(void);
}
#endif

static SceUID g_producer_sema = -1;   /* one producer at a time; the exec thread never takes it */
static SceUID g_request_sema  = -1;   /* the exec thread waits here for work */
static SceUID g_response_sema = -1;   /* the producer waits here for the answer */
static SceUID g_exec_tid  = -1;
static mhfu_lua_serve_fn       g_serve;
static mhfu_lua_req_t *volatile g_pending;   /* on the producer's stack */
static volatile int            g_ready;

/* Serves one request per loop, and always answers. */
static int exec_thread(SceSize args, void *argp)
{
    (void)args; (void)argp;
    for (;;) {
        sceKernelWaitSema(g_request_sema, 1, 0);
        mhfu_lua_req_t *request = g_pending;
        if (request) {
            g_serve(request);
            mhfu_status_beat(MHFU_FW_THREAD_LUA_EXEC);
        }
        sceKernelSignalSema(g_response_sema, 1);
    }
    return 0;
}

uint32_t mhfu_lua_marshal(mhfu_lua_req_t *request)
{
    request->output = request->input;
    if (!g_ready || mhfu_lua_vm_held()) return request->input;
    sceKernelWaitSema(g_producer_sema, 1, 0);
    if (g_ready) {                        /* a panic may have stopped it meanwhile */
        g_pending = request;
        sceKernelSignalSema(g_request_sema, 1);
        sceKernelWaitSema(g_response_sema, 1, 0);
        g_pending = 0;
    }
    sceKernelSignalSema(g_producer_sema, 1);
    return request->output;
}

/* Priority above the worker's, so it answers the blocked game thread first. */
int mhfu_lua_exec_start(mhfu_lua_serve_fn serve)
{
    g_serve     = serve;
    g_producer_sema = sceKernelCreateSema("mhfu_lua_prod", 0, 1, 1, 0);
    g_request_sema  = sceKernelCreateSema("mhfu_lua_req",  0, 0, 1, 0);
    g_response_sema = sceKernelCreateSema("mhfu_lua_resp", 0, 0, 1, 0);
    if (g_producer_sema < 0 || g_request_sema < 0 || g_response_sema < 0) {
        mhfu_log("[lua_host] marshal sema create FAILED"); return -1;
    }
    SceUID thread_id = sceKernelCreateThread("mhfu_lua_exec", exec_thread, 0x11,
                                             MHFU_LUA_STACK, 0, 0);
    if (thread_id < 0) { mhfu_log("[lua_host] exec CreateThread FAILED"); return -1; }
    g_exec_tid = thread_id;
    sceKernelStartThread(thread_id, 0, 0);
    g_ready = 1;
    return 0;
}

void mhfu_lua_exec_stop(void) { g_ready = 0; }

/* A panic on the exec thread happens inside a request: its producer is waiting. */
void mhfu_lua_exec_panic(void)
{
    g_ready = 0;
    if (g_exec_tid < 0 || sceKernelGetThreadId() != g_exec_tid) return;
    mhfu_lua_req_t *request = g_pending;
    if (request) request->output = request->input;
    sceKernelSignalSema(g_response_sema, 1);
}

void mhfu_lua_exec_free(void)
{
    SceUID *semas[] = { &g_producer_sema, &g_request_sema, &g_response_sema };
    for (SceUID *sema : semas)
        if (*sema >= 0) { sceKernelDeleteSema(*sema); *sema = -1; }
}
