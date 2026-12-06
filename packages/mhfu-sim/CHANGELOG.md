# Changelog

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-sim-v0.1.0...mhfu-sim-v0.2.0) (2026-12-06)


### ⚠ BREAKING CHANGES

* **mhfu-sim:** mhfu_sim.sandbox, files.sandbox, files.SANDBOX, world.PACKAGE_DROPPED and world.DOC_LINE are gone; mhfu_sim.hostconfig and files.host replace them, and files.embedded_prelude is the one prelude transform.

### Features

* **mhfu-live:** mhfu scenario run ([227900a](https://github.com/MHFU-ModKit/modkit/commit/227900a3e8ab7bd5ce2f45dbe7caa401ebf65090))
* **mhfu-live:** scenario suites smoke and full ([0bbe040](https://github.com/MHFU-ModKit/modkit/commit/0bbe04065843dfd99f3afba1323f934b5bfea1d3))
* **mhfu-sim:** events, an extra-RAM window and stubs that get what the mod passed ([f13410c](https://github.com/MHFU-ModKit/modkit/commit/f13410c1cf8b7724f558aa2b1c9dc82ce17282e4))
* **mhfu-sim:** mhfu-sim scenario, tier A runs a scenario file ([d37473f](https://github.com/MHFU-ModKit/modkit/commit/d37473f7c8a6cce7a420015b68cf5014c7458f44))
* **mhfu-sim:** read the sandbox list ([2515a66](https://github.com/MHFU-ModKit/modkit/commit/2515a66a4a88ec08d1c5bf1532ebab183f165e06))
* **mhfu-sim:** reload runs a required library again ([5b59407](https://github.com/MHFU-ModKit/modkit/commit/5b59407381225cd4602dea978c9dce5ab8c9eeb3))
* **mhfu-sim:** scenario files in the simulator ([49ee2e2](https://github.com/MHFU-ModKit/modkit/commit/49ee2e2f2c6bb4a751c6fa2d56c3abfe069bd4b1))
* **mhfu-sim:** the declarations' types, and one place the files come from ([1b9d3d1](https://github.com/MHFU-ModKit/modkit/commit/1b9d3d15dacf86ca7a125661839ba633df72c96f))
* **mhfu-sim:** World runs mods as lua_host does, offline ([983ecb5](https://github.com/MHFU-ModKit/modkit/commit/983ecb5ce17931bfd717479903a7d259f3e99254))
* **mhfu-sim:** World runs mods offline as lua_host does ([b0e6b29](https://github.com/MHFU-ModKit/modkit/commit/b0e6b29bd2f29aa4b54278591f3689573e368b34))
* **mhfu,mhfu-live,mhfu-sim:** series hash, rewrite_mod and push_brain steps ([a64eb9a](https://github.com/MHFU-ModKit/modkit/commit/a64eb9af135eeba089499bf2e346b737cdb3840a))
* **monster-ai:** each monster of the wrapped species keeps its own dwell and distance ([ffa508d](https://github.com/MHFU-ModKit/modkit/commit/ffa508d5ff0daf0cea2c1b6f60bb1c7dbb19b596))


### Documentation

* **mhfu-sim:** docstrings name host.toml's values, not their numbers ([07e4552](https://github.com/MHFU-ModKit/modkit/commit/07e4552aa6691ea55a8f79359d3611b6e0744e86))
* **mhfu-sim:** the scenario command ([bde158a](https://github.com/MHFU-ModKit/modkit/commit/bde158a527115fa2c5edab792b0f8ff51df98d58))


### Code Refactoring

* **mhfu-sim:** hostconfig reads host.toml, where sandbox read sandbox.toml ([02f4bab](https://github.com/MHFU-ModKit/modkit/commit/02f4bab06f3fcc247e8687e2117e578fb297f155))
