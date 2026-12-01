# Changelog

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
