# Changelog

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/ui-driver-v0.1.0...ui-driver-v0.2.0) (2026-12-05)


### ⚠ BREAKING CHANGES

* **ui-driver:** ui_driver.qt.pump.CHECK, ui_driver.qt.backend.CHANGED_LIMIT and ui_driver.qt.backend.FIND_LIMIT are gone; use ui_driver.parts.

### Features

* **hud:** regions and hud --agent ([8443200](https://github.com/MHFU-ModKit/modkit/commit/8443200579c84fbc7d03e8df725900835f04497e))
* **repo:** hunt GUI bugs over the driver ([3da366c](https://github.com/MHFU-ModKit/modkit/commit/3da366cc79a6f0c72bda4e3717fa9c1a8b3271b4))
* **studio:** every control has a name ([8172303](https://github.com/MHFU-ModKit/modkit/commit/81723030194439c59fffe503238376f9a425c475))
* **ui-driver:** a serve helper and containers in task paths ([c655c47](https://github.com/MHFU-ModKit/modkit/commit/c655c4722f099fc3d42c02ba0f39c45084d5f272))
* **ui-driver:** a wait reports the events of the wait ([d84f47f](https://github.com/MHFU-ModKit/modkit/commit/d84f47f5d269909810550217b8f51b48849c6b97))
* **ui-driver:** drive the studio offscreen over a socket ([63a2702](https://github.com/MHFU-ModKit/modkit/commit/63a27023787a15c352f1520dd4a7dff9ec24550e))
* **ui-driver:** protocol, transport and client ([f434c8d](https://github.com/MHFU-ModKit/modkit/commit/f434c8dc7b987893ae0cb369fb1ac2b33dd924db))
* **ui-driver:** task files, the runner and the report ([578843a](https://github.com/MHFU-ModKit/modkit/commit/578843aa54c6dbe7da98bd7af0cd2dd00218af33))
* **ui-driver:** the out-dir guard ([382ccd7](https://github.com/MHFU-ModKit/modkit/commit/382ccd75df4368a3e77e178e830ccd346895ab20))
* **ui-driver:** the Qt backend ([09b8ebc](https://github.com/MHFU-ModKit/modkit/commit/09b8ebc8f45628bef234916397bc42cfa60ee6fe))
* **ui-driver:** transient controls and placeholders in step parameters ([6bc3d91](https://github.com/MHFU-ModKit/modkit/commit/6bc3d91b2eb00ece9e973d47ccd41d87ac7c7dd3))
* **ui-driver:** UX task files, their runner and report ([969cbaa](https://github.com/MHFU-ModKit/modkit/commit/969cbaa34711629dc5b134882bbd449d3a1e06fe))


### Bug Fixes

* **ui-driver:** a menu bar's overflow menu is no root of its own ([7e12e43](https://github.com/MHFU-ModKit/modkit/commit/7e12e430f7f32c81c205a037d7abed982690f1a9))
* **ui-driver:** a short timeout is the wait for idle, not the UI thread's answer time ([36b154b](https://github.com/MHFU-ModKit/modkit/commit/36b154b9cb192cc566b1b3beff8331cee9a5943a))
* **ui-driver:** close lets the reply in flight out before it ends the connections ([4f58f38](https://github.com/MHFU-ModKit/modkit/commit/4f58f385e4b6d7ca4c7c53230c019f449c49483d))
* **ui-driver:** driver races and the test client's thread ([f6ebad4](https://github.com/MHFU-ModKit/modkit/commit/f6ebad4bea981af508e43a5c87a7953ed21ac7d6))
* **ui-driver:** off_thread runs an event loop, so its client is not starved ([bda4177](https://github.com/MHFU-ModKit/modkit/commit/bda41771333f4044f610d9fd59ab93cf63cea046))
* **ui-driver:** the out-dir guard refuses a .git that git cannot read ([6e17b73](https://github.com/MHFU-ModKit/modkit/commit/6e17b732ae792f1fdf273e0c4291c9849ab37411))
* **ui-driver:** type sends text QTest cannot map as key events ([16126a1](https://github.com/MHFU-ModKit/modkit/commit/16126a1f3dcbae874a8d2fb43d0ad3b14e688920))


### Documentation

* **ui-driver:** a docstring on every public object ([94201ea](https://github.com/MHFU-ModKit/modkit/commit/94201ea5989847b3fb655eb0c1ace1367e6e8a6d))
* **ui-driver:** check, run and report ([29dc80e](https://github.com/MHFU-ModKit/modkit/commit/29dc80e79091db5f8635d412fc3181e01efd5917))


### Code Refactoring

* **ui-driver:** the backend limits only in ui_driver.parts ([55ddda8](https://github.com/MHFU-ModKit/modkit/commit/55ddda863975a2a75566a858a3bf7a2a9b604da2))
