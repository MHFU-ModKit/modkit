# Changelog

## [0.3.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-live-v0.2.0...mhfu-live-v0.3.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **mhfu:** name all an attack record does to a hunter
* **mhfu-port:** a port file with `replace` no longer loads; install with `--replace`.
* **mhfu-port,port-runtime:** `<name>_hit.lua` has a new layout and needs `mhfu.api_version` 24; rebuild every port. A port on the Tigrex leaves the Tigrex as it is; remove a `mods/brain_row_75.lua` an earlier build left on the stick. FRAMEWORK_BUDGET goes from 452884 to 452948 (mhfu.addr.RESERVED_BYTES).
* **mhfu:** SPECIES_TABLE moves from 0x09BB87C0 to 0x09BB89B0, and SPECIES loses COOLDOWNS, WEIGHTS, ACTION_LIST, RANGE_PARAMS, SCALARS and ATTACK_PATTERNS.
* **framework:** mhfu.inject_relocate, inject_now and inject_locate are removed, port.define takes neither orig nor fid, and mhfu_port needs api_version 21.
* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** `Steer.aim_out`, `moves.IDS` and `p3motion.Lunge` are gone (`steering.LungePath`); `settles` is a number, `along` a name and `blend` signed; `moves.picks` gives `Move`s and `motion.heights` is `motion.places`; combos are entered as main 17; `mhfu_em_move`, `mhfu_em_combo` and `mhfu_em_chain` take new arguments and MOVE, STEER_SPEC, STEER_STATE and EM_OWN have new fields.
* **mhfu-live:** mhfu_live.blocks, mhfu_live.framework.WINDOW and mhfu_live.moves.own_registry are gone; mhfu.blocks has them.
* **mhfu-live:** `faces` and `wall_climbs` take the surface ids that climb; `CLIMB_MATERIALS` is gone.

### Features

* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** a port's moves go, turn and hit as the donor's ([9e08be6](https://github.com/MHFU-ModKit/modkit/commit/9e08be6de804b6348acef746a4418422738392d6))
* **framework:** a port's file is served when the game loads it ([637f0e5](https://github.com/MHFU-ModKit/modkit/commit/637f0e56a75abab49a6273f3e9b7d5bdedc06960))
* **framework:** tables, events and a brain for the claimed monster number ([1a27686](https://github.com/MHFU-ModKit/modkit/commit/1a27686dd54a08317f28a71a3c8991d35fa58076))
* **mhfu-live,studio:** tools find a port by its number ([6726cce](https://github.com/MHFU-ModKit/modkit/commit/6726cce5dbfebae295190059d5af069fc09506cd))
* **mhfu-live:** a census event holds the monster's size ([bc0ee44](https://github.com/MHFU-ModKit/modkit/commit/bc0ee44a04f501ea0288d2b09282a9265ff5ab50))
* **mhfu-live:** a census event says where the monster and the hunter stood ([be6dfc0](https://github.com/MHFU-ModKit/modkit/commit/be6dfc099a0c8ff60323eb841b4a838211f28904))
* **mhfu-live:** a played attack goes through the species' own spawner ([3dddbb3](https://github.com/MHFU-ModKit/modkit/commit/3dddbb33cc8c124dc260dc7b9c9b9776033df208))
* **mhfu-live:** the hit census logs every clip start with the clip it ends ([670e31f](https://github.com/MHFU-ModKit/modkit/commit/670e31f1571107e77eae27ec222e37fb906f4f6f))
* **mhfu-port,monster-ai:** turn a donor's launches into the port's projectiles ([4da7e75](https://github.com/MHFU-ModKit/modkit/commit/4da7e7540ead6ca00d89946fba219e567a837fcc))
* **mhfu-port,port-runtime:** a port runs on its own number ([3793a59](https://github.com/MHFU-ModKit/modkit/commit/3793a5962255c60525d865a6bb095c2d0b7bc295))
* **mhfu-port:** who a port replaces is chosen at the install ([29d4e2c](https://github.com/MHFU-ModKit/modkit/commit/29d4e2c965665dcbc7c4075503e8a6ded7c1384a))
* **mhfu,mhfu-live,hud,studio:** a port goes by its own name ([5e5746a](https://github.com/MHFU-ModKit/modkit/commit/5e5746adf92f7209ec8f20e33a9f32da2cc91724))
* **monster-ai:** own moves fire projectiles and light the mouth's flame ([af37007](https://github.com/MHFU-ModKit/modkit/commit/af37007508f6d21f7cca3cd9cfe5f96be7de7811))
* **monster-ai:** own moves fire projectiles; Espinas' fire moves ([861cfd0](https://github.com/MHFU-ModKit/modkit/commit/861cfd04f90857dc26b60e3cdff64351e2e7994a))
* rate hitboxes, clip changes and behaviour against the original ([946050f](https://github.com/MHFU-ModKit/modkit/commit/946050fa6601ab9690ed69ad268909f7ea330005))
* **studio:** rate a port ([6562318](https://github.com/MHFU-ModKit/modkit/commit/65623188bdae39621b924b14afb63386ba58b3d9))
* **ui-driver:** UX task files, their runner and report ([969cbaa](https://github.com/MHFU-ModKit/modkit/commit/969cbaa34711629dc5b134882bbd449d3a1e06fe))


### Bug Fixes

* **mhfu-live:** --port is refused for a row no port has a number beside ([e9e49fc](https://github.com/MHFU-ModKit/modkit/commit/e9e49fc8897af2a2cb3a19878e06f34d13edb396))
* **mhfu-live:** a cold boot that did not load the build is an error ([74b9978](https://github.com/MHFU-ModKit/modkit/commit/74b9978085397339491aa2fc087a9b4ee7856f92))
* **mhfu-live:** a route climbs what the hunter climbs, by wall class ([63ec8d1](https://github.com/MHFU-ModKit/modkit/commit/63ec8d19c8e38814230e77fbe400a6dc83241506))
* **mhfu-live:** a scenario builds a port again when Frontier's folders change ([f08bbfb](https://github.com/MHFU-ModKit/modkit/commit/f08bbfb66830cf0d4a7712bc59f8ecde2b00cff6))
* **mhfu-live:** a scenario may name the Tigrex beside a port its mod defines ([7904550](https://github.com/MHFU-ModKit/modkit/commit/7904550de236cf80e2a6d05db6bdc3c1ab2ab883))
* **mhfu-live:** brain push and restore leave no row in a container they reuse ([0bd0ea3](https://github.com/MHFU-ModKit/modkit/commit/0bd0ea342f175dba358f58248407beedebbaf453))
* **mhfu-live:** hitbox show reads a port's records from its block ([34d9f2e](https://github.com/MHFU-ModKit/modkit/commit/34d9f2ea52389b13ddb96d64d33f003afa5675bf))
* **mhfu-live:** two runs may build one port at once ([ecd99dd](https://github.com/MHFU-ModKit/modkit/commit/ecd99dd47b51c04c84818ec854f15cb5d3d058cd))
* **mhfu-port,studio:** the port's build writes its hit tables ([c6651da](https://github.com/MHFU-ModKit/modkit/commit/c6651da869502953bc8302ae09ab65eb2cbdf4cf))
* **mhfu-port:** only the install names its --no-mod ([82c2e88](https://github.com/MHFU-ModKit/modkit/commit/82c2e88f8ecd87163bada6387aac9730eb12112f))
* **mhfu-port:** refuse a second mod of the port and say what a stand-in host does ([008f145](https://github.com/MHFU-ModKit/modkit/commit/008f1453cb63fc23102682c816f9858d45988a33))
* **mhfu-port:** the port's moves turn to the hunter as the donor's do ([0a23279](https://github.com/MHFU-ModKit/modkit/commit/0a232797d227039df1f3d955ff8df4ab5607f188))
* **mhfu,mhfu-live:** scenarios with a built port bind it by its own number ([0750813](https://github.com/MHFU-ModKit/modkit/commit/0750813d0a943d106114068cfb53729a42c5a529))
* **mhfu:** every species' whole attack table, em01 and em33 included ([b35a110](https://github.com/MHFU-ModKit/modkit/commit/b35a11007fa578204df1932e7f6e0a22e152941e))
* **mhfu:** SPECIES_TABLE starts at the species' own row ([bb221ce](https://github.com/MHFU-ModKit/modkit/commit/bb221ce13ae65db642576f6e2feb0675283b9a59))
* **mhfu:** the species list follows sign extends and maps the size calls ([c5822ef](https://github.com/MHFU-ModKit/modkit/commit/c5822ef831c08c1060a58175bfc1edded6ad8912))
* **monster-ai:** a projectile leaves along the move's heading, not the clip's turn ([2d21a0b](https://github.com/MHFU-ModKit/modkit/commit/2d21a0bb38369d992b597dd053e055cf779d3518))
* **studio:** a climbable wall climbs, and a send no longer stalls the game ([7123277](https://github.com/MHFU-ModKit/modkit/commit/7123277a5ecf99f191ed03ffee41a3a3760d3a68))
* **studio:** an agent session keeps new documents in its own folder ([a41467d](https://github.com/MHFU-ModKit/modkit/commit/a41467d6973d2c7c3957047e38d3cc387a2ea985))


### Documentation

* **mhfu-live:** a steer's total and window for an aim ([284931c](https://github.com/MHFU-ModKit/modkit/commit/284931c8aa2e77b21dbba29053f47cc0493950be))
* **mhfu-live:** every port has its own skeleton ([cf6daa8](https://github.com/MHFU-ModKit/modkit/commit/cf6daa8070202120a30feea17c99be951b851740))
* **repo:** the hit block and the port brain in place of the old way ([2b4f16b](https://github.com/MHFU-ModKit/modkit/commit/2b4f16bb89aa06b8032a2f5aae9748b338373abe))


### Code Refactoring

* **mhfu-live:** the search for the framework's blocks is mhfu.blocks alone ([ac0f297](https://github.com/MHFU-ModKit/modkit/commit/ac0f2973726a7d379d118cc40798a4c21318709b))
* **mhfu:** name all an attack record does to a hunter ([b2ee5a6](https://github.com/MHFU-ModKit/modkit/commit/b2ee5a6c8a2316c9a46f85c029c28ca56dd9dd1d))

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-live-v0.1.0...mhfu-live-v0.2.0) (2026-12-01)


### ⚠ BREAKING CHANGES

* **mhfu-live:** mhfu_live.teleport.Vec3 -> mhfu.points.Vec3.
* **mhfu-live:** names left out of a submodule's __all__ are private; modkit-ci api lists them.
* **mhfu-live:** mhfu_live.route.Gate(stage, target, trigger, radius, height, dest, yaw, address, end) -> Gate(stage, exit); the fields are exit.target, exit.trigger, exit.radius, exit.height, exit.dest, exit.yaw and exit.base; Gate.from_exit is gone.

### Documentation

* **mhfu-live:** README at the module template ([9ac5da7](https://github.com/MHFU-ModKit/modkit/commit/9ac5da7e8d23025420e9e6ff554568f5237ffb90))
* **mhfu-live:** the status of the automation ([11ad158](https://github.com/MHFU-ModKit/modkit/commit/11ad15826f1832dadc93bbd696054deab02b5752))


### Code Refactoring

* **mhfu-live:** a Gate holds its mhfu.stage.Exit ([dc58365](https://github.com/MHFU-ModKit/modkit/commit/dc583654e26b2818d7f5c066988ba16a61a92e92))
* **mhfu-live:** each submodule declares __all__ ([06cebb2](https://github.com/MHFU-ModKit/modkit/commit/06cebb2619909a57ee5c5e0c180a2a045e537b2d))
* **mhfu-live:** Vec3 comes from mhfu.points ([47cb736](https://github.com/MHFU-ModKit/modkit/commit/47cb736c95939d52be892e6d26055c986cb56c16))
