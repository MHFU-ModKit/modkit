# Changelog

## [0.2.1](https://github.com/MHFU-ModKit/modkit/compare/mhfu-ai-script-v0.2.0...mhfu-ai-script-v0.2.1) (2026-12-06)


### Features

* **mhfu-ai-script:** hypothesis strategies ([eba0876](https://github.com/MHFU-ModKit/modkit/commit/eba0876cc480b432edb5ca7b9d8497ca43b532e4))


### Bug Fixes

* **mhfu-ai-script:** a brain file that is not UTF-8 is a BrainFileError ([641ec35](https://github.com/MHFU-ModKit/modkit/commit/641ec353a6dc28de2394007557c8c3f69237c3b6))
* **mhfu-ai-script:** a CRLF in a brain file's text survives a save ([9164e99](https://github.com/MHFU-ModKit/modkit/commit/9164e9955fb15d3a5bc0b3d9b2d0eb5fb8d821b3))
* **mhfu-ai-script:** a refused list slot keeps its own message ([0dad5f0](https://github.com/MHFU-ModKit/modkit/commit/0dad5f05353687e9c9cd4b07ec7eeb4b7146fcd5))
* **mhfu-ai-script:** a refused list slot keeps its own message ([90059e7](https://github.com/MHFU-ModKit/modkit/commit/90059e7d7556637def4ba841c9c8fdbb90055a1a))
* **mhfu-ai-script:** native keeps a blob out of the padding ([083438e](https://github.com/MHFU-ModKit/modkit/commit/083438e83ea7323d1e7b92c2a65fd152c40d638e))
* **mhfu-ai-script:** one parser per thread ([025f2e4](https://github.com/MHFU-ModKit/modkit/commit/025f2e4345e04a03319c58ee2bbdd4626926360c))
* **mhfu-ai-script:** one parser per thread ([de57c08](https://github.com/MHFU-ModKit/modkit/commit/de57c08eaf620a952b1e5d1295166a2919dd33c1))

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
