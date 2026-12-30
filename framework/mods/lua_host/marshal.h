/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The exec thread (marshal.cpp) runs every event's Lua: allocating on the engine's game thread
 * corrupts the heap, and the registry poll thread has no stack for Lua. The event's thread hands
 * a request over and waits for the answer. Free of PSP and Lua headers, for the host test. */
#ifndef MHFU_LUA_MARSHAL_H
#define MHFU_LUA_MARSHAL_H

#include <stdint.h>

struct lua_State;
typedef struct mhfu_lua_req mhfu_lua_req_t;

/* Pushes a handler's arguments from request's context and input; returns how many. */
typedef int (*mhfu_lua_push_fn)(struct lua_State *L, const mhfu_lua_req_t *request);

struct mhfu_lua_req {
    const char      *event;      /* for the log */
    const int       *handler;    /* its registry reference, read inside the VM: a reload moves it */
    mhfu_lua_push_fn push;
    const void      *context;    /* the event's */
    uint32_t         input;      /* the engine's value */
    uint32_t         output;     /* the answer; input until the server sets it */
};

/* Runs one request on the exec thread. */
typedef void (*mhfu_lua_serve_fn)(mhfu_lua_req_t *request);

int  mhfu_lua_exec_start(mhfu_lua_serve_fn serve);   /* the exec thread; -1 on failure */
void mhfu_lua_exec_stop(void);                       /* marshal passes through from now */
void mhfu_lua_exec_free(void);
/* From the panic handler: stops marshalling and answers a caller blocked on the exec thread. */
void mhfu_lua_exec_panic(void);

/* Runs request on the exec thread and returns its answer, from any thread; one request at a time.
 * Passes request->input through when the exec thread is down, and when the caller is inside the VM,
 * whose exec thread would wait for it. */
uint32_t mhfu_lua_marshal(mhfu_lua_req_t *request);

/* 1 when the calling thread is inside the VM (vm.cpp). */
int mhfu_lua_vm_held(void);

#endif /* MHFU_LUA_MARSHAL_H */
