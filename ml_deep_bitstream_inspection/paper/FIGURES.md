# Real-bitstream results and section order — 2026-11-15

The manuscript now reports real inputs only. Evaluation presents the NET
FPGA/GPU comparison before detection quality and deployment implications.
A separate **Checker Optimizations** section follows, with its own timing scope.
The real NET subset has 6,400 measured calls and 640 excluded warmups; the
full archived campaign and its previous evidence files remain unchanged.

`generate_real_optimization_figures.py` creates only:

- `real_bitstream_streaming`: buffering/streaming medians and p95 for R1–R8,
  with scheduling intervals from nearest-median R1 trials.
- `real_bitstream_reuse`: unchanged routed DSP counts and the measured reuse
  tradeoff for real input R1 (5.28 MiB).
- `real_bitstream_optimization_evidence.json`: raw-CSV hashes, recomputed
  statistics, selected trials and real-only NET round drift.

Each diagram has editable PPTX, vector PDF and PNG. Regenerate with:

```sh
PYTHONPATH=/tmp/paper-net-deps ml_baseline/.venv/bin/python paper/generate_real_optimization_figures.py
```

Figure 10 (`real_bitstream_reuse`) now matches the comparison figures' 11×7.9-inch
canvas, stacked full-width A/B panels, 22-point title, 17-point panel headings,
13-point ticks/annotations, 14-point axis labels, blue marks and light grid lines.
The DSP percentage axis is retained. Median latency remains a connected-point
tradeoff plot, with its 1.095 ms lower bound explicit in the axis and caption.
“Streaming” names the baseline consistently with the preceding optimization plot.
Three source/PPTX/PDF/PNG review iterations and the previous version are preserved
under `archive/2026-11-15_figure10_style_review/`. This is a presentation-only
revision; all 240 recomputed median/p95 values match the existing evidence.

The generator verifies the accepted image identity and CSV digest, and checks
200 measured trials per real input/optimization variant against the archived
summary. Earlier synthetic figures are preserved but no longer included in the
manuscript. Existing NET comparison/setup/timeline assets are not regenerated.

# Figure 6 Coyote-style setup — 2026-11-15

`net_journal_setup` reuses the original Coyote PowerPoint artwork: memory,
neural-network and binary-input icons from `related_work/coyote-figure.pptx`,
and the FPGA symbol from the hls4ml presentation. Native GPU/mailbox geometry
comes from the established `generate_coyote_benchmark_setup.py` helper. Dashed
device boundaries, rectangular green memory/network blocks, teal compute blocks,
gray ring/result blocks, black arrows and Arial labels match the other Coyote
figures. All objects remain editable in the PPTX; PDF/PNG share the same geometry.

The icon-led revision uses the original sender, network and verdict-shield icons,
native queue slots for the ring, pixel grids feeding the original CNN icons, and
stopwatches for the start/end boundaries. Short labels replace explanatory blocks;
the caption defines preprocessing, timestamps and the separate alternatives.
The layout refinement attaches both clock callouts to their measurement points,
marks alternatives A/B, labels the HBM branch ``Store'', and separates the
GPU-to-FPGA verdict arrow from the circular FPGA polling symbol. Device headers
are closer to the data path; preprocessing and CNN icons have explicit labels.

Three further visual review passes are preserved under
`archive/2026-11-15_figure6_three_pass_review/` (source, PPTX, PDF and PNG):

1. Equal-sized compute blocks, larger icons/labels, and CNN-specific precision labels.
2. Gray dashed timestamp leaders and endpoint markers, distinct from data arrows.
3. Grouped device headers, a compact A-or-B legend, a single-line network label,
   and a shorter caption. Final verification includes the compiled manuscript.

Regenerate **only this diagram**, without overwriting concurrently edited plots:

```sh
PYTHONPATH=/tmp/paper-net-deps ml_baseline/.venv/bin/python paper/generate_net_setup.py
```

The complete NET figure generator calls this same function. Paths and timing
boundaries are unchanged: ring-to-GPU forwarding does not first read HBM,
HBM stores the complete input, and the FPGA autonomously retrieves the GPU
verdict. The two inference branches represent separate benchmark alternatives.

# Grad-CAM example — 2026-11-15

`figures/gradcam_ro_example.png` is extracted unchanged from slide 16 of
`related_work/[hls4ml] ML-Based Deep Bitstream Inspection for Serverless FPGAs .pptx`
(ZIP member `ppt/media/image25.png`). The original presentation remains intact.
Source and image hashes are recorded in `figures/gradcam_ro_example_source.json`.

The three panels show input, malicious-class Grad-CAM and overlay for
`it2_S013` (`ro_21000`), fold 0, layer `conv2` (64×64×24), probability 0.9999.
This is a qualitative example from the earlier software exploration, not a new
attribution run or an explanation of the final quantized production model.
The embedded source is a 1920×640 raster; retain it without claiming vector
or editable heatmap data. The original slide provides the presentation source.

# Hostless deployment background — 2026-11-15

Figure 1 uses only `hostless_deployment_model`, with editable PPTX, vector PDF
and PNG assets under `figures/`. It retains the former panel (a)'s deployment
overview and uses the other Coyote figures' rectangular blocks, green management,
light-green services, cyan vFPGA regions and dashed FPGA boundary. The user icon
comes from `related_work/coyote-figure.pptx`; the FPGA icon comes from slide 7 of
the hls4ml presentation. Both are editable vector geometry. Regenerate with:

```sh
PYTHONPATH=/tmp/paper-net-deps ml_baseline/.venv/bin/python paper/generate_hostless_figures.py
```

The refined overview shows three service clients (blue, orange and purple), a
deployment-manager server, and an Ethernet switch with port cages, LEDs and
switching arrows. Concrete FPGA labels describe configuration loading and
service-ID-based accelerator selection. Labels are shortened to “PR controller”,
"Ethernet interface", "Dispatch" and "Accelerators". A shared physical link
feeds the Ethernet interface; deployment and request paths separate inside the
FPGA. The compact PR controller connects directly to the top of each vertically
stacked vFPGA. One external junction selects between the accelerators; "Service
ID" is placed within Dispatch, and the caption explicitly excludes broadcast. Logic-cell icons
identify computation, while gears identify configuration. The heading is "FPGA".
Three refinement passes addressed block alignment, path interpretation and
paper-scale typography. Accelerator icons sit above larger labels, Dispatch is
centered between its destinations, and the region ellipsis clears the PR path.
Packet symbols identify the shared interface; the legend distinguishes logical
request/deployment arrows from the neutral physical link. All artwork remains
editable. The figure deliberately omits admission checks and response paths.
Server/switch artwork uses editable
shapes; user, FPGA and gear icons reuse the existing presentation geometry.
Client colors distinguish origins rather than physical links. Solid arrows show
service requests; dashed arrows show bitstreams and configuration commands.
The former panel (b), `hostless_inspection_path`, is preserved as a separate asset
but is no longer included in Figure 1 or regenerated by the default command.
The overview is conceptual, not a claim that the benchmark has an implemented
hostless control plane. Sources and editorial decisions are in
`HOSTLESS_BACKGROUND_NOTES.md`. Existing threat-model and detailed Coyote diagrams
remain separate.

# Current NET journal figures — 2026-11-15

The paper now evaluates **network-to-verdict** inspection, not HBM-resident
inspection. Older sections below document archived figure sets.

| Asset stem | Content |
| --- | --- |
| `net_journal_setup` | RoCE, U55C ring, concurrent HBM storage, FPGA checker and GPU_P2P; timing boundary |
| `net_journal_synthetic` | Synthetic NET median/p95 and GPU/FPGA latency ratios |
| `net_journal_real` | Real-input NET median/p95 and ratios, R1–R8 |
| `net_journal_timeline` | Representative R1/R8 measured reception, remaining wait and storage endpoint |
| `net_journal_streaming` | Matched buffering/streaming medians and measured 4MiB pixel/CNN spans |
| `net_journal_reuse` | Routed wrapper DSP count/utilization and measured 4MiB latency tradeoff |

Each has native editable **PPTX**, vector **PDF** and preview **PNG** under
`figures/`. Comparison labels are FPGA_HLS4ML and GPU_P2P. Prequeuing is explained
in prose, not in plot labels. The optimization study is introduced once as
preceding networking integration and uses its own matched measurement boundary.

NET data: validated revision008, 9,600 measured calls, first accepted payload to
FPGA verdict. The user admitted this run on November15; the generator resolves
its explicit admission record. The October13 optimization campaign supplies
accepted-arm-to-verdict comparisons at250MHz. Do not pool these timing origins.
The selected NET application runs at200MHz; network250MHz and HBM350MHz.

`net_journal_evidence.json` binds source hashes, input identities, all numerical
statistics, selected representative trials, accepted NET resources and the
admission record. `net_journal_review.json` records336 statistical checks,
42 source hashes, editable shapes and text geometry. CNN timeline spans include
waiting for input; the NET remainder after reception is not pure inference.

Regenerate from the repository root:

```sh
PYTHONPATH=/tmp/paper-net-deps ml_baseline/.venv/bin/python paper/generate_net_journal_figures.py
```

Dependencies: python-pptx, Matplotlib and NumPy. Existing drawing helpers are
reused; no archived report generator runs and no device operations occur.

---

# Paper figures

## Section 6: local inspection versus GPU offloading — 2026-11-08

Section 6 now uses the November 8 HBM-resident campaign. The scientific question
is verdict latency once a complete bitstream is locally available to the FPGA;
HBM is the local-storage implementation. Preload and file I/O are excluded,
GPU inference remains CPU-dispatched, and FPGA verdict polling is autonomous.
The earlier host-fed figures below remain archived but are no longer included
in Section 6. Detection quality and all manuscript sections outside Section 6
are unchanged by this update.

| Current figure | Source adaptation | Editable source |
| --- | --- | --- |
| `benchmark_local_setup.pdf` | Report `03_topology`, restyled to match Figure 3 with original Coyote icons and colors | `benchmark_local_setup.pptx` |
| `benchmark_local_latency.pdf` | Report `01_real_latency` and `02_real_speedup`; shared R1–R8 order, initial-state medians/p95 and median speedup | `benchmark_local_latency.pptx` |
| `benchmark_local_execution_r4.pdf` | Report `04_timelines`, R4 only; original nearest-median trials on a shared 0–5 ms axis | `benchmark_local_execution_r4.pptx` |

Figure 4 now uses Figure 3's Coyote artwork and styling: dashed device
boundaries, green memory blocks, teal checker blocks, gray result blocks,
black connectors, and Arial labels. `generate_coyote_benchmark_setup.py`
reuses the original CPU, memory, neural-network, binary, and shield SVG
geometry from `../coyote-figure.pptx`, converted into editable freeform paths.
The FPGA logic-gate icon matches Figure 3. GPU-card and mailbox icons are
native editable vector shapes. The data paths and timing scope are unchanged.
The shared generator delegates the setup figure to this drawing module.

All files are under `figures/`. PowerPoint text, shapes, connectors, bars,
markers, and axes are editable objects, not screenshots. The PDF and PNG are
vector/preview outputs drawn from the same geometry with Matplotlib. Open the
PPTX in PowerPoint to edit; export the modified slide as the matching PDF for
LaTeX. Port manual edits back to the generator before regenerating.

Source report: `../hls4ml/optimize/reports/optimizations/2026-11-08_hbm_resident_verdict/`.
Sources are read only. Regenerate the paper derivatives from the project root:

```bash
PYTHONPATH=/tmp/paper-figure-deps ml_baseline/.venv/bin/python paper/generate_local_inspection_figures.py
```

The generator needs `python-pptx`, Matplotlib, and NumPy, and shares drawing
helpers with `generate_background_figure.py`. If the temporary dependency
folder has expired, install `python-pptx` in the selected Python environment.
`figures/benchmark_local_sources.json` records source hashes, selected R4 trials,
resource accounting, and deployment calculations. The generator checks all
32 source workload/state cells against accepted trial medians and p95 values.
The latency figure shows only initial-state medians and p95 ticks; later-cycle
markers and speedup ranges are omitted per the user's editorial instruction.
The 9.825% cross-program variation remains documented in the manuscript and
archived report. No new measurements or report outputs are generated.


## Editable standalone Coyote diagram

Created and revised 8 November 2026 for Section 5.
`figures/coyote_network_standalone.pptx` directly reuses the original objects
from `../coyote-figure.pptx`. Per the user's preference, it preserves the FPGA
layout, colors, fonts, icons, shell and service blocks, checker, admission
branches, and TLB/vFPGA groups. It replaces the CPU/PCIe submission path with
a compact user-bitstream card above the FPGA, reusing the original user and
binary icons. The narrower canvas enlarges the FPGA at paper width. HBM,
100G networking, and the checker are enlarged or emphasized, with blue
outlines and arrows tracing user input → networking → HBM → checker verdict
→ admission to PR of a selected vFPGA. PR loads the raw bitstream from HBM;
the highlighted sequence is not a claim that the CNN emits a bitstream.
The red reject branch remains separate. Obsolete routing and decorative
arrows are removed to keep the admission sequence clear. The shell's XDMA block remains
as architectural context; it is not the depicted ingress path.

The complete admission path remains proposed. Acceptance and complete input
reception are required before PR, as explained in Section 5. The paper's
reported measurements remain host-submitted.

Regenerate the editable PPTX from the project root:

```bash
PYTHONPATH=/tmp/paper-figure-deps ml_baseline/.venv/bin/python paper/generate_coyote_network_figure.py
```

Open it in Microsoft PowerPoint to edit and export the slide to
`figures/coyote_network_standalone.pdf`. All original SVG icons remain vector
assets; the generator exposes their existing relationship in the standard
image slot as well as the Office SVG extension for compatible rendering.
Text, shapes, connectors, and groups remain editable. No flattened slide is
used. Preserve the original source presentation.

The current PDF is an actual LibreOffice export of this PPTX, and its PNG is
a preview of that PDF. Automated export is available with
`--soffice /path/to/soffice`. A temporary user-local LibreOffice 7.3 renderer
was extracted under `/tmp/paper-libreoffice/root` without system installation.
It needs its `program` directory first in `LD_LIBRARY_PATH`, followed by its
`usr/lib/x86_64-linux-gnu` directory. Its local configuration paths were
relocated and `.registry` defaults copied to its local `etc/libreoffice/registry`.
Those temporary files are not a persistent dependency; a regular LibreOffice
installation or PowerPoint can export the PPTX. Do not regenerate after manual
PowerPoint edits unless those edits have also been ported to the script.

## Editable background diagram

`figures/background_threat_model.pptx` contains one fully editable slide,
refined in three review passes on 15 November 2026. The diagram is titled
"Proposed inspection gate" and reuses the happy/devil faces, binary data,
shield, gears and lightning from
`../related_work/[hls4ml] ML-Based Deep Bitstream Inspection for Serverless FPGAs .pptx`
(slide 4; media images 11, 7, 10/9, 8, 12, and 13). These SVG outlines are
converted to grouped, editable PowerPoint freeform shapes. Text boxes and
connectors are also editable. The native logic-gate FPGA symbol is adapted
from slide 7, group 119. The affected-tenant icon comes from
`../related_work/coyote-figure.pptx` (media image 7), replacing the ambiguous
scorpion symbol. Native thermometer and stop symbols represent heating and
blocked submissions. The
FPGA outline encloses both inspection and partial reconfiguration.
The diagram now matches Figures 3 and 4: a dashed FPGA boundary, a black
FPGA icon, rectangular blocks, teal inspection fill, green PR fill, and
consistent Arial labels. Red and green retain their threat/reject and allow
meanings. The shared Coyote drawing helpers keep these styles consistent.
`background_threat_model.pdf`
is the vector version included in the background section, and the PNG is a
preview. Created 8 November 2026; revised 15 November 2026.

The three inspect-and-improve iterations are preserved with source and exports in
`archive/2026-11-15_figure2_three_pass_review/`:

1. Icons inside aligned inspection/PR blocks, a short title, and clearer flow.
2. A visible reject/log endpoint and explicit proposed/conditional scope.
3. Consistent tenant labels, larger impact icons and an identifiable affected tenant.

The caption distinguishes the proposed admission/control path from the measured
checker implementation. The dashed red arrow shows physical effects only if
malicious logic is admitted, not a bypass of inspection.

Both formats are generated from the same layout in
`generate_threat_model.py`, which reuses the unchanged drawing helpers in
`generate_background_figure.py` and needs Matplotlib and `python-pptx`:

```bash
PYTHONPATH=/tmp/paper-net-deps ml_baseline/.venv/bin/python paper/generate_threat_model.py
```

`python-pptx` is available in `/tmp/paper-net-deps` for this generation.
If that temporary directory is unavailable, install `python-pptx` in your
Python environment and omit the `PYTHONPATH` prefix. For manual changes, edit
the PowerPoint and export its slide as `figures/background_threat_model.pdf`.
Do not rerun the generator afterward unless you also port those changes to
the script, because generation replaces both outputs. The older Coyote
integration diagram (previously Figure 3, `coyote_integration_path.pdf`) is
no longer included in the manuscript; its source asset is preserved.

## Benchmark and model-selection figures

Updated 5 November 2026. Measurements are from 21 October 2026.

Regenerate from the repository root:

```bash
ml_baseline/.venv/bin/python paper/generate_benchmark_figures.py
```

The script needs Matplotlib, NumPy, and Ghostscript (`gs`). It does not import
or run the archived report generator, access hardware, or rerun benchmarks.

| Paper asset | Existing source | Adaptation |
| --- | --- | --- |
| `benchmark_real_latency.pdf` | Presentation report `A1_real_latency` and exported statistics | Same eight inputs, FPGA_HLS4ML/GPU_HOST medians and p95; paper-sized layout |
| `benchmark_streaming_4mib.pdf` | Report `09_streaming_timelines` | Only 4 MiB, labeled Before/After our streaming optimization; original buffering/streaming trials 177 and 97 |
| `benchmark_execution_4mib.pdf` | Report `05_execution_overlap` | Only 4 MiB, FPGA_HLS4ML/GPU_HOST; original trials 95 and 1382; vertically arranged panels on a shared scale |
| `benchmark_topology.pdf` | hls4ml talk PDF page 18, displayed slide 22 | Original artwork cropped to its diagram and input-path legend |

The source report directories under `hls4ml/optimize/reports/optimizations/` are
`2026-10-22_gpu_opt_xla_concretefunction` and
`2026-10-22_gpu_opt_xla_concretefunction_presentation_input_timing`.
The latter's full PDF and generator are absent from this checkout, but its
CSV exports and figure ZIP are available. The full R06 report exports the same
representative trials and their calibrated intervals. We reuse those exports
without selecting new trials or recalculating clocks.

The generator verifies every real-input median and p95 against the corresponding
200 accepted per-call records. `figures/benchmark_sources.json` records source
hashes, selected statistics and timelines, resource attribution, and topology
crop coordinates. The JSON also distinguishes the invocation origin of the
execution plot from the FPGA-arm origin of the streaming plot.

`f1_resolution_depth.pdf` appears in model selection. On 8 November 2026,
the embedded JPEG was replaced with a vector rendering of the original
`hls4ml/results/plots/f1_heatmap.png`, using `hls4ml/results/experiment_summary.csv`
and the same cell selection, values, axes, and color scale as the original
`heatmap()` in `hls4ml/pipeline/experiment_plots.py`. Text contrast is improved
on light cells. Regenerate only this figure with:

```bash
ml_baseline/.venv/bin/python paper/generate_f1_figure.py
```

The RO-count distribution figure is no longer included in the manuscript.
The contextual F3/Coyote v2 comparison is typeset in `sigconf.tex`, using the
presentation's existing table and the bibliography's original references.

Compile and view with the existing user-local Tectonic installation:

```bash
cd paper
/home/sdeheredia/.local/bin/tectonic --synctex --keep-logs sigconf.tex
```

Open `paper/sigconf.pdf` in the PDF viewer. LaTeX Workshop's Tectonic tool
must pass `%DOC_EXT%` (or `%DOC%.tex`), including the filename extension.
