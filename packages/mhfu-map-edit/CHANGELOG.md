# Changelog

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-map-edit-v0.1.0...mhfu-map-edit-v0.2.0) (2026-12-01)


### ⚠ BREAKING CHANGES

* **mhfu-map-edit:** names left out of a submodule's __all__ are private; modkit-ci api lists them.
* **mhfu-map-edit:** mhfu_map_edit.scene.ExitRecord(index, target, target_name, flag, trigger, radius, height, dest, yaw) -> ExitRecord(index, target_name, exit); the fields are exit.target, exit.flag, exit.trigger, exit.radius, exit.height, exit.dest and exit.yaw.
* **mhfu-map-edit:** mhfu_map_edit.testing.Game -> ppsspp_debug.testing.ThreadedFake
* **mhfu-map-edit:** mhfu_map_edit.fixtures.shipped -> mhfu.fixtures.game
* **mhfu-map-edit:** mhfu_map_edit.scene.TextureImage -> mhp_formats.tmh.TextureImage

### Documentation

* **mhfu-map-edit:** README at the module template ([ed2eebf](https://github.com/MHFU-ModKit/modkit/commit/ed2eebfc2f6d1e9b822578ca7bddaf1b501d013d))


### Code Refactoring

* **mhfu-map-edit:** drop testing.Game ([b031924](https://github.com/MHFU-ModKit/modkit/commit/b031924078ed08cd7557017acbafa108ff897e7b))
* **mhfu-map-edit:** each submodule declares __all__ ([0c09899](https://github.com/MHFU-ModKit/modkit/commit/0c0989916e351b3ecd38d5b5cc73e19dd6949aad))
* **mhfu-map-edit:** ExitRecord keeps only its index, target name and exit ([6c7ecd2](https://github.com/MHFU-ModKit/modkit/commit/6c7ecd2911ca369f97c4d4e635f97c1c3cb7a4db))
* **mhfu-map-edit:** fixtures.shipped is gone ([335b210](https://github.com/MHFU-ModKit/modkit/commit/335b21020f7edc33f4e9812481722a099116896b))
* **mhfu-map-edit:** TextureImage is mhp_formats.tmh.TextureImage ([815f220](https://github.com/MHFU-ModKit/modkit/commit/815f220bb8695ab66b6267d72e6d651247b235a4))
