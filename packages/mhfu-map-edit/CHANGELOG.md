# Changelog

## [0.3.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-map-edit-v0.2.0...mhfu-map-edit-v0.3.0) (2026-12-06)


### ⚠ BREAKING CHANGES

* **mhfu-map-edit:** live.run's undo_file is gone; pass keep_undo=True, which uses live.undo_path(stage).

### Features

* **mhfu-map-edit:** a map document suggests where it is first saved ([0f1b33e](https://github.com/MHFU-ModKit/modkit/commit/0f1b33e3f57379521177462ca1260411121be087))
* **mhfu-map-edit:** hypothesis strategies ([de9b29f](https://github.com/MHFU-ModKit/modkit/commit/de9b29fd31e2cb5bb67f0161b6f249b6f2bb41b5))
* **mhfu-map-edit:** live.run keep_undo takes the stage's own undo file ([4267831](https://github.com/MHFU-ModKit/modkit/commit/4267831e51e467433bceeb47f8a850706df2f52d))
* **ui-driver:** UX task files, their runner and report ([969cbaa](https://github.com/MHFU-ModKit/modkit/commit/969cbaa34711629dc5b134882bbd449d3a1e06fe))


### Bug Fixes

* **mhfu-map-edit:** a map push reaches the lane's PPSSPP ([8c58855](https://github.com/MHFU-ModKit/modkit/commit/8c588553e91d094aafea49b5435b5e5523f27a45))
* **mhfu-map-edit:** a map.toml that is not UTF-8 is a DocumentError ([98b543b](https://github.com/MHFU-ModKit/modkit/commit/98b543beadaecf36415af794f80478f28aeccb60))
* **mhfu-map-edit:** every shape winds outward ([4c802c3](https://github.com/MHFU-ModKit/modkit/commit/4c802c3ec75afda782e1e253de961672956c2d50))
* **mhfu-map-edit:** every shape winds outward ([18abc1e](https://github.com/MHFU-ModKit/modkit/commit/18abc1e0b3d3770ca35f9f12530ca3e3650db205))
* **mhfu-map-edit:** the push log counts retagged triangles and names the hold ([6ae0c9c](https://github.com/MHFU-ModKit/modkit/commit/6ae0c9caeee5e1038916bf902f4573caeebded94))
* **studio:** a collision pick's surface in Selection; Save starts in the user's documents ([27de2a6](https://github.com/MHFU-ModKit/modkit/commit/27de2a6890b3752c4672bb98290e22f5a9b36d88))
* **studio:** a holding send says its edit landed and what it waits for ([b03f17b](https://github.com/MHFU-ModKit/modkit/commit/b03f17b993e7bbe9c638176a67e2d90927d5dbf3))


### Code Refactoring

* **mhfu-map-edit:** live.run no longer takes an undo file ([a814679](https://github.com/MHFU-ModKit/modkit/commit/a814679c2d38b91fedca1a8c0635f37b27c6b333))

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
