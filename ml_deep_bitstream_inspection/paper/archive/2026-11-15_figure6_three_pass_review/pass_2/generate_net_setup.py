#!/usr/bin/env python3
"""Draw the measured NET topology using the original editable Coyote artwork."""

from pathlib import Path

from matplotlib.path import Path as VectorPath
from matplotlib.transforms import Affine2D

import generate_background_figure as artwork
import generate_coyote_benchmark_setup as coyote
from generate_background_figure import Diagram, plt
from generate_local_inspection_figures import marker, rectangle, save


SOURCES = Path(__file__).resolve().parent.parent / "related_work"
CAPTION = (
    "Logical measured topology. Both alternatives receive through RoCE and store "
    "the complete input in HBM. FPGA_HLS4ML runs the quantized CNN locally; "
    "GPU_P2P forwards directly from the input ring to MI210 and autonomously "
    "retrieves its verdict. GPU work is queued before measurement. Solid arrows "
    "show data/result paths, not physical PCIe switch placement. Timing starts "
    "at accepted application payload, not sender submission. PR enforcement is "
    "not depicted as implemented. Artwork reuses the original Coyote PowerPoint."
)


def draw_setup(emit=save):
    """Keep source selection scoped so other figure generators are unaffected."""
    old_coyote_source = coyote.SOURCE
    old_icon_source = artwork.ICON_SOURCE
    coyote.SOURCE = SOURCES / "coyote-figure.pptx"
    artwork.ICON_SOURCE = SOURCES / (
        "[hls4ml] ML-Based Deep Bitstream Inspection for Serverless FPGAs .pptx"
    )
    try:
        with plt.rc_context({"font.family": "Liberation Sans", "pdf.fonttype": 42}):
            draw_topology(emit)
    finally:
        coyote.SOURCE = old_coyote_source
        artwork.ICON_SOURCE = old_icon_source


def draw_topology(emit):
    d = Diagram(width=11.9, height=6.3)
    box = coyote.box
    text = coyote.text
    icon = coyote.icon

    text(d, "Title", "Network → verdict", 0.2, 0.04, 11.5, 0.4, 23, True)
    box(d, "FPGA boundary", 2.2, 0.6, 6.35, 5.5, dashed=True)
    box(d, "GPU boundary", 9.0, 0.6, 2.65, 5.5, dashed=True)
    coyote.fpga_icon(d, 2.48, 0.74, 0.7)
    text(d, "FPGA device", "U55C FPGA", 3.3, 0.88, 4.8, 0.4, 21, True)
    coyote.gpu_icon(d, 9.2, 0.78, 0.58)
    text(d, "GPU device", "MI210 GPU", 9.87, 0.88, 1.6, 0.4, 18, True)

    box(d, "Remote sender", 0.15, 1.65, 1.55, 1.15)
    icon(d, "Original sender icon", 7, 0.30, 1.79, 0.5)
    icon(d, "Original bitstream icon", 8, 0.95, 1.79, 0.5)
    text(d, "Sender label", "Sender", 0.2, 2.44, 1.45, 0.28, 16)
    box(d, "RoCE ingress", 2.45, 1.65, 1.55, 1.15, coyote.MEMORY)
    icon(d, "Original network icon", 3, 2.93, 1.7, 0.6)
    text(d, "Ingress label", "RoCE v2", 2.49, 2.44, 1.47, 0.28, 16)
    d.arrow("Network payload", [(1.7, 2.25), (2.45, 2.25)], coyote.BLACK)
    rectangle(d, "Network label background", 1.73, 1.70, 0.66, 0.5, "FFFFFF")
    text(d, "Network link", "100\nGbE", 1.72, 1.71, 0.7, 0.48, 14)

    box(d, "Input ring", 4.45, 1.65, 1.45, 1.15, coyote.GRAY)
    for slot in range(4):
        fill = coyote.TEAL if slot < 3 else "FFFFFF"
        box(d, f"Ring slot {slot}", 4.61 + slot * 0.29, 1.92, 0.24, 0.35, fill)
    text(d, "Ring label", "Ring", 4.5, 2.44, 1.35, 0.28, 16)
    d.arrow("Ingress to ring", [(4.0, 2.25), (4.45, 2.25)], coyote.BLACK)
    # The timestamp callout touches the accepted application-payload path,
    # rather than suggesting timing starts at the physical network connector.
    d.arrow("Start timestamp leader", [(4.20, 2.25), (4.20, 3.32), (3.93, 3.32)],
            "65717C", dashed=True, head=False)
    marker(d, "First accepted payload timestamp", 4.20, 2.25, "o",
           color=coyote.BLACK, radius=0.035)
    clock_icon(d, "Start timestamp", 3.42, 3.02, 0.55)
    text(d, "Timing start", "Start", 3.30, 3.64, 0.8, 0.3, 16, True)

    box(d, "HBM storage", 4.35, 3.5, 1.4, 1.45, coyote.MEMORY)
    icon(d, "Original memory icon", 4, 4.55, 3.78, 1.0)
    text(d, "HBM label", "HBM", 4.4, 4.57, 1.3, 0.28, 17)
    d.arrow("Full input storage", [(5.15, 2.8), (5.15, 3.5)], coyote.BLACK)
    text(d, "Storage label", "Store", 4.47, 3.03, 0.64, 0.28, 14)

    box(d, "FPGA checker", 6.0, 3.15, 2.3, 1.85, coyote.TEAL)
    path_badge(d, "A", 6.10, 3.26)
    text(d, "FPGA variant", "FPGA_HLS4ML", 6.49, 3.27, 1.71, 0.3, 14, True,
         color="FFFFFF")
    compute_icons(d, 6.21, 3.84, "Quantized")
    d.arrow("Local inspection input", [(5.9, 2.55), (7.15, 2.55), (7.15, 3.15)],
            coyote.BLACK)

    box(d, "GPU input memory", 9.25, 1.65, 2.3, 1.15, coyote.MEMORY)
    icon(d, "GPU memory icon", 4, 9.90, 1.75, 1.0)
    text(d, "GPU input label", "GPU memory", 9.3, 2.44, 2.2, 0.28, 16)
    d.arrow("Direct ring to GPU", [(5.9, 2.0), (9.25, 2.0)], coyote.BLACK)
    text(d, "P2P label", "PCIe P2P", 6.25, 1.59, 1.9, 0.3, 16)
    box(d, "GPU compute", 9.25, 3.15, 2.3, 1.85, coyote.TEAL)
    path_badge(d, "B", 9.35, 3.26)
    text(d, "GPU variant", "GPU_P2P", 9.74, 3.27, 1.71, 0.3, 14, True,
         color="FFFFFF")
    compute_icons(d, 9.46, 3.84, "Float")
    d.arrow("GPU input consumption", [(10.4, 2.8), (10.4, 3.15)], coyote.BLACK)

    box(d, "FPGA result", 6.0, 5.35, 2.3, 0.55, coyote.GRAY)
    icon(d, "Original verdict shield", 6, 6.10, 5.43, 0.36)
    text(d, "FPGA result label", "Verdict", 6.54, 5.48, 1.05, 0.3, 16)
    polling_icon(d, 7.78, 5.43, 0.35)
    d.arrow("Local result", [(7.15, 5.0), (7.15, 5.35)], coyote.BLACK)
    clock_icon(d, "End timestamp", 5.0, 5.32, 0.55)
    d.arrow("End timestamp leader", [(5.5, 5.625), (6.0, 5.625)],
            "65717C", dashed=True, head=False)
    marker(d, "FPGA verdict timestamp", 6.0, 5.625, "o",
           color=coyote.BLACK, radius=0.035)
    text(d, "Timing end", "End", 4.12, 5.48, 0.75, 0.3, 16, True)
    box(d, "GPU verdict mailbox", 9.25, 5.35, 2.3, 0.55, coyote.GRAY)
    coyote.mailbox_icon(d, 9.33, 5.44, 0.35)
    text(d, "Mailbox label", "Mailbox", 9.75, 5.48, 1.5, 0.3, 16)
    d.arrow("GPU result publication", [(10.4, 5.0), (10.4, 5.35)], coyote.BLACK)
    d.arrow("Polled result", [(9.25, 5.625), (8.3, 5.625)], coyote.BLACK)
    rectangle(d, "Verdict label background", 8.36, 5.15, 0.82, 0.32, "FFFFFF")
    text(d, "Returned verdict", "Verdict", 8.30, 5.16, 0.95, 0.3, 13)

    path_badge(d, "A", 0.58, 4.2)
    path_badge(d, "B", 1.05, 4.2)
    text(d, "Alternative paths", "Alternative\npaths", 0.22, 4.66, 1.5, 0.6, 16)
    emit(d, "net_journal_setup", CAPTION)


def path_badge(d, label, x, y):
    coyote.box(d, f"Alternative {label}", x, y, 0.32, 0.32, "FFFFFF")
    coyote.text(d, f"Alternative {label} label", label, x, y, 0.32, 0.32,
                15, True, color=coyote.TEAL)


def polling_icon(d, x, y, size):
    """Circular read-retry symbol, inside the FPGA rather than on returned data."""
    outlines = [artwork.svg_path(
        "M76 28 C60 8 28 12 16 36 C5 59 18 83 42 86 "
        "M20 70 C36 90 68 86 80 62 C91 39 78 15 54 12 "
        "M62 27 L78 30 L78 14 M34 71 L18 68 L18 84"
    )]
    d.path_group("Autonomous FPGA polling", outlines, x, y, size,
                 coyote.BLACK, filled=False)

def clock_icon(d, name, x, y, size):
    """Editable stopwatch symbol for the two timestamp boundaries."""
    circle = Affine2D().scale(32).translate(48, 53).transform_path(
        VectorPath.unit_circle()
    )
    details = artwork.svg_path(
        "M38 8 L58 8 M48 8 L48 21 M72 25 L79 18 "
        "M48 30 L48 53 L64 62"
    )
    d.path_group(name, [circle, details], x, y, size, coyote.BLACK, filled=False)


def compute_icons(d, x, y, precision):
    """Labeled preprocessing grid and original CNN icon in each alternative."""
    shades = ("FFFFFF", "D9D9D9", "A5A5A5", "808080", "404040")
    for row in range(3):
        for column in range(3):
            coyote.box(d, f"Pixel {row},{column}", x + column * 0.18,
                       y + row * 0.18, 0.18, 0.18,
                       shades[(row + column) % len(shades)])
    d.arrow("Pixels to CNN", [(x + 0.66, y + 0.27), (x + 1.10, y + 0.27)],
            "FFFFFF")
    coyote.icon(d, "Original CNN icon", 5, x + 1.25, y - 0.05, 0.65)
    coyote.text(d, "Preprocessing label", "Preprocess", x - 0.15, y + 0.70,
                1.08, 0.28, 14, color="FFFFFF")
    coyote.text(d, "CNN label", f"{precision}\nCNN", x + 1.03, y + 0.58,
                1.08, 0.50, 14, color="FFFFFF")


if __name__ == "__main__":
    draw_setup()
