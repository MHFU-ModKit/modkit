# Changelog

## [0.3.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-port-v0.2.0...mhfu-port-v0.3.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **mhfu-port:** brain.splice has no TOTAL, ARMS, shares and layout: mhfu_ai_script.draw has them (DRAW for TOTAL).
* **mhfu-port:** a port's hits do what the original's do
* **mhfu:** name all an attack record does to a hunter
* **mhfu-port,studio:** mhfu_port.brain.spare is mhfu_port.brain.records; own.expand, own.expanded and Donor.derived return a donors.Prepared; own.volume_shares takes one; the finding P3_OWN_SPARE is P3_OWN_RECORD.
* **mhfu-port:** layout.ENTRIES, layout.ACTIONS, moves.hub, brain.defaults.COMBAT and brain.fatigue.HOSTS are gone; read mhfu_port.hosts.HOSTS.
* **mhfu-port,studio:** `mhfu-port frontier FOLDER --port FILE.toml --enemies FILE -o X/NAME.bin` is now `mhfu-port inject FILE.toml --dir X --lib X`: the mod goes beside X, the brain into brain/ there. `mhfu-port build` writes the PAC and its modules only: no brain, no `brain_id`, no mod. The two folders come from `--frontier-data` and `--frontier-unpacked` or `MHFZ_DATA` and `MHFZ_UNPACKED`. A folder without a port file makes no PAC any more (`--host`, `--glow`): write a port file; `mhfu-port meshes MODEL --game frontier` lists its meshes. `mhfu_port.frontier` and `mhfu_port.frontier_port` are `mhfu_port.games.frontier`, the steps of `mhfu_port.build` that read an MHP3rd donor are `mhfu_port.p3monster`, `Source.file`, `geo` and `anim` are `p3files.files`, and what `mhfu_port.cli.splice` had for other code is `mhfu_port.brain.report`. `lua_modules.write` takes a `donors.Prepared`.
* **mhfu-port:** a schema 1 port file, hold_max, min_gap and a pair move's after are refused when the file is read.
* **mhfu-port:** the build's port rules are listed once and the studio shows that list
* **mhfu-port:** a port file with `replace` no longer loads; install with `--replace`.
* **mhfu-port,port-runtime:** `<name>_hit.lua` has a new layout and needs `mhfu.api_version` 24; rebuild every port. A port on the Tigrex leaves the Tigrex as it is; remove a `mods/brain_row_75.lua` an earlier build left on the stick. FRAMEWORK_BUDGET goes from 452884 to 452948 (mhfu.addr.RESERVED_BYTES).
* **mhfu:** `mhfu inject` loses --relocate, --orig and --data; mhfu.inject loses ORIG, orig_filename, relocate_filename and write_relocate_bytes, and the orig argument of write_inject_bytes; Port.fid and Port.orig are removed.
* **mhfu-port,studio:** a manifest's build.source_skeleton, build.skin and build.nb are unknown keys. mhfu_port.retarget and mhfu_port.skin are removed. build.Binding, binding, bound and Mode give way to build.rigged, which returns the Rig; build.skin takes the parts and the joint map; fidelity.of_build returns the Fidelity. A donor without skin weights is an error.
* **mhfu-port:** EffectMesh.tint is None by default, the donor's colour where the mesh flies.
* **mhfu-port:** a port file's `[brain.posture]` has `answers` in place of `rests` and can be left out, the module `brain.posture` and `brain.splice.TRANSFERS` are gone, `p3travel.lunge_of` takes the frame and `p3motion.Motion` has two more fields.
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** `Move.sides` is `ways`; `mhfu_em_combo` and `mhfu_em_chain` take an `mhfu_em_then_t`; the layouts of `EM_OWN` and `EM_COMBO` change; the check `ANIMATED_COUNT` is `ROOTS`; `mhfu_port.lua` needs `mhfu.api_version` 14.
* **mhfu,mhfu-port:** `hitbox.AttackTable` starts with the memory its tables lie in; `hitbox.setter_calls` takes the code alone; `em.intel.attacks` takes the tables; `mhfu_port.slots.driven` takes the host species.
* **mhfu-port,studio,blender:** source.em_id is gone from the port manifest, with build.em_of, records.for_monster, records.em_for_model and the per-monster tables; records.for_moveset takes the skeleton, Model.from_path and from_bytes take no em id, and studio's --em-id is gone.
* **mhfu-port:** `build.Built` holds the whole `rig`; its tail tip is `rig.tip`.
* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** `Steer.aim_out`, `moves.IDS` and `p3motion.Lunge` are gone (`steering.LungePath`); `settles` is a number, `along` a name and `blend` signed; `moves.picks` gives `Move`s and `motion.heights` is `motion.places`; combos are entered as main 17; `mhfu_em_move`, `mhfu_em_combo` and `mhfu_em_chain` take new arguments and MOVE, STEER_SPEC, STEER_STATE and EM_OWN have new fields.
* **mhfu-port:** `bench.side.Job.follows` is gone and `Job.enter` is the pair the port enters.

### Features

* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** a port's moves go, turn and hit as the donor's ([9e08be6](https://github.com/MHFU-ModKit/modkit/commit/9e08be6de804b6348acef746a4418422738392d6))
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** a port turns, walks and picks its next move as the donor ([e8eb312](https://github.com/MHFU-ModKit/modkit/commit/e8eb312acc5f992b5621459f42fb832e4171394f))
* **framework:** tables, events and a brain for the claimed monster number ([1a27686](https://github.com/MHFU-ModKit/modkit/commit/1a27686dd54a08317f28a71a3c8991d35fa58076))
* **mhfu-ai-script:** a monster's script as combat sheets ([71118c3](https://github.com/MHFU-ModKit/modkit/commit/71118c3f3bd3d1d303b78f50c88012872ccd5167))
* **mhfu-ai-script:** change a brain by its combat tables ([f49ca66](https://github.com/MHFU-ModKit/modkit/commit/f49ca66133285384652c23c8da7e377be08b6941))
* **mhfu-live,studio:** tools find a port by its number ([6726cce](https://github.com/MHFU-ModKit/modkit/commit/6726cce5dbfebae295190059d5af069fc09506cd))
* **mhfu-port,framework:** the zinogre and the brute are hit where the donor is ([aebf091](https://github.com/MHFU-ModKit/modkit/commit/aebf091a916468fc5f3371486ab71bce9fcf7ee8))
* **mhfu-port,mhfu:** the bench measures what a monster sends off ([fe4800b](https://github.com/MHFU-ModKit/modkit/commit/fe4800bf584ddad1a4e142b023ebed261be6cfda))
* **mhfu-port,monster-ai:** turn a donor's launches into the port's projectiles ([4da7e75](https://github.com/MHFU-ModKit/modkit/commit/4da7e7540ead6ca00d89946fba219e567a837fcc))
* **mhfu-port,port-runtime,framework:** Espinas hits with his own attacks ([8986bb2](https://github.com/MHFU-ModKit/modkit/commit/8986bb2e1ce940681f2d74cab80955b3b65665f7))
* **mhfu-port,port-runtime:** a port runs on its own number ([3793a59](https://github.com/MHFU-ModKit/modkit/commit/3793a5962255c60525d865a6bb095c2d0b7bc295))
* **mhfu-port,studio,blender:** the rig's bone names tell which bones a moveset drives ([4d2e9d1](https://github.com/MHFU-ModKit/modkit/commit/4d2e9d13d4a7057ea926e1fc4e5c9461ede3d9b7))
* **mhfu-port:** a clip's poses say which way it turns the body ([43f89e0](https://github.com/MHFU-ModKit/modkit/commit/43f89e053e54d67a34459faa71de7a86d8969bc1))
* **mhfu-port:** a converted monster plays the host's clip where it has none ([e083112](https://github.com/MHFU-ModKit/modkit/commit/e083112d2e8a548befb9e81c2ef32530202feea8))
* **mhfu-port:** a hurt volume off the port's rig is said ([b016a17](https://github.com/MHFU-ModKit/modkit/commit/b016a174fe827c6221531788897ba6622eaf8fe3))
* **mhfu-port:** a port file names the moves that stay wrong, and why ([2935f1a](https://github.com/MHFU-ModKit/modkit/commit/2935f1a8799a99d41f9e47bb6496644efb07119b))
* **mhfu-port:** a port is hit where the donor is ([ef780d3](https://github.com/MHFU-ModKit/modkit/commit/ef780d383dab911e096d5bc7ac305fb291328af5))
* **mhfu-port:** a port looks at its target in the clips its donor does ([58c60e7](https://github.com/MHFU-ModKit/modkit/commit/58c60e7314af8b5c4e5603dff6ce864bb6ba1d1d))
* **mhfu-port:** a port's clips have fewer keys, the same motion ([6202d9c](https://github.com/MHFU-ModKit/modkit/commit/6202d9c0379212ab7ba730679db26f80e3b64030))
* **mhfu-port:** a port's clips have fewer keys, the same motion ([794e427](https://github.com/MHFU-ModKit/modkit/commit/794e427abc0851013e0790139c1216185b87895e))
* **mhfu-port:** a port's hits do what the original's do ([23f2e89](https://github.com/MHFU-ModKit/modkit/commit/23f2e894a24725df2997115778f0f437597c1f1a))
* **mhfu-port:** a port's projectiles fly and hit as the donor's ([4d06a72](https://github.com/MHFU-ModKit/modkit/commit/4d06a7279f28c5563b75d796a8f2661c03437932))
* **mhfu-port:** a projectile flies in the donor's colour ([08217f5](https://github.com/MHFU-ModKit/modkit/commit/08217f558fcd743c8a3a700581d3cc5c0d413922))
* **mhfu-port:** a trail hides nothing and glows as the donor's ([7116884](https://github.com/MHFU-ModKit/modkit/commit/7116884db0311be39eed3a098e5bc52c347bfdbc))
* **mhfu-port:** bench holds a port's moves against the original's ([d42d215](https://github.com/MHFU-ModKit/modkit/commit/d42d21584cff9062a1b957f6035ed078542f2587))
* **mhfu-port:** bench holds a port's moves against the original's, with neither game running ([15cf12e](https://github.com/MHFU-ModKit/modkit/commit/15cf12e21e741a29f6a781e3ea17a088960a4721))
* **mhfu-port:** change a port's combat tables ([528dafc](https://github.com/MHFU-ModKit/modkit/commit/528dafc83ad8ed088d00259213e297b4a78df81c))
* **mhfu-port:** change a port's combat tables ([bdf8b88](https://github.com/MHFU-ModKit/modkit/commit/bdf8b886d89fd4a0f11b6a82167a528247e4cd90))
* **mhfu-port:** convert frontier monsters ([ca943ca](https://github.com/MHFU-ModKit/modkit/commit/ca943ca472e8045dec16ee068c6379eaf73034fc))
* **mhfu-port:** convert frontier monsters, play and check size channels ([8f72715](https://github.com/MHFU-ModKit/modkit/commit/8f72715c376064dd894f736996beb1d315166b94))
* **mhfu-port:** copy = true puts a cut of a clip beside its source ([8f59ca1](https://github.com/MHFU-ModKit/modkit/commit/8f59ca10998bcbeef175da3177949bf12f5314e7))
* **mhfu-port:** effect meshes keep their vertex colours ([06923fa](https://github.com/MHFU-ModKit/modkit/commit/06923fae09f59fefe8c02d6be414b748741292dc))
* **mhfu-port:** em01 as a second host for own moves ([ce98456](https://github.com/MHFU-ModKit/modkit/commit/ce98456f957f6442a4b112a2f0d63ba9d1f68d3f))
* **mhfu-port:** Espinas hits with his own attacks and is hit on his own body ([d3ffa7a](https://github.com/MHFU-ModKit/modkit/commit/d3ffa7a8cf0e5840704249b1beda70f994410a83))
* **mhfu-port:** hit volumes placed on a rig, and how far two hits are apart ([626097b](https://github.com/MHFU-ModKit/modkit/commit/626097bf93fecc192ac3ffd242267b9efbc0a3d8))
* **mhfu-port:** lagombi and volvidon throw as their donors do ([3879044](https://github.com/MHFU-ModKit/modkit/commit/3879044e540f1ffe75334b200f97315127d4b8c1))
* **mhfu-port:** own projectiles curve, glide and splash as the donor's do ([3ceea39](https://github.com/MHFU-ModKit/modkit/commit/3ceea3946557bfa20864dd0d3a9a33ae64290ab6))
* **mhfu-port:** own projectiles strike the ground, in patterns, and shake it ([a1860b5](https://github.com/MHFU-ModKit/modkit/commit/a1860b5078114aa7d21e7de7e46e822718c3a853))
* **mhfu-port:** own projectiles swing, hover, fade and splash ([3a59a60](https://github.com/MHFU-ModKit/modkit/commit/3a59a602ee4975cfd6e30961dcb0c532e053bdc4))
* **mhfu-port:** poses anywhere in a clip, and how much of the donor's volumes an attack has ([4fa5487](https://github.com/MHFU-ModKit/modkit/commit/4fa548772a74696efa2635c250612f23af6e210f))
* **mhfu-port:** projectile kinds of a port's own that fly and hit as the donor's ([0e23551](https://github.com/MHFU-ModKit/modkit/commit/0e23551c51c9faee77a10ad0a01076cdd7b234df))
* **mhfu-port:** projectiles fly as meshes of the donor ([6dba820](https://github.com/MHFU-ModKit/modkit/commit/6dba820f46d1e677e15b802b9f837adc2eb7245e))
* **mhfu-port:** projectiles fly as meshes of the donor ([1bdb446](https://github.com/MHFU-ModKit/modkit/commit/1bdb44690a979e6cf3f356fcf38c056b5d4ca318))
* **mhfu-port:** rubric v2 judges render absolutely and adds stretch ([517fa17](https://github.com/MHFU-ModKit/modkit/commit/517fa17389a21ee07ea7d9ea7ce145662cac6103))
* **mhfu-port:** rubric v2, absolute render judge and a stretch metric ([2783175](https://github.com/MHFU-ModKit/modkit/commit/278317594430650b77c3be94b1f870b80ecd4890))
* **mhfu-port:** rubric v3 holds a port's behaviour against the original's ([f9824d1](https://github.com/MHFU-ModKit/modkit/commit/f9824d1f922169af46376ecaa514d28702c7cfff))
* **mhfu-port:** rubric v3 scores hit volumes, hit windows and clip changes ([9008ed5](https://github.com/MHFU-ModKit/modkit/commit/9008ed55adf8a548d7a269c5f018068cb2720638))
* **mhfu-port:** splice a Frontier monster's own AI ([50c7bdd](https://github.com/MHFU-ModKit/modkit/commit/50c7bddbbd16339b5f017b3f64525f7b3127ed65))
* **mhfu-port:** splice a Frontier monster's own AI ([8728c2d](https://github.com/MHFU-ModKit/modkit/commit/8728c2df0a27aaff4cebcdd52695b2d9c0e89add))
* **mhfu-port:** strikes, patterns, wind and tremors, by hand and from the donor ([3389022](https://github.com/MHFU-ModKit/modkit/commit/338902255d0e6ed67a64d48ef6fb6738fdc13e2a))
* **mhfu-port:** the bench also looks a degree to either side ([9f1a8c9](https://github.com/MHFU-ModKit/modkit/commit/9f1a8c9a050f05c0e99c0883ad70f932a14edf90))
* **mhfu-port:** the bench measures what a monster sends off ([9c34926](https://github.com/MHFU-ModKit/modkit/commit/9c3492651afb31fa5452d55fcf0a0d2f09129eca))
* **mhfu-port:** the lagombi ([92d8149](https://github.com/MHFU-ModKit/modkit/commit/92d814932fb462944eb4c5cea0f322b4896be356))
* **mhfu-port:** the zinogre and the brute are hit where the donor is ([87015d9](https://github.com/MHFU-ModKit/modkit/commit/87015d935a59a07141e0a39f2ed3994970066c7b))
* **mhfu-port:** the zinogre throws his orbs, and the volvidon's spit splashes ([492d12a](https://github.com/MHFU-ModKit/modkit/commit/492d12aeeed714ca74b79ffd1fa47822ddab320e))
* **mhfu-port:** the zinogre throws his orbs, and the volvidon's spit splashes ([fa3fcd1](https://github.com/MHFU-ModKit/modkit/commit/fa3fcd170f5eaf0e27ba529dd9e882a830b3e448))
* **mhfu-port:** the zinogre's lightning strikes, and the volvidon's landing shakes ([1e85fdb](https://github.com/MHFU-ModKit/modkit/commit/1e85fdba44e6f33a6c95d08a89f6c77f9b0ee923))
* **mhfu-port:** the zinogre's lightning strikes, and the volvidon's landing shakes ([5c8ad5a](https://github.com/MHFU-ModKit/modkit/commit/5c8ad5a0f8cfdb7560abcaf81ebbf39351038a0a))
* **mhfu-port:** turn a donor's launches into the port's projectiles ([8b2ef52](https://github.com/MHFU-ModKit/modkit/commit/8b2ef522c451ce98a11a22d26088b60444f1b513))
* **mhfu-port:** warn of a projectile mesh far smaller than what it hits ([f72a3ae](https://github.com/MHFU-ModKit/modkit/commit/f72a3ae49c98e1fce136c74ca36fc7eda9b1cf0e))
* **mhfu-port:** what a port leaves unsaid is read from the donor ([06cc8b4](https://github.com/MHFU-ModKit/modkit/commit/06cc8b472a2bf6580ff42975da0806e41d692801))
* **mhfu-port:** who a port replaces is chosen at the install ([29d4e2c](https://github.com/MHFU-ModKit/modkit/commit/29d4e2c965665dcbc7c4075503e8a6ded7c1384a))
* **mhfu,mhfu-live,hud,studio:** a port goes by its own name ([5e5746a](https://github.com/MHFU-ModKit/modkit/commit/5e5746adf92f7209ec8f20e33a9f32da2cc91724))
* **mhfu,mhfu-port,port-runtime:** a port brings the action rows its host lacks ([f4ce255](https://github.com/MHFU-ModKit/modkit/commit/f4ce255f29e8dd5496067fe29a7ce7cbf85dc401))
* **mhfu,mhfu-port:** one place says whose code a species number runs and what it is called ([2c2c53b](https://github.com/MHFU-ModKit/modkit/commit/2c2c53b34bca2547f2067a3a57154b47e392197b))
* **mhfu,mhfu-port:** the hit block header names its port and counts its records and sets ([f0d2663](https://github.com/MHFU-ModKit/modkit/commit/f0d2663a2b3d775b2f7305c4c0034b5388639f52))
* **mhfu:** a placed file is one file the framework serves ([495359b](https://github.com/MHFU-ModKit/modkit/commit/495359b6e5f36947a76823c4a8be191811392629))
* **monster-ai,port-runtime,mhfu-port:** a port without a tail tip is never cut ([ec953f2](https://github.com/MHFU-ModKit/modkit/commit/ec953f25d670a5d60135b4ef14aeec8d8e64f0bf))
* **monster-ai:** own moves fire projectiles and light the mouth's flame ([af37007](https://github.com/MHFU-ModKit/modkit/commit/af37007508f6d21f7cca3cd9cfe5f96be7de7811))
* **monster-ai:** own moves fire projectiles; Espinas' fire moves ([861cfd0](https://github.com/MHFU-ModKit/modkit/commit/861cfd04f90857dc26b60e3cdff64351e2e7994a))
* **monster-ai:** own projectile kinds leave a trail ([7446f1a](https://github.com/MHFU-ModKit/modkit/commit/7446f1a2e2c87d66b541298d51634ad5da3c8f00))
* **monster-ai:** own projectiles leave a trail, read from the donor ([c23067f](https://github.com/MHFU-ModKit/modkit/commit/c23067fb36378de0205bc41dbbf9bb58feea41db))
* rate hitboxes, clip changes and behaviour against the original ([946050f](https://github.com/MHFU-ModKit/modkit/commit/946050fa6601ab9690ed69ad268909f7ea330005))
* **studio:** a combat table of its own for a situation ([9c5e09d](https://github.com/MHFU-ModKit/modkit/commit/9c5e09d0fa4e16ffd9429b76169fc001c980412a))
* **studio:** a combat table of its own for a situation ([d86b767](https://github.com/MHFU-ModKit/modkit/commit/d86b767baf60cadbc4e89195ed85e812b4b60476))
* **studio:** combos of your own in a combat table ([9ff7522](https://github.com/MHFU-ModKit/modkit/commit/9ff7522e99ba4735928897349ea15a30e5839fe3))
* **studio:** combos of your own in a combat table ([27bc4ef](https://github.com/MHFU-ModKit/modkit/commit/27bc4eff30d862e776bf68e90b034a6a72f70fca))
* **studio:** one Send puts a monster's script on the stick and into the hunt ([6d038cc](https://github.com/MHFU-ModKit/modkit/commit/6d038cc4dcfd5213873af0c69f1fb3cc357a793e))
* **studio:** one Send puts a monster's script on the stick and into the hunt ([cf4cd48](https://github.com/MHFU-ModKit/modkit/commit/cf4cd48f415bfbe34e05c47bd6340245f98d1e17))
* **studio:** rate a port ([6562318](https://github.com/MHFU-ModKit/modkit/commit/65623188bdae39621b924b14afb63386ba58b3d9))


### Bug Fixes

* **mhfu-port,port-runtime,studio:** a port's words and records hold still while it plays ([de8ec70](https://github.com/MHFU-ModKit/modkit/commit/de8ec70d8f072395d45aa317de66caf06a816358))
* **mhfu-port,port-runtime,studio:** a rebuilt brain reaches the running game ([e45d13f](https://github.com/MHFU-ModKit/modkit/commit/e45d13fe2cf95140222c327524622f706d3220f2))
* **mhfu-port,port-runtime:** a rebuilt hit block is safe to write over in a running game ([19b1e47](https://github.com/MHFU-ModKit/modkit/commit/19b1e4731da763238dba1ec1e597a0790b57c176))
* **mhfu-port,port-runtime:** write a hit block from its end, only what differs ([3224845](https://github.com/MHFU-ModKit/modkit/commit/32248451c1bb55f5ed627b2e7b9961cb808c52cb))
* **mhfu-port,studio:** a donor's meshes are listed without MHFU ([8bb7b68](https://github.com/MHFU-ModKit/modkit/commit/8bb7b6898e7635886956e6d53be061897d5b41f6))
* **mhfu-port,studio:** a layout knows how long its clips are ([17f92e0](https://github.com/MHFU-ModKit/modkit/commit/17f92e07520cfcb0c6f6cade65cc9c48f706d15f))
* **mhfu-port,studio:** a layout without its host's pack knows the host's entries ([5ec0a98](https://github.com/MHFU-ModKit/modkit/commit/5ec0a98e4cf2b6573afc902b3de0804082fc9b09))
* **mhfu-port,studio:** one rule says how many hitboxes a hit group holds ([3dbd134](https://github.com/MHFU-ModKit/modkit/commit/3dbd13467fe3ebf2280f71c863d64d0e9c9fd842))
* **mhfu-port,studio:** the port's build writes its hit tables ([c6651da](https://github.com/MHFU-ModKit/modkit/commit/c6651da869502953bc8302ae09ab65eb2cbdf4cf))
* **mhfu-port,studio:** the port's build writes its hit tables, one write a record ([d66725a](https://github.com/MHFU-ModKit/modkit/commit/d66725ad50b7a03384181ab8990a40011dbe267a))
* **mhfu-port:** a bench job starts where the monster stood ([435755d](https://github.com/MHFU-ModKit/modkit/commit/435755df2b4553f8cf8ba7c762579b15845abaf0))
* **mhfu-port:** a body rolled up all clip long faces where its sides do ([c2a7d73](https://github.com/MHFU-ModKit/modkit/commit/c2a7d73f38a9daec7e931800a8ed80d5303e9ed1))
* **mhfu-port:** a charge-up plays every round its pair counts ([7568bbc](https://github.com/MHFU-ModKit/modkit/commit/7568bbc2ef62b0d0a10ca3e7d99d056b1d700911))
* **mhfu-port:** a charge-up plays every round its pair counts ([3609a83](https://github.com/MHFU-ModKit/modkit/commit/3609a832ac65cd0a9f27811e4938ee90b477e11e))
* **mhfu-port:** a clip that moves joint 0 alone carries the monster ([0af34a2](https://github.com/MHFU-ModKit/modkit/commit/0af34a2f90e1f0d7feeb28801a8a28d51e4a0b37))
* **mhfu-port:** a clip whose turn never turns has none ([447e5f2](https://github.com/MHFU-ModKit/modkit/commit/447e5f20674dd5fb68d9fcc8d289da6fec125c4c))
* **mhfu-port:** a derived throw leaves the hand where the donor's does ([25d1d9e](https://github.com/MHFU-ModKit/modkit/commit/25d1d9e3d546e2427fbe754b3401baa7f1d9fef8))
* **mhfu-port:** a donor attack plays its own volumes, not the closest Tigrex ones ([a0e9a27](https://github.com/MHFU-ModKit/modkit/commit/a0e9a273b156e4570c353c46c429375fbb82ebcf))
* **mhfu-port:** a donor's turn by the angle to the target reaches its moves ([cd46f6a](https://github.com/MHFU-ModKit/modkit/commit/cd46f6a4c1b3234127cf509f33f1027e910d4d79))
* **mhfu-port:** a hit block's volume records come last ([d335b8c](https://github.com/MHFU-ModKit/modkit/commit/d335b8c8d11aac2d9007e04b339387a16c8b06a3))
* **mhfu-port:** a judgement's check asks only the criteria a sheet was asked for ([02d6cfb](https://github.com/MHFU-ModKit/modkit/commit/02d6cfbfd39cae45767410be157d0ff6e26ecaa8))
* **mhfu-port:** a move launches what the donor does at the usual distance ([159b214](https://github.com/MHFU-ModKit/modkit/commit/159b21462e5f2bf305778d51c658dd292ee470cb))
* **mhfu-port:** a pass that plays nothing draws again ([9babb6a](https://github.com/MHFU-ModKit/modkit/commit/9babb6a684c2b481a3d30cad8cc65b9660685d08))
* **mhfu-port:** a pass that plays nothing draws again ([e298983](https://github.com/MHFU-ModKit/modkit/commit/e298983f046cd04efa638f6ba6e71fadf89fa540))
* **mhfu-port:** a port from Frontier is told which [build] keys do nothing ([986c445](https://github.com/MHFU-ModKit/modkit/commit/986c445f13bdeade1b6745856627b40fa0965a70))
* **mhfu-port:** a port with a number always carries its records and sets ([8882427](https://github.com/MHFU-ModKit/modkit/commit/8882427bad3f758d6265fe84bb2369ab44c40b61))
* **mhfu-port:** a port's script and modules go together or not at all ([07f7537](https://github.com/MHFU-ModKit/modkit/commit/07f753742a54d6537adb6a32a16b0a975245aa6d))
* **mhfu-port:** a projectile needs its meshes in the PAC's effect model ([6089226](https://github.com/MHFU-ModKit/modkit/commit/60892261679ade56f3fd6b3ddfa72fed9858deb6))
* **mhfu-port:** an empty group still builds ([b762ad0](https://github.com/MHFU-ModKit/modkit/commit/b762ad040bd3732fb048b09a3a2a1edfb2a334a9))
* **mhfu-port:** an own projectile's node is freed, and orbs leave at the donor's angle ([5fa5a16](https://github.com/MHFU-ModKit/modkit/commit/5fa5a168ed54b7f5c62fcbebd43eb0e6eca8a47f))
* **mhfu-port:** attacks hit with the donor's volumes, the Zinogre rests on its idle ([ac61b4a](https://github.com/MHFU-ModKit/modkit/commit/ac61b4ae99c22aa951f871dae53d2651d00ca201))
* **mhfu-port:** draw every own projectile kind, and burst on a hunter too ([db620ab](https://github.com/MHFU-ModKit/modkit/commit/db620ab9b67a9a52857137054db67af19099d3e1))
* **mhfu-port:** inject and frontier both name a leftover brain mod of the host ([bcba8ac](https://github.com/MHFU-ModKit/modkit/commit/bcba8ac90fca9b47aafde11ff6d0fdee8366963b))
* **mhfu-port:** inject and frontier make everything before they write ([c2c0fc5](https://github.com/MHFU-ModKit/modkit/commit/c2c0fc5f840beb90c067d8118699cd3ea9e25482))
* **mhfu-port:** one writer puts the brain before the modules, and leaves goldens without a mod ([cd7c6d2](https://github.com/MHFU-ModKit/modkit/commit/cd7c6d282a4757ef97013cbecf08f0be02e6a6f9))
* **mhfu-port:** only the install names its --no-mod ([82c2e88](https://github.com/MHFU-ModKit/modkit/commit/82c2e88f8ecd87163bada6387aac9730eb12112f))
* **mhfu-port:** pick the donor's full model, face a rolling body by its sides ([f36eb9d](https://github.com/MHFU-ModKit/modkit/commit/f36eb9d3391542ac3b9b683470dfaaad71c294b5))
* **mhfu-port:** read the game's projectile tables only for a port with own kinds ([dd047b2](https://github.com/MHFU-ModKit/modkit/commit/dd047b24eaf121e51130bba18e9615da2702958c))
* **mhfu-port:** refuse a port name the memory reservation cannot take ([238a791](https://github.com/MHFU-ModKit/modkit/commit/238a79152df3cee7171d46d79c9b219e82d481be))
* **mhfu-port:** refuse a second mod of the port and say what a stand-in host does ([008f145](https://github.com/MHFU-ModKit/modkit/commit/008f1453cb63fc23102682c816f9858d45988a33))
* **mhfu-port:** the bench compares a launch from the frame it can hit in ([06e264b](https://github.com/MHFU-ModKit/modkit/commit/06e264b464e2aa8bf65cc76663df6b6966ffbabe))
* **mhfu-port:** the bench leaves the next move's attacks alone ([2050be8](https://github.com/MHFU-ModKit/modkit/commit/2050be838804cc3d78313cad302651a79421d1c4))
* **mhfu-port:** the bench records the original's whole move ([145755a](https://github.com/MHFU-ModKit/modkit/commit/145755a272233a4e6001e6be6ad87372ac597c74))
* **mhfu-port:** the bench takes two strikes at one address for two ([d0e0876](https://github.com/MHFU-ModKit/modkit/commit/d0e0876a8d266536bcb533f2fff68b314351a492))
* **mhfu-port:** the brain's new field comes last ([045e72e](https://github.com/MHFU-ModKit/modkit/commit/045e72eb2276790beb057dbbc2e097dfedc09dd5))
* **mhfu-port:** the charge's new field comes last ([a4d2a24](https://github.com/MHFU-ModKit/modkit/commit/a4d2a24159daa60606db090cd80c69cf76988391))
* **mhfu-port:** the derivation knows which monster it reads ([a6f2daa](https://github.com/MHFU-ModKit/modkit/commit/a6f2daaf0680dd31214d22c7af11eacb570fc2d8))
* **mhfu-port:** the donor's model is the one with its geometry in the companion file ([970dbc2](https://github.com/MHFU-ModKit/modkit/commit/970dbc24bd48a0fc5d858ad14c53d503a3e3f31d))
* **mhfu-port:** the host's walk plays a clip that walks ([f8b78d5](https://github.com/MHFU-ModKit/modkit/commit/f8b78d577cf88b611b294b5fcefade660c22f308))
* **mhfu-port:** the host's walk plays a clip that walks ([b76402b](https://github.com/MHFU-ModKit/modkit/commit/b76402bfc421ea1e88edbe09e00677f7c6014573))
* **mhfu-port:** the port's moves turn to the hunter as the donor's do ([0a23279](https://github.com/MHFU-ModKit/modkit/commit/0a232797d227039df1f3d955ff8df4ab5607f188))
* **mhfu-port:** the side hop carries the monster ([927c066](https://github.com/MHFU-ModKit/modkit/commit/927c0666d4878350a34e403eedf9718bd4a5b363))
* **mhfu-port:** the zinogre rests between moves on its idle, not on a horn attack ([c402046](https://github.com/MHFU-ModKit/modkit/commit/c4020460d2f72c0d574d0cf3442f848778abde20))
* **mhfu-port:** volume sets 12 and 13 are not spare ([9cab885](https://github.com/MHFU-ModKit/modkit/commit/9cab885af1cd70eb25adacd5999fd01b961e26f7))
* **mhfu:** every species' whole attack table, em01 and em33 included ([b35a110](https://github.com/MHFU-ModKit/modkit/commit/b35a11007fa578204df1932e7f6e0a22e152941e))
* **mhfu:** keep Table.in_game and the order of ProjectileKind ([e0fe8e6](https://github.com/MHFU-ModKit/modkit/commit/e0fe8e602a453e20ab254db06991cb774b35b3e9))
* **mhfu:** Walker.ends reports a path cut at a loop or a bound ([17f47f9](https://github.com/MHFU-ModKit/modkit/commit/17f47f969fd1ab0b3843e5614d6c6474b9068f99))
* **monster-ai:** a projectile leaves along the move's heading, not the clip's turn ([2d21a0b](https://github.com/MHFU-ModKit/modkit/commit/2d21a0bb38369d992b597dd053e055cf779d3518))
* **studio,mhfu-port:** a port from Frontier is not spoken of as one from MHP3rd ([f71b4c0](https://github.com/MHFU-ModKit/modkit/commit/f71b4c09e3bed83ee9960d507ed9ead88df1f5fa))
* **studio,mhfu-port:** a port whose brain lists no pair sends its hit tables ([18e0cfb](https://github.com/MHFU-ModKit/modkit/commit/18e0cfb3e7c4e534d0967ac6be77e2d3c64ba7f9))
* **studio:** a severed sheet judged on its tail alone counts ([816c73e](https://github.com/MHFU-ModKit/modkit/commit/816c73ee12b162ab8b518627450414a4d3b2a236))
* **studio:** attack ids of a port that brings records are the build's to judge ([2a98b98](https://github.com/MHFU-ModKit/modkit/commit/2a98b981aadd418b7bd430c8712b42987d9da18a))
* **studio:** push finds the block by its hurtboxes wherever they lie ([2c61d1f](https://github.com/MHFU-ModKit/modkit/commit/2c61d1f73749714fceb64f616e0cbc02dfa6d9ff))
* **studio:** what a combo takes over comes back with it, and nothing else ([88c4cf2](https://github.com/MHFU-ModKit/modkit/commit/88c4cf261996403aaf5b3444ee32cee337b5a640))


### Performance Improvements

* **mhfu-port:** a port's own moves derive in seconds, not minutes ([3c7e85f](https://github.com/MHFU-ModKit/modkit/commit/3c7e85fb08858fd7075eaadd1209a3efb204b7c0))
* **mhfu-port:** Play move in game derives in seconds, not minutes ([8659d3e](https://github.com/MHFU-ModKit/modkit/commit/8659d3ec21e31c235a5527544d4293a3bc4edb23))


### Documentation

* **mhfu-port:** docstrings for the host row ([edf581f](https://github.com/MHFU-ModKit/modkit/commit/edf581fbedf030a8e300794405882069a670eb58))
* **mhfu-port:** docstrings for the splice's new methods ([91f7b5f](https://github.com/MHFU-ModKit/modkit/commit/91f7b5fbeb22220293ea7a979485a70ba0c5b5da))
* **mhfu-port:** docstrings of the install choice ([5104a98](https://github.com/MHFU-ModKit/modkit/commit/5104a986d61fed3e6d2011a4cf0fe6c4413610fe))
* **mhfu-port:** each set constant under its own docstring ([bb4ebca](https://github.com/MHFU-ModKit/modkit/commit/bb4ebcab7b64c51207c103f60b343e295195f272))
* **mhfu-port:** say what the two flame kinds look like ([b9a4cb0](https://github.com/MHFU-ModKit/modkit/commit/b9a4cb0c8f20829dbfa3ed1e75104d0597fbe3a9))
* **repo:** the hit block and the port brain in place of the old way ([2b4f16b](https://github.com/MHFU-ModKit/modkit/commit/2b4f16bb89aa06b8032a2f5aae9748b338373abe))
* **repo:** who a port replaces is chosen at the install ([bc93d1b](https://github.com/MHFU-ModKit/modkit/commit/bc93d1bece0464d76212bfabbdf0728dae47609e))


### Code Refactoring

* **mhfu-port,studio:** a port brings its own attack records ([dd27f1a](https://github.com/MHFU-ModKit/modkit/commit/dd27f1a0fa10f133b3713adb58de8eeb0ccc950a))
* **mhfu-port,studio:** one build for every source game ([841b4bd](https://github.com/MHFU-ModKit/modkit/commit/841b4bdee4e2b61c8f3184f7d91857f6ce8ea5e3))
* **mhfu-port,studio:** one build mode, the donor's own rig and skin ([72e50bd](https://github.com/MHFU-ModKit/modkit/commit/72e50bd4141d5fbdf1861f952ad1854f466f2142))
* **mhfu-port:** lay a random out in mhfu-ai-script ([4c7318e](https://github.com/MHFU-ModKit/modkit/commit/4c7318e54b539eb875e5193ea9827343bdfc2044))
* **mhfu-port:** one row per host species ([7f15b42](https://github.com/MHFU-ModKit/modkit/commit/7f15b42aece03d4b42d1e85cee2d9900f4eda7a7))
* **mhfu-port:** refuse schema 1 and the keys that ended a pair move ([fc29910](https://github.com/MHFU-ModKit/modkit/commit/fc2991050b0e8a7a9eb79a785bb2e367a72a8d40))
* **mhfu-port:** the build's port rules are listed once and the studio shows that list ([5917a24](https://github.com/MHFU-ModKit/modkit/commit/5917a24d02a9d9214fabd692ecf956f15555e85e))
* **mhfu,mhfu-port:** attack tables and driven entries need their species ([a4005dd](https://github.com/MHFU-ModKit/modkit/commit/a4005ddc59c1f18cb3c9daba7c0f2f11e11212b7))
* **mhfu:** name all an attack record does to a hunter ([b2ee5a6](https://github.com/MHFU-ModKit/modkit/commit/b2ee5a6c8a2316c9a46f85c029c28ca56dd9dd1d))

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-port-v0.1.0...mhfu-port-v0.2.0) (2026-12-01)


### ⚠ BREAKING CHANGES

* **mhfu-port:** names left out of a submodule's __all__ are private; modkit-ci api lists them.
* **mhfu-port:** mhfu_port.manifest.Lunge -> mhfu.steering.Lunge (frozen), and mhfu_port.moves.lunge_record -> Lunge.pack().
* **mhfu-port:** mhfu_port.model.TextureImage -> mhp_formats.tmh.TextureImage
* **mhfu-port:** mhfu_port.cli.finding_line -> mhfu.em.script.check.Finding.line, mhfu_port.cli.build.modules -> mhfu_port.lua_modules.write, mhfu_port.brain.p3.{Species,Slot,GAME_TASK,SPECIES_TABLE,IDS,RESIDENT} -> mhfu_port.p3species, mhfu_port.brain.splice.GLOBAL_540 -> mhfu_port.p3species.GLOBAL_540.
* **mhfu-port:** public attributes renamed to descriptive ones; file keys are unchanged.
* **mhfu-port:** public names and parameters renamed to descriptive ones; keyword callers use the new names.

### Bug Fixes

* **mhfu-port:** the donor translator evaluates as the host's does ([62067ce](https://github.com/MHFU-ModKit/modkit/commit/62067ce290f4d0d5fa6595dad28184366caf7f94))
* **repo:** declare license-files for every module and test the wheel metadata ([e99700b](https://github.com/MHFU-ModKit/modkit/commit/e99700b55b7b4b138e4ea2ba28fddcbe87275e2c))


### Documentation

* **mhfu-port:** README at the module template ([88aa5ce](https://github.com/MHFU-ModKit/modkit/commit/88aa5cea30944330088bcda1caefbbe86bd6e2ab))


### Code Refactoring

* **mhfu-port:** descriptive attribute names ([453e9d6](https://github.com/MHFU-ModKit/modkit/commit/453e9d652b0a2a23d767854dc9128083ec27a8ef))
* **mhfu-port:** descriptive names ([469cd1e](https://github.com/MHFU-ModKit/modkit/commit/469cd1e387afb028f29a1f10696dd41be56c6a09))
* **mhfu-port:** each submodule declares __all__ ([6ed6d5b](https://github.com/MHFU-ModKit/modkit/commit/6ed6d5b43567f5686e6f4daff3dcc1e5941f437f))
* **mhfu-port:** finding_line, cli.build.modules and the old Species paths are gone ([93a7cd6](https://github.com/MHFU-ModKit/modkit/commit/93a7cd6bd4819f62477433534d684ae978ae8d6b))
* **mhfu-port:** manifest.Lunge is gone, use mhfu.steering.Lunge ([cad6feb](https://github.com/MHFU-ModKit/modkit/commit/cad6feb216ba9694b85ccea070fddafcaa3d39f2))
* **mhfu-port:** TextureImage is mhp_formats.tmh.TextureImage ([1bcace1](https://github.com/MHFU-ModKit/modkit/commit/1bcace1b2d10adc60184e22ccae347f597443eb1))
