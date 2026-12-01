# Changelog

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
