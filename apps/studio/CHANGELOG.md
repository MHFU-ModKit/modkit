# Changelog

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/studio-v0.1.1...studio-v0.2.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **mhfu-port,studio:** mhfu_port.brain.spare is mhfu_port.brain.records; own.expand, own.expanded and Donor.derived return a donors.Prepared; own.volume_shares takes one; the finding P3_OWN_SPARE is P3_OWN_RECORD.
* **mhfu-port:** layout.ENTRIES, layout.ACTIONS, moves.hub, brain.defaults.COMBAT and brain.fatigue.HOSTS are gone; read mhfu_port.hosts.HOSTS.
* **mhfu-port,studio:** `mhfu-port frontier FOLDER --port FILE.toml --enemies FILE -o X/NAME.bin` is now `mhfu-port inject FILE.toml --dir X --lib X`: the mod goes beside X, the brain into brain/ there. `mhfu-port build` writes the PAC and its modules only: no brain, no `brain_id`, no mod. The two folders come from `--frontier-data` and `--frontier-unpacked` or `MHFZ_DATA` and `MHFZ_UNPACKED`. A folder without a port file makes no PAC any more (`--host`, `--glow`): write a port file; `mhfu-port meshes MODEL --game frontier` lists its meshes. `mhfu_port.frontier` and `mhfu_port.frontier_port` are `mhfu_port.games.frontier`, the steps of `mhfu_port.build` that read an MHP3rd donor are `mhfu_port.p3monster`, `Source.file`, `geo` and `anim` are `p3files.files`, and what `mhfu_port.cli.splice` had for other code is `mhfu_port.brain.report`. `lua_modules.write` takes a `donors.Prepared`.
* **mhfu-port:** a schema 1 port file, hold_max, min_gap and a pair move's after are refused when the file is read.
* **mhfu-port:** the build's port rules are listed once and the studio shows that list
* **mhfu-port:** a port file with `replace` no longer loads; install with `--replace`.
* **mhfu-port,port-runtime:** `<name>_hit.lua` has a new layout and needs `mhfu.api_version` 24; rebuild every port. A port on the Tigrex leaves the Tigrex as it is; remove a `mods/brain_row_75.lua` an earlier build left on the stick. FRAMEWORK_BUDGET goes from 452884 to 452948 (mhfu.addr.RESERVED_BYTES).
* **mhfu-port,studio:** a manifest's build.source_skeleton, build.skin and build.nb are unknown keys. mhfu_port.retarget and mhfu_port.skin are removed. build.Binding, binding, bound and Mode give way to build.rigged, which returns the Rig; build.skin takes the parts and the joint map; fidelity.of_build returns the Fidelity. A donor without skin weights is an error.
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** `Move.sides` is `ways`; `mhfu_em_combo` and `mhfu_em_chain` take an `mhfu_em_then_t`; the layouts of `EM_OWN` and `EM_COMBO` change; the check `ANIMATED_COUNT` is `ROOTS`; `mhfu_port.lua` needs `mhfu.api_version` 14.
* **mhfu-port,studio,blender:** source.em_id is gone from the port manifest, with build.em_of, records.for_monster, records.em_for_model and the per-monster tables; records.for_moveset takes the skeleton, Model.from_path and from_bytes take no em id, and studio's --em-id is gone.
* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** `Steer.aim_out`, `moves.IDS` and `p3motion.Lunge` are gone (`steering.LungePath`); `settles` is a number, `along` a name and `blend` signed; `moves.picks` gives `Move`s and `motion.heights` is `motion.places`; combos are entered as main 17; `mhfu_em_move`, `mhfu_em_combo` and `mhfu_em_chain` take new arguments and MOVE, STEER_SPEC, STEER_STATE and EM_OWN have new fields.

### Features

* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** a port's moves go, turn and hit as the donor's ([9e08be6](https://github.com/MHFU-ModKit/modkit/commit/9e08be6de804b6348acef746a4418422738392d6))
* **framework,monster-ai,port-runtime,mhfu,mhfu-port,studio,blender:** a port turns, walks and picks its next move as the donor ([e8eb312](https://github.com/MHFU-ModKit/modkit/commit/e8eb312acc5f992b5621459f42fb832e4171394f))
* **framework:** tables, events and a brain for the claimed monster number ([1a27686](https://github.com/MHFU-ModKit/modkit/commit/1a27686dd54a08317f28a71a3c8991d35fa58076))
* **mhfu-ai-script:** a monster's script as combat sheets ([71118c3](https://github.com/MHFU-ModKit/modkit/commit/71118c3f3bd3d1d303b78f50c88012872ccd5167))
* **mhfu-ai-script:** change a brain by its combat tables ([f49ca66](https://github.com/MHFU-ModKit/modkit/commit/f49ca66133285384652c23c8da7e377be08b6941))
* **mhfu-ai-script:** change a brain by its combat tables ([01692dc](https://github.com/MHFU-ModKit/modkit/commit/01692dc4fc7c99c65354e49d2b21b6b684e7ebaf))
* **mhfu-live,studio:** tools find a port by its number ([6726cce](https://github.com/MHFU-ModKit/modkit/commit/6726cce5dbfebae295190059d5af069fc09506cd))
* **mhfu-port,framework:** the zinogre and the brute are hit where the donor is ([aebf091](https://github.com/MHFU-ModKit/modkit/commit/aebf091a916468fc5f3371486ab71bce9fcf7ee8))
* **mhfu-port,port-runtime,framework:** Espinas hits with his own attacks ([8986bb2](https://github.com/MHFU-ModKit/modkit/commit/8986bb2e1ce940681f2d74cab80955b3b65665f7))
* **mhfu-port,port-runtime:** a port runs on its own number ([3793a59](https://github.com/MHFU-ModKit/modkit/commit/3793a5962255c60525d865a6bb095c2d0b7bc295))
* **mhfu-port,studio,blender:** the rig's bone names tell which bones a moveset drives ([4d2e9d1](https://github.com/MHFU-ModKit/modkit/commit/4d2e9d13d4a7057ea926e1fc4e5c9461ede3d9b7))
* **mhfu-port:** a port's clips have fewer keys, the same motion ([6202d9c](https://github.com/MHFU-ModKit/modkit/commit/6202d9c0379212ab7ba730679db26f80e3b64030))
* **mhfu-port:** convert frontier monsters ([ca943ca](https://github.com/MHFU-ModKit/modkit/commit/ca943ca472e8045dec16ee068c6379eaf73034fc))
* **mhfu-port:** convert frontier monsters, play and check size channels ([8f72715](https://github.com/MHFU-ModKit/modkit/commit/8f72715c376064dd894f736996beb1d315166b94))
* **mhfu-port:** em01 as a second host for own moves ([ce98456](https://github.com/MHFU-ModKit/modkit/commit/ce98456f957f6442a4b112a2f0d63ba9d1f68d3f))
* **mhfu-port:** rubric v2, absolute render judge and a stretch metric ([2783175](https://github.com/MHFU-ModKit/modkit/commit/278317594430650b77c3be94b1f870b80ecd4890))
* **mhfu-port:** splice a Frontier monster's own AI ([50c7bdd](https://github.com/MHFU-ModKit/modkit/commit/50c7bddbbd16339b5f017b3f64525f7b3127ed65))
* **mhfu-port:** splice a Frontier monster's own AI ([8728c2d](https://github.com/MHFU-ModKit/modkit/commit/8728c2df0a27aaff4cebcdd52695b2d9c0e89add))
* **mhfu-port:** who a port replaces is chosen at the install ([29d4e2c](https://github.com/MHFU-ModKit/modkit/commit/29d4e2c965665dcbc7c4075503e8a6ded7c1384a))
* **mhfu,mhfu-live,hud,studio:** a port goes by its own name ([5e5746a](https://github.com/MHFU-ModKit/modkit/commit/5e5746adf92f7209ec8f20e33a9f32da2cc91724))
* **monster-ai:** own moves fire projectiles and light the mouth's flame ([af37007](https://github.com/MHFU-ModKit/modkit/commit/af37007508f6d21f7cca3cd9cfe5f96be7de7811))
* **monster-ai:** own moves fire projectiles; Espinas' fire moves ([861cfd0](https://github.com/MHFU-ModKit/modkit/commit/861cfd04f90857dc26b60e3cdff64351e2e7994a))
* rate hitboxes, clip changes and behaviour against the original ([946050f](https://github.com/MHFU-ModKit/modkit/commit/946050fa6601ab9690ed69ad268909f7ea330005))
* **studio:** a combat table of its own for a situation ([9c5e09d](https://github.com/MHFU-ModKit/modkit/commit/9c5e09d0fa4e16ffd9429b76169fc001c980412a))
* **studio:** a combat table of its own for a situation ([d86b767](https://github.com/MHFU-ModKit/modkit/commit/d86b767baf60cadbc4e89195ed85e812b4b60476))
* **studio:** a move's clip on the hub is a finding ([e3574a6](https://github.com/MHFU-ModKit/modkit/commit/e3574a6658bdf8989344aa27283f60f1f2ebcf5c))
* **studio:** a script's program as combat sheets ([d90d7a4](https://github.com/MHFU-ModKit/modkit/commit/d90d7a4d138ae9e0a2ca7b9d36f5b861399faa94))
* **studio:** combos of your own in a combat table ([9ff7522](https://github.com/MHFU-ModKit/modkit/commit/9ff7522e99ba4735928897349ea15a30e5839fe3))
* **studio:** combos of your own in a combat table ([27bc4ef](https://github.com/MHFU-ModKit/modkit/commit/27bc4eff30d862e776bf68e90b034a6a72f70fca))
* **studio:** one Send puts a monster's script on the stick and into the hunt ([6d038cc](https://github.com/MHFU-ModKit/modkit/commit/6d038cc4dcfd5213873af0c69f1fb3cc357a793e))
* **studio:** one Send puts a monster's script on the stick and into the hunt ([cf4cd48](https://github.com/MHFU-ModKit/modkit/commit/cf4cd48f415bfbe34e05c47bd6340245f98d1e17))
* **studio:** port pick names the clips a person rates ([d09f727](https://github.com/MHFU-ModKit/modkit/commit/d09f727daec0f236850e87d18b72295371f2f4f7))
* **studio:** port pick names the clips a person rates ([601fffc](https://github.com/MHFU-ModKit/modkit/commit/601fffcfb2635b4e8ef523574715063027426c6d))
* **studio:** port rate --original compares a port's fights with the original's ([72fd7eb](https://github.com/MHFU-ModKit/modkit/commit/72fd7ebb5e41079415c3f2e8334bbcae516d8620))
* **studio:** rate a port ([6562318](https://github.com/MHFU-ModKit/modkit/commit/65623188bdae39621b924b14afb63386ba58b3d9))
* **studio:** set the shares of a combat table ([98839b2](https://github.com/MHFU-ModKit/modkit/commit/98839b250d60c8942b22611997c4dfeed99b357f))
* **studio:** split a column of a combat table at a distance ([ba04215](https://github.com/MHFU-ModKit/modkit/commit/ba04215523f9ce11799639fd2152c344ad28b898))
* **studio:** split a column of a combat table at a distance ([4815607](https://github.com/MHFU-ModKit/modkit/commit/4815607d6b61db5b8c1a96a6eb860939a722f54a))
* **studio:** the Brain tab opens on the combat table ([df2a186](https://github.com/MHFU-ModKit/modkit/commit/df2a186bfacf3ffdf3fe08289d0ff9401d724abd))
* **studio:** the Brain tab opens on the combat table ([396624e](https://github.com/MHFU-ModKit/modkit/commit/396624e19825503aaccada807ee84666f613b9c2))
* **studio:** the brain's graph is a view, edits are on the lines and in the tables ([309a1c6](https://github.com/MHFU-ModKit/modkit/commit/309a1c6b394266116e3f42d0ee9e4eda0cb6a9cd))
* **studio:** the brain's graph is a view, edits are on the lines and in the tables ([da7b5be](https://github.com/MHFU-ModKit/modkit/commit/da7b5be37d82eedb67b31eec847b70841c6287a3))
* **studio:** the live part reads every clip change of a fight from the census ([9873d3a](https://github.com/MHFU-ModKit/modkit/commit/9873d3a7a586e7c21455cf78204343801f6c5095))
* **studio:** the static part measures the worst stretch ([3caedc3](https://github.com/MHFU-ModKit/modkit/commit/3caedc3e2b6b97d646dc75b5587908a4484c20af))
* **studio:** the way of a move is off the body's facing, over its size ([a053283](https://github.com/MHFU-ModKit/modkit/commit/a0532830821e8893ded9ed07c8c37a0111ab8e6c))
* **studio:** type the chances of a combat table ([db77438](https://github.com/MHFU-ModKit/modkit/commit/db77438399bb71bb391fb150059637266adf3083))
* **studio:** type the chances of a combat table ([0ca4316](https://github.com/MHFU-ModKit/modkit/commit/0ca4316f0c501faf508a276edec03a64d495eee6))
* **ui-driver:** UX task files, their runner and report ([969cbaa](https://github.com/MHFU-ModKit/modkit/commit/969cbaa34711629dc5b134882bbd449d3a1e06fe))


### Bug Fixes

* **mhfu-ai-script:** a share past 32 draws is refused as it is set ([68cc7b6](https://github.com/MHFU-ModKit/modkit/commit/68cc7b69067e051e464c4ab1d4b332f134e5bb1a))
* **mhfu-ai-script:** pad the nested blocks the game's scan misreads ([ed5a947](https://github.com/MHFU-ModKit/modkit/commit/ed5a9478c67d2b275883933c8d125ce281538367))
* **mhfu-port,port-runtime,studio:** a port's words and records hold still while it plays ([de8ec70](https://github.com/MHFU-ModKit/modkit/commit/de8ec70d8f072395d45aa317de66caf06a816358))
* **mhfu-port,port-runtime,studio:** a rebuilt brain reaches the running game ([e45d13f](https://github.com/MHFU-ModKit/modkit/commit/e45d13fe2cf95140222c327524622f706d3220f2))
* **mhfu-port,studio:** a donor's meshes are listed without MHFU ([8bb7b68](https://github.com/MHFU-ModKit/modkit/commit/8bb7b6898e7635886956e6d53be061897d5b41f6))
* **mhfu-port,studio:** a layout knows how long its clips are ([17f92e0](https://github.com/MHFU-ModKit/modkit/commit/17f92e07520cfcb0c6f6cade65cc9c48f706d15f))
* **mhfu-port,studio:** a layout without its host's pack knows the host's entries ([5ec0a98](https://github.com/MHFU-ModKit/modkit/commit/5ec0a98e4cf2b6573afc902b3de0804082fc9b09))
* **mhfu-port,studio:** one rule says how many hitboxes a hit group holds ([3dbd134](https://github.com/MHFU-ModKit/modkit/commit/3dbd13467fe3ebf2280f71c863d64d0e9c9fd842))
* **mhfu-port,studio:** the port's build writes its hit tables ([c6651da](https://github.com/MHFU-ModKit/modkit/commit/c6651da869502953bc8302ae09ab65eb2cbdf4cf))
* **mhfu-port,studio:** the port's build writes its hit tables, one write a record ([d66725a](https://github.com/MHFU-ModKit/modkit/commit/d66725ad50b7a03384181ab8990a40011dbe267a))
* **mhfu-port:** a pass that plays nothing draws again ([9babb6a](https://github.com/MHFU-ModKit/modkit/commit/9babb6a684c2b481a3d30cad8cc65b9660685d08))
* **mhfu-port:** a pass that plays nothing draws again ([e298983](https://github.com/MHFU-ModKit/modkit/commit/e298983f046cd04efa638f6ba6e71fadf89fa540))
* **mhfu-port:** attacks hit with the donor's volumes, the Zinogre rests on its idle ([ac61b4a](https://github.com/MHFU-ModKit/modkit/commit/ac61b4ae99c22aa951f871dae53d2651d00ca201))
* **mhfu-port:** inject and frontier make everything before they write ([c2c0fc5](https://github.com/MHFU-ModKit/modkit/commit/c2c0fc5f840beb90c067d8118699cd3ea9e25482))
* **mhfu-port:** refuse a second mod of the port and say what a stand-in host does ([008f145](https://github.com/MHFU-ModKit/modkit/commit/008f1453cb63fc23102682c816f9858d45988a33))
* **mhfu-port:** the host's walk plays a clip that walks ([f8b78d5](https://github.com/MHFU-ModKit/modkit/commit/f8b78d577cf88b611b294b5fcefade660c22f308))
* **mhfu-port:** the host's walk plays a clip that walks ([b76402b](https://github.com/MHFU-ModKit/modkit/commit/b76402bfc421ea1e88edbe09e00677f7c6014573))
* **mhfu-port:** the port's moves turn to the hunter as the donor's do ([0a23279](https://github.com/MHFU-ModKit/modkit/commit/0a232797d227039df1f3d955ff8df4ab5607f188))
* **studio,mhfu-port:** a port from Frontier is not spoken of as one from MHP3rd ([f71b4c0](https://github.com/MHFU-ModKit/modkit/commit/f71b4c09e3bed83ee9960d507ed9ead88df1f5fa))
* **studio,mhfu-port:** a port whose brain lists no pair sends its hit tables ([18e0cfb](https://github.com/MHFU-ModKit/modkit/commit/18e0cfb3e7c4e534d0967ac6be77e2d3c64ba7f9))
* **studio:** a changed table stays as wide as the page ([b8ff011](https://github.com/MHFU-ModKit/modkit/commit/b8ff0114600ab41267d27dcf6e4dfcfcfd930ec8))
* **studio:** a climbable wall climbs, and a send no longer stalls the game ([7123277](https://github.com/MHFU-ModKit/modkit/commit/7123277a5ecf99f191ed03ffee41a3a3760d3a68))
* **studio:** a collision pick shows its surface in Selection and is outlined ([e77a967](https://github.com/MHFU-ModKit/modkit/commit/e77a967918541e2f5706965086b451ab875211d1))
* **studio:** a collision pick's hints name what it can do ([b229ec1](https://github.com/MHFU-ModKit/modkit/commit/b229ec1fc3fed05bf0bc66585c72a44d9cf15da1))
* **studio:** a collision pick's surface in Selection; Save starts in the user's documents ([27de2a6](https://github.com/MHFU-ModKit/modkit/commit/27de2a6890b3752c4672bb98290e22f5a9b36d88))
* **studio:** a holding send says its edit landed and what it waits for ([b03f17b](https://github.com/MHFU-ModKit/modkit/commit/b03f17b993e7bbe9c638176a67e2d90927d5dbf3))
* **studio:** a holding send says its edit landed and what it waits for ([f420d5f](https://github.com/MHFU-ModKit/modkit/commit/f420d5f4f8b6cfdde62cb238c6bc2cb5ab70e003))
* **studio:** a judgement file counts once when its folder is named twice ([e53405e](https://github.com/MHFU-ModKit/modkit/commit/e53405e2e601349b17511641c4077be67f06cc59))
* **studio:** a judgement file counts once when its folder is named twice ([1ec455e](https://github.com/MHFU-ModKit/modkit/commit/1ec455ea28699c74d0cfad392817b8e1e20fd481))
* **studio:** a send no longer asks to leave the area for a climbable wall ([0346012](https://github.com/MHFU-ModKit/modkit/commit/0346012d4a929454b5af6c08ad9f91f3c57ab561))
* **studio:** a send says what came of it, a climb asks for the area load ([bd869f6](https://github.com/MHFU-ModKit/modkit/commit/bd869f6e371998edfe71fd7da963a5e99969776c))
* **studio:** a send says what came of it, a climb asks for the area load ([70c6bc2](https://github.com/MHFU-ModKit/modkit/commit/70c6bc259c3b26ef8cd9dc31c7b6b275faf3a7ea))
* **studio:** a send that fails late leaves no new script beside an old library ([39ea840](https://github.com/MHFU-ModKit/modkit/commit/39ea840703d0d015b5fd16f93b9dcb9e1b9a0ca9))
* **studio:** a severed sheet judged on its tail alone counts ([816c73e](https://github.com/MHFU-ModKit/modkit/commit/816c73ee12b162ab8b518627450414a4d3b2a236))
* **studio:** a severed sheet judged on its tail alone counts ([a652d34](https://github.com/MHFU-ModKit/modkit/commit/a652d34a12c29850471b96edac31c08bd96d2375))
* **studio:** a table refuses what does not fit in a port, and holds still while you type ([9970b0a](https://github.com/MHFU-ModKit/modkit/commit/9970b0a2dbe3bdfad651bdad92049db0e88cf5dc))
* **studio:** an agent session keeps new documents in its own folder ([a41467d](https://github.com/MHFU-ModKit/modkit/commit/a41467d6973d2c7c3957047e38d3cc387a2ea985))
* **studio:** an agent session keeps new documents in its own folder ([d297c67](https://github.com/MHFU-ModKit/modkit/commit/d297c678f891075dca7b7d8150b4ab8088bdac7e))
* **studio:** an aim says where it turns ([052d300](https://github.com/MHFU-ModKit/modkit/commit/052d300287f1736dab6f4670b562fed63d1216a8))
* **studio:** attack ids of a port that brings records are the build's to judge ([2a98b98](https://github.com/MHFU-ModKit/modkit/commit/2a98b981aadd418b7bd430c8712b42987d9da18a))
* **studio:** Climbable takes the whole flat wall and works at once ([3c3088c](https://github.com/MHFU-ModKit/modkit/commit/3c3088c247cda012e55bf6f34b6e9580878f1f45))
* **studio:** clip provenance reads where the port PAC lies ([122cbba](https://github.com/MHFU-ModKit/modkit/commit/122cbba3a207f04faa03a64f679012f612a6eb9a))
* **studio:** follow a run that resumes at a padded opener ([ee15745](https://github.com/MHFU-ModKit/modkit/commit/ee157457c9ce7f8b79ce60cb72f65a79ae45c2da))
* **studio:** Follow and Count take the open port's monster ([7498ffd](https://github.com/MHFU-ModKit/modkit/commit/7498ffd381caac5a128ba55f0294226d603dc16f))
* **studio:** next steps and send buttons say what happens ([229a0cc](https://github.com/MHFU-ModKit/modkit/commit/229a0cc180da0f03471525293ac8c37c365c6d05))
* **studio:** next steps follow the edit; the brain's buttons name where it goes ([405be6e](https://github.com/MHFU-ModKit/modkit/commit/405be6e99913ab1143ac810efdcf038210609dff))
* **studio:** push finds the block by its hurtboxes wherever they lie ([2c61d1f](https://github.com/MHFU-ModKit/modkit/commit/2c61d1f73749714fceb64f616e0cbc02dfa6d9ff))
* **studio:** rebuild cached species data of an older schema ([3514de3](https://github.com/MHFU-ModKit/modkit/commit/3514de3eba7dbf23e6bb2f25c694261f59b380c8))
* **studio:** Save of an untitled document starts in the user's Documents ([a15d861](https://github.com/MHFU-ModKit/modkit/commit/a15d86113793cc028174700cea8a62a01d17856b))
* **studio:** the brain tasks accept any weight edit ([14d1a01](https://github.com/MHFU-ModKit/modkit/commit/14d1a01c63ca36de8a36317a997b3330df492627))
* **studio:** the brain tasks accept any weight edit ([b8e34df](https://github.com/MHFU-ModKit/modkit/commit/b8e34df92d35903a3e2243f89c3ac235ed6002c1))
* **studio:** the climb hint goes once the surface is climbable ([8fddcf2](https://github.com/MHFU-ModKit/modkit/commit/8fddcf29f9eb6345874357f52526bbfb97a8d64b))
* **studio:** the first send says how long it really takes ([1a9d842](https://github.com/MHFU-ModKit/modkit/commit/1a9d8429cfe484c46a6fe4a69fd693f1a8e40105))
* **studio:** the port's brain and a send derive one after the other ([7461ca9](https://github.com/MHFU-ModKit/modkit/commit/7461ca9ce0023e665d1061423eb5891e8dc38f8d))
* **studio:** the window stays usable while a port's own moves are worked out ([f9286d1](https://github.com/MHFU-ModKit/modkit/commit/f9286d100c19bfb6a5ba48a5bec7a578c4c23ef3))
* **studio:** the window stays usable while a port's own moves are worked out ([1336352](https://github.com/MHFU-ModKit/modkit/commit/1336352e57d099b67dcb77f37ab3a946d245cc85))
* **studio:** translucent layers write no depth; the picked collision shows ([699acf8](https://github.com/MHFU-ModKit/modkit/commit/699acf8a92a3475341bfcb474cc35a35bead5833))
* **studio:** translucent layers write no depth; the picked collision shows ([24dc9b9](https://github.com/MHFU-ModKit/modkit/commit/24dc9b978d6f6ce02bce5c8b5b770d094d4efdba))
* **studio:** what a combo takes over comes back with it, and nothing else ([88c4cf2](https://github.com/MHFU-ModKit/modkit/commit/88c4cf261996403aaf5b3444ee32cee337b5a640))
* **ui-driver:** a control the app replaced ends the step ([d70b799](https://github.com/MHFU-ModKit/modkit/commit/d70b7999977cdbb618b9426edcb11a2629736e4f))
* **ui-driver:** an outline line starts with its target; menus have items; titles as shown ([17e02ee](https://github.com/MHFU-ModKit/modkit/commit/17e02ee0de0d17ab14392ea8a3ee6718b9505ebc))


### Documentation

* **repo:** the hit block and the port brain in place of the old way ([2b4f16b](https://github.com/MHFU-ModKit/modkit/commit/2b4f16bb89aa06b8032a2f5aae9748b338373abe))
* **studio:** a send's outcome may come later ([a5d1093](https://github.com/MHFU-ModKit/modkit/commit/a5d109304854c24b3a8aa9fce27ca221f4b694d5))
* **studio:** port rate --original ([a33266e](https://github.com/MHFU-ModKit/modkit/commit/a33266ef8d55a0b97792d0c74e3dcb3b2c80f440))
* **studio:** the Brain tab edits an open brain file ([5ea4676](https://github.com/MHFU-ModKit/modkit/commit/5ea4676bf2b833212845fe17251c32aca89bd529))
* **studio:** the Brain tab edits an open brain file ([318d047](https://github.com/MHFU-ModKit/modkit/commit/318d047748c1c4269b7f7e20701ebf1f9714c766))


### Code Refactoring

* **mhfu-port,studio:** a port brings its own attack records ([dd27f1a](https://github.com/MHFU-ModKit/modkit/commit/dd27f1a0fa10f133b3713adb58de8eeb0ccc950a))
* **mhfu-port,studio:** one build for every source game ([841b4bd](https://github.com/MHFU-ModKit/modkit/commit/841b4bdee4e2b61c8f3184f7d91857f6ce8ea5e3))
* **mhfu-port,studio:** one build mode, the donor's own rig and skin ([72e50bd](https://github.com/MHFU-ModKit/modkit/commit/72e50bd4141d5fbdf1861f952ad1854f466f2142))
* **mhfu-port:** one row per host species ([7f15b42](https://github.com/MHFU-ModKit/modkit/commit/7f15b42aece03d4b42d1e85cee2d9900f4eda7a7))
* **mhfu-port:** refuse schema 1 and the keys that ended a pair move ([fc29910](https://github.com/MHFU-ModKit/modkit/commit/fc2991050b0e8a7a9eb79a785bb2e367a72a8d40))
* **mhfu-port:** the build's port rules are listed once and the studio shows that list ([5917a24](https://github.com/MHFU-ModKit/modkit/commit/5917a24d02a9d9214fabd692ecf956f15555e85e))

## [0.1.1](https://github.com/MHFU-ModKit/modkit/compare/studio-v0.1.0...studio-v0.1.1) (2026-12-01)


### Features

* **studio:** check_file and a synthetic map schema corpus ([d689223](https://github.com/MHFU-ModKit/modkit/commit/d68922389e73bd58f1eed68dafc9a6c219604cf1))
* **studio:** skip the image build in run.sh when CI built it ([d36cbd2](https://github.com/MHFU-ModKit/modkit/commit/d36cbd28ef599ef7b7672ee2031f508597eb6120))


### Bug Fixes

* **repo:** declare license-files for every module and test the wheel metadata ([e99700b](https://github.com/MHFU-ModKit/modkit/commit/e99700b55b7b4b138e4ea2ba28fddcbe87275e2c))
* **studio:** qt job reuses the runner's uv cache in the container ([e9169b3](https://github.com/MHFU-ModKit/modkit/commit/e9169b3aa8c2d19b8a16189bd49b91edee86e6f3))
* **studio:** the tooltip and move preview styles are whole again ([ff6be95](https://github.com/MHFU-ModKit/modkit/commit/ff6be95e949547bc540e2a0b3c705bf0ac7058c2))
* **studio:** the window owns every widget it makes ([7e447ec](https://github.com/MHFU-ModKit/modkit/commit/7e447ec8317f689a8b00dffb07aa5dc9ca8cd230))
* **studio:** the window owns every widget it makes ([3c702bb](https://github.com/MHFU-ModKit/modkit/commit/3c702bb5ff96cd7fec01c5058de43b5bb512f8f3))
* **studio:** theme.apply installs its style once and skips a theme already shown ([e1836b5](https://github.com/MHFU-ModKit/modkit/commit/e1836b57533fef807f272de375af823e038515fc))
* **studio:** theme.apply styles once; the tooltip rule is whole again ([3e4d4ab](https://github.com/MHFU-ModKit/modkit/commit/3e4d4ab03cd4b7ac6024941252d25af5c7b04f83))


### Documentation

* **studio:** the port library's path in the runtime docstring ([fe4a457](https://github.com/MHFU-ModKit/modkit/commit/fe4a457883fc7e11f1a6ff49939dcc80e72a3cb4))
