# Changelog

## [0.3.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-map-edit-v0.2.0...mhfu-map-edit-v0.3.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **mhfu-map-edit:** `live.climbs`, `live.CLIMB` and `scene.CLIMB_MATERIALS` are gone: a climbable wall needs no area load.

### Features

* **mhfu-map-edit:** a map document suggests where it is first saved ([0f1b33e](https://github.com/MHFU-ModKit/modkit/commit/0f1b33e3f57379521177462ca1260411121be087))
* **ui-driver:** UX task files, their runner and report ([969cbaa](https://github.com/MHFU-ModKit/modkit/commit/969cbaa34711629dc5b134882bbd449d3a1e06fe))


### Bug Fixes

* **mhfu-map-edit:** a climb warning says how steep, a hold names its reload ([fcd6fab](https://github.com/MHFU-ModKit/modkit/commit/fcd6fab36d179eb1995114b55e05f30ca1e838e5))
* **mhfu-map-edit:** a climbable wall climbs, and a send or a hold no longer stalls the game ([ad81c62](https://github.com/MHFU-ModKit/modkit/commit/ad81c62af8f2304dbe20360ca2e361ebacef6bbf))
* **mhfu-map-edit:** a surface edit keeps the triangle's plane ([1959b59](https://github.com/MHFU-ModKit/modkit/commit/1959b59aad95db76ed1f23b97925f2ff978ae676))
* **mhfu-map-edit:** the push log counts retagged triangles and names the hold ([6ae0c9c](https://github.com/MHFU-ModKit/modkit/commit/6ae0c9caeee5e1038916bf902f4573caeebded94))
* **studio:** a climbable wall climbs, and a send no longer stalls the game ([7123277](https://github.com/MHFU-ModKit/modkit/commit/7123277a5ecf99f191ed03ffee41a3a3760d3a68))
* **studio:** a collision pick's surface in Selection; Save starts in the user's documents ([27de2a6](https://github.com/MHFU-ModKit/modkit/commit/27de2a6890b3752c4672bb98290e22f5a9b36d88))
* **studio:** a holding send says its edit landed and what it waits for ([b03f17b](https://github.com/MHFU-ModKit/modkit/commit/b03f17b993e7bbe9c638176a67e2d90927d5dbf3))
* **studio:** a send says what came of it, a climb asks for the area load ([bd869f6](https://github.com/MHFU-ModKit/modkit/commit/bd869f6e371998edfe71fd7da963a5e99969776c))
* **studio:** an agent session keeps new documents in its own folder ([a41467d](https://github.com/MHFU-ModKit/modkit/commit/a41467d6973d2c7c3957047e38d3cc387a2ea985))
* **studio:** next steps and send buttons say what happens ([229a0cc](https://github.com/MHFU-ModKit/modkit/commit/229a0cc180da0f03471525293ac8c37c365c6d05))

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
