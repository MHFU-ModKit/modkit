/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * mhfu_boot.prx: the real-PSP entry, a small kernel plugin that loads mhfu_framework.prx from its
 * own directory once the game shows the title or a menu. PPSSPP loads the framework directly.
 */
#include <pspkernel.h>
#include <pspsysmem.h>
#include <pspiofilemgr.h>
#include <pspthreadman.h>
#include <pspsdk.h>

#include "addresses.gen.h"
#include "mhfu/world.h"

/* Kernel mode: when plugins load the user partition is full (0x800200D9), the kernel one is not. */
PSP_MODULE_INFO("mhfu_boot", PSP_MODULE_KERNEL, 1, 1);
PSP_MAIN_THREAD_ATTR(0);

#define FRAMEWORK_NAME "mhfu_framework.prx"
#define FALLBACK_PATH  "ms0:/PSP/PLUGINS/mhfu_framework/" FRAMEWORK_NAME
/* Load at the title or a menu: the framework installs its code hooks only while the JIT is cold
 * there, so a load in-area installs none. */
/* Load anyway this many seconds after the settle if no menu is seen. */
#define LOAD_FALLBACK_S   60
/* The first ms0 I/O waits out the boot's disc read, during which it faults. */
#define BOOT_SETTLE_US (15 * 1000 * 1000)

/* libc-free helpers: this PRX links no newlib */
static unsigned string_length(const char *text)
{
    unsigned length = 0;
    while (text[length]) length++;
    return length;
}
static char *write_decimal(char *out, unsigned value)
{
    char digits[12]; int count = 0;
    if (!value) digits[count++] = '0';
    while (value) { digits[count++] = (char)('0' + value % 10); value /= 10; }
    while (count) *out++ = digits[--count];
    return out;
}
static char *write_string(char *out, const char *text) { while (*text) *out++ = *text++; return out; }

static void write_log_line(const char *line, int length)
{
    SceUID file = sceIoOpen("ms0:/PSP/mhfu_boot.txt",
                            PSP_O_WRONLY | PSP_O_CREAT | PSP_O_APPEND, 0777);
    if (file >= 0) { sceIoWrite(file, line, length); sceIoClose(file); }
}
static void log_msg(const char *text)
{
    char line[160]; char *end = write_string(line, text);
    *end++ = '\n'; write_log_line(line, (int)(end - line));
}
static void log_kv(const char *text, unsigned value)
{
    char line[160]; char *end = write_string(line, text);
    end = write_decimal(end, value); *end++ = '\n'; write_log_line(line, (int)(end - line));
}
static void log_path(const char *text, const char *path)
{
    char line[320]; char *end = write_string(line, text);
    end = write_string(end, path); *end++ = '\n'; write_log_line(line, (int)(end - line));
}

static char g_path[256];

/* The framework's path: this plugin's directory (from argp) plus FRAMEWORK_NAME, as psplink does. */
static void build_path(SceSize args, void *argp)
{
    g_path[0] = 0;
    if (argp && args > 1) {
        const char *plugin_path = (const char *)argp;
        int index = 0, slash = -1;
        while (plugin_path[index] && index < 200) {
            g_path[index] = plugin_path[index];
            if (plugin_path[index] == '/') slash = index;
            index++;
        }
        g_path[index] = 0;
        if (slash >= 0) g_path[slash + 1] = 0;   /* dir + trailing slash */
        else g_path[0] = 0;
    }
    if (g_path[0] == 0) {
        const char *fallback = FALLBACK_PATH; int index = 0;
        while (fallback[index]) { g_path[index] = fallback[index]; index++; }
        g_path[index] = 0;
        return;
    }
    { unsigned dir_length = string_length(g_path); const char *name = FRAMEWORK_NAME; int index = 0;
      while (name[index] && dir_length + index < 255) { g_path[dir_length + index] = name[index]; index++; }
      g_path[dir_length + index] = 0; }
}

static int boot_thread(SceSize args, void *argp)
{
    build_path(args, argp);
    sceKernelDelayThread(BOOT_SETTLE_US);
    log_path("[boot] framework=", g_path);

    for (int second = 0;; second++) {   /* 1 s poll; the fallback load ends the wait */
        unsigned char screen = *(volatile unsigned char *)MHFU_SCREEN_STATE;
        int quiet = (screen == MHFU_WORLD_SCREEN_MENU || screen == MHFU_WORLD_SCREEN_TITLE);
        if (quiet || second >= LOAD_FALLBACK_S) {
            log_kv(quiet ? "[boot] quiet menu load, screen_state="
                         : "[boot] fallback load, screen_state=", screen);
            /* K1 cleared around the load so the path pointer passes the kernel's check */
            unsigned int k1 = pspSdkSetK1(0);
            SceUID module_id = sceKernelLoadModule(g_path, 0, NULL);
            if (module_id >= 0) {
                int start_status = sceKernelStartModule(module_id, args, argp, NULL, NULL);
                pspSdkSetK1(k1);
                log_kv("[boot] loadmodule OK modid=", (unsigned)module_id);
                log_kv("[boot] startmodule rc=", (unsigned)start_status);
                log_msg("[boot] framework loaded — done");
                return 0;
            }
            pspSdkSetK1(k1);
            log_kv("[boot] loadmodule FAILED rc=", (unsigned)module_id);
            return 0;   /* a load failure does not heal, so no retry */
        }
        if ((second % 5) == 0) log_kv("[boot] waiting for menu, screen_state=", screen);
        sceKernelDelayThread(1000 * 1000);
    }
}

int module_start(SceSize args, void *argp)
{
    SceUID thread = sceKernelCreateThread("mhfu_boot", boot_thread, 0x18, 0x2000, 0, NULL);
    if (thread >= 0) sceKernelStartThread(thread, args, argp);
    return 0;
}

int module_stop(SceSize args, void *argp) { (void)args; (void)argp; return 0; }
/* declared noreturn; this plugin never exits */
void _exit(int status) { (void)status; for (;;) sceKernelDelayThread(1000000); }
