# Changelog

## [0.3.1](https://github.com/MHFU-ModKit/modkit/compare/mhp-formats-v0.3.0...mhp-formats-v0.3.1) (2026-12-06)


### Features

* **mhp-formats:** hypothesis strategies for every format ([5e0314b](https://github.com/MHFU-ModKit/modkit/commit/5e0314bd47fd469c522c4ec308afd419a5c9d550))
* **repo:** modkit-ci mutate, mutmut on demand ([ed149cc](https://github.com/MHFU-ModKit/modkit/commit/ed149ccdb2316a8582441622f7586f51ef236271))


### Bug Fixes

* **mhp-formats:** a size record of 0 is not one, the zero fill reads like it ([87115cc](https://github.com/MHFU-ModKit/modkit/commit/87115ccebd89d242cb88fc58fe97879d922ff627))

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
