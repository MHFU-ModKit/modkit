# Changelog

## [0.3.1](https://github.com/MHFU-ModKit/modkit/compare/mhp-formats-v0.3.0...mhp-formats-v0.3.1) (2027-01-02)


### Features

* **mhfu-port:** convert frontier monsters ([ca943ca](https://github.com/MHFU-ModKit/modkit/commit/ca943ca472e8045dec16ee068c6379eaf73034fc))
* **mhfu-port:** projectiles fly as meshes of the donor ([6dba820](https://github.com/MHFU-ModKit/modkit/commit/6dba820f46d1e677e15b802b9f837adc2eb7245e))
* **mhfu-port:** projectiles fly as meshes of the donor ([1bdb446](https://github.com/MHFU-ModKit/modkit/commit/1bdb44690a979e6cf3f356fcf38c056b5d4ca318))
* **mhp-formats:** a pack's slot table offsets ([8e4efa5](https://github.com/MHFU-ModKit/modkit/commit/8e4efa589d6eb81cda0de077e963d9a0398bbd40))
* **mhp-formats:** read frontier models and clips, name the size channels ([aea0d6d](https://github.com/MHFU-ModKit/modkit/commit/aea0d6ddf2983edc3c50c7100aaf26ff667c99e1))
* **mhp-formats:** the GE command that keeps a draw from writing depth ([a2691b0](https://github.com/MHFU-ModKit/modkit/commit/a2691b02be4f33c1eb4267f9fbe52059f0f0ff60))
* **studio:** port pick names the clips a person rates ([d09f727](https://github.com/MHFU-ModKit/modkit/commit/d09f727daec0f236850e87d18b72295371f2f4f7))


### Bug Fixes

* **studio:** a climbable wall climbs, and a send no longer stalls the game ([7123277](https://github.com/MHFU-ModKit/modkit/commit/7123277a5ecf99f191ed03ffee41a3a3760d3a68))
* **studio:** an agent session keeps new documents in its own folder ([a41467d](https://github.com/MHFU-ModKit/modkit/commit/a41467d6973d2c7c3957047e38d3cc387a2ea985))


### Documentation

* **mhp-formats:** what makes a wall climbable ([58ea54a](https://github.com/MHFU-ModKit/modkit/commit/58ea54aa648c4f75c86f41acac2e64ae486711c1))

## [0.3.0](https://github.com/MHFU-ModKit/modkit/compare/mhp-formats-v0.2.0...mhp-formats-v0.3.0) (2026-11-30)


### ⚠ BREAKING CHANGES

* **mhp-formats:** mhp_formats.pmo.Vec3 and mhp_formats.skeleton.Vec3 -> mhp_formats.Vec3.
* **mhp-formats:** names left out of a submodule's __all__ are private; modkit-ci api lists them.

### Documentation

* **mhp-formats:** README at the module template ([946d356](https://github.com/MHFU-ModKit/modkit/commit/946d35640c14821ad2292ff330c6a3614dfa27e6))


### Code Refactoring

* **mhp-formats:** each submodule declares __all__ ([a208965](https://github.com/MHFU-ModKit/modkit/commit/a2089654c84a5e43d578666e8af84b24819af4c0))
* **mhp-formats:** pmo and skeleton no longer export Vec3 ([14446f7](https://github.com/MHFU-ModKit/modkit/commit/14446f74bbb3648d2a20ddb32d165b1981e4c0de))

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/mhp-formats-v0.1.0...mhp-formats-v0.2.0) (2026-11-29)


### ⚠ BREAKING CHANGES

* **mhp-formats:** public attributes renamed to descriptive ones; file keys are unchanged.
* **mhp-formats:** public names and parameters renamed to descriptive ones; keyword callers use the new names.

### Bug Fixes

* **repo:** declare license-files for every module and test the wheel metadata ([e99700b](https://github.com/MHFU-ModKit/modkit/commit/e99700b55b7b4b138e4ea2ba28fddcbe87275e2c))


### Code Refactoring

* **mhp-formats:** descriptive attribute names ([d2f4d18](https://github.com/MHFU-ModKit/modkit/commit/d2f4d183199c62688ef350e2231e0e3b8d69552c))
* **mhp-formats:** descriptive names ([d1a4a13](https://github.com/MHFU-ModKit/modkit/commit/d1a4a131fe0e8d94aaed5c41fe384bed7493a939))
