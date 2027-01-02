# Changelog

## [0.3.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-ai-script-v0.2.0...mhfu-ai-script-v0.3.0) (2027-01-02)


### ⚠ BREAKING CHANGES

* **mhfu-port,port-runtime:** `<name>_hit.lua` has a new layout and needs `mhfu.api_version` 24; rebuild every port. A port on the Tigrex leaves the Tigrex as it is; remove a `mods/brain_row_75.lua` an earlier build left on the stick. FRAMEWORK_BUDGET goes from 452884 to 452948 (mhfu.addr.RESERVED_BYTES).
* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** `Steer.aim_out`, `moves.IDS` and `p3motion.Lunge` are gone (`steering.LungePath`); `settles` is a number, `along` a name and `blend` signed; `moves.picks` gives `Move`s and `motion.heights` is `motion.places`; combos are entered as main 17; `mhfu_em_move`, `mhfu_em_combo` and `mhfu_em_chain` take new arguments and MOVE, STEER_SPEC, STEER_STATE and EM_OWN have new fields.

### Features

* **framework,monster-ai,port-runtime,mhfu,mhfu-ai-script,mhfu-live,mhfu-port,studio:** a port's moves go, turn and hit as the donor's ([9e08be6](https://github.com/MHFU-ModKit/modkit/commit/9e08be6de804b6348acef746a4418422738392d6))
* **mhfu-ai-script:** a monster's script as combat sheets ([71118c3](https://github.com/MHFU-ModKit/modkit/commit/71118c3f3bd3d1d303b78f50c88012872ccd5167))
* **mhfu-ai-script:** a script as combat sheets ([c662847](https://github.com/MHFU-ModKit/modkit/commit/c6628478b4c6c976780f0e33c6c99be2fc4da931))
* **mhfu-ai-script:** change a brain by its combat tables ([f49ca66](https://github.com/MHFU-ModKit/modkit/commit/f49ca66133285384652c23c8da7e377be08b6941))
* **mhfu-ai-script:** change a brain by its combat tables ([01692dc](https://github.com/MHFU-ModKit/modkit/commit/01692dc4fc7c99c65354e49d2b21b6b684e7ebaf))
* **mhfu-ai-script:** mhfu script --table ([5ec2295](https://github.com/MHFU-ModKit/modkit/commit/5ec229524c0a3eb87e9cff53286988950c975663))
* **mhfu-port,port-runtime:** a port runs on its own number ([3793a59](https://github.com/MHFU-ModKit/modkit/commit/3793a5962255c60525d865a6bb095c2d0b7bc295))
* **mhfu-port:** change a port's combat tables ([528dafc](https://github.com/MHFU-ModKit/modkit/commit/528dafc83ad8ed088d00259213e297b4a78df81c))
* **mhfu-port:** change a port's combat tables ([bdf8b88](https://github.com/MHFU-ModKit/modkit/commit/bdf8b886d89fd4a0f11b6a82167a528247e4cd90))
* **mhfu-port:** splice a Frontier monster's own AI ([50c7bdd](https://github.com/MHFU-ModKit/modkit/commit/50c7bddbbd16339b5f017b3f64525f7b3127ed65))
* **mhfu-port:** splice a Frontier monster's own AI ([8728c2d](https://github.com/MHFU-ModKit/modkit/commit/8728c2df0a27aaff4cebcdd52695b2d9c0e89add))
* **studio:** a combat table of its own for a situation ([9c5e09d](https://github.com/MHFU-ModKit/modkit/commit/9c5e09d0fa4e16ffd9429b76169fc001c980412a))
* **studio:** a combat table of its own for a situation ([d86b767](https://github.com/MHFU-ModKit/modkit/commit/d86b767baf60cadbc4e89195ed85e812b4b60476))
* **studio:** combos of your own in a combat table ([9ff7522](https://github.com/MHFU-ModKit/modkit/commit/9ff7522e99ba4735928897349ea15a30e5839fe3))
* **studio:** combos of your own in a combat table ([27bc4ef](https://github.com/MHFU-ModKit/modkit/commit/27bc4eff30d862e776bf68e90b034a6a72f70fca))
* **studio:** one Send puts a monster's script on the stick and into the hunt ([6d038cc](https://github.com/MHFU-ModKit/modkit/commit/6d038cc4dcfd5213873af0c69f1fb3cc357a793e))
* **studio:** set the shares of a combat table ([98839b2](https://github.com/MHFU-ModKit/modkit/commit/98839b250d60c8942b22611997c4dfeed99b357f))
* **studio:** split a column of a combat table at a distance ([ba04215](https://github.com/MHFU-ModKit/modkit/commit/ba04215523f9ce11799639fd2152c344ad28b898))
* **studio:** split a column of a combat table at a distance ([4815607](https://github.com/MHFU-ModKit/modkit/commit/4815607d6b61db5b8c1a96a6eb860939a722f54a))
* **studio:** the Brain tab opens on the combat table ([df2a186](https://github.com/MHFU-ModKit/modkit/commit/df2a186bfacf3ffdf3fe08289d0ff9401d724abd))
* **studio:** type the chances of a combat table ([db77438](https://github.com/MHFU-ModKit/modkit/commit/db77438399bb71bb391fb150059637266adf3083))
* **studio:** type the chances of a combat table ([0ca4316](https://github.com/MHFU-ModKit/modkit/commit/0ca4316f0c501faf508a276edec03a64d495eee6))


### Bug Fixes

* **mhfu-ai-script:** a share past 32 draws is refused as it is set ([68cc7b6](https://github.com/MHFU-ModKit/modkit/commit/68cc7b69067e051e464c4ab1d4b332f134e5bb1a))
* **mhfu-ai-script:** headlines say what may happen and mark only what they show ([deb7c78](https://github.com/MHFU-ModKit/modkit/commit/deb7c784dceb463803d8052ecaaba5d3462f0e9e))
* **mhfu-ai-script:** mark chances behind shared draw bits and lost calls ([bba2a1d](https://github.com/MHFU-ModKit/modkit/commit/bba2a1decc5e1d817081e0a442e791272044a40d))
* **mhfu-ai-script:** no container on the stick without its mod ([159729a](https://github.com/MHFU-ModKit/modkit/commit/159729ad7595574bdc2b64785567dcea3eff5c0a))
* **mhfu-ai-script:** one parser per thread ([025f2e4](https://github.com/MHFU-ModKit/modkit/commit/025f2e4345e04a03319c58ee2bbdd4626926360c))
* **mhfu-ai-script:** one parser per thread ([de57c08](https://github.com/MHFU-ModKit/modkit/commit/de57c08eaf620a952b1e5d1295166a2919dd33c1))
* **mhfu-ai-script:** pad the nested blocks the game's scan misreads ([ed5a947](https://github.com/MHFU-ModKit/modkit/commit/ed5a9478c67d2b275883933c8d125ce281538367))
* **mhfu-ai-script:** pad the nested blocks the game's scan misreads ([251df55](https://github.com/MHFU-ModKit/modkit/commit/251df55435430d740c851c2504907c82c89d36b8))
* **mhfu-port:** a pass that plays nothing draws again ([9babb6a](https://github.com/MHFU-ModKit/modkit/commit/9babb6a684c2b481a3d30cad8cc65b9660685d08))
* **mhfu-port:** a pass that plays nothing draws again ([e298983](https://github.com/MHFU-ModKit/modkit/commit/e298983f046cd04efa638f6ba6e71fadf89fa540))
* **studio:** a table refuses what does not fit in a port, and holds still while you type ([9970b0a](https://github.com/MHFU-ModKit/modkit/commit/9970b0a2dbe3bdfad651bdad92049db0e88cf5dc))
* **studio:** what a combo takes over comes back with it, and nothing else ([88c4cf2](https://github.com/MHFU-ModKit/modkit/commit/88c4cf261996403aaf5b3444ee32cee337b5a640))


### Documentation

* **mhfu-ai-script:** a line for each new public name ([d937e0a](https://github.com/MHFU-ModKit/modkit/commit/d937e0a6398c24f36982b77039cb22bedcb4b709))

## [0.2.0](https://github.com/MHFU-ModKit/modkit/compare/mhfu-ai-script-v0.1.0...mhfu-ai-script-v0.2.0) (2026-12-01)


### ⚠ BREAKING CHANGES

* **mhfu-ai-script:** names left out of a submodule's __all__ are private; modkit-ci api lists them.
* **mhfu-ai-script:** mhfu_ai_script.testing.pack_words -> mhfu.testing.words_text
* **mhfu-ai-script:** mhfu_ai_script.check.Finding (level, code, text, node, item, line()) -> mhfu.findings.Finding (level, code, message, where, target); check.finding_at builds one and check.node_of reads its node.

### Documentation

* **mhfu-ai-script:** README at the module template ([1200f81](https://github.com/MHFU-ModKit/modkit/commit/1200f8102e32030568554c4fbfea6adfb48a6316))


### Code Refactoring

* **mhfu-ai-script:** check.Finding is gone, use mhfu.findings.Finding ([8f6e742](https://github.com/MHFU-ModKit/modkit/commit/8f6e742f8bc6c8de16855fc713d7bedb94006813))
* **mhfu-ai-script:** each submodule declares __all__ ([12de540](https://github.com/MHFU-ModKit/modkit/commit/12de540a0698b2ab34df6c30f5f182a4c2739507))
* **mhfu-ai-script:** pack_words gives way to mhfu.testing.words_text ([d2ff2ab](https://github.com/MHFU-ModKit/modkit/commit/d2ff2ab1fef27a57a247d2727a5b6ac3b6a36c65))
