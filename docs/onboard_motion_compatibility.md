# Onboard Motion Compatibility Findings

**Status:** Source audit and Codespaces implementation completed for the independent Ruckig naturalization stage. No G1 compilation, inference, or physical motion tests have been run.

## Environment distinction

The G1 software profile supplied for this work is Orin NX ARM64, Ubuntu 20.04.6, JetPack 5.1.1/L4T R35.3.1, CUDA 11.4, TensorRT 8.5.2, with existing Python 3.8 environments. These values are user-provided and have not been independently measured on the robot.

The available development host is an x86_64 Ubuntu 24.04 environment with Python 3.14, 7.8 GiB RAM, no NVIDIA/Jetson runtime, and about 15 GiB free workspace storage at audit time. It cannot certify ARM64 builds, CUDA inference, throughput, or video-to-motion quality on the G1.

Run the read-only probe on the G1 and attach its output to future validation:

```bash
python3 backend/verify_motion_dependencies.py --json
```

The probe does not install packages, create directories, download model files, or certify compatibility.

## Upstream source audit

| Project | Pinned source revision inspected | License | Relevant documented constraints |
|---|---|---|---|
| [GEM-X](https://github.com/NVlabs/GEM-X) | `4aef1452e5df171deff4f293c08e643eb450981e` | Apache-2.0 source; model weights use NVIDIA Open Model License | Python >=3.10, PyTorch >=2.10. Linux ARM64 CUDA inference is documented only with a prepared runtime; current guide uses `nvcr.io/nvidia/pytorch:26.03-py3` and additional OpenUSD/cholespy preparation. ARM64 mesh rendering is unsupported. Compatibility of this runtime with JetPack 5.1.1/CUDA 11.4 has not been established. |
| [SOMA-X](https://github.com/NVlabs/SOMA-X) | `01ab5b5c0876058bd27d34b1607d74b2e55e0cf4` | Apache-2.0 source/assets; optional SMPL/MANO identity files have separate terms | PyPI runtime is `py-soma-x`; documented developer setup uses Python environments and CUDA-enabled PyTorch. The documented shared GEM/SOMA assets include version-specific rig/identity data. ARM64 JetPack 5.1.1 compatibility has not been tested. |
| [SOMA Retargeter](https://github.com/NVIDIA/soma-retargeter) | `cbdb2b494a2af82137bf9b6f15122d60167281c4` | Apache-2.0 source; bundled example motion data has separate attribution/permission | Official install says Linux x86-64, Python 3.12, NVIDIA driver >=545/CUDA 12, Newton 1.3.0 and Warp >=1.14. This is not a supported install for the stated G1 profile. Do not install it or its viewer/physics stack on the G1 as-is. |
| [Ruckig](https://github.com/pantor/ruckig) | `4b30fdc917360740092b6a07baa263876d9ba15d` (0.19.6) | MIT | Native C++ library, C++20; Python package supports Python >=3.9. The local C++ worker was built and tested on the x86_64 Codespaces compiler with the cloud waypoint client disabled. Native compilation has not yet been tested on the G1 compiler. |

The pinned upstream source trees are now vendored under `vendor/`; their exact inclusions and excluded model/sample data are listed in [vendor/manifest.json](../vendor/manifest.json) and [vendor-licenses.md](./vendor-licenses.md). There were no Git submodules in the inspected pinned revisions. GEM-X checkpoints are listed with revision-pinned SHA-256 values in [model_manifest.json](../backend/motion_assets/model_manifest.json), but automatic downloading remains disabled until compatibility and license preflight pass.

## GEM-X model storage and terms

The selected GEM-X RGB-video path is not a small add-on. At inspected model revision `b111f2dcf3ebcf57965fd53499cb645dfa5ba25c`, the documented Body Pose checkpoint is 3,538,753,341 bytes, the Body Motion checkpoint 187,134,331 bytes, and the original ViTPose weights 3,388,483,384 bytes. The detector, Python/CUDA environment, and other dependencies are additional. The core SOMA-X v0.3.3 rig/identity assets add tens of megabytes. Plan for a substantial free-space reserve (at least 20 GiB until measured installation sizes are known), check before download, and fail closed on insufficient space.

The GEM-X code is Apache-2.0, but its model weights are under the NVIDIA Open Model License. The G1 installer must display and record acceptance of the applicable model terms before downloading these weights; it must not bundle the weights in Git or imply that the code license covers the models. Avoid downloading separately licensed hand or SMPL/MANO assets for the arm-only workflow.

The GEM-X code supports a SOMA body-motion output, but the official SOMA Retargeter is not supported on the target operating-system/driver profile. If the G1 can run GEM-X, implement and validate a direct mapper from its human arm/torso joints to the existing G1 arm/waist workspace rather than installing the unsupported retargeter. Preserve the supported 5+5 arm joints and optional waist only; ignore human root translation and unsupported legs.

## Implementation decision

1. Ruckig naturalization now uses the vendored local C++ core with cloud waypoint support disabled. The installer builds it into an application-managed directory; the controller fails closed if it is unavailable.
2. Do not promise GEM-X video processing on the current G1 profile until a full inference self-test runs on that hardware. The documented ARM64 path and large model files make a blind boot-time installation unsafe.
3. Keep video inference explicitly disabled with a diagnostic reason when the compatible runtime, model-term acceptance, required assets, or disk reserve is missing. The editor supports browser recording/file preview, but does not upload the clip, run inference, or return mock retargeted motions.
4. Investigate an onboard-compatible human-motion extractor only if it can produce sufficiently validated 3D arm motion on the G1. Any model/quality substitution must remain on the G1 and produce editable keyframes subject to existing safety checks.
5. A deterministic prompt parser now creates editable poses only from explicit joint-angle assignments. It does not infer a 3D pose from free-form prose or bypass collision, joint-limit, preview, or approval checks.

## What has been tested

- Native Ruckig C++ worker build on x86_64 GCC 13 and local synchronized trajectory generation.
- Python worker adapter, API naturalization validation, generated preview samples, and unchanged authored targets.
- G1 arm controller's simulated 250 Hz execution path, including pre-execution collision and kinematic limit checks.
- Browser UI production build, explicit joint-angle prompt parser, and naturalized preview interpolation.
- No G1 Orin NX build, JetPack/CUDA inference, video-to-motion conversion, or physical robot execution.

## Sources

- GEM-X [installation](https://github.com/NVlabs/GEM-X/blob/4aef1452e5df171deff4f293c08e643eb450981e/docs/INSTALL.md), [pretrained models](https://github.com/NVlabs/GEM-X/blob/4aef1452e5df171deff4f293c08e643eb450981e/docs/PRETRAINED_MODELS.md), and [model card](https://huggingface.co/nvidia/GEM-X).
- SOMA-X [installation](https://github.com/NVlabs/SOMA-X/blob/01ab5b5c0876058bd27d34b1607d74b2e55e0cf4/docs/installation.md) and [versioned v0.3.3 assets](https://huggingface.co/nvidia/SOMA-X/tree/v0.3.3).
- SOMA Retargeter [installation](https://github.com/NVIDIA/soma-retargeter/blob/cbdb2b494a2af82137bf9b6f15122d60167281c4/documentation/installation.md) and [dependency metadata](https://github.com/NVIDIA/soma-retargeter/blob/cbdb2b494a2af82137bf9b6f15122d60167281c4/pyproject.toml).
- Ruckig [CMake configuration](https://github.com/pantor/ruckig/blob/4b30fdc917360740092b6a07baa263876d9ba15d/CMakeLists.txt) and [license](https://github.com/pantor/ruckig/blob/4b30fdc917360740092b6a07baa263876d9ba15d/LICENSE).
