# Changelog

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-v0.1.0...mhfu-v0.2.0) (2026-12-01)


### ⚠ BREAKING CHANGES

* **mhfu:** names left out of a submodule's __all__ are private; modkit-ci api lists them.
* **mhfu:** mhfu.hitbox.MAX_OFFSET, MAX_BONE, MAX_ROW, MAX_PART -> mhfu.hitzone's.
* **mhfu:** mhfu.em.script -> mhfu_ai_script, mhfu.cli.script -> mhfu_ai_script.cli, mhfu.live -> mhfu_live, mhfu.cli.{brain,clips,events,hits,live,moves,observe,quest,rig,shell} -> mhfu_live.cli.*. The mhfu command keeps every subcommand while mhfu-ai-script and mhfu-live are installed.
* **mhfu:** mhfu.addresses.main and python -m mhfu.addresses -> mhfu addresses c|lua|c-table.
* **mhfu:** mhfu.em.script.inject.{Container,ContainerError,Head,Item,Kind,Span,MAGIC, VERSION,HEAD,IMAGE_OFF,container} -> mhfu.em.script.container.*, mhfu.em.script.inject.{GUARD,PUSH_SIZE,TIMEOUT,NEEDS_64,SCAN,Monster,Status,around,plan, plan_restore,push,pushed,restore,status} -> mhfu.live.script_push.*, mhfu.live.moves.Lunge -> mhfu.steering.Lunge, mhfu.live.observe.{Frame,Leg,legs,write_frames,read_frames,FRAME_FIELDS} -> mhfu.monster_frames.*, mhfu.live.rig.{teleport,floor,OffFloor,Vec3} -> mhfu.live.teleport.*, mhfu.live.shell.{CommandError,Monster,Poller,integer,table,vec,SCENES,FREEZE_BITS} -> mhfu.live.shell_base.*, mhfu.cli.intel.species -> mhfu.cli.arguments.species, mhfu.live.clips.{CHECKOUT,LUA,BRIDGE_LUA,RUNTIME_LUA,PRX} -> mhfu.checkout.{root,cli_bridge, port_runtime,framework_prx}. The mhfu command now takes its subcommands from the mhfu.commands entry points.
* **mhfu:** public attributes renamed to descriptive ones; file keys are unchanged.
* **mhfu:** public names and parameters renamed to descriptive ones; keyword callers use the new names.

### Bug Fixes

* **repo:** declare license-files for every module and test the wheel metadata ([e99700b](https://github.com/MHFU-ModKit/modkit/commit/e99700b55b7b4b138e4ea2ba28fddcbe87275e2c))


### Documentation

* **mhfu:** README at the module template ([66b1aa7](https://github.com/MHFU-ModKit/modkit/commit/66b1aa7d519a8fb1df8b518611d4b1d491aec12e))


### Code Refactoring

* **mhfu:** AI scripts and live driving moved to mhfu-ai-script and mhfu-live ([33281f0](https://github.com/MHFU-ModKit/modkit/commit/33281f0f2af79cb7f8bccf96f6d81a944a13526b))
* **mhfu:** descriptive attribute names ([a7d58ec](https://github.com/MHFU-ModKit/modkit/commit/a7d58ecbe0398c800f9e7db37ae9464e2d9ab241))
* **mhfu:** descriptive names ([3dde78a](https://github.com/MHFU-ModKit/modkit/commit/3dde78a0e40c800476beb269db1c8a55615401c8))
* **mhfu:** each submodule declares __all__ ([1af4cc8](https://github.com/MHFU-ModKit/modkit/commit/1af4cc86c3fdeecad38e299d022ab24131c5a7fe))
* **mhfu:** hitbox's copies of hitzone's bounds are gone ([2714714](https://github.com/MHFU-ModKit/modkit/commit/27147149e55097fbe9e27e9b89cd73acfa9585ee))
* **mhfu:** old inject, Lunge, frame, teleport, shell and species paths are gone ([f7f0f4d](https://github.com/MHFU-ModKit/modkit/commit/f7f0f4d10d83df204947cab71838925bfcc43bc4))
* **mhfu:** python -m mhfu.addresses is gone ([d739a6b](https://github.com/MHFU-ModKit/modkit/commit/d739a6b59f685016bb56551e3b227aa959ad6872))
