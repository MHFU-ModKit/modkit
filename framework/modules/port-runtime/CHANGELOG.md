# Changelog

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/port-runtime-v0.1.0...port-runtime-v0.2.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **mhfu-port:** a schema 1 port file, hold_max, min_gap and a pair move's after are refused when the file is read.
* **port-runtime:** mhfu_port no longer has play, act_set, pin, unpin, hold_pin and native_status.
* **mhfu-port:** a port file with `replace` no longer loads; install with `--replace`.
* **mhfu-port,port-runtime:** `<name>_hit.lua` has a new layout and needs `mhfu.api_version` 24; rebuild every port. A port on the Tigrex leaves the Tigrex as it is; remove a `mods/brain_row_75.lua` an earlier build left on the stick. FRAMEWORK_BUDGET goes from 452884 to 452948 (mhfu.addr.RESERVED_BYTES).
* **framework:** mhfu.inject_served and mhfu_inject_served take the path too.
* **mhfu:** `mhfu inject` loses --relocate, --orig and --data; mhfu.inject loses ORIG, orig_filename, relocate_filename and write_relocate_bytes, and the orig argument of write_inject_bytes; Port.fid and Port.orig are removed.
* **framework:** mhfu.inject_relocate, inject_now and inject_locate are removed, port.define takes neither orig nor fid, and mhfu_port needs api_version 21.
* **framework,monster-ai,port-runtime,mhfu:** `mhfu.MoveLunge.sight` can be `"ahead"`, and `near` of a walk that `keeps` its way counts on top of what was left of it.
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** `Move.sides` is `ways`; `mhfu_em_combo` and `mhfu_em_chain` take an `mhfu_em_then_t`; the layouts of `EM_OWN` and `EM_COMBO` change; the check `ANIMATED_COUNT` is `ROOTS`; `mhfu_port.lua` needs `mhfu.api_version` 14.
* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** `Steer.aim_out`, `moves.IDS` and `p3motion.Lunge` are gone (`steering.LungePath`); `settles` is a number, `along` a name and `blend` signed; `moves.picks` gives `Move`s and `motion.heights` is `motion.places`; combos are entered as main 17; `mhfu_em_move`, `mhfu_em_combo` and `mhfu_em_chain` take new arguments and MOVE, STEER_SPEC, STEER_STATE and EM_OWN have new fields.

### Features

* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** a port's moves go, turn and hit as the donor's ([9e08be6](https://github.com/MHFU-ModKit/modkit/commit/9e08be6de804b6348acef746a4418422738392d6))
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** a port turns, walks and picks its next move as the donor ([e8eb312](https://github.com/MHFU-ModKit/modkit/commit/e8eb312acc5f992b5621459f42fb832e4171394f))
* **framework,monster-ai,port-runtime,mhfu:** a lunge along the monster's own facing ([09b7883](https://github.com/MHFU-ModKit/modkit/commit/09b7883252bfc6d1c96ddbd162fe8893d29f4822))
* **framework,monster-ai,port-runtime,mhfu:** a port's neck turns toward its target ([4bb587c](https://github.com/MHFU-ModKit/modkit/commit/4bb587c1dd1a96a8a9b83c2b88845466dd93bfe3))
* **framework,port-runtime:** the lua api is at version 12 ([ee25175](https://github.com/MHFU-ModKit/modkit/commit/ee251759fa98d3b613e1cefdf068e4790ad465fb))
* **framework:** a port's file is served when the game loads it ([637f0e5](https://github.com/MHFU-ModKit/modkit/commit/637f0e56a75abab49a6273f3e9b7d5bdedc06960))
* **mhfu-port,port-runtime,framework:** Espinas hits with his own attacks ([8986bb2](https://github.com/MHFU-ModKit/modkit/commit/8986bb2e1ce940681f2d74cab80955b3b65665f7))
* **mhfu-port,port-runtime:** a port runs on its own number ([3793a59](https://github.com/MHFU-ModKit/modkit/commit/3793a5962255c60525d865a6bb095c2d0b7bc295))
* **mhfu-port:** a port's projectiles fly and hit as the donor's ([4d06a72](https://github.com/MHFU-ModKit/modkit/commit/4d06a7279f28c5563b75d796a8f2661c03437932))
* **mhfu-port:** own projectiles curve, glide and splash as the donor's do ([3ceea39](https://github.com/MHFU-ModKit/modkit/commit/3ceea3946557bfa20864dd0d3a9a33ae64290ab6))
* **mhfu-port:** own projectiles strike the ground, in patterns, and shake it ([a1860b5](https://github.com/MHFU-ModKit/modkit/commit/a1860b5078114aa7d21e7de7e46e822718c3a853))
* **mhfu-port:** own projectiles swing, hover, fade and splash ([3a59a60](https://github.com/MHFU-ModKit/modkit/commit/3a59a602ee4975cfd6e30961dcb0c532e053bdc4))
* **mhfu-port:** projectile kinds of a port's own that fly and hit as the donor's ([0e23551](https://github.com/MHFU-ModKit/modkit/commit/0e23551c51c9faee77a10ad0a01076cdd7b234df))
* **mhfu-port:** projectiles fly as meshes of the donor ([6dba820](https://github.com/MHFU-ModKit/modkit/commit/6dba820f46d1e677e15b802b9f837adc2eb7245e))
* **mhfu-port:** projectiles fly as meshes of the donor ([1bdb446](https://github.com/MHFU-ModKit/modkit/commit/1bdb44690a979e6cf3f356fcf38c056b5d4ca318))
* **mhfu-port:** who a port replaces is chosen at the install ([29d4e2c](https://github.com/MHFU-ModKit/modkit/commit/29d4e2c965665dcbc7c4075503e8a6ded7c1384a))
* **mhfu,mhfu-port,port-runtime:** a port brings the action rows its host lacks ([f4ce255](https://github.com/MHFU-ModKit/modkit/commit/f4ce255f29e8dd5496067fe29a7ce7cbf85dc401))
* **mhfu:** a placed file is one file the framework serves ([495359b](https://github.com/MHFU-ModKit/modkit/commit/495359b6e5f36947a76823c4a8be191811392629))
* **monster-ai,port-runtime,mhfu-port:** a port without a tail tip is never cut ([ec953f2](https://github.com/MHFU-ModKit/modkit/commit/ec953f25d670a5d60135b4ef14aeec8d8e64f0bf))
* **monster-ai:** own moves fire projectiles and light the mouth's flame ([af37007](https://github.com/MHFU-ModKit/modkit/commit/af37007508f6d21f7cca3cd9cfe5f96be7de7811))
* **monster-ai:** own moves fire projectiles; Espinas' fire moves ([861cfd0](https://github.com/MHFU-ModKit/modkit/commit/861cfd04f90857dc26b60e3cdff64351e2e7994a))
* **monster-ai:** own projectiles strike the ground, in patterns, eight kinds a quest ([5c0b643](https://github.com/MHFU-ModKit/modkit/commit/5c0b64389d959cd4fb63749b549141013a827b90))
* **port-runtime:** a port's hit tables in a block of its own, and what rage changes ([e68524c](https://github.com/MHFU-ModKit/modkit/commit/e68524c964be67f82afe09f2778192d895d52b9d))


### Bug Fixes

* **framework,monster-ai,port-runtime:** names of three letters and a typed own move ([e5786ec](https://github.com/MHFU-ModKit/modkit/commit/e5786ece788c1864b367a9a1100c24021efe8b21))
* **framework:** a refused port does nothing to the native monster ([b7a9a13](https://github.com/MHFU-ModKit/modkit/commit/b7a9a1397106b6becf71f28e87b9b20ced6a45f0))
* **framework:** the plan and the served file hold where a review broke them ([77ae8d1](https://github.com/MHFU-ModKit/modkit/commit/77ae8d1602be137499e3543bbd691f7228ef28e8))
* **mhfu-port,port-runtime,studio:** a port's words and records hold still while it plays ([de8ec70](https://github.com/MHFU-ModKit/modkit/commit/de8ec70d8f072395d45aa317de66caf06a816358))
* **mhfu-port,port-runtime,studio:** a rebuilt brain reaches the running game ([e45d13f](https://github.com/MHFU-ModKit/modkit/commit/e45d13fe2cf95140222c327524622f706d3220f2))
* **mhfu-port,port-runtime:** a rebuilt hit block is safe to write over in a running game ([19b1e47](https://github.com/MHFU-ModKit/modkit/commit/19b1e4731da763238dba1ec1e597a0790b57c176))
* **mhfu-port,port-runtime:** write a hit block from its end, only what differs ([3224845](https://github.com/MHFU-ModKit/modkit/commit/32248451c1bb55f5ed627b2e7b9961cb808c52cb))
* **mhfu-port,studio:** the port's build writes its hit tables ([c6651da](https://github.com/MHFU-ModKit/modkit/commit/c6651da869502953bc8302ae09ab65eb2cbdf4cf))
* **mhfu-port:** a port with a number always carries its records and sets ([8882427](https://github.com/MHFU-ModKit/modkit/commit/8882427bad3f758d6265fe84bb2369ab44c40b61))
* **mhfu-port:** draw every own projectile kind, and burst on a hunter too ([db620ab](https://github.com/MHFU-ModKit/modkit/commit/db620ab9b67a9a52857137054db67af19099d3e1))
* **mhfu-port:** read the game's projectile tables only for a port with own kinds ([dd047b2](https://github.com/MHFU-ModKit/modkit/commit/dd047b24eaf121e51130bba18e9615da2702958c))
* **mhfu-port:** refuse a second mod of the port and say what a stand-in host does ([008f145](https://github.com/MHFU-ModKit/modkit/commit/008f1453cb63fc23102682c816f9858d45988a33))
* **port-runtime:** a port arms its seam again when it adopts a monster ([6024c4f](https://github.com/MHFU-ModKit/modkit/commit/6024c4f3f9ba0b20c4916b28d4ac139e71193201))
* **port-runtime:** a port's moves load before its hit tables ([e416e0a](https://github.com/MHFU-ModKit/modkit/commit/e416e0a61dd9596aa335a33f5c1dc95cbce3d5ea))
* **port-runtime:** a port's moves load before its hit tables ([1b6a25c](https://github.com/MHFU-ModKit/modkit/commit/1b6a25ca084fdc128496d0cb18d1c92cd423b00e))
* **port-runtime:** the block's room is asked for itself, not through its tables ([18f3595](https://github.com/MHFU-ModKit/modkit/commit/18f3595ee74afae1d88264c2d8833b88358b3c66))
* **port-runtime:** the hit tables load with the port, before its moves ([73b19e1](https://github.com/MHFU-ModKit/modkit/commit/73b19e1b964e776bcf9a6126c032133fcf21d349))
* **port-runtime:** the hit tables' block is typed ([5a4285f](https://github.com/MHFU-ModKit/modkit/commit/5a4285f3bcd543464f6cd4ca75ed3b1d01411678))


### Code Refactoring

* **mhfu-port:** refuse schema 1 and the keys that ended a pair move ([fc29910](https://github.com/MHFU-ModKit/modkit/commit/fc2991050b0e8a7a9eb79a785bb2e367a72a8d40))
* **port-runtime:** remove the old way to play a port's move ([fe8eb4b](https://github.com/MHFU-ModKit/modkit/commit/fe8eb4b46d5208425fca3638f2dbaa83414bc67f))
