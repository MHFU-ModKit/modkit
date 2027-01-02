# Changelog

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-sim-v0.1.0...mhfu-sim-v0.2.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **mhfu-port,port-runtime:** `<name>_hit.lua` has a new layout and needs `mhfu.api_version` 24; rebuild every port. A port on the Tigrex leaves the Tigrex as it is; remove a `mods/brain_row_75.lua` an earlier build left on the stick. FRAMEWORK_BUDGET goes from 452884 to 452948 (mhfu.addr.RESERVED_BYTES).
* **framework,monster-ai,mhfu-sim:** the Lua functions mhfu.node_clone, node_of, node_linked, node_relink, node_sync, node_detach, clone_combat, clones_set, combat_swap, combat_nodes, combat_register_all, resolve_attack, bone_pos, spawn_effect, action_ptr_for, capture, capture_status, move_react, on_bigmonster_slot_picked, on_bigmonster_action_input, on_bigmonster_action_decided, entity_set_ai_state, entity_set_engaged and entity_force_aggro are gone, with the classes mhfu.PickCtx and mhfu.SlotCtx. In C, mhfu_on_bigmonster_slot_picked, mhfu_on_bigmonster_action_input, mhfu_on_bigmonster_action_decided, mhfu_on_bigmonster_ai_step, mhfu_ai_action_ptr_for, mhfu_entity_node, mhfu_entity_node_clone, mhfu_entity_node_linked, mhfu_entity_node_relink, mhfu_entity_node_sync, mhfu_entity_node_detach, mhfu_entity_set_ai_state, mhfu_entity_set_engaged, mhfu_entity_force_aggro, mhfu_move_react and MHFU_REACT_FLINCH are gone. FW_EVENT is renumbered and FW_LAYOUT is 3; api_version is 20. mhfu-sim's hostconfig.Entity keeps only engaged_threshold.

### Features

* **framework,mhfu,mhfu-sim:** a mod reserves memory the game may point into ([d9daa47](https://github.com/MHFU-ModKit/modkit/commit/d9daa47c2636cf2fafc9bbc6936514ca8a6352e7))
* **framework:** Lua is built from source, the image falls by 138 KB ([ee3dd60](https://github.com/MHFU-ModKit/modkit/commit/ee3dd6078dd62ecf1e0915b7571ee0a8416a2d9e))
* **framework:** Lua is built from source, the image falls by 138 KB ([839ab42](https://github.com/MHFU-ModKit/modkit/commit/839ab42968eb0a97bdb8b4768fac0bed634749a1))
* **mhfu-port,port-runtime,framework:** Espinas hits with his own attacks ([8986bb2](https://github.com/MHFU-ModKit/modkit/commit/8986bb2e1ce940681f2d74cab80955b3b65665f7))
* **mhfu-port,port-runtime:** a port runs on its own number ([3793a59](https://github.com/MHFU-ModKit/modkit/commit/3793a5962255c60525d865a6bb095c2d0b7bc295))


### Bug Fixes

* **framework:** every event's lua runs on the lua thread ([ffd6d86](https://github.com/MHFU-ModKit/modkit/commit/ffd6d86d616796e4703f2ae1e899e4ba4e968947))
* **framework:** every event's lua runs on the lua thread ([59f431f](https://github.com/MHFU-ModKit/modkit/commit/59f431fe7bf60f0022640538f41d9b891e8e0aa8))
* **mhfu-port,studio:** the port's build writes its hit tables ([c6651da](https://github.com/MHFU-ModKit/modkit/commit/c6651da869502953bc8302ae09ab65eb2cbdf4cf))


### Code Refactoring

* **framework,monster-ai,mhfu-sim:** Lua and C calls nobody uses are gone ([f275ebd](https://github.com/MHFU-ModKit/modkit/commit/f275ebdeb9fa50ccd3791e3dd554214fb60c3b53))
