# Changelog

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/hud-v0.1.1...hud-v0.2.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **mhfu:** SPECIES_TABLE moves from 0x09BB87C0 to 0x09BB89B0, and SPECIES loses COOLDOWNS, WEIGHTS, ACTION_LIST, RANGE_PARAMS, SCALARS and ATTACK_PATTERNS.

### Features

* **framework:** a claimed number has a vtable of its own and the latch ([37576b2](https://github.com/MHFU-ModKit/modkit/commit/37576b28b18bc1683f8f5578bfc74ea58c980146))
* **framework:** tables, events and a brain for the claimed monster number ([1a27686](https://github.com/MHFU-ModKit/modkit/commit/1a27686dd54a08317f28a71a3c8991d35fa58076))
* **mhfu,mhfu-live,hud,studio:** a port goes by its own name ([5e5746a](https://github.com/MHFU-ModKit/modkit/commit/5e5746adf92f7209ec8f20e33a9f32da2cc91724))


### Bug Fixes

* **hud:** a ported monster goes by its port's name ([0dfc13a](https://github.com/MHFU-ModKit/modkit/commit/0dfc13a3fde1405e20e8233bb3eca8d1303e30e9))
* **hud:** the out-dir guard from ui_driver.outdir ([a6e0871](https://github.com/MHFU-ModKit/modkit/commit/a6e08710446c2fed811344e39398ce05f3a95d5d))
* **hud:** the out-dir guard from ui_driver.outdir ([1198d53](https://github.com/MHFU-ModKit/modkit/commit/1198d5377598db4e895702778c30329080c721b3))
* **mhfu:** SPECIES_TABLE starts at the species' own row ([bb221ce](https://github.com/MHFU-ModKit/modkit/commit/bb221ce13ae65db642576f6e2feb0675283b9a59))
* **mhfu:** the species list follows sign extends and maps the size calls ([c5822ef](https://github.com/MHFU-ModKit/modkit/commit/c5822ef831c08c1060a58175bfc1edded6ad8912))

## [0.1.1](https://github.com/MHFU-ModKit/modkit/compare/hud-v0.1.0...hud-v0.1.1) (2026-12-01)


### Bug Fixes

* **repo:** declare license-files for every module and test the wheel metadata ([e99700b](https://github.com/MHFU-ModKit/modkit/commit/e99700b55b7b4b138e4ea2ba28fddcbe87275e2c))
