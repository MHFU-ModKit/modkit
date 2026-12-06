# Changelog

## [0.1.2](https://github.com/MHFU-ModKit/modkit/compare/studio-v0.1.1...studio-v0.1.2) (2026-12-06)


### Features

* **mhfu-port:** rubric v2, absolute render judge and a stretch metric ([2783175](https://github.com/MHFU-ModKit/modkit/commit/278317594430650b77c3be94b1f870b80ecd4890))
* **repo:** hunt GUI bugs over the driver ([3da366c](https://github.com/MHFU-ModKit/modkit/commit/3da366cc79a6f0c72bda4e3717fa9c1a8b3271b4))
* **studio:** a headless view where Qt has no GL ([bf0b045](https://github.com/MHFU-ModKit/modkit/commit/bf0b0458d4b7d5bdca90de78f93a4aca93b94bac))
* **studio:** busy() says what keeps the studio from idle; failures counts each caught exception ([9f022c5](https://github.com/MHFU-ModKit/modkit/commit/9f022c5a2b7f4262b63f9758fbddb123387c2c6b))
* **studio:** donor and port contact sheets ([6a2b32c](https://github.com/MHFU-ModKit/modkit/commit/6a2b32cf76165e4a3653395150c1e4b2381ea638))
* **studio:** donor and port contact sheets ([78cba24](https://github.com/MHFU-ModKit/modkit/commit/78cba24f2f64893fd8df370cbad5464faf097b13))
* **studio:** every control has a name ([8172303](https://github.com/MHFU-ModKit/modkit/commit/81723030194439c59fffe503238376f9a425c475))
* **studio:** every control has a name ([4b99b31](https://github.com/MHFU-ModKit/modkit/commit/4b99b31d26ee4f16d7c6ee0fb7f247cbf96db971))
* **studio:** one Workers registry and a headless view ([7b936a0](https://github.com/MHFU-ModKit/modkit/commit/7b936a07eaed475f76213d7168c01d2aebe4d548))
* **studio:** one Workers registry for background work ([c8bba96](https://github.com/MHFU-ModKit/modkit/commit/c8bba96b01ff83001f35c526f4441d09547a44c8))
* **studio:** rate a port ([6562318](https://github.com/MHFU-ModKit/modkit/commit/65623188bdae39621b924b14afb63386ba58b3d9))
* **studio:** rate a port ([b4eca19](https://github.com/MHFU-ModKit/modkit/commit/b4eca196b853d56f645863971e1dc23806d100f2))
* **studio:** studio open --agent ([c35f5b3](https://github.com/MHFU-ModKit/modkit/commit/c35f5b3114fe605e8596dddd21009d50fc485cc5))
* **studio:** the static part measures the worst stretch ([3caedc3](https://github.com/MHFU-ModKit/modkit/commit/3caedc3e2b6b97d646dc75b5587908a4484c20af))
* **studio:** the window takes the headless view where Qt has no GL ([f6d00cb](https://github.com/MHFU-ModKit/modkit/commit/f6d00cbd20ad2a947351306e05bd89d82e4c28af))
* **ui-driver:** drive the studio offscreen over a socket ([63a2702](https://github.com/MHFU-ModKit/modkit/commit/63a27023787a15c352f1520dd4a7dff9ec24550e))
* **ui-driver:** UX task files, their runner and report ([969cbaa](https://github.com/MHFU-ModKit/modkit/commit/969cbaa34711629dc5b134882bbd449d3a1e06fe))


### Bug Fixes

* **repo:** the hunt's draws no longer depend on the app ([5e18a76](https://github.com/MHFU-ModKit/modkit/commit/5e18a7651243b7bf9c302fa81cdc43e602e397ed))
* **studio:** a collision pick shows its surface in Selection and is outlined ([e77a967](https://github.com/MHFU-ModKit/modkit/commit/e77a967918541e2f5706965086b451ab875211d1))
* **studio:** a collision pick's surface in Selection; Save starts in the user's documents ([27de2a6](https://github.com/MHFU-ModKit/modkit/commit/27de2a6890b3752c4672bb98290e22f5a9b36d88))
* **studio:** a failed job is an app error to the driver ([525e4e9](https://github.com/MHFU-ModKit/modkit/commit/525e4e9e00b7f14026949d369b256a497cb1c302))
* **studio:** a holding send says its edit landed and what it waits for ([b03f17b](https://github.com/MHFU-ModKit/modkit/commit/b03f17b993e7bbe9c638176a67e2d90927d5dbf3))
* **studio:** a holding send says its edit landed and what it waits for ([f420d5f](https://github.com/MHFU-ModKit/modkit/commit/f420d5f4f8b6cfdde62cb238c6bc2cb5ab70e003))
* **studio:** a judgement file counts once when its folder is named twice ([e53405e](https://github.com/MHFU-ModKit/modkit/commit/e53405e2e601349b17511641c4077be67f06cc59))
* **studio:** a judgement file counts once when its folder is named twice ([1ec455e](https://github.com/MHFU-ModKit/modkit/commit/1ec455ea28699c74d0cfad392817b8e1e20fd481))
* **studio:** a severed sheet judged on its tail alone counts ([816c73e](https://github.com/MHFU-ModKit/modkit/commit/816c73ee12b162ab8b518627450414a4d3b2a236))
* **studio:** a severed sheet judged on its tail alone counts ([a652d34](https://github.com/MHFU-ModKit/modkit/commit/a652d34a12c29850471b96edac31c08bd96d2375))
* **studio:** agent mode keeps brain files in its session ([a79ddeb](https://github.com/MHFU-ModKit/modkit/commit/a79ddeb24899a45b06454b180a699d154314c325))
* **studio:** align skips own moves ([e0fa27b](https://github.com/MHFU-ModKit/modkit/commit/e0fa27b77f04330bca628784b4d286420dfe5de2))
* **studio:** clip playback asks the port the lane listens on ([a14b297](https://github.com/MHFU-ModKit/modkit/commit/a14b297eb9daea2aadfa8c15e8f16220fd51b560))
* **studio:** one reading of a port's donor ([8f9e539](https://github.com/MHFU-ModKit/modkit/commit/8f9e5390ada1bacc5244aa302eb5c111ab2b502d))
* **studio:** Save of an untitled document starts in the user's Documents ([a15d861](https://github.com/MHFU-ModKit/modkit/commit/a15d86113793cc028174700cea8a62a01d17856b))
* **studio:** the brain tasks accept any weight edit ([14d1a01](https://github.com/MHFU-ModKit/modkit/commit/14d1a01c63ca36de8a36317a997b3330df492627))
* **studio:** the brain tasks accept any weight edit ([b8e34df](https://github.com/MHFU-ModKit/modkit/commit/b8e34df92d35903a3e2243f89c3ac235ed6002c1))
* **studio:** the headless view gives a context back on EGL ([01c1a5a](https://github.com/MHFU-ModKit/modkit/commit/01c1a5a2b999e56e536d353d725b957a77e39df7))
* **studio:** the rater reuses a run only on the stick a build stages now ([3441a39](https://github.com/MHFU-ModKit/modkit/commit/3441a3994574842104c6e6d2164c99101bef8571))
* **ui-driver:** a control the app replaced ends the step ([d70b799](https://github.com/MHFU-ModKit/modkit/commit/d70b7999977cdbb618b9426edcb11a2629736e4f))
* **ui-driver:** an outline line starts with its target; menus have items; titles as shown ([17e02ee](https://github.com/MHFU-ModKit/modkit/commit/17e02ee0de0d17ab14392ea8a3ee6718b9505ebc))
* **ui-driver:** type sends text QTest cannot map as key events ([16126a1](https://github.com/MHFU-ModKit/modkit/commit/16126a1f3dcbae874a8d2fb43d0ad3b14e688920))


### Documentation

* **studio:** the Brain tab edits an open brain file ([5ea4676](https://github.com/MHFU-ModKit/modkit/commit/5ea4676bf2b833212845fe17251c32aca89bd529))
* **studio:** the Brain tab edits an open brain file ([318d047](https://github.com/MHFU-ModKit/modkit/commit/318d047748c1c4269b7f7e20701ebf1f9714c766))

## [0.1.1](https://github.com/MHFU-ModKit/modkit/compare/studio-v0.1.0...studio-v0.1.1) (2026-12-01)


### Features

* **studio:** check_file and a synthetic map schema corpus ([d689223](https://github.com/MHFU-ModKit/modkit/commit/d68922389e73bd58f1eed68dafc9a6c219604cf1))
* **studio:** skip the image build in run.sh when CI built it ([d36cbd2](https://github.com/MHFU-ModKit/modkit/commit/d36cbd28ef599ef7b7672ee2031f508597eb6120))


### Bug Fixes

* **repo:** declare license-files for every module and test the wheel metadata ([e99700b](https://github.com/MHFU-ModKit/modkit/commit/e99700b55b7b4b138e4ea2ba28fddcbe87275e2c))
* **studio:** qt job reuses the runner's uv cache in the container ([e9169b3](https://github.com/MHFU-ModKit/modkit/commit/e9169b3aa8c2d19b8a16189bd49b91edee86e6f3))
* **studio:** the tooltip and move preview styles are whole again ([ff6be95](https://github.com/MHFU-ModKit/modkit/commit/ff6be95e949547bc540e2a0b3c705bf0ac7058c2))
* **studio:** the window owns every widget it makes ([7e447ec](https://github.com/MHFU-ModKit/modkit/commit/7e447ec8317f689a8b00dffb07aa5dc9ca8cd230))
* **studio:** the window owns every widget it makes ([3c702bb](https://github.com/MHFU-ModKit/modkit/commit/3c702bb5ff96cd7fec01c5058de43b5bb512f8f3))
* **studio:** theme.apply installs its style once and skips a theme already shown ([e1836b5](https://github.com/MHFU-ModKit/modkit/commit/e1836b57533fef807f272de375af823e038515fc))
* **studio:** theme.apply styles once; the tooltip rule is whole again ([3e4d4ab](https://github.com/MHFU-ModKit/modkit/commit/3e4d4ab03cd4b7ac6024941252d25af5c7b04f83))


### Documentation

* **studio:** the port library's path in the runtime docstring ([fe4a457](https://github.com/MHFU-ModKit/modkit/commit/fe4a457883fc7e11f1a6ff49939dcc80e72a3cb4))
