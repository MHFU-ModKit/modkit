# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
# build/mhfu_framework.prx and build/mhfu_boot.prx: `make -C framework`. Needs docker, uv and make;
# the image has no Python, so the address tables are rendered here first.

IMAGE = pspdev/pspdev:v20260901@sha256:b22811072ea0721d7f6c666a5a279b6def2b0cd95892b819d9570f8ffc4452c0
GEN   = build/gen
ADDR  = ../packages/mhfu/src/mhfu/addresses
PRXS  = build/mhfu_framework.prx build/mhfu_boot.prx

# ceilings on PT_LOAD p_memsz in bytes; the image shares the user partition with the game, so
# growth is a reviewed edit of the number
FRAMEWORK_BUDGET = 448500
BOOT_BUDGET      = 4096

.PHONY: all clean tidy tidy-run

# the framework family (MODULE_DIRS, DECLARATIONS), from the registry
ifneq ($(MAKECMDGOALS),clean)
include $(GEN)/modules.mk
endif

# psp-prxgen copies EF_MIPS_ABI_EABI32 into the PRX, which old firmware rejects (0x800200D9)
all: $(GEN)/addresses.gen.h $(GEN)/addresses.gen.lua $(GEN)/addresses_table.gen.inc $(GEN)/lua_api.gen.h $(GEN)/prelude.lua \
     $(GEN)/hooks.gen.inc
	docker run --rm --platform linux/amd64 --user "$$(id -u):$$(id -g)" -v "$(CURDIR)":/work -w /work \
	    $(IMAGE) make -f Makefile.psp $(if $(findstring k,$(firstword -$(MAKEFLAGS))),-k)
	uv run python tools/patch_prx_eflags.py $(PRXS)
	uv run python tools/check_prx.py build/mhfu_framework.prx $(FRAMEWORK_BUDGET)
	uv run python tools/check_prx.py --kernel build/mhfu_boot.prx $(BOOT_BUDGET)

$(GEN)/addresses.gen.h: $(ADDR).toml $(ADDR).py
	@mkdir -p $(@D)
	uv run mhfu addresses c -o $@

$(GEN)/addresses.gen.lua: $(ADDR).toml $(ADDR).py
	@mkdir -p $(@D)
	uv run mhfu addresses lua -o $@

# what lua_host builds mhfu.addr from
$(GEN)/addresses_table.gen.inc: $(ADDR).toml $(ADDR).py
	@mkdir -p $(@D)
	uv run mhfu addresses c-table -o $@

# the module table (modules.gen.inc comes with it); a new file in a link group re-checks its names
$(GEN)/modules.mk: ../release-please-config.json ../.release-please-manifest.json tools/modules.py \
                   $(wildcard src/core mods/lua_host modules/*/src modules/*/lua)
	@mkdir -p $(@D)
	uv run python tools/modules.py -o $(GEN)

# the Lua API's registration table and prototypes (lua_api.gen.inc and host.gen.h come with the header)
$(GEN)/lua_api.gen.h: $(DECLARATIONS) lua/host.toml tools/lua_api.py \
		../packages/mhfu-sim/src/mhfu_sim/declarations.py ../packages/mhfu-sim/src/mhfu_sim/hostconfig.py
	uv run python tools/lua_api.py $(DECLARATIONS) --host lua/host.toml -o $(GEN)

# the hook table's rows (hooks.gen.h, their ids, comes with them)
$(GEN)/hooks.gen.inc: hooks.toml tools/hooks.py
	@mkdir -p $(@D)
	uv run python tools/hooks.py hooks.toml -o $(GEN)

# the prelude the PRX embeds, annotations blanked so line numbers in its errors still hold
$(GEN)/prelude.lua: lua/lib/_prelude.lua tools/lua_api.py ../packages/mhfu-sim/src/mhfu_sim/files.py
	uv run python tools/lua_api.py --prelude $< -o $(GEN)

# short names (.clang-tidy), parsed against the image's headers
SYSROOT  = build/sysroot
TIDY_C   = $(shell git ls-files '*.c' | grep -v '^third_party/')
TIDY_CXX = $(shell git ls-files '*.cpp' | grep -v -e '^third_party/' -e '/\?tests/')
TIDY_HOST = $(shell git ls-files '*.cpp' | grep '/\?tests/')
TIDY_LANG = -x c++ -std=gnu++17 -fno-exceptions -fno-rtti  # the tests' as conftest.py builds them
TIDY_SYS = --target=mipsel-unknown-elf -nostdinc -Iinclude -Isrc/core -I$(GEN) \
           -Ithird_party/tlsf -Ithird_party/lua \
           $(addprefix -I,$(addsuffix /include,$(MODULE_DIRS))) -Imods/lua_host \
           $(addprefix -isystem ,$(wildcard $(SYSROOT)/psp/include/c++/*) \
           $(wildcard $(SYSROOT)/psp/include/c++/*/psp) $(wildcard $(SYSROOT)/lib/gcc/psp/*/include) \
           $(SYSROOT)/psp/include $(SYSROOT)/psp/sdk/include)

tidy: $(GEN)/addresses.gen.h $(GEN)/addresses_table.gen.inc $(GEN)/lua_api.gen.h $(GEN)/hooks.gen.inc \
      $(SYSROOT)/.extracted
	$(MAKE) tidy-run  # again: TIDY_SYS globs the sysroot, which only exists now

tidy-run:
	$(if $(TIDY_CXX),uv run clang-tidy --quiet $(TIDY_CXX) -- $(TIDY_LANG) $(TIDY_SYS))
	$(if $(TIDY_HOST),uv run clang-tidy --quiet $(TIDY_HOST) -- $(TIDY_LANG) -DMHFU_HOST $(addprefix -I,$(sort $(dir $(TIDY_HOST)))) $(TIDY_SYS))
	$(if $(TIDY_C),uv run clang-tidy --quiet $(TIDY_C) -- -x c -std=gnu11 $(TIDY_SYS))

$(SYSROOT)/.extracted:
	@mkdir -p $(@D)
	docker run --rm --platform linux/amd64 $(IMAGE) sh -c \
	    'cd /usr/local/pspdev && tar -c psp/sdk/include psp/include lib/gcc/psp/*/include' | tar -C $(@D) -x
	touch $@

clean:
	rm -rf build
