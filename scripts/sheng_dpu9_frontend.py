
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Stage the sheng 26C5035r optional GOP interfaces in the device build directory."""
import hashlib
from pathlib import Path
import subprocess
import tempfile

# Public GopFramebuffer 9c23b508. Re-review both sides when changing the pin.
INPUTS = {
    'NativeDpuBackend.h': 'c21c6e8642d2a8e20922363d818cc26f1e69acc84a5462383347d44b1d0abee8',
    'NativeLegacyDisplay.cpp': 'cc5c7439f72b527bc2c69c2be11471dfb9f0b8881352b3b4885e135a39c6d008',
}
OUTPUTS = {
    'NativeDpuBackend.h': 'b3aca771a29d7b314e35252cd18886cea7599eb58f38a3ed22f2ffc8520da221',
    'NativeLegacyDisplay.cpp': '91fab05e727b7827c323fde0606534593946916fcde016d83fd6be73a4883554',
}
INCLUDES = ('ShengDpu9Motion.h', 'ShengDpu9Layers.inc', 'ShengDpu9Video.inc', 'ShengDpu9Planes.inc')

# The single-layer sheng build uses this same private frontend copy. Public
# GopFramebuffer 9c23b508 only uses nativeSurfaceStride() for single-plane '&BGA'
# surfaces in its multi-layer planner; the single-layer validation, direct
# scanout, copy and rejection report still call the raw stride getter. For the
# 3048-wide single-plane '&BGA' surface that getter reports 3072 instead of the
# real plane-0 row stride, so validateSwap rejects every swap with reason 4.
# Apply the helper after the pinned device patch has been verified, keeping the
# INPUTS/OUTPUTS hashes above as the review of the public source and that patch.
STRIDE_RAW = 'native_legacy_surface_stride(surface)'
STRIDE_HELPER = 'nativeSurfaceStride(surface)'


def fix_single_layer_bga_stride(path: Path) -> None:
    """Use the plane-0 stride in the single-layer validation, scanout and copy."""
    text = path.read_text()
    fallback = f'return {STRIDE_RAW};'
    if text.count(fallback) != 1:
        raise ValueError(f'Expected one raw stride fallback in {path}')
    raw = text.count(STRIDE_RAW)
    helper = text.count('nativeSurfaceStride(')
    if raw < 2:
        raise ValueError(f'Expected single-layer raw stride call sites in {path}')
    protected = text.replace(fallback, 'return __KEEP_ORIGINAL_STRIDE__(surface);', 1)
    fixed = protected.replace(STRIDE_RAW, STRIDE_HELPER)
    fixed = fixed.replace('return __KEEP_ORIGINAL_STRIDE__(surface);', fallback, 1)
    if fixed.count(STRIDE_RAW) != 1:
        raise ValueError(f'Raw stride calls remain beyond the helper fallback in {path}')
    if fixed.count('nativeSurfaceStride(') != helper + raw - 1:
        raise ValueError(f'Unexpected stride helper call count in {path}')
    path.write_text(fixed)


def stage_frontend(gop: Path, display: Path, dest: Path) -> None:
    """Use private copies so parallel builds and the shared driver remain independent."""
    source, board = gop.resolve(strict=True), display.resolve(strict=True)
    target = dest.resolve()
    if dest.is_symlink() or target.is_relative_to(source) or target.is_relative_to(board):
        raise ValueError('Expected a build directory separate from the display sources')
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target, prefix='prepare-') as scratch:
        work = Path(scratch)
        for name, expected in INPUTS.items():
            data = (source / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(f'{name} differs from GopFramebuffer 9c23b508. Check the sheng feed pin.')
            (work / name).write_bytes(data)
        subprocess.run(['patch', '-f', '-s', '-F', '0', '-p1', '-i', board / 'GopFramebuffer.patch'],
                       cwd=work, check=True, timeout=30)
        for name, expected in OUTPUTS.items():
            if hashlib.sha256((work / name).read_bytes()).hexdigest() != expected:
                raise ValueError(f'Unexpected sheng display patch result for {name}')
        fix_single_layer_bga_stride(work / 'NativeLegacyDisplay.cpp')
        for name in INCLUDES:
            (work / name).write_bytes((board / name).read_bytes())
        for name in (*OUTPUTS, *INCLUDES):
            (work / name).replace(target / name)
