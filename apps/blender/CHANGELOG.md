# Changelog

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/blender-v0.1.1...blender-v0.2.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **mhfu:** `mhfu inject` loses --relocate, --orig and --data; mhfu.inject loses ORIG, orig_filename, relocate_filename and write_relocate_bytes, and the orig argument of write_inject_bytes; Port.fid and Port.orig are removed.
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** `Move.sides` is `ways`; `mhfu_em_combo` and `mhfu_em_chain` take an `mhfu_em_then_t`; the layouts of `EM_OWN` and `EM_COMBO` change; the check `ANIMATED_COUNT` is `ROOTS`; `mhfu_port.lua` needs `mhfu.api_version` 14.
* **mhfu-port,studio,blender:** source.em_id is gone from the port manifest, with build.em_of, records.for_monster, records.em_for_model and the per-monster tables; records.for_moveset takes the skeleton, Model.from_path and from_bytes take no em id, and studio's --em-id is gone.

### Features

* **blender:** size channels are the bone's scale ([8f8a0f7](https://github.com/MHFU-ModKit/modkit/commit/8f8a0f78a1e453a3627a0bc66cc6ea383a8d5e8e))
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** a port turns, walks and picks its next move as the donor ([e8eb312](https://github.com/MHFU-ModKit/modkit/commit/e8eb312acc5f992b5621459f42fb832e4171394f))
* **mhfu-port,studio,blender:** the rig's bone names tell which bones a moveset drives ([4d2e9d1](https://github.com/MHFU-ModKit/modkit/commit/4d2e9d13d4a7057ea926e1fc4e5c9461ede3d9b7))
* **mhfu-port:** convert frontier monsters ([ca943ca](https://github.com/MHFU-ModKit/modkit/commit/ca943ca472e8045dec16ee068c6379eaf73034fc))
* **mhfu:** a placed file is one file the framework serves ([495359b](https://github.com/MHFU-ModKit/modkit/commit/495359b6e5f36947a76823c4a8be191811392629))
* **mhp-formats:** read frontier models and clips, name the size channels ([aea0d6d](https://github.com/MHFU-ModKit/modkit/commit/aea0d6ddf2983edc3c50c7100aaf26ff667c99e1))

## [0.1.1](https://github.com/MHFU-ModKit/modkit/compare/blender-v0.1.0...blender-v0.1.1) (2026-12-01)


### Bug Fixes

* **repo:** declare license-files for every module and test the wheel metadata ([e99700b](https://github.com/MHFU-ModKit/modkit/commit/e99700b55b7b4b138e4ea2ba28fddcbe87275e2c))
