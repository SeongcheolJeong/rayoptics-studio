"""Energy-conservative physical-grid transfer of sampled scalar FFT images."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable

import numpy as np


TARGET_ENERGY = 0.99
PREFERRED_SIZE = 129
MAX_SIZE = 257
EXTENDED_MAX_SIZE = 513


class WaveSupportSamplingError(ValueError):
    """The native FFT field of view truncates a significant part of the PSF."""


@dataclass(frozen=True)
class WaveNode:
    energy: np.ndarray
    pitch_um: float
    center: int
    cutoff_lpmm: float
    radial_x: float
    radial_y: float

    @classmethod
    def from_diffraction(cls, response, chief_xy):
        energy = np.asarray(response["psf"], dtype=float)
        pitch = float(response["pixelSizeUm"])
        center = int(response["centerIndex"])
        cutoff = float(response["cutoffLpMm"])
        if energy.ndim != 2 or energy.shape[0] != energy.shape[1] or center != energy.shape[0] // 2:
            raise ValueError("The FFT PSF must be square and centered on its declared zero-frequency bin.")
        if (not np.isfinite(energy).all() or np.any(energy < 0) or
                not math.isclose(float(energy.sum()), 1, abs_tol=1e-7)):
            raise ValueError("The FFT source must contain nonnegative finite unit-sum energy.")
        if not all(math.isfinite(v) and v > 0 for v in (pitch, cutoff)) or pitch * cutoff > 500 * (1 + 1e-9):
            raise ValueError("Native FFT spacing does not resolve its declared optical cutoff.")
        x, y = map(float, chief_xy)
        norm = math.hypot(x, y)
        if not math.isfinite(norm):
            raise ValueError("A finite image chief-ray direction is required for radial PSF orientation.")
        rx, ry = (x / norm, y / norm) if norm > 1e-14 else (1.0, 0.0)
        node = cls(energy, pitch, center, cutoff, rx, ry)
        if node.edge_energy() > 0.05:
            raise WaveSupportSamplingError(
                "More than 5% of native PSF energy lies at the FFT boundary. Increase pupil sampling."
            )
        return node

    def edge_energy(self):
        band = max(1, round(self.energy.shape[0] * 0.025))
        return max(0.0, 1 - float(self.energy[band:-band, band:-band].sum()))

    def coordinates(self):
        positive_y, x = np.nonzero(self.energy > 0)
        xx = (x - self.center) * self.pitch_um
        yy = (positive_y - self.center) * self.pitch_um
        return (self.radial_x * xx + self.radial_y * yy,
                -self.radial_y * xx + self.radial_x * yy,
                self.energy[positive_y, x])

    def support_halfwidth_um(self):
        radial, tangent, weights = self.coordinates()
        distances = np.maximum(np.abs(radial), np.abs(tangent))
        order = np.argsort(distances)
        index = np.searchsorted(np.cumsum(weights[order]), TARGET_ENERGY)
        half_pixel = self.pitch_um * (abs(self.radial_x) + abs(self.radial_y)) / 2
        return float(distances[order[index]]) + half_pixel


def common_wave_grid(nodes: Iterable[WaveNode], *, extended: bool = False) -> tuple[int, float]:
    """Choose an odd chief-centered grid with common pitch in µm across a complete LUT."""
    width, finest, max_cutoff = 0.0, math.inf, 0.0
    for node in nodes:
        width = max(width, 2 * node.support_halfwidth_um())
        finest = min(finest, node.pitch_um)
        max_cutoff = max(max_cutoff, node.cutoff_lpmm)
    if width <= 0 or not math.isfinite(finest):
        raise ValueError("At least one wave PSF is required to select a common image grid.")
    # Keep at least 2.5 samples per cycle at the highest native diffraction cutoff.
    # Never claim a finer source resolution when the native input is already coarser.
    max_pitch = max(finest, 1000 / (2.5 * max_cutoff))
    pitch = min(max(finest, width / PREFERRED_SIZE), max_pitch)
    size = max(3, math.ceil(width / pitch - 1e-10))
    if size % 2 == 0:
        size += 1
    max_size = EXTENDED_MAX_SIZE if extended else MAX_SIZE
    if size > max_size:
        detail = (
            f"The 99% FFT energy support needs {size} pixels across to preserve optical resolution "
            f"(maximum {max_size})."
        )
        if not extended:
            detail += " Choose extended diffraction sampling for a larger output grid."
        raise ValueError(detail)
    return size, pitch


def _positive_primitive(x):
    # Antiderivative of clip(x,0,1), evaluated without quadratic cancellation far to the right.
    return np.maximum(x - 1, 0) + 0.5 * np.clip(x, 0, 1)**2


def _square_intersection(cx, cy, corner_x, corner_y):
    """Exact area of a rotated source square inside a unit destination pixel.

    Green's theorem gives the area as an edge integral of clip(x,0,1) dy
    over the part of each edge inside the horizontal strip 0 <= y <= 1.
    Coordinates are relative to the candidate destination pixel's lower left.
    """
    area = np.zeros_like(cx)
    for edge in range(4):
        next_edge = (edge + 1) % 4
        x0 = cx + corner_x[edge]
        y0 = cy + corner_y[edge]
        dx = corner_x[next_edge] - corner_x[edge]
        dy = corner_y[next_edge] - corner_y[edge]
        if abs(dy) < 1e-12:
            continue
        a, b = -y0 / dy, (1 - y0) / dy
        lo = np.maximum(0, np.minimum(a, b))
        hi = np.minimum(1, np.maximum(a, b))
        length = np.maximum(hi - lo, 0)
        xa, xb = x0 + dx * lo, x0 + dx * hi
        difference = xb - xa
        avg = np.clip((xa + xb) * 0.5, 0, 1)
        usable = (length > 0) & (np.abs(difference) > 1e-10)
        np.divide(_positive_primitive(xb) - _positive_primitive(xa), difference, out=avg, where=usable)
        area += dy * length * avg
    return np.maximum(0, area)


def radial_wave_kernel(node: WaveNode, size: int, pitch_um: float, *, extended: bool = False):
    """Return a unit-sum kernel and mass retained before normalization.

    Treat each native sample as a piecewise-constant pixel-area density. Rebin
    by exact area of overlap, with the optical-axis convention +X radial/+Y tangential.
    Array columns run toward +radial and row zero lies toward +tangential.
    """
    max_size = EXTENDED_MAX_SIZE if extended else MAX_SIZE
    if not (3 <= size <= max_size and size % 2 == 1 and math.isfinite(pitch_um) and pitch_um > 0):
        raise ValueError("The common wave grid must have finite positive pitch and an odd supported size.")
    if pitch_um * node.cutoff_lpmm > 500 * (1 + 1e-9):
        raise ValueError("The common grid undersamples this node's optical cutoff.")
    radial, tangent, energy = node.coordinates()
    # Cell boundaries in this frame are integers, and (0,0) lies at the middle of the central pixel.
    rx, ty = radial / pitch_um + size / 2, tangent / pitch_um + size / 2
    ratio = node.pitch_um / pitch_um
    half = ratio / 2
    extent = half * (abs(node.radial_x) + abs(node.radial_y))
    x0 = np.maximum(0, np.floor(rx - extent)).astype(int)
    y0 = np.maximum(0, np.floor(ty - extent)).astype(int)
    x1 = np.minimum(size-1, np.floor(rx + extent)).astype(int)
    y1 = np.minimum(size-1, np.floor(ty + extent)).astype(int)
    columns = np.maximum(0, x1 - x0 + 1)
    rows = np.maximum(0, y1 - y0 + 1)
    pair_counts = columns * rows
    sources = np.flatnonzero(pair_counts)
    corners = np.array([[-half, -half], [half, -half], [half, half], [-half, half]])
    corner_x = corners[:, 0] * node.radial_x + corners[:, 1] * node.radial_y
    corner_y = -corners[:, 0] * node.radial_y + corners[:, 1] * node.radial_x
    aligned = abs(node.radial_x * node.radial_y) < 1e-13
    density = energy / ratio**2
    result = np.zeros(size * size, dtype=float)
    # Enumerate only intersecting bounding boxes. A group of 4096 native
    # pixels bounds temporary arrays for both fine-to-coarse and upsampled LUTs.
    for offset in range(0, len(sources), 4096):
        group = sources[offset:offset + 4096]
        counts = pair_counts[group]
        source_index = np.repeat(group, counts)
        local_index = np.arange(len(source_index)) - np.repeat(np.cumsum(counts) - counts, counts)
        ix = x0[source_index] + local_index % columns[source_index]
        iy = y0[source_index] + local_index // columns[source_index]
        cx, cy = rx[source_index] - ix, ty[source_index] - iy
        if aligned:
            overlap_x = np.maximum(0, np.minimum(1, cx + half) - np.maximum(0, cx - half))
            overlap_y = np.maximum(0, np.minimum(1, cy + half) - np.maximum(0, cy - half))
            area = overlap_x * overlap_y
        else:
            area = _square_intersection(cx, cy, corner_x, corner_y)
        bins = (size - 1 - iy) * size + ix
        result += np.bincount(bins, weights=density[source_index] * area, minlength=size*size)

    retained = float(result.sum())
    if retained > 1 + 2e-7 or retained < TARGET_ENERGY - 2e-7:
        raise ValueError(f"Common PSF grid retained {100 * retained:.3f}% of native energy (minimum 99%).")
    diagnostics = {
        "retainedEnergyFraction": min(1.0, retained), "clippedEnergyFraction": max(0.0, 1 - retained),
        "nativeBorderEnergyFraction": node.edge_energy(), "originalPitchUm": node.pitch_um,
        "originalSize": node.energy.shape[0], "nominalCutoffLpMm": node.cutoff_lpmm,
        "commonNyquistLpMm": 500 / pitch_um, "outputToNativePitchRatio": pitch_um / node.pitch_um,
        "radialUnitXY": [node.radial_x, node.radial_y], "resampler": "conservative-pixel-area-overlap",
    }
    return (result / retained).reshape((size, size)), diagnostics
