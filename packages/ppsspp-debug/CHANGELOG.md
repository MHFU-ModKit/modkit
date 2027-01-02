# Changelog

## [0.3.0](https://github.com/MHFU-ModKit/modkit/compare/ppsspp-debug-v0.2.0...ppsspp-debug-v0.3.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **ppsspp-debug:** `Lane.root` has no fixed default: it is `lanes` in `cache_home()` when the lane is made.

### Features

* **ppsspp-debug:** call a game's functions on a memory snapshot, with no game running ([6e46c74](https://github.com/MHFU-ModKit/modkit/commit/6e46c74402d230a75bd69e16ff53ebe93a964908))
* **ppsspp-debug:** take a game's memory and replay its functions on it ([d8ff201](https://github.com/MHFU-ModKit/modkit/commit/d8ff201e6dbf9e0d03c42547419350a3ae651ec9))


### Bug Fixes

* **ppsspp-debug:** a paused block lets the game run on beside another client ([0d8b5a1](https://github.com/MHFU-ModKit/modkit/commit/0d8b5a18b32446690c062bc787058a0d842892ef))
* **ppsspp-debug:** a paused block lets the game run on beside another client ([a5af8d8](https://github.com/MHFU-ModKit/modkit/commit/a5af8d829a4f7034e7b4f95ea5a444b19e35b0c1))
* **ppsspp-debug:** lanes live in $MODKIT_CACHE like the rest of modkit's cache ([b943c91](https://github.com/MHFU-ModKit/modkit/commit/b943c9167bf4185b3732273a82421e55561e7f98))

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/ppsspp-debug-v0.1.0...ppsspp-debug-v0.2.0) (2026-12-01)


### ⚠ BREAKING CHANGES

* **ppsspp-debug:** names left out of a submodule's __all__ are private; modkit-ci api lists them.
* **ppsspp-debug:** public names and parameters renamed to descriptive ones; keyword callers use the new names.

### Bug Fixes

* **repo:** declare license-files for every module and test the wheel metadata ([e99700b](https://github.com/MHFU-ModKit/modkit/commit/e99700b55b7b4b138e4ea2ba28fddcbe87275e2c))


### Documentation

* **ppsspp-debug:** ThreadedFake in the testing section ([985377c](https://github.com/MHFU-ModKit/modkit/commit/985377c94b18611424bf89e8a3b2b5b77ec362ec))


### Code Refactoring

* **ppsspp-debug:** descriptive names ([95b8bb3](https://github.com/MHFU-ModKit/modkit/commit/95b8bb3e6e1dc4f51cf882e981727dc91d909a13))
* **ppsspp-debug:** each submodule declares __all__ ([deaddc2](https://github.com/MHFU-ModKit/modkit/commit/deaddc2156cca1e1dc71ed6db4dd16fc6724ea76))
