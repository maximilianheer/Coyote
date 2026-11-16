#!/usr/bin/env python3
"""Editable Coyote-style threat model; the complete admission gate is proposed."""

from pathlib import Path

from matplotlib.path import Path as VectorPath
from matplotlib.transforms import Affine2D

import generate_background_figure as artwork
import generate_coyote_benchmark_setup as coyote
from generate_background_figure import Diagram, plt
from generate_local_inspection_figures import marker, save


ROOT = Path(__file__).resolve().parent.parent
NOTES = (
    "Conceptual threat model and proposed admission gate, not the implemented "
    "benchmark topology. Benign and malicious tenant bitstreams share inspection. "
    "A rejected submission is blocked and logged. An allowed submission proceeds "
    "to partial reconfiguration. The dashed red branch shows potential shared "
    "resource harm only if malicious RO logic is admitted; this is not an observed "
    "benchmark outcome or a claim of perfect classification. This work implements "
    "and evaluates the checker; complete PR enforcement remains proposed. "
    "Icons reuse the original hls4ml talk and Coyote PowerPoint sources."
)


def draw_threat_model():
    old_icon_source = artwork.ICON_SOURCE
    old_coyote_source = coyote.SOURCE
    artwork.ICON_SOURCE = ROOT / "related_work" / (
        "[hls4ml] ML-Based Deep Bitstream Inspection for Serverless FPGAs .pptx"
    )
    coyote.SOURCE = ROOT / "related_work/coyote-figure.pptx"
    try:
        with plt.rc_context({"font.family": "Liberation Sans", "pdf.fonttype": 42}):
            draw_layout()
    finally:
        artwork.ICON_SOURCE = old_icon_source
        coyote.SOURCE = old_coyote_source


def draw_layout():
    d = Diagram(width=11.6, height=5.85)
    text = coyote.text
    box = coyote.box
    red = artwork.RED
    green = artwork.GREEN

    text(d, "Title", "Proposed inspection gate", 0.2, 0.05, 11.2, 0.4,
         23, True)
    box(d, "FPGA boundary", 3.12, 0.65, 8.20, 4.98, dashed=True)
    coyote.fpga_icon(d, 3.40, 0.82, 0.70)
    text(d, "FPGA heading", "Shared FPGA", 4.20, 0.93, 2.6, 0.4, 20, True)

    d.icon("Benign tenant icon", 11, 0.40, 1.42, 0.64, coyote.TEAL)
    d.icon("Benign bitstream", 10, 1.34, 1.47, 0.56, coyote.TEAL)
    text(d, "Benign tenant label", "Benign tenant", 0.15, 2.18, 2.2, 0.35, 18)
    d.icon("Malicious tenant icon", 7, 0.40, 3.72, 0.64, red)
    d.icon("Malicious bitstream", 9, 1.34, 3.77, 0.56, red)
    text(d, "Malicious tenant label", "Malicious tenant", 0.08, 4.48,
         2.43, 0.4, 18, color=red)

    box(d, "Inspection", 3.50, 1.90, 2.4, 1.5, coyote.TEAL)
    d.icon("Inspection shield", 8, 4.36, 2.04, 0.68, "FFFFFF")
    text(d, "Inspection label", "Inspection", 3.60, 2.91, 2.2, 0.32,
         20, True, color="FFFFFF")
    box(d, "Partial reconfiguration", 7.30, 1.90, 2.8, 1.5, coyote.MEMORY)
    d.icon("Reconfiguration gears", 12, 8.35, 2.04, 0.70, green)
    text(d, "PR label", "Partial\nreconfiguration", 7.40, 2.81, 2.6, 0.50, 18)

    d.arrow("Benign submission", [(2.08, 1.79), (2.73, 1.79),
                                  (2.73, 2.65), (3.50, 2.65)], coyote.BLACK)
    d.arrow("Malicious submission", [(2.08, 4.09), (2.73, 4.09),
                                     (2.73, 2.65)], red, head=False)
    marker(d, "Common inspection entry", 2.73, 2.65, "o",
           color=coyote.BLACK, radius=0.035)
    d.arrow("Allow", [(5.90, 2.65), (7.30, 2.65)], green)
    text(d, "Allow label", "Allow", 6.08, 2.24, 1.05, 0.3, 18, color=green)
    d.arrow("Reject", [(4.70, 3.40), (4.70, 4.22)], red)
    box(d, "Blocked submission", 3.50, 4.22, 2.4, 1.15, "F9EEEE")
    stop_icon(d, 4.42, 4.30, 0.55)
    text(d, "Reject label", "Reject / log", 3.65, 4.94, 2.10, 0.28,
         18, True, color=red)

    d.arrow("Conditional shared harm", [(8.70, 3.40), (8.70, 4.15)],
            red, dashed=True)
    text(d, "Conditional harm label", "If RO is\nadmitted",
         7.00, 3.59, 1.5, 0.5, 16, color=red)
    box(d, "Shared resource effects", 6.55, 4.22, 4.48, 1.15, "F9EEEE")
    d.icon("Power stress", 13, 7.00, 4.30, 0.58, red)
    d.thermometer(8.52, 4.30, 0.58)
    # The original Coyote user symbol depicts the affected tenant; the red
    # lightning marker conveys harm without treating that tenant as malicious.
    coyote.icon(d, "Affected tenant", 7, 9.95, 4.30, 0.55)
    d.icon("Tenant danger marker", 13, 10.47, 4.33, 0.26, red)
    text(d, "Power label", "Power stress", 6.60, 4.98, 1.37, 0.28, 16, color=red)
    text(d, "Heat label", "Heating", 8.15, 4.98, 1.30, 0.28, 16, color=red)
    text(d, "Fault label", "Faults / DoS", 9.58, 4.98, 1.38, 0.28, 16, color=red)
    save(d, "background_threat_model", NOTES)


def stop_icon(d, x, y, size):
    """Native editable stop marker; no stock raster assets."""
    circle = Affine2D().scale(36).translate(48, 48).transform_path(
        VectorPath.unit_circle()
    )
    cross = artwork.svg_path("M32 32 L64 64 M32 64 L64 32")
    d.path_group("Blocked submission stop icon", [circle, cross], x, y, size,
                 artwork.RED, filled=False)


if __name__ == "__main__":
    draw_threat_model()
