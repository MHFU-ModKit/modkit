# Changelog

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
