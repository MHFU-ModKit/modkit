# Changelog

## [0.3.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-port-v0.2.0...mhfu-port-v0.3.0) (2026-12-06)


### ⚠ BREAKING CHANGES

* **mhfu-port:** scorecard version 2; a version 1 scorecard is refused, rate the port again.

### Features

* **mhfu-live:** mhfu scenario run ([227900a](https://github.com/MHFU-ModKit/modkit/commit/227900a3e8ab7bd5ce2f45dbe7caa401ebf65090))
* **mhfu-port:** hypothesis strategies ([4e8bd69](https://github.com/MHFU-ModKit/modkit/commit/4e8bd695bcbe74ef20c0bb08fa33a68e125f198d))
* **mhfu-port:** inject writes a manifest's spliced brain ([38c842d](https://github.com/MHFU-ModKit/modkit/commit/38c842dbea504841e7fc28641de952092f3660eb))
* **mhfu-port:** port scorecards, judgements and the rubric ([4362949](https://github.com/MHFU-ModKit/modkit/commit/4362949c9274bbfc41d690c55c60cb90596d2060))
* **mhfu-port:** port scorecards, judgements and the rubric ([2a037a3](https://github.com/MHFU-ModKit/modkit/commit/2a037a30e674ef7691733b6b71ed0db61cc50817))
* **mhfu-port:** rubric v2 judges render absolutely and adds stretch ([517fa17](https://github.com/MHFU-ModKit/modkit/commit/517fa17389a21ee07ea7d9ea7ce145662cac6103))
* **mhfu-port:** rubric v2, absolute render judge and a stretch metric ([2783175](https://github.com/MHFU-ModKit/modkit/commit/278317594430650b77c3be94b1f870b80ecd4890))
* **mhfu-port:** scorecards record their scenario files; splice_report; Synthetic in testing ([d60f2be](https://github.com/MHFU-ModKit/modkit/commit/d60f2be0f3b4e69599edb661c3988b4d45121cb1))
* **mhfu-port:** the silhouette criterion weighs 0.20 ([5b159a3](https://github.com/MHFU-ModKit/modkit/commit/5b159a335c9bab079b7e8276a683fafa6ae09e87))
* **mhfu,mhfu-port,mhfu-live:** port facts from inject --report, built ports cached ([35e0078](https://github.com/MHFU-ModKit/modkit/commit/35e007805e00546b6c9d70ce0f16edcdf2fff4e3))
* **studio:** rate a port ([6562318](https://github.com/MHFU-ModKit/modkit/commit/65623188bdae39621b924b14afb63386ba58b3d9))


### Bug Fixes

* **mhfu-port:** a judgement's check asks only the criteria a sheet was asked for ([02d6cfb](https://github.com/MHFU-ModKit/modkit/commit/02d6cfbfd39cae45767410be157d0ff6e26ecaa8))
* **mhfu-port:** a manifest that is not UTF-8 is a ManifestError ([7b897b1](https://github.com/MHFU-ModKit/modkit/commit/7b897b1e1d4f956d3b6ee4a1de26ca08a6380efe))
* **mhfu-port:** one resolution for a donor clip placed in two entries ([d7454ea](https://github.com/MHFU-ModKit/modkit/commit/d7454ea0e6d0f20a7fd49da2b6ad0d18570e6850))
* **studio:** a severed sheet judged on its tail alone counts ([816c73e](https://github.com/MHFU-ModKit/modkit/commit/816c73ee12b162ab8b518627450414a4d3b2a236))


### Documentation

* **mhfu-port:** a docstring on each scorecard command ([756b6cb](https://github.com/MHFU-ModKit/modkit/commit/756b6cb6d663fa82b442c7e1ee3453fef7e10a49))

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
