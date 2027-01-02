# Changelog

## [0.3.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-v0.2.0...mhfu-v0.3.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **mhfu:** name all an attack record does to a hunter
* **mhfu:** hitbox.spare_sets, hitbox.covered, hitbox.room and hitbox.CODE_SETS are gone; the last is mhfu_port.hosts.HostRow.code_sets.
* **mhfu-port:** a port file with `replace` no longer loads; install with `--replace`.
* **mhfu-port,port-runtime:** `<name>_hit.lua` has a new layout and needs `mhfu.api_version` 24; rebuild every port. A port on the Tigrex leaves the Tigrex as it is; remove a `mods/brain_row_75.lua` an earlier build left on the stick. FRAMEWORK_BUDGET goes from 452884 to 452948 (mhfu.addr.RESERVED_BYTES).
* **mhfu:** SPECIES_TABLE moves from 0x09BB87C0 to 0x09BB89B0, and SPECIES loses COOLDOWNS, WEIGHTS, ACTION_LIST, RANGE_PARAMS, SCALARS and ATTACK_PATTERNS.
* **mhfu:** quest records and objectives are named for what they hold
* **framework:** mhfu.inject_served and mhfu_inject_served take the path too.
* **framework:** the addresses VOLATILE_LOCK and VOLATILE_UNLOCK are removed.
* **mhfu:** `mhfu inject` loses --relocate, --orig and --data; mhfu.inject loses ORIG, orig_filename, relocate_filename and write_relocate_bytes, and the orig argument of write_inject_bytes; Port.fid and Port.orig are removed.
* **framework:** the joint_fix hook row and the addresses JOINT_BUILDER_HOOK and JOINT_BUILDER_RESUME are removed.
* **framework:** mhfu.inject_relocate, inject_now and inject_locate are removed, port.define takes neither orig nor fid, and mhfu_port needs api_version 21.
* **framework,monster-ai,mhfu-sim:** the Lua functions mhfu.node_clone, node_of, node_linked, node_relink, node_sync, node_detach, clone_combat, clones_set, combat_swap, combat_nodes, combat_register_all, resolve_attack, bone_pos, spawn_effect, action_ptr_for, capture, capture_status, move_react, on_bigmonster_slot_picked, on_bigmonster_action_input, on_bigmonster_action_decided, entity_set_ai_state, entity_set_engaged and entity_force_aggro are gone, with the classes mhfu.PickCtx and mhfu.SlotCtx. In C, mhfu_on_bigmonster_slot_picked, mhfu_on_bigmonster_action_input, mhfu_on_bigmonster_action_decided, mhfu_on_bigmonster_ai_step, mhfu_ai_action_ptr_for, mhfu_entity_node, mhfu_entity_node_clone, mhfu_entity_node_linked, mhfu_entity_node_relink, mhfu_entity_node_sync, mhfu_entity_node_detach, mhfu_entity_set_ai_state, mhfu_entity_set_engaged, mhfu_entity_force_aggro, mhfu_move_react and MHFU_REACT_FLINCH are gone. FW_EVENT is renumbered and FW_LAYOUT is 3; api_version is 20. mhfu-sim's hostconfig.Entity keeps only engaged_threshold.
* **framework,monster-ai,port-runtime,mhfu:** `mhfu.MoveLunge.sight` can be `"ahead"`, and `near` of a walk that `keeps` its way counts on top of what was left of it.
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** `Move.sides` is `ways`; `mhfu_em_combo` and `mhfu_em_chain` take an `mhfu_em_then_t`; the layouts of `EM_OWN` and `EM_COMBO` change; the check `ANIMATED_COUNT` is `ROOTS`; `mhfu_port.lua` needs `mhfu.api_version` 14.
* **mhfu,mhfu-port:** `hitbox.AttackTable` starts with the memory its tables lie in; `hitbox.setter_calls` takes the code alone; `em.intel.attacks` takes the tables; `mhfu_port.slots.driven` takes the host species.
* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** `Steer.aim_out`, `moves.IDS` and `p3motion.Lunge` are gone (`steering.LungePath`); `settles` is a number, `along` a name and `blend` signed; `moves.picks` gives `Move`s and `motion.heights` is `motion.places`; combos are entered as main 17; `mhfu_em_move`, `mhfu_em_combo` and `mhfu_em_chain` take new arguments and MOVE, STEER_SPEC, STEER_STATE and EM_OWN have new fields.

### Features

* **framework,mhfu,mhfu-sim:** a mod reserves memory the game may point into ([d9daa47](https://github.com/MHFU-ModKit/modkit/commit/d9daa47c2636cf2fafc9bbc6936514ca8a6352e7))
* **framework,monster-ai,mhfu:** the charge picks the damage grid ([fb2cc68](https://github.com/MHFU-ModKit/modkit/commit/fb2cc685c4d988e65252f31987f9ad87688bcca5))
* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** a port's moves go, turn and hit as the donor's ([9e08be6](https://github.com/MHFU-ModKit/modkit/commit/9e08be6de804b6348acef746a4418422738392d6))
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** a port turns, walks and picks its next move as the donor ([e8eb312](https://github.com/MHFU-ModKit/modkit/commit/e8eb312acc5f992b5621459f42fb832e4171394f))
* **framework,monster-ai,port-runtime,mhfu:** a lunge along the monster's own facing ([09b7883](https://github.com/MHFU-ModKit/modkit/commit/09b7883252bfc6d1c96ddbd162fe8893d29f4822))
* **framework,monster-ai,port-runtime,mhfu:** a port's neck turns toward its target ([4bb587c](https://github.com/MHFU-ModKit/modkit/commit/4bb587c1dd1a96a8a9b83c2b88845466dd93bfe3))
* **framework:** a claimed number has a vtable of its own and the latch ([37576b2](https://github.com/MHFU-ModKit/modkit/commit/37576b28b18bc1683f8f5578bfc74ea58c980146))
* **framework:** a port's file is served when the game loads it ([637f0e5](https://github.com/MHFU-ModKit/modkit/commit/637f0e56a75abab49a6273f3e9b7d5bdedc06960))
* **framework:** claim a second species number that runs the Tigrex's code ([4ca87db](https://github.com/MHFU-ModKit/modkit/commit/4ca87db819ad992d22974f9cf5b886bc9e7d145d))
* **framework:** keep a claimed number's kills and sizes out of the save ([532e90b](https://github.com/MHFU-ModKit/modkit/commit/532e90b0c053936ab72eaa1f4a13bce5498dc089))
* **framework:** own hit tables for a claimed number ([7f40422](https://github.com/MHFU-ModKit/modkit/commit/7f40422f8ee70fd22e6d1976381f6130fdbaf540))
* **framework:** tables, events and a brain for the claimed monster number ([1a27686](https://github.com/MHFU-ModKit/modkit/commit/1a27686dd54a08317f28a71a3c8991d35fa58076))
* **framework:** the claimed number's VRAM word fits its file ([a833e4d](https://github.com/MHFU-ModKit/modkit/commit/a833e4d2587e3410a4b62ec3f869a0f536583d57))
* **framework:** write the family byte behind both writers of the species byte ([adc80f4](https://github.com/MHFU-ModKit/modkit/commit/adc80f420e969f33460d101dbb525ff27f763d9c))
* **mhfu-live,studio:** tools find a port by its number ([6726cce](https://github.com/MHFU-ModKit/modkit/commit/6726cce5dbfebae295190059d5af069fc09506cd))
* **mhfu-port,framework:** the zinogre and the brute are hit where the donor is ([aebf091](https://github.com/MHFU-ModKit/modkit/commit/aebf091a916468fc5f3371486ab71bce9fcf7ee8))
* **mhfu-port,mhfu:** the bench measures what a monster sends off ([fe4800b](https://github.com/MHFU-ModKit/modkit/commit/fe4800bf584ddad1a4e142b023ebed261be6cfda))
* **mhfu-port,monster-ai:** turn a donor's launches into the port's projectiles ([4da7e75](https://github.com/MHFU-ModKit/modkit/commit/4da7e7540ead6ca00d89946fba219e567a837fcc))
* **mhfu-port,port-runtime,framework:** Espinas hits with his own attacks ([8986bb2](https://github.com/MHFU-ModKit/modkit/commit/8986bb2e1ce940681f2d74cab80955b3b65665f7))
* **mhfu-port,port-runtime:** a port runs on its own number ([3793a59](https://github.com/MHFU-ModKit/modkit/commit/3793a5962255c60525d865a6bb095c2d0b7bc295))
* **mhfu-port:** a port's projectiles fly and hit as the donor's ([4d06a72](https://github.com/MHFU-ModKit/modkit/commit/4d06a7279f28c5563b75d796a8f2661c03437932))
* **mhfu-port:** a trail hides nothing and glows as the donor's ([7116884](https://github.com/MHFU-ModKit/modkit/commit/7116884db0311be39eed3a098e5bc52c347bfdbc))
* **mhfu-port:** own projectiles curve, glide and splash as the donor's do ([3ceea39](https://github.com/MHFU-ModKit/modkit/commit/3ceea3946557bfa20864dd0d3a9a33ae64290ab6))
* **mhfu-port:** own projectiles strike the ground, in patterns, and shake it ([a1860b5](https://github.com/MHFU-ModKit/modkit/commit/a1860b5078114aa7d21e7de7e46e822718c3a853))
* **mhfu-port:** own projectiles swing, hover, fade and splash ([3a59a60](https://github.com/MHFU-ModKit/modkit/commit/3a59a602ee4975cfd6e30961dcb0c532e053bdc4))
* **mhfu-port:** projectile kinds of a port's own that fly and hit as the donor's ([0e23551](https://github.com/MHFU-ModKit/modkit/commit/0e23551c51c9faee77a10ad0a01076cdd7b234df))
* **mhfu-port:** projectiles fly as meshes of the donor ([6dba820](https://github.com/MHFU-ModKit/modkit/commit/6dba820f46d1e677e15b802b9f837adc2eb7245e))
* **mhfu-port:** projectiles fly as meshes of the donor ([1bdb446](https://github.com/MHFU-ModKit/modkit/commit/1bdb44690a979e6cf3f356fcf38c056b5d4ca318))
* **mhfu-port:** the zinogre throws his orbs, and the volvidon's spit splashes ([492d12a](https://github.com/MHFU-ModKit/modkit/commit/492d12aeeed714ca74b79ffd1fa47822ddab320e))
* **mhfu-port:** turn a donor's launches into the port's projectiles ([8b2ef52](https://github.com/MHFU-ModKit/modkit/commit/8b2ef522c451ce98a11a22d26088b60444f1b513))
* **mhfu-port:** who a port replaces is chosen at the install ([29d4e2c](https://github.com/MHFU-ModKit/modkit/commit/29d4e2c965665dcbc7c4075503e8a6ded7c1384a))
* **mhfu,mhfu-live,hud,studio:** a port goes by its own name ([5e5746a](https://github.com/MHFU-ModKit/modkit/commit/5e5746adf92f7209ec8f20e33a9f32da2cc91724))
* **mhfu,mhfu-port,port-runtime:** a port brings the action rows its host lacks ([f4ce255](https://github.com/MHFU-ModKit/modkit/commit/f4ce255f29e8dd5496067fe29a7ce7cbf85dc401))
* **mhfu,mhfu-port:** one place says whose code a species number runs and what it is called ([2c2c53b](https://github.com/MHFU-ModKit/modkit/commit/2c2c53b34bca2547f2067a3a57154b47e392197b))
* **mhfu,mhfu-port:** the hit block header names its port and counts its records and sets ([f0d2663](https://github.com/MHFU-ModKit/modkit/commit/f0d2663a2b3d775b2f7305c4c0034b5388639f52))
* **mhfu:** a placed file is one file the framework serves ([495359b](https://github.com/MHFU-ModKit/modkit/commit/495359b6e5f36947a76823c4a8be191811392629))
* **mhfu:** a species' hit data without its whole intel, and every failed load is a fault line ([d4e4175](https://github.com/MHFU-ModKit/modkit/commit/d4e4175fd45b3872eb4d81d3be1bea2e90c5d2a8))
* **mhfu:** files that go onto the stick together or not at all ([40e31bd](https://github.com/MHFU-ModKit/modkit/commit/40e31bdf6d60c6028e29d28420f7821bf0ae58cf))
* **mhfu:** list what a second species number needs, from the binaries ([2697cdb](https://github.com/MHFU-ModKit/modkit/commit/2697cdb6cd82ce27af8227494482af9279e19e6b))
* **mhfu:** name the game's block scan, SCRIPT_SCAN ([c31f08e](https://github.com/MHFU-ModKit/modkit/commit/c31f08e664a3930627a541c5892fa3d6dd5e663e))
* **mhfu:** the attacks' frame functions, the companion and a joint's world matrix ([ccb1143](https://github.com/MHFU-ModKit/modkit/commit/ccb1143885350a59e62eee394ef6f21740a4095f))
* **mhfu:** the file system, the heap and the quest's areas; a monster's PAC ([f90cc8d](https://github.com/MHFU-ModKit/modkit/commit/f90cc8dc82f3e0d0bb1100acc3a9b5460d3aca44))
* **mhfu:** the walker counts loops on values it knows ([d4c2359](https://github.com/MHFU-ModKit/modkit/commit/d4c2359b821ada170e2c2ed2f60a9866e9d6bbd2))
* **mhfu:** the walker follows code on the vector unit ([0a0aee3](https://github.com/MHFU-ModKit/modkit/commit/0a0aee35b90a4e436e3d86731a7ac67c63ef34f9))
* **mhfu:** the wall class of a surface says what the hunter climbs ([9da03b6](https://github.com/MHFU-ModKit/modkit/commit/9da03b6157cf6697d2654b0a43ed2ac7b838c3a3))
* **mhfu:** what else asks for the floor's height ([f42b143](https://github.com/MHFU-ModKit/modkit/commit/f42b143eac5b85cea04c9eee1c6d2a09da8b7874))
* **monster-ai:** own moves fire projectiles and light the mouth's flame ([af37007](https://github.com/MHFU-ModKit/modkit/commit/af37007508f6d21f7cca3cd9cfe5f96be7de7811))
* **monster-ai:** own moves fire projectiles; Espinas' fire moves ([861cfd0](https://github.com/MHFU-ModKit/modkit/commit/861cfd04f90857dc26b60e3cdff64351e2e7994a))
* **monster-ai:** own projectile kinds leave a trail ([7446f1a](https://github.com/MHFU-ModKit/modkit/commit/7446f1a2e2c87d66b541298d51634ad5da3c8f00))
* **monster-ai:** own projectiles leave a trail, read from the donor ([c23067f](https://github.com/MHFU-ModKit/modkit/commit/c23067fb36378de0205bc41dbbf9bb58feea41db))
* **monster-ai:** own projectiles strike the ground, in patterns, eight kinds a quest ([5c0b643](https://github.com/MHFU-ModKit/modkit/commit/5c0b64389d959cd4fb63749b549141013a827b90))
* **studio:** one Send puts a monster's script on the stick and into the hunt ([6d038cc](https://github.com/MHFU-ModKit/modkit/commit/6d038cc4dcfd5213873af0c69f1fb3cc357a793e))
* **studio:** one Send puts a monster's script on the stick and into the hunt ([cf4cd48](https://github.com/MHFU-ModKit/modkit/commit/cf4cd48f415bfbe34e05c47bd6340245f98d1e17))
* **ui-driver:** UX task files, their runner and report ([969cbaa](https://github.com/MHFU-ModKit/modkit/commit/969cbaa34711629dc5b134882bbd449d3a1e06fe))


### Bug Fixes

* **framework:** a big monster is one whose species row says so ([3d97e92](https://github.com/MHFU-ModKit/modkit/commit/3d97e92205a22d8ca2bd7aaa6750c2c120069c54))
* **framework:** a wave never needs two AI overlays ([abef94a](https://github.com/MHFU-ModKit/modkit/commit/abef94a8f6344d25b8e8a81a3d7f5e5253aea231))
* **framework:** an added monster no longer overwrites quest data ([94a1455](https://github.com/MHFU-ModKit/modkit/commit/94a1455b6740c29b72cecf85aec86b3b27d875e1))
* **framework:** an effect of a claimed number takes its own model slot ([10d6321](https://github.com/MHFU-ModKit/modkit/commit/10d63213d54d307ff74fce1b621e6bb9bdaf22b6))
* **framework:** every event's lua runs on the lua thread ([ffd6d86](https://github.com/MHFU-ModKit/modkit/commit/ffd6d86d616796e4703f2ae1e899e4ba4e968947))
* **framework:** quest_replace_monster and quest_add_monster work for every big monster ([e81362b](https://github.com/MHFU-ModKit/modkit/commit/e81362b0db984ae4444a331f6ebc881540e3a540))
* **framework:** replace and add work for every big monster, and the quest completes ([3b1841c](https://github.com/MHFU-ModKit/modkit/commit/3b1841c8ccb183da8fbc63dd38f588bda6a6e682))
* **framework:** the overlay loader takes no volatile memory ([e15eb83](https://github.com/MHFU-ModKit/modkit/commit/e15eb834c12ad1fc721e8c43bd057cba138dfdb8))
* **framework:** the plan and the served file hold where a review broke them ([77ae8d1](https://github.com/MHFU-ModKit/modkit/commit/77ae8d1602be137499e3543bbd691f7228ef28e8))
* **mhfu-ai-script:** pad the nested blocks the game's scan misreads ([ed5a947](https://github.com/MHFU-ModKit/modkit/commit/ed5a9478c67d2b275883933c8d125ce281538367))
* **mhfu-port,port-runtime,studio:** a rebuilt brain reaches the running game ([e45d13f](https://github.com/MHFU-ModKit/modkit/commit/e45d13fe2cf95140222c327524622f706d3220f2))
* **mhfu-port,studio:** the port's build writes its hit tables ([c6651da](https://github.com/MHFU-ModKit/modkit/commit/c6651da869502953bc8302ae09ab65eb2cbdf4cf))
* **mhfu-port:** an own projectile's node is freed, and orbs leave at the donor's angle ([5fa5a16](https://github.com/MHFU-ModKit/modkit/commit/5fa5a168ed54b7f5c62fcbebd43eb0e6eca8a47f))
* **mhfu-port:** only the install names its --no-mod ([82c2e88](https://github.com/MHFU-ModKit/modkit/commit/82c2e88f8ecd87163bada6387aac9730eb12112f))
* **mhfu-port:** refuse a second mod of the port and say what a stand-in host does ([008f145](https://github.com/MHFU-ModKit/modkit/commit/008f1453cb63fc23102682c816f9858d45988a33))
* **mhfu-port:** the port's moves turn to the hunter as the donor's do ([0a23279](https://github.com/MHFU-ModKit/modkit/commit/0a232797d227039df1f3d955ff8df4ab5607f188))
* **mhfu-port:** volume sets 12 and 13 are not spare ([9cab885](https://github.com/MHFU-ModKit/modkit/commit/9cab885af1cd70eb25adacd5999fd01b961e26f7))
* **mhfu,mhfu-live:** scenarios with a built port bind it by its own number ([0750813](https://github.com/MHFU-ModKit/modkit/commit/0750813d0a943d106114068cfb53729a42c5a529))
* **mhfu:** a failing lua event handler fails the scenario ([f9c6669](https://github.com/MHFU-ModKit/modkit/commit/f9c666938c536d7157cec89775f8dcdb85f67379))
* **mhfu:** a store of a loaded cell takes what a branch showed it to be ([ca8f333](https://github.com/MHFU-ModKit/modkit/commit/ca8f333544f1a89605ef7562162438170c1d9d3b))
* **mhfu:** an integer worked out as a float stays the entity's ([4c8ea2b](https://github.com/MHFU-ModKit/modkit/commit/4c8ea2bba3a763888f88c33194b47e76afd28ebe))
* **mhfu:** every species' whole attack table, em01 and em33 included ([b35a110](https://github.com/MHFU-ModKit/modkit/commit/b35a11007fa578204df1932e7f6e0a22e152941e))
* **mhfu:** inject loads without the native wheels again ([6dc5ba4](https://github.com/MHFU-ModKit/modkit/commit/6dc5ba456b94edb8649bdbba3cbfcc8d090485dc))
* **mhfu:** keep Table.in_game and the order of ProjectileKind ([e0fe8e6](https://github.com/MHFU-ModKit/modkit/commit/e0fe8e602a453e20ab254db06991cb774b35b3e9))
* **mhfu:** quest records and objectives are named for what they hold ([36b15f3](https://github.com/MHFU-ModKit/modkit/commit/36b15f3ddbb03995ca55e07c46071ca4a6214b65))
* **mhfu:** SPECIES_TABLE starts at the species' own row ([bb221ce](https://github.com/MHFU-ModKit/modkit/commit/bb221ce13ae65db642576f6e2feb0675283b9a59))
* **mhfu:** the default folder variable reads in the signature ([d31739b](https://github.com/MHFU-ModKit/modkit/commit/d31739b3e4f9f9037cdcf0aa5a84fe0e65783bad))
* **mhfu:** the move player is told from its canary among the framework's constants ([7c4f252](https://github.com/MHFU-ModKit/modkit/commit/7c4f2523fc2397e4a0816f485460233a0e673db3))
* **mhfu:** the species list follows sign extends and maps the size calls ([c5822ef](https://github.com/MHFU-ModKit/modkit/commit/c5822ef831c08c1060a58175bfc1edded6ad8912))
* **mhfu:** Walker.ends reports a path cut at a loop or a bound ([17f47f9](https://github.com/MHFU-ModKit/modkit/commit/17f47f969fd1ab0b3843e5614d6c6474b9068f99))
* **monster-ai:** an own projectile hits with its own volumes, for all its life ([5128adc](https://github.com/MHFU-ModKit/modkit/commit/5128adcfcb011cee17a0a3cd22b492ef0d569942))
* **monster-ai:** both monsters of a native pair take the latch ([3b0086f](https://github.com/MHFU-ModKit/modkit/commit/3b0086fc0ad7823f007bc0b3a7a0632b338bf45b))
* **studio:** a climbable wall climbs, and a send no longer stalls the game ([7123277](https://github.com/MHFU-ModKit/modkit/commit/7123277a5ecf99f191ed03ffee41a3a3760d3a68))
* **studio:** a send that fails late leaves no new script beside an old library ([39ea840](https://github.com/MHFU-ModKit/modkit/commit/39ea840703d0d015b5fd16f93b9dcb9e1b9a0ca9))
* **studio:** an agent session keeps new documents in its own folder ([a41467d](https://github.com/MHFU-ModKit/modkit/commit/a41467d6973d2c7c3957047e38d3cc387a2ea985))


### Performance Improvements

* **mhfu-port:** Play move in game derives in seconds, not minutes ([8659d3e](https://github.com/MHFU-ModKit/modkit/commit/8659d3ec21e31c235a5527544d4293a3bc4edb23))
* **mhfu:** a decided walk replays, an instruction is decoded once ([e90eb71](https://github.com/MHFU-ModKit/modkit/commit/e90eb71f4c846eec227613cc821e1a4746a5352a))


### Documentation

* **framework,mhfu:** an example and a docstring the API gate asks for ([747670c](https://github.com/MHFU-ModKit/modkit/commit/747670c04436f4a73d14015931feb0e0c41aef1a))
* **framework,mhfu:** the examples and docstrings the API gate asks for ([f154418](https://github.com/MHFU-ModKit/modkit/commit/f1544182c0abae60b43aa8170b1ee740e409d325))
* **mhfu-port:** say what the two flame kinds look like ([b9a4cb0](https://github.com/MHFU-ModKit/modkit/commit/b9a4cb0c8f20829dbfa3ed1e75104d0597fbe3a9))
* **mhfu:** STEER_PARAMS says what an aim across a window reads ([eb9623d](https://github.com/MHFU-ModKit/modkit/commit/eb9623de0c4cf0bcb4c6de11f11ebc7ace0b5fb5))
* **mhfu:** what the extra-RAM staging window holds ([628cb88](https://github.com/MHFU-ModKit/modkit/commit/628cb884d8521d6f7018c1e721308142cbe64740))


### Code Refactoring

* **framework,monster-ai,mhfu-sim:** Lua and C calls nobody uses are gone ([f275ebd](https://github.com/MHFU-ModKit/modkit/commit/f275ebdeb9fa50ccd3791e3dd554214fb60c3b53))
* **framework:** the joint fix is out ([5dadc3a](https://github.com/MHFU-ModKit/modkit/commit/5dadc3aabe6fd0babbb2542a5492062040d8082a))
* **mhfu,mhfu-port:** attack tables and driven entries need their species ([a4005dd](https://github.com/MHFU-ModKit/modkit/commit/a4005ddc59c1f18cb3c9daba7c0f2f11e11212b7))
* **mhfu:** name all an attack record does to a hunter ([b2ee5a6](https://github.com/MHFU-ModKit/modkit/commit/b2ee5a6c8a2316c9a46f85c029c28ca56dd9dd1d))
* **mhfu:** no search for unused records in a shared table ([de4ee49](https://github.com/MHFU-ModKit/modkit/commit/de4ee49f6f825cb3ae2f45e160cb94180a3fb890))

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
