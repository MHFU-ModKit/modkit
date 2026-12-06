# Changelog

## [0.3.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-v0.2.0...mhfu-v0.3.0) (2026-12-06)


### ⚠ BREAKING CHANGES

* **mhfu:** a scenario result of version 1 is refused; Result gains series_sha256 and RESULT_VERSION is 2.

### Features

* **framework,mhfu:** the status block carries the Lua slab's bytes in use ([7740a66](https://github.com/MHFU-ModKit/modkit/commit/7740a669b03910a32e482e4795e02eaa5289ee86))
* **framework:** count move ends by reason ([b86a5d8](https://github.com/MHFU-ModKit/modkit/commit/b86a5d8cfff6dfd6fbc955d9c4ee7aed22a7d243))
* **framework:** FW_STATUS heartbeats and counters ([e35c6bf](https://github.com/MHFU-ModKit/modkit/commit/e35c6bfd3e7a602bf90a229bb481023e1847d32d))
* **framework:** FW_STATUS heartbeats and counters ([362565e](https://github.com/MHFU-ModKit/modkit/commit/362565ef6279f1655020718ac0f5c83a6dfd5a1b))
* **framework:** hooks.toml drives every hook install ([99e4188](https://github.com/MHFU-ModKit/modkit/commit/99e418897160ff77984b57811e3713b723a5abe7))
* **mhfu-live:** live instruments for port ratings ([30fff73](https://github.com/MHFU-ModKit/modkit/commit/30fff7314de69c96bebcf52d982d0f938b0589a1))
* **mhfu-live:** mhfu scenario run ([227900a](https://github.com/MHFU-ModKit/modkit/commit/227900a3e8ab7bd5ce2f45dbe7caa401ebf65090))
* **mhfu-live:** scenario suites smoke and full ([0bbe040](https://github.com/MHFU-ModKit/modkit/commit/0bbe04065843dfd99f3afba1323f934b5bfea1d3))
* **mhfu-live:** time control ([c5e6132](https://github.com/MHFU-ModKit/modkit/commit/c5e6132b94dbc82393468fbbe43f63ca07c2efeb))
* **mhfu-sim:** scenario files in the simulator ([49ee2e2](https://github.com/MHFU-ModKit/modkit/commit/49ee2e2f2c6bb4a751c6fa2d56c3abfe069bd4b1))
* **mhfu,framework:** MOVE_STATE.END_COUNTS, one count per end reason ([3d25a8f](https://github.com/MHFU-ModKit/modkit/commit/3d25a8f5376d00671d955f3381a1166cd72dd030))
* **mhfu,framework:** MOVE_STATE.END_COUNTS, one count per end reason ([38db528](https://github.com/MHFU-ModKit/modkit/commit/38db528a37aa202f75d5f317bac8da0bb3496b7d))
* **mhfu,mhfu-live,mhfu-sim:** series hash, rewrite_mod and push_brain steps ([a64eb9a](https://github.com/MHFU-ModKit/modkit/commit/a64eb9af135eeba089499bf2e346b737cdb3840a))
* **mhfu,mhfu-live:** build.port_assets stages a port with its runtime and no rider ([7451d6c](https://github.com/MHFU-ModKit/modkit/commit/7451d6c142a7336e11a2a1ab7be3cf5d2bf48464))
* **mhfu,mhfu-live:** clearance, clip and sever views ([0039f2f](https://github.com/MHFU-ModKit/modkit/commit/0039f2fd378b852c54e3ea477a12f386cc83aae9))
* **mhfu,mhfu-live:** start.point takes the hunter to a point of the map before the start is cached ([94f4003](https://github.com/MHFU-ModKit/modkit/commit/94f400307cbc59e27d8fcd73c2ff36729a2a9586))
* **mhfu,mhfu-port,mhfu-live:** port facts from inject --report, built ports cached ([35e0078](https://github.com/MHFU-ModKit/modkit/commit/35e007805e00546b6c9d70ce0f16edcdf2fff4e3))
* **mhfu:** frame seam and RNG state addresses ([961661d](https://github.com/MHFU-ModKit/modkit/commit/961661d63d0e5e5794ce6b754eff2324a44b0e08))
* **mhfu:** one resolver for the debugger port ([5416296](https://github.com/MHFU-ModKit/modkit/commit/541629643d5e20cf4522ea519cc2ba9c5cb9b53c))
* **mhfu:** result version 2 carries series_sha256 ([6849f8d](https://github.com/MHFU-ModKit/modkit/commit/6849f8db3b44bbf3b8032668fdcd8516510b1bb4))
* **mhfu:** scenario files, their checks and results ([6a1c1e6](https://github.com/MHFU-ModKit/modkit/commit/6a1c1e69484422f6b64616e83f2bf0b2c7b74496))
* **mhfu:** scenario files, their checks and results ([a99b70c](https://github.com/MHFU-ModKit/modkit/commit/a99b70c7258e826f230ce6b3eafa52db00155af6))
* **mhfu:** scenario series, census and port monsters ([e61700d](https://github.com/MHFU-ModKit/modkit/commit/e61700d692941cde64624355c592e61227bb75fe))
* **mhfu:** sim_problems, why tier A cannot run a scenario ([83f224b](https://github.com/MHFU-ModKit/modkit/commit/83f224b44b181ed41e2021d81c3bb681d5bb2476))
* **mhfu:** Step.times and Scenario.timeline ([0e58d9f](https://github.com/MHFU-ModKit/modkit/commit/0e58d9fdc74050c168b52751575de80d26236c58))
* **mhfu:** the codec takes fixed tuples, unstored fields, per-format hooks and keyed() ([983cec4](https://github.com/MHFU-ModKit/modkit/commit/983cec4083c5c2b961d3dbfc704fb735375d49d1))
* **mhfu:** the framework status block's layout and view ([2a51568](https://github.com/MHFU-ModKit/modkit/commit/2a5156814b9eee3e063ecc9fbe99ef84a3d3dff6))
* **mhfu:** the framework status block's layout and view ([a1752fb](https://github.com/MHFU-ModKit/modkit/commit/a1752fb981df823fb00ba67a94824348817c212b))
* **mhfu:** verdict.count_log ([e232239](https://github.com/MHFU-ModKit/modkit/commit/e232239d4142e3788eb101380e9729a8b23246ae))
* **studio:** donor and port contact sheets ([6a2b32c](https://github.com/MHFU-ModKit/modkit/commit/6a2b32cf76165e4a3653395150c1e4b2381ea638))
* **ui-driver:** drive the studio offscreen over a socket ([63a2702](https://github.com/MHFU-ModKit/modkit/commit/63a27023787a15c352f1520dd4a7dff9ec24550e))
* **ui-driver:** UX task files, their runner and report ([969cbaa](https://github.com/MHFU-ModKit/modkit/commit/969cbaa34711629dc5b134882bbd449d3a1e06fe))


### Bug Fixes

* **mhfu,mhfu-live:** a lockstep run sets up with the CPU stopped on its state loaded again ([c93a9fc](https://github.com/MHFU-ModKit/modkit/commit/c93a9fc37b11fe4a178c74f2468e085d07a48b11))
* **mhfu,mhfu-live:** the clip tuple is BigMonster.clip_player, Entity.clip stays the pointer ([06acf5d](https://github.com/MHFU-ModKit/modkit/commit/06acf5df83af4b609bd08fc09932b5899ea2a359))
* **mhfu:** a decoded srl is a known shift ([e8b320e](https://github.com/MHFU-ModKit/modkit/commit/e8b320e25527da0c6daa6e0184788c2c167a31f4))
* **mhfu:** a decoded srl is a known shift ([71e20ae](https://github.com/MHFU-ModKit/modkit/commit/71e20ae59e78698b14af4fa2abf433e74ec7eb28))
* **mhfu:** a union error names a generic member whole ([74f15a6](https://github.com/MHFU-ModKit/modkit/commit/74f15a6f35e47ccc04f4a23a643c594cc859edd2))
* **mhfu:** Build.port_assets goes last, so no positional parameter moves ([c0e0ff1](https://github.com/MHFU-ModKit/modkit/commit/c0e0ff1cfefddbb51e2fee587fc2f0d37f4dd680))
* **mhfu:** clearance is None over no floor ([3f92b3d](https://github.com/MHFU-ModKit/modkit/commit/3f92b3da10d8946a28e095958f5e95563d084f86))
* **mhfu:** clearance leaves out the tail tip's chain ([fd47d71](https://github.com/MHFU-ModKit/modkit/commit/fd47d7141eff862f4e832197ff9cfcd541fdc8ed))
* **mhfu:** codec.decode and codec.encode stay functions ([ea8e1d7](https://github.com/MHFU-ModKit/modkit/commit/ea8e1d76a38113c2de7687833b25ebc0cddb9616))
* **mhfu:** series_sha256 after version, no moved parameter ([c623a05](https://github.com/MHFU-ModKit/modkit/commit/c623a057616cdbcefe86d9c4ec4edeb521d28a42))


### Documentation

* **framework:** hooks.gen in the build outputs; CAM rows name no removed hook ([07e00d7](https://github.com/MHFU-ModKit/modkit/commit/07e00d7f25baef219133c52caa6cc58729af3b4c))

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
