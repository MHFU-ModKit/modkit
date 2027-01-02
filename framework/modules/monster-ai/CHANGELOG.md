# Changelog

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/monster-ai-v0.1.0...monster-ai-v0.2.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **framework:** mhfu.inject_served and mhfu_inject_served take the path too.
* **framework,monster-ai,mhfu-sim:** the Lua functions mhfu.node_clone, node_of, node_linked, node_relink, node_sync, node_detach, clone_combat, clones_set, combat_swap, combat_nodes, combat_register_all, resolve_attack, bone_pos, spawn_effect, action_ptr_for, capture, capture_status, move_react, on_bigmonster_slot_picked, on_bigmonster_action_input, on_bigmonster_action_decided, entity_set_ai_state, entity_set_engaged and entity_force_aggro are gone, with the classes mhfu.PickCtx and mhfu.SlotCtx. In C, mhfu_on_bigmonster_slot_picked, mhfu_on_bigmonster_action_input, mhfu_on_bigmonster_action_decided, mhfu_on_bigmonster_ai_step, mhfu_ai_action_ptr_for, mhfu_entity_node, mhfu_entity_node_clone, mhfu_entity_node_linked, mhfu_entity_node_relink, mhfu_entity_node_sync, mhfu_entity_node_detach, mhfu_entity_set_ai_state, mhfu_entity_set_engaged, mhfu_entity_force_aggro, mhfu_move_react and MHFU_REACT_FLINCH are gone. FW_EVENT is renumbered and FW_LAYOUT is 3; api_version is 20. mhfu-sim's hostconfig.Entity keeps only engaged_threshold.
* **framework,monster-ai,port-runtime,mhfu:** `mhfu.MoveLunge.sight` can be `"ahead"`, and `near` of a walk that `keeps` its way counts on top of what was left of it.
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** `Move.sides` is `ways`; `mhfu_em_combo` and `mhfu_em_chain` take an `mhfu_em_then_t`; the layouts of `EM_OWN` and `EM_COMBO` change; the check `ANIMATED_COUNT` is `ROOTS`; `mhfu_port.lua` needs `mhfu.api_version` 14.
* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** `Steer.aim_out`, `moves.IDS` and `p3motion.Lunge` are gone (`steering.LungePath`); `settles` is a number, `along` a name and `blend` signed; `moves.picks` gives `Move`s and `motion.heights` is `motion.places`; combos are entered as main 17; `mhfu_em_move`, `mhfu_em_combo` and `mhfu_em_chain` take new arguments and MOVE, STEER_SPEC, STEER_STATE and EM_OWN have new fields.

### Features

* **framework,monster-ai,mhfu:** the charge picks the damage grid ([fb2cc68](https://github.com/MHFU-ModKit/modkit/commit/fb2cc685c4d988e65252f31987f9ad87688bcca5))
* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** a port's moves go, turn and hit as the donor's ([9e08be6](https://github.com/MHFU-ModKit/modkit/commit/9e08be6de804b6348acef746a4418422738392d6))
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** a port turns, walks and picks its next move as the donor ([e8eb312](https://github.com/MHFU-ModKit/modkit/commit/e8eb312acc5f992b5621459f42fb832e4171394f))
* **framework,monster-ai,port-runtime,mhfu:** a lunge along the monster's own facing ([09b7883](https://github.com/MHFU-ModKit/modkit/commit/09b7883252bfc6d1c96ddbd162fe8893d29f4822))
* **framework,monster-ai,port-runtime,mhfu:** a port's neck turns toward its target ([4bb587c](https://github.com/MHFU-ModKit/modkit/commit/4bb587c1dd1a96a8a9b83c2b88845466dd93bfe3))
* **framework:** a brain for a row named at run time ([ceb4e13](https://github.com/MHFU-ModKit/modkit/commit/ceb4e133c51e131a22aab7fda772fef78618a3e2))
* **framework:** a claimed number has a vtable of its own and the latch ([37576b2](https://github.com/MHFU-ModKit/modkit/commit/37576b28b18bc1683f8f5578bfc74ea58c980146))
* **framework:** tables, events and a brain for the claimed monster number ([1a27686](https://github.com/MHFU-ModKit/modkit/commit/1a27686dd54a08317f28a71a3c8991d35fa58076))
* **mhfu-port,framework:** the zinogre and the brute are hit where the donor is ([aebf091](https://github.com/MHFU-ModKit/modkit/commit/aebf091a916468fc5f3371486ab71bce9fcf7ee8))
* **mhfu-port,monster-ai:** turn a donor's launches into the port's projectiles ([4da7e75](https://github.com/MHFU-ModKit/modkit/commit/4da7e7540ead6ca00d89946fba219e567a837fcc))
* **mhfu-port:** a trail hides nothing and glows as the donor's ([7116884](https://github.com/MHFU-ModKit/modkit/commit/7116884db0311be39eed3a098e5bc52c347bfdbc))
* **mhfu-port:** own projectiles curve, glide and splash as the donor's do ([3ceea39](https://github.com/MHFU-ModKit/modkit/commit/3ceea3946557bfa20864dd0d3a9a33ae64290ab6))
* **mhfu-port:** own projectiles strike the ground, in patterns, and shake it ([a1860b5](https://github.com/MHFU-ModKit/modkit/commit/a1860b5078114aa7d21e7de7e46e822718c3a853))
* **mhfu-port:** own projectiles swing, hover, fade and splash ([3a59a60](https://github.com/MHFU-ModKit/modkit/commit/3a59a602ee4975cfd6e30961dcb0c532e053bdc4))
* **mhfu-port:** the zinogre throws his orbs, and the volvidon's spit splashes ([492d12a](https://github.com/MHFU-ModKit/modkit/commit/492d12aeeed714ca74b79ffd1fa47822ddab320e))
* **monster-ai,port-runtime,mhfu-port:** a port without a tail tip is never cut ([ec953f2](https://github.com/MHFU-ModKit/modkit/commit/ec953f25d670a5d60135b4ef14aeec8d8e64f0bf))
* **monster-ai:** a move's steer takes an aim across a window ([a7e008e](https://github.com/MHFU-ModKit/modkit/commit/a7e008e4f332dffb6cb91788ffc26d70dc7cde8f))
* **monster-ai:** own moves fire projectiles and light the mouth's flame ([af37007](https://github.com/MHFU-ModKit/modkit/commit/af37007508f6d21f7cca3cd9cfe5f96be7de7811))
* **monster-ai:** own moves fire projectiles; Espinas' fire moves ([861cfd0](https://github.com/MHFU-ModKit/modkit/commit/861cfd04f90857dc26b60e3cdff64351e2e7994a))
* **monster-ai:** own projectile kinds leave a trail ([7446f1a](https://github.com/MHFU-ModKit/modkit/commit/7446f1a2e2c87d66b541298d51634ad5da3c8f00))
* **monster-ai:** own projectiles leave a trail, read from the donor ([c23067f](https://github.com/MHFU-ModKit/modkit/commit/c23067fb36378de0205bc41dbbf9bb58feea41db))
* **monster-ai:** own projectiles strike the ground, in patterns, eight kinds a quest ([5c0b643](https://github.com/MHFU-ModKit/modkit/commit/5c0b64389d959cd4fb63749b549141013a827b90))


### Bug Fixes

* **framework,monster-ai,port-runtime:** names of three letters and a typed own move ([e5786ec](https://github.com/MHFU-ModKit/modkit/commit/e5786ece788c1864b367a9a1100c24021efe8b21))
* **framework,monster-ai:** the look compiles under g++'s warnings ([88f120d](https://github.com/MHFU-ModKit/modkit/commit/88f120d8157171704b2b15eb6f39094238740b43))
* **framework:** a move quiets the AI script's wake on any carrier ([1a3d633](https://github.com/MHFU-ModKit/modkit/commit/1a3d6339f8451c00621696450adef1650944107a))
* **framework:** a refused port does nothing to the native monster ([b7a9a13](https://github.com/MHFU-ModKit/modkit/commit/b7a9a1397106b6becf71f28e87b9b20ced6a45f0))
* **framework:** every event's lua runs on the lua thread ([ffd6d86](https://github.com/MHFU-ModKit/modkit/commit/ffd6d86d616796e4703f2ae1e899e4ba4e968947))
* **framework:** every event's lua runs on the lua thread ([59f431f](https://github.com/MHFU-ModKit/modkit/commit/59f431fe7bf60f0022640538f41d9b891e8e0aa8))
* **framework:** replace and add work for every big monster, and the quest completes ([3b1841c](https://github.com/MHFU-ModKit/modkit/commit/3b1841c8ccb183da8fbc63dd38f588bda6a6e682))
* **framework:** the plan and the served file hold where a review broke them ([77ae8d1](https://github.com/MHFU-ModKit/modkit/commit/77ae8d1602be137499e3543bbd691f7228ef28e8))
* **mhfu-port:** an own projectile's node is freed, and orbs leave at the donor's angle ([5fa5a16](https://github.com/MHFU-ModKit/modkit/commit/5fa5a168ed54b7f5c62fcbebd43eb0e6eca8a47f))
* **mhfu-port:** the port's moves turn to the hunter as the donor's do ([0a23279](https://github.com/MHFU-ModKit/modkit/commit/0a232797d227039df1f3d955ff8df4ab5607f188))
* **mhfu:** keep Table.in_game and the order of ProjectileKind ([e0fe8e6](https://github.com/MHFU-ModKit/modkit/commit/e0fe8e602a453e20ab254db06991cb774b35b3e9))
* **monster-ai:** a fast fall ends at the hover height, not in the floor ([863799f](https://github.com/MHFU-ModKit/modkit/commit/863799f2b5ef851cff7dd564377c1b10fa95bd88))
* **monster-ai:** a projectile leaves along the move's heading, not the clip's turn ([2d21a0b](https://github.com/MHFU-ModKit/modkit/commit/2d21a0bb38369d992b597dd053e055cf779d3518))
* **monster-ai:** an own projectile hits with its own volumes, for all its life ([5128adc](https://github.com/MHFU-ModKit/modkit/commit/5128adcfcb011cee17a0a3cd22b492ef0d569942))
* **monster-ai:** both monsters of a native pair take the latch ([3b0086f](https://github.com/MHFU-ModKit/modkit/commit/3b0086fc0ad7823f007bc0b3a7a0632b338bf45b))


### Code Refactoring

* **framework,monster-ai,mhfu-sim:** Lua and C calls nobody uses are gone ([f275ebd](https://github.com/MHFU-ModKit/modkit/commit/f275ebdeb9fa50ccd3791e3dd554214fb60c3b53))
