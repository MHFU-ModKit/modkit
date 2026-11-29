/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Low-fps framebuffer capture streamed to ms0: or host0: (psplink usbhostfs) on a private
 * thread, so the game never waits on it; nothing is allocated until mhfu_capture_set(1). */
#include <pspkernel.h>
#include <pspdisplay.h>
#include <pspiofilemgr.h>
#include <pspusb.h>
#include <pspusbbus.h>
#include <stdint.h>
#include <string.h>

#include "internal.h"
#include "mhfu/log.h"

/* usbhostfs.prx only registers its USB driver; psplink's shell normally starts USB, so
 * capture does it for a host0: target. */
#define CAP_HOSTFS_DRIVER "USBHostFSDriver"   /* HOSTFSDRIVER_NAME */
#define CAP_HOSTFS_PID    0x1C9               /* HOSTFSDRIVER_PID  */

#define CAP_SCREEN_W 480
#define CAP_SCREEN_H 272
#define CAP_MAGIC    0x46505350u   /* 'P''S''P''F' little-endian */

/* --- config (changed only while inactive) --- */
static int  g_config_scale    = 2;                          /* 1=full,2=half,... */
static int  g_config_interval = 66;                         /* ms between grabs  */
static char g_config_path[160] = "host0:/cap/stream.bin";

/* --- live state --- */
static volatile int      g_run    = 0;   /* request: keep looping             */
static volatile int      g_active = 0;   /* thread is alive (start/stop guard) */
static SceUID            g_thread = -1;
static SceUID            g_buffer_uid = -1;
static uint8_t          *g_buffer    = 0;
static volatile uint32_t g_frames = 0;
static volatile uint32_t g_bytes  = 0;
static volatile int      g_last_error = 0;

/* One record per frame, back to back on one open fd, followed by len bytes of pixels in the
 * PSP format fmt (0 565, 1 5551, 2 4444, 3 8888). */
typedef struct {
    uint32_t magic;
    uint32_t frame;
    uint16_t width, height;
    uint16_t fmt, bpp;
    uint32_t len;
} cap_rec_t;

static int g_usb_up = 0;

/* host0: needs the USB link; any other path is a plain file write. */
static int path_is_host(const char *path)
{
    return (path[0] == 'h' && path[1] == 'o' && path[2] == 's' && path[3] == 't');
}

/* mkdir the directory portion of a path (one level; parent must exist). */
static void mkdir_parent(const char *path)
{
    char folder[160];
    int length = 0, last = -1;
    while (path[length] && length < (int)sizeof(folder) - 1) { folder[length] = path[length]; if (path[length] == '/') last = length; length++; }
    if (last > 0) { folder[last] = 0; sceIoMkdir(folder, 0777); }
}

/* Bring the usbhostfs link up the way psplink's start_usbhost does; the host0: open is the
 * real test. */
static void cap_usb_up(void)
{
    if (g_usb_up) return;
    /* deactivate any earlier USB function first so the host re-enumerates the device */
    sceUsbDeactivate(CAP_HOSTFS_PID);
    int bus_status = sceUsbStart(PSP_USBBUS_DRIVERNAME, 0, 0);
    int host_status = sceUsbStart(CAP_HOSTFS_DRIVER, 0, 0);
    int activate_status = sceUsbActivate(CAP_HOSTFS_PID);
    mhfu_log("[capture] usb up: bus=0x%08X host=0x%08X activate=0x%08X", bus_status, host_status, activate_status);
    g_usb_up = 1;
}

static void cap_usb_down(void)
{
    if (!g_usb_up) return;
    sceUsbDeactivate(CAP_HOSTFS_PID);
    sceUsbStop(CAP_HOSTFS_DRIVER, 0, 0);
    sceUsbStop(PSP_USBBUS_DRIVERNAME, 0, 0);
    g_usb_up = 0;
}

/* Grab one frame, downscale, write a record. Returns 0, or <0 on a grab or write error. */
static int grab_and_write(SceUID file)
{
    void *top = 0;
    int   buffer_width = 0, pixel_format = 0;
    if (sceDisplayGetFrameBuf(&top, &buffer_width, &pixel_format, PSP_DISPLAY_SETBUF_IMMEDIATE) < 0)
        return -1;
    if (!top || buffer_width <= 0) return -1;

    int bpp = (pixel_format == PSP_DISPLAY_PIXEL_FORMAT_8888) ? 4 : 2;
    int step   = g_config_scale; if (step < 1) step = 1; if (step > 4) step = 4;
    int out_width  = CAP_SCREEN_W / step;
    int out_height  = CAP_SCREEN_H / step;

    /* read through the uncached mirror: the GE writes the framebuffer behind the cache */
    uintptr_t base = ((uintptr_t)top) | 0x40000000u;
    uint8_t  *dst  = g_buffer;

    if (bpp == 2) {
        const volatile uint16_t *src = (const volatile uint16_t *)base;
        uint16_t *cursor = (uint16_t *)dst;
        for (int y = 0; y < out_height; y++) {
            const volatile uint16_t *row = src + (size_t)(y * step) * buffer_width;
            for (int x = 0; x < out_width; x++) *cursor++ = row[x * step];
        }
    } else {
        const volatile uint32_t *src = (const volatile uint32_t *)base;
        uint32_t *cursor = (uint32_t *)dst;
        for (int y = 0; y < out_height; y++) {
            const volatile uint32_t *row = src + (size_t)(y * step) * buffer_width;
            for (int x = 0; x < out_width; x++) *cursor++ = row[x * step];
        }
    }

    cap_rec_t rec;
    rec.magic = CAP_MAGIC;
    rec.frame = g_frames;
    rec.width = (uint16_t)out_width; rec.height = (uint16_t)out_height;
    rec.fmt = (uint16_t)pixel_format; rec.bpp = (uint16_t)bpp;
    rec.len = (uint32_t)(out_width * out_height * bpp);

    if (sceIoWrite(file, &rec, sizeof(rec)) != (int)sizeof(rec)) return -2;
    if (sceIoWrite(file, dst, (int)rec.len) != (int)rec.len)     return -3;

    g_frames++;
    g_bytes += sizeof(rec) + rec.len;
    return 0;
}

/* The whole capture lifecycle runs here, so a host0: open that blocks stalls only this
 * thread and a stop never frees a buffer still being written. */
static int cap_thread(SceSize args, void *argp)
{
    (void)args; (void)argp;
    g_active = 1;

    int step  = g_config_scale; if (step < 1) step = 1; if (step > 4) step = 4;
    int out_width = CAP_SCREEN_W / step, out_height = CAP_SCREEN_H / step;
    unsigned need = (unsigned)(out_width * out_height * 4) + 64;   /* worst case 4 bpp */

    g_buffer_uid = sceKernelAllocPartitionMemory(
        PSP_MEMORY_PARTITION_USER, "mhfu_capbuf", PSP_SMEM_Low, need, 0);
    if (g_buffer_uid < 0) {
        mhfu_log("[capture] buf alloc FAILED rc=0x%08X (%uKB)", g_buffer_uid, need / 1024);
        g_last_error = g_buffer_uid; g_buffer_uid = -1;
        goto done;
    }
    g_buffer = (uint8_t *)sceKernelGetBlockHeadAddr(g_buffer_uid);

    if (path_is_host(g_config_path))
        cap_usb_up();

    mkdir_parent(g_config_path);
    {
        SceUID file = sceIoOpen(g_config_path,
                              PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0777);
        if (file < 0) {
            mhfu_log("[capture] open %s FAILED rc=0x%08X — is the Mac host (usbhostfs_pc) running?",
                     g_config_path, file);
            g_last_error = file;
            goto done_free;
        }
        mhfu_log("[capture] streaming -> %s  scale=%d (%dx%d) ~%dms/frame",
                 g_config_path, step, out_width, out_height, g_config_interval);

        while (g_run) {
            sceDisplayWaitVblankStart();      /* less tearing */
            int status = grab_and_write(file);
            if (status < 0) {
                mhfu_log("[capture] grab/write err rc=%d, stopping (frames=%u)", status, (unsigned)g_frames);
                g_last_error = status;
                break;
            }
            int delay_millis = g_config_interval - 16;     /* the vblank wait cost about a frame */
            if (delay_millis > 0) sceKernelDelayThread(delay_millis * 1000);
        }
        sceIoClose(file);
        mhfu_log("[capture] stopped — %u frames, %uKB", (unsigned)g_frames, (unsigned)(g_bytes / 1024));
    }

done_free:
    if (g_buffer_uid >= 0) { sceKernelFreePartitionMemory(g_buffer_uid); g_buffer_uid = -1; g_buffer = 0; }
done:
    cap_usb_down();   /* so XMB USB mass storage works again */
    g_active = 0;
    g_thread = -1;
    g_run    = 0;
    sceKernelExitDeleteThread(0);   /* frees the UID; a plain return leaves it dormant */
    return 0;
}

/* ---- internal.h API ---- */

extern "C" void mhfu_capture_configure(int scale, int interval_ms, const char *path)
{
    if (g_active) return;
    if (scale >= 1 && scale <= 4) g_config_scale = scale;
    if (interval_ms >= 10)        g_config_interval = interval_ms;
    if (path && path[0]) {
        unsigned length = 0; while (path[length] && length < sizeof(g_config_path) - 1) { g_config_path[length] = path[length]; length++; }
        g_config_path[length] = 0;
    }
}

extern "C" int mhfu_capture_set(int enable)
{
    if (enable) {
        if (g_active || g_thread >= 0) return 1;   /* already running */
        g_frames = 0; g_bytes = 0; g_last_error = 0;
        g_run = 1;
        SceUID thread = sceKernelCreateThread("mhfu_capture",
                                          (SceKernelThreadEntry)cap_thread,
                                          0x20 /* below the Lua worker's 0x18 */,
                                          0x8000, PSP_THREAD_ATTR_USER, 0);
        if (thread < 0) {
            mhfu_log("[capture] CreateThread FAILED rc=0x%08X", thread);
            g_run = 0; g_last_error = thread; return 0;
        }
        g_thread = thread;
        sceKernelStartThread(thread, 0, 0);
        return 1;
    }
    /* stop: the thread closes its file and frees its buffer on its next loop check */
    g_run = 0;
    return 0;
}

extern "C" int mhfu_capture_status(int *frames, int *kilobytes, int *err)
{
    if (frames) *frames = (int)g_frames;
    if (kilobytes)     *kilobytes     = (int)(g_bytes / 1024);
    if (err)    *err    = g_last_error;
    return g_active;
}
