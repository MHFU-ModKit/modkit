# Changelog

## [0.2.1](https://github.com/MHFU-ModKit/modkit/compare/ppsspp-debug-v0.2.0...ppsspp-debug-v0.2.1) (2026-12-05)


### Features

* **framework:** FW_STATUS heartbeats and counters ([e35c6bf](https://github.com/MHFU-ModKit/modkit/commit/e35c6bfd3e7a602bf90a229bb481023e1847d32d))
* **mhfu-live:** mhfu scenario run ([227900a](https://github.com/MHFU-ModKit/modkit/commit/227900a3e8ab7bd5ce2f45dbe7caa401ebf65090))
* **ppsspp-debug:** hold_lock, the one flock ([2e7d1b2](https://github.com/MHFU-ModKit/modkit/commit/2e7d1b226f8ebe70a7dd1563b0b6292f35614c08))
* **ppsspp-debug:** lane lock ([5658540](https://github.com/MHFU-ModKit/modkit/commit/56585403fbc1a52ef44e04cd2eefc2dd3181ef71))
* **ppsspp-debug:** typed thread and module lists ([432c883](https://github.com/MHFU-ModKit/modkit/commit/432c883fcfda37fac791ff614db4a3e88d515e6a))


### Bug Fixes

* **ppsspp-debug,mhfu-live:** pause asks again for a swallowed stop, a failed run keeps how far it got ([2621fff](https://github.com/MHFU-ModKit/modkit/commit/2621fffa1a1777470ac09bb32e2340e076a6699e))
* **ppsspp-debug,mhfu-live:** wait_for_game waits until the CPU takes requests ([d6aa331](https://github.com/MHFU-ModKit/modkit/commit/d6aa33124ed2caeaba45a1a3f3b016feb82657c7))


### Documentation

* **framework,ppsspp,ppsspp-debug,mhfu-live:** a savestate carries a running framework ([a647633](https://github.com/MHFU-ModKit/modkit/commit/a64763369ce01337dd71bffbd362b3c22ece1a76))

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
