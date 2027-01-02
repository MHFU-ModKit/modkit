# Changelog

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/framework-v0.1.2...framework-v0.2.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **mhfu-port:** a schema 1 port file, hold_max, min_gap and a pair move's after are refused when the file is read.
* **port-runtime:** mhfu_port no longer has play, act_set, pin, unpin, hold_pin and native_status.
* **mhfu-port,port-runtime:** `<name>_hit.lua` has a new layout and needs `mhfu.api_version` 24; rebuild every port. A port on the Tigrex leaves the Tigrex as it is; remove a `mods/brain_row_75.lua` an earlier build left on the stick. FRAMEWORK_BUDGET goes from 452884 to 452948 (mhfu.addr.RESERVED_BYTES).
* **framework:** mhfu.inject_served and mhfu_inject_served take the path too.
* **framework:** the addresses VOLATILE_LOCK and VOLATILE_UNLOCK are removed.
* **mhfu:** `mhfu inject` loses --relocate, --orig and --data; mhfu.inject loses ORIG, orig_filename, relocate_filename and write_relocate_bytes, and the orig argument of write_inject_bytes; Port.fid and Port.orig are removed.
* **framework:** the joint_fix hook row and the addresses JOINT_BUILDER_HOOK and JOINT_BUILDER_RESUME are removed.
* **framework:** mhfu.inject_relocate, inject_now and inject_locate are removed, port.define takes neither orig nor fid, and mhfu_port needs api_version 21.
* **framework,monster-ai,mhfu-sim:** the Lua functions mhfu.node_clone, node_of, node_linked, node_relink, node_sync, node_detach, clone_combat, clones_set, combat_swap, combat_nodes, combat_register_all, resolve_attack, bone_pos, spawn_effect, action_ptr_for, capture, capture_status, move_react, on_bigmonster_slot_picked, on_bigmonster_action_input, on_bigmonster_action_decided, entity_set_ai_state, entity_set_engaged and entity_force_aggro are gone, with the classes mhfu.PickCtx and mhfu.SlotCtx. In C, mhfu_on_bigmonster_slot_picked, mhfu_on_bigmonster_action_input, mhfu_on_bigmonster_action_decided, mhfu_on_bigmonster_ai_step, mhfu_ai_action_ptr_for, mhfu_entity_node, mhfu_entity_node_clone, mhfu_entity_node_linked, mhfu_entity_node_relink, mhfu_entity_node_sync, mhfu_entity_node_detach, mhfu_entity_set_ai_state, mhfu_entity_set_engaged, mhfu_entity_force_aggro, mhfu_move_react and MHFU_REACT_FLINCH are gone. FW_EVENT is renumbered and FW_LAYOUT is 3; api_version is 20. mhfu-sim's hostconfig.Entity keeps only engaged_threshold.
* **framework,monster-ai,port-runtime,mhfu:** `mhfu.MoveLunge.sight` can be `"ahead"`, and `near` of a walk that `keeps` its way counts on top of what was left of it.
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** `Move.sides` is `ways`; `mhfu_em_combo` and `mhfu_em_chain` take an `mhfu_em_then_t`; the layouts of `EM_OWN` and `EM_COMBO` change; the check `ANIMATED_COUNT` is `ROOTS`; `mhfu_port.lua` needs `mhfu.api_version` 14.
* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** `Steer.aim_out`, `moves.IDS` and `p3motion.Lunge` are gone (`steering.LungePath`); `settles` is a number, `along` a name and `blend` signed; `moves.picks` gives `Move`s and `motion.heights` is `motion.places`; combos are entered as main 17; `mhfu_em_move`, `mhfu_em_combo` and `mhfu_em_chain` take new arguments and MOVE, STEER_SPEC, STEER_STATE and EM_OWN have new fields.

### Features

* **framework,mhfu,mhfu-sim:** a mod reserves memory the game may point into ([d9daa47](https://github.com/MHFU-ModKit/modkit/commit/d9daa47c2636cf2fafc9bbc6936514ca8a6352e7))
* **framework,monster-ai,mhfu:** the charge picks the damage grid ([fb2cc68](https://github.com/MHFU-ModKit/modkit/commit/fb2cc685c4d988e65252f31987f9ad87688bcca5))
* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** a port's moves go, turn and hit as the donor's ([9e08be6](https://github.com/MHFU-ModKit/modkit/commit/9e08be6de804b6348acef746a4418422738392d6))
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** a port turns, walks and picks its next move as the donor ([e8eb312](https://github.com/MHFU-ModKit/modkit/commit/e8eb312acc5f992b5621459f42fb832e4171394f))
* **framework,monster-ai,port-runtime,mhfu:** a lunge along the monster's own facing ([09b7883](https://github.com/MHFU-ModKit/modkit/commit/09b7883252bfc6d1c96ddbd162fe8893d29f4822))
* **framework,monster-ai,port-runtime,mhfu:** a port's neck turns toward its target ([4bb587c](https://github.com/MHFU-ModKit/modkit/commit/4bb587c1dd1a96a8a9b83c2b88845466dd93bfe3))
* **framework,port-runtime:** the lua api is at version 12 ([ee25175](https://github.com/MHFU-ModKit/modkit/commit/ee251759fa98d3b613e1cefdf068e4790ad465fb))
* **framework:** a brain for a row named at run time ([ceb4e13](https://github.com/MHFU-ModKit/modkit/commit/ceb4e133c51e131a22aab7fda772fef78618a3e2))
* **framework:** a claimed number has a vtable of its own and the latch ([37576b2](https://github.com/MHFU-ModKit/modkit/commit/37576b28b18bc1683f8f5578bfc74ea58c980146))
* **framework:** a port's file is served when the game loads it ([637f0e5](https://github.com/MHFU-ModKit/modkit/commit/637f0e56a75abab49a6273f3e9b7d5bdedc06960))
* **framework:** an aim turns the angle to the target across a window ([baff51c](https://github.com/MHFU-ModKit/modkit/commit/baff51cd8b560c52a80c075ab33f1f651799462b))
* **framework:** claim a second species number that runs the Tigrex's code ([4ca87db](https://github.com/MHFU-ModKit/modkit/commit/4ca87db819ad992d22974f9cf5b886bc9e7d145d))
* **framework:** keep a claimed number's kills and sizes out of the save ([532e90b](https://github.com/MHFU-ModKit/modkit/commit/532e90b0c053936ab72eaa1f4a13bce5498dc089))
* **framework:** Lua is built from source, the image falls by 138 KB ([ee3dd60](https://github.com/MHFU-ModKit/modkit/commit/ee3dd6078dd62ecf1e0915b7571ee0a8416a2d9e))
* **framework:** Lua is built from source, the image falls by 138 KB ([839ab42](https://github.com/MHFU-ModKit/modkit/commit/839ab42968eb0a97bdb8b4768fac0bed634749a1))
* **framework:** own hit tables for a claimed number ([7f40422](https://github.com/MHFU-ModKit/modkit/commit/7f40422f8ee70fd22e6d1976381f6130fdbaf540))
* **framework:** tables, events and a brain for the claimed monster number ([1a27686](https://github.com/MHFU-ModKit/modkit/commit/1a27686dd54a08317f28a71a3c8991d35fa58076))
* **framework:** the C heap gives back 246 KB, the Lua heap grows to 448 KB ([9fcc09d](https://github.com/MHFU-ModKit/modkit/commit/9fcc09dfc7db504fbe07b633faad154895dbd0e5))
* **framework:** the C heap gives back 246 KB, the Lua heap grows to 448 KB ([446930c](https://github.com/MHFU-ModKit/modkit/commit/446930cd13b7d53aa2a7787ec52bf4b9e73b7846))
* **framework:** the claimed number's VRAM word fits its file ([a833e4d](https://github.com/MHFU-ModKit/modkit/commit/a833e4d2587e3410a4b62ec3f869a0f536583d57))
* **framework:** write the family byte behind both writers of the species byte ([adc80f4](https://github.com/MHFU-ModKit/modkit/commit/adc80f420e969f33460d101dbb525ff27f763d9c))
* **mhfu-port,framework:** the zinogre and the brute are hit where the donor is ([aebf091](https://github.com/MHFU-ModKit/modkit/commit/aebf091a916468fc5f3371486ab71bce9fcf7ee8))
* **mhfu-port,port-runtime,framework:** Espinas hits with his own attacks ([8986bb2](https://github.com/MHFU-ModKit/modkit/commit/8986bb2e1ce940681f2d74cab80955b3b65665f7))
* **mhfu-port,port-runtime:** a port runs on its own number ([3793a59](https://github.com/MHFU-ModKit/modkit/commit/3793a5962255c60525d865a6bb095c2d0b7bc295))
* **mhfu-port:** a trail hides nothing and glows as the donor's ([7116884](https://github.com/MHFU-ModKit/modkit/commit/7116884db0311be39eed3a098e5bc52c347bfdbc))
* **mhfu-port:** own projectiles curve, glide and splash as the donor's do ([3ceea39](https://github.com/MHFU-ModKit/modkit/commit/3ceea3946557bfa20864dd0d3a9a33ae64290ab6))
* **mhfu-port:** own projectiles strike the ground, in patterns, and shake it ([a1860b5](https://github.com/MHFU-ModKit/modkit/commit/a1860b5078114aa7d21e7de7e46e822718c3a853))
* **mhfu-port:** own projectiles swing, hover, fade and splash ([3a59a60](https://github.com/MHFU-ModKit/modkit/commit/3a59a602ee4975cfd6e30961dcb0c532e053bdc4))
* **mhfu,mhfu-port,port-runtime:** a port brings the action rows its host lacks ([f4ce255](https://github.com/MHFU-ModKit/modkit/commit/f4ce255f29e8dd5496067fe29a7ce7cbf85dc401))
* **mhfu:** a placed file is one file the framework serves ([495359b](https://github.com/MHFU-ModKit/modkit/commit/495359b6e5f36947a76823c4a8be191811392629))
* **mhfu:** list what a second species number needs, from the binaries ([2697cdb](https://github.com/MHFU-ModKit/modkit/commit/2697cdb6cd82ce27af8227494482af9279e19e6b))
* **monster-ai,port-runtime,mhfu-port:** a port without a tail tip is never cut ([ec953f2](https://github.com/MHFU-ModKit/modkit/commit/ec953f25d670a5d60135b4ef14aeec8d8e64f0bf))
* **monster-ai:** own moves fire projectiles and light the mouth's flame ([af37007](https://github.com/MHFU-ModKit/modkit/commit/af37007508f6d21f7cca3cd9cfe5f96be7de7811))
* **monster-ai:** own moves fire projectiles; Espinas' fire moves ([861cfd0](https://github.com/MHFU-ModKit/modkit/commit/861cfd04f90857dc26b60e3cdff64351e2e7994a))
* **monster-ai:** own projectile kinds leave a trail ([7446f1a](https://github.com/MHFU-ModKit/modkit/commit/7446f1a2e2c87d66b541298d51634ad5da3c8f00))
* **monster-ai:** own projectiles leave a trail, read from the donor ([c23067f](https://github.com/MHFU-ModKit/modkit/commit/c23067fb36378de0205bc41dbbf9bb58feea41db))
* **monster-ai:** own projectiles strike the ground, in patterns, eight kinds a quest ([5c0b643](https://github.com/MHFU-ModKit/modkit/commit/5c0b64389d959cd4fb63749b549141013a827b90))


### Bug Fixes

* **framework,monster-ai,port-runtime:** names of three letters and a typed own move ([e5786ec](https://github.com/MHFU-ModKit/modkit/commit/e5786ece788c1864b367a9a1100c24021efe8b21))
* **framework,monster-ai:** the look compiles under g++'s warnings ([88f120d](https://github.com/MHFU-ModKit/modkit/commit/88f120d8157171704b2b15eb6f39094238740b43))
* **framework:** a big monster is one whose species row says so ([3d97e92](https://github.com/MHFU-ModKit/modkit/commit/3d97e92205a22d8ca2bd7aaa6750c2c120069c54))
* **framework:** a change of the compiler flags rebuilds every object ([cb8533e](https://github.com/MHFU-ModKit/modkit/commit/cb8533ef5a7cb278131d5b4b7b51aa68e8245e36))
* **framework:** a change of the compiler flags rebuilds every object ([cf65d89](https://github.com/MHFU-ModKit/modkit/commit/cf65d896a18854f02faad00f254a44a30e814f73))
* **framework:** a claimed number has a size, its family's model and waits until ready ([2e50cf2](https://github.com/MHFU-ModKit/modkit/commit/2e50cf21eab549ab32d3af1b245a1ae4e1077392))
* **framework:** a refused port does nothing to the native monster ([b7a9a13](https://github.com/MHFU-ModKit/modkit/commit/b7a9a1397106b6becf71f28e87b9b20ced6a45f0))
* **framework:** a wave never needs two AI overlays ([abef94a](https://github.com/MHFU-ModKit/modkit/commit/abef94a8f6344d25b8e8a81a3d7f5e5253aea231))
* **framework:** an added monster no longer overwrites quest data ([94a1455](https://github.com/MHFU-ModKit/modkit/commit/94a1455b6740c29b72cecf85aec86b3b27d875e1))
* **framework:** an effect of a claimed number takes its own model slot ([10d6321](https://github.com/MHFU-ModKit/modkit/commit/10d63213d54d307ff74fce1b621e6bb9bdaf22b6))
* **framework:** every event's lua runs on the lua thread ([ffd6d86](https://github.com/MHFU-ModKit/modkit/commit/ffd6d86d616796e4703f2ae1e899e4ba4e968947))
* **framework:** every event's lua runs on the lua thread ([59f431f](https://github.com/MHFU-ModKit/modkit/commit/59f431fe7bf60f0022640538f41d9b891e8e0aa8))
* **framework:** quest_replace_monster and quest_add_monster work for every big monster ([e81362b](https://github.com/MHFU-ModKit/modkit/commit/e81362b0db984ae4444a331f6ebc881540e3a540))
* **framework:** replace and add work for every big monster, and the quest completes ([3b1841c](https://github.com/MHFU-ModKit/modkit/commit/3b1841c8ccb183da8fbc63dd38f588bda6a6e682))
* **framework:** the bridge passes on an error of the tick it wraps ([49ac224](https://github.com/MHFU-ModKit/modkit/commit/49ac2246e0d4f125e42df36b7a800ce923609194))
* **framework:** the bridge passes on an error of the tick it wraps ([beccf44](https://github.com/MHFU-ModKit/modkit/commit/beccf44d955acb63e91e7965adcc89c16db1e66e))
* **framework:** the overlay loader takes no volatile memory ([e15eb83](https://github.com/MHFU-ModKit/modkit/commit/e15eb834c12ad1fc721e8c43bd057cba138dfdb8))
* **framework:** the plan and the served file hold where a review broke them ([77ae8d1](https://github.com/MHFU-ModKit/modkit/commit/77ae8d1602be137499e3543bbd691f7228ef28e8))
* **framework:** two hunts of a quest never become one ([490c6a4](https://github.com/MHFU-ModKit/modkit/commit/490c6a41cc9122c073bef5194650a33592d755a7))
* **mhfu-port:** an own projectile's node is freed, and orbs leave at the donor's angle ([5fa5a16](https://github.com/MHFU-ModKit/modkit/commit/5fa5a168ed54b7f5c62fcbebd43eb0e6eca8a47f))
* **mhfu-port:** refuse a second mod of the port and say what a stand-in host does ([008f145](https://github.com/MHFU-ModKit/modkit/commit/008f1453cb63fc23102682c816f9858d45988a33))
* **mhfu-port:** the port's moves turn to the hunter as the donor's do ([0a23279](https://github.com/MHFU-ModKit/modkit/commit/0a232797d227039df1f3d955ff8df4ab5607f188))
* **mhfu:** the species list follows sign extends and maps the size calls ([c5822ef](https://github.com/MHFU-ModKit/modkit/commit/c5822ef831c08c1060a58175bfc1edded6ad8912))


### Code Refactoring

* **framework,monster-ai,mhfu-sim:** Lua and C calls nobody uses are gone ([f275ebd](https://github.com/MHFU-ModKit/modkit/commit/f275ebdeb9fa50ccd3791e3dd554214fb60c3b53))
* **framework:** the joint fix is out ([5dadc3a](https://github.com/MHFU-ModKit/modkit/commit/5dadc3aabe6fd0babbb2542a5492062040d8082a))
* **mhfu-port:** refuse schema 1 and the keys that ended a pair move ([fc29910](https://github.com/MHFU-ModKit/modkit/commit/fc2991050b0e8a7a9eb79a785bb2e367a72a8d40))
* **port-runtime:** remove the old way to play a port's move ([fe8eb4b](https://github.com/MHFU-ModKit/modkit/commit/fe8eb4b46d5208425fca3638f2dbaa83414bc67f))

## [0.1.2](https://github.com/MHFU-ModKit/modkit/compare/framework-v0.1.1...framework-v0.1.2) (2026-12-01)


### Features

* **framework:** the PRX logs the module versions it carries ([06a4e78](https://github.com/MHFU-ModKit/modkit/commit/06a4e787ae52a43ed4ee9bd7b31bd69231d5c2ec))

## [0.1.1](https://github.com/MHFU-ModKit/modkit/compare/framework-v0.1.0...framework-v0.1.1) (2026-11-29)


### Features

* **framework:** check the PRX footprint and its real-PSP exports in the build ([464f5fb](https://github.com/MHFU-ModKit/modkit/commit/464f5fbe3818fe00a7bacb24998d4201258b0380))
* **framework:** parse lua examples from the declaration's doc blocks ([54b421f](https://github.com/MHFU-ModKit/modkit/commit/54b421fa4a49507700824e8a2408206faed603ca))


### Bug Fixes

* **framework:** check_prx steps stubs by the entry's own length ([06e5d04](https://github.com/MHFU-ModKit/modkit/commit/06e5d04cdc4c08864ae92ef0ccb2bf83b91308bc))
* **repo:** build release assets from the released tag with narrow tokens ([536bb46](https://github.com/MHFU-ModKit/modkit/commit/536bb462404589238f64961e12f1cb5cd67df91e))
