# Vendored motion-processing sources

Upstream source revisions are pinned in [vendor/manifest.json](../vendor/manifest.json). The upstream license and attribution files are retained in each vendor directory.

| Source | Revision | License | Included material |
|---|---|---|---|
| [GEM-X](https://github.com/NVlabs/GEM-X) | `4aef1452e5df171deff4f293c08e643eb450981e` | Apache-2.0 source; model weights use NVIDIA Open Model License | Source, docs, tests, license/attribution. Demo media and model weights are excluded. |
| [SOMA-X](https://github.com/NVlabs/SOMA-X) | `01ab5b5c0876058bd27d34b1607d74b2e55e0cf4` | Apache-2.0 source; identity/model assets can have separate terms | Source, docs, tests, license/attribution. LFS model, rig, identity, and example assets are excluded. |
| [SOMA Retargeter](https://github.com/NVIDIA/soma-retargeter) | `cbdb2b494a2af82137bf9b6f15122d60167281c4` | Apache-2.0 source plus individual dependency/robot asset terms | Source, configuration, docs, and license notices. BONES-SEED samples, robot meshes, and LFS documentation media are excluded. |
| [Ruckig](https://github.com/pantor/ruckig) | `4b30fdc917360740092b6a07baa263876d9ba15d` (0.19.6) | MIT | Full source tree and bundled third-party license notices; cloud waypoint client is not built. |

No Git submodules were present in the pinned revisions. Model weights and licensed motion datasets are not stored in Git. GEM-X download candidates, sizes, checksums, and license terms are in the model manifest; downloads remain blocked until the G1 runtime and required licenses are verified.
