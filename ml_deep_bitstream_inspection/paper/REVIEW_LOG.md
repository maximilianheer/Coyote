# Paper review log

## 2026-11-16 — feedback imported, revisions pending

- Source: [`__TASKS_FOR_ME.md`](../__TASKS_FOR_ME.md). The file is unchanged.
- Source SHA-256: `f49ce99f0558d94fb8d67a96e9d4ac767ab19d34f1bb8b788ee430b2aaa3cb35`.
- Pre-annotation manuscript SHA-256: `bf55c093983e0dd30c02cbae6f85328c058572dac65fde9d8fa6f9e721e08201`.
- Comments are visible in [`sigconf.pdf`](sigconf.pdf) and stored as `\reviewcomment[Cnnn]{...}` in [`sigconf.tex`](sigconf.tex).
- IDs are stable. Figure and section numbers below refer to the reviewed draft. LaTeX labels and nearby text locate the notes as pagination changes.
- Every item is **OPEN**. Importing feedback does not mean the requested revision has been completed. Manuscript prose, figures, tables and numerical claims are unchanged.
- PDF notes are concise transcriptions. The verbatim source below preserves exact wording, quoted passages and nested requirements.
- C036 and C051 include editor reminders to verify cohort/profiling claims when addressing them. They are not new scientific findings.
- When addressing an item, record the change, evidence or visual check, date and disposition here. Retain the original feedback. Do not silently mark a disputed or superseded item resolved.

## Feedback register

| ID | Source lines | Manuscript location | Requested revision | Status / disposition |
| --- | --- | --- | --- | --- |
| [C001](sigconf.tex#L176) | 4 | Abstract | Do not single out ring oscillators in the abstract. | OPEN |
| [C002](sigconf.tex#L178) | 5 | Abstract | Do not mention Coyote here before it has been introduced. | OPEN |
| [C003](sigconf.tex#L180) | 6 | Abstract | Do not emphasize the optimizations in the abstract. | OPEN |
| [C004](sigconf.tex#L182) | 7 | Abstract | Remove the GPU queuing mechanism from the abstract. The baseline is a comparison, not a contribution. | OPEN |
| [C005](sigconf.tex#L184) | 8 | Abstract | Do not emphasize future work in the abstract. | OPEN |
| [C006](sigconf.tex#L295) | 11 | Introduction / contributions | Clarify what "payload footprints" means. | OPEN |
| [C007](sigconf.tex#L304) | 12 | Introduction / contributions | Describe optimization using native hls4ml configurations instead of "per-layer arithmetic reuse". | OPEN |
| [C008](sigconf.tex#L313) | 13 | Introduction / contributions | Use "against a GPU-peer baseline" instead of "against GPU offloading". Do not emphasize the CPU here. | OPEN |
| [C009](sigconf.tex#L322) | 17–18 | Hostless FPGA Deployment Model | Motivate independent provisioning more clearly, including freeing CPU time for useful work. | OPEN |
| [C010](sigconf.tex#L385) | 19 | Figure 1 / hostless deployment | Explain what "shared link" means in this figure. | OPEN |
| [C011](sigconf.tex#L422) | 20–22 | Threat Model | Remove the paragraph about plaintext access, decryption, authentication and integrity. | OPEN |
| [C012](sigconf.tex#L449) | 23 | Figure 2 / threat model | Center the figure better, add detail and make it more engaging. | OPEN |
| [C013](sigconf.tex#L578) | 24 | Table 1 / defenses | Mark this table TODO and provisional, and color it red. The current comparison needs revision. | OPEN |
| [C014](sigconf.tex#L456) | 25 | Existing Defenses and Research Gap | Briefly explain what ICAP is here. | OPEN |
| [C015](sigconf.tex#L458) | 26–32 | Existing Defenses / document-wide style | Rewrite the origin/integrity and content-inspection passage naturally. Never use semicolons in paper prose, and avoid artificial binary contrasts. Apply these rules throughout. | OPEN |
| [C016](sigconf.tex#L602) | 33–35 | Existing Defenses and Research Gap | Refer to SoCs generally instead of singling out the PYNQ-Z1 platform. | OPEN |
| [C017](sigconf.tex#L629) | 38–43 | Dataset and Preprocessing | Add a dataset-generation figure covering Coyote applications and variants (ILA/no ILA), RO counts, floorplans, dataset size N, and the training path through preprocessing and horizontal/vertical flip augmentation. | OPEN |
| [C018](sigconf.tex#L676) | 47–48 | CNN Architecture | Add a model diagram showing preprocessing, CNN layers, dense output and maliciousness score. Include quantization and pruning. | OPEN |
| [C019](sigconf.tex#L745) | 49–50 | Hardware-Aware Design-Space Exploration | Present Figure 3 as a design-space exploration result and identify the plotted quality metric, rather than merely saying it summarizes the exploration. | OPEN |
| [C020](sigconf.tex#L766) | 51 | Figure 3 / model exploration | Replace the F1 plot with the corresponding ROC AUC figure and update its surrounding text. | OPEN |
| [C021](sigconf.tex#L812) | 54–57 | Hardware Generation | Add a citation for quantization-aware training at this explanation. | OPEN |
| [C022](sigconf.tex#L829) | 58–59 | Hardware Generation | Remove "HLS latency estimates are not substituted for these measurements". | OPEN |
| [C023](sigconf.tex#L852) | 60–62 | Hardware Optimization / streaming | Remove the sentence explaining that the first-pixel guard prevents padding from advancing the CNN. | OPEN |
| [C024](sigconf.tex#L843) | 63 | Hardware Optimization / Section 5.2 | Consider removing this subsection. It seems unnecessary because Section 7 already covers the optimizations. | OPEN |
| [C025](sigconf.tex#L892) | 64–69 | Proposed Coyote Integration | Make explicit that inspection runs on the same FPGA to which the bitstream will be deployed. | OPEN |
| [C026](sigconf.tex#L943) | 70–72 | Proposed Coyote Integration | Remove "The measured completion endpoint is not execution of partial reconfiguration". | OPEN |
| [C027](sigconf.tex#L957) | 76–77 | Evaluation / introduction | Call the comparison the "GPU-offloading baseline". | OPEN |
| [C028](sigconf.tex#L969) | 78–79 | Experimental Setup / clocks | Explain that higher HBM clock frequencies remain a challenge when giving the chosen clocks. | OPEN |
| [C029](sigconf.tex#L971) | 80–82 | Experimental Setup / network platform | Remove the logical-path versus PCIe-switch-layout disclaimer. Avoid low-relevance technical asides and binary contrasts. | OPEN |
| [C030](sigconf.tex#L936) | 83 | Figure 5 / Coyote integration | Fix uneven spacing in the dynamic services box. | OPEN |
| [C031](sigconf.tex#L938) | 84–86 | Figure 5 / caption | Remove the sentence about networking rather than the shell XDMA core. | OPEN |
| [C032](sigconf.tex#L973) | 87–88 | Experimental Setup / network platform | Remove "The two implementations execute in separate programmed sessions". | OPEN |
| [C033](sigconf.tex#L1009) | 90–93 | Experimental Setup / compared implementations | Explain prequeuing as a way to simplify the experiment and avoid per-bitstream CPU kernel invocation affecting the GPU baseline, giving a realistic comparison. | OPEN |
| [C034](sigconf.tex#L1011) | 95 | Document-wide / implementation labels | Remove internal OPT variant numbers throughout the paper. Use descriptive names. | OPEN |
| [C035](sigconf.tex#L1013) | 96–98 | Experimental Setup / compared implementations | Remove the sentence about one input per inference and prequeuing not increasing model batch size. | OPEN |
| [C036](sigconf.tex#L1029) | 99 | Experimental Setup / workloads | Do not emphasize "real" bitstreams. Explain the selection of eight inputs spaced across bitstream sizes, report the mean and standard deviation of dataset bitstream sizes, and frame the results around handling different inputs. Verify the selection description and statistics against the data when revising. | OPEN |
| [C037](sigconf.tex#L1001) | 100 | Figure 6 / benchmark setup | Rename "Ring" to "Ring buffer". | OPEN |
| [C038](sigconf.tex#L1039) | 102–106 | Experimental Setup / timing | Remove the passage beginning "Complete input reception and HBM storage have separate timestamps", including the overlap and sender-to-verdict clarification. | OPEN |
| [C039](sigconf.tex#L1003) | 108–110 | Figure 6 / caption | Remove "network submission uses host software, and PR enforcement is outside this benchmark". | OPEN |
| [C040](sigconf.tex#L1041) | 112–116 | Experimental Setup / timing | Simplify the latency definition and replace "primary interval" with more natural wording. | OPEN |
| [C041](sigconf.tex#L1054) | 118–124 | Experimental Setup / validation | Remove the passage from "GPU numerical tolerance is unchanged" through the additional audit, coherence-proof disclaimer and exclusion of audit timing. | OPEN |
| [C042](sigconf.tex#L1071) | 126–128 | Network Inspection versus GPU Offloading | Remove the sentence contrasting complete inspection paths with isolated CNN arithmetic on identical kernels. | OPEN |
| [C043](sigconf.tex#L1129) | 130 | Network comparison / repeatability | Remove the separate Repeatability paragraph. Fold its numbers into the bitstream-results paragraph using "between programming rounds", without "the two programming rounds". | OPEN |
| [C044](sigconf.tex#L1189) | 132–143 | Implications for Deployment / Section 6.4 | Remove this entire subsection. | OPEN |
| [C045](sigconf.tex#L1214) | 147 | Checker Optimizations / document-wide wording | Do not mention internal campaigns or specific experiment dates in the paper. | OPEN |
| [C046](sigconf.tex#L1216) | 148–150 | Checker Optimizations / Study Setup | Remove the sentence about comparing within experiments and not subtracting from the 200 MHz network measurements. | OPEN |
| [C047](sigconf.tex#L1218) | 151 | Checker Optimizations / document-wide wording | Do not use internal abbreviations such as "NET path". Use ordinary network terminology throughout. | OPEN |
| [C048](sigconf.tex#L1259) | 152–155 | Latency Optimization through Streaming | Remove the buffered-NET-control and post-reception-versus-total-CNN-time caveats from this paragraph. | OPEN |
| [C049](sigconf.tex#L1233) | 156 | Latency Optimization through Streaming | Add a figure explaining and contrasting the buffered and streaming implementations. | OPEN |
| [C050](sigconf.tex#L1273) | 159–162 | Resource Optimization / motivation | Rework this section to follow the hls4ml presentation. First show layers with high resource use and small latency contribution. Include plot 3b from the D I resource-analysis report for now, adapting or simplifying it later. | OPEN |
| [C051](sigconf.tex#L1275) | 163 | Resource Optimization / FIFO motivation | Explain the opportunity for smaller FIFOs when deployed input arrives over the network rather than at the profiling stimulus rate, including layers with high latency. Check the exact profiling assumptions against the recorded evidence when drafting. | OPEN |
| [C052](sigconf.tex#L1277) | 164 | Resource Optimization / results | After explaining the per-layer resource and FIFO opportunities, present the optimizations and their results in that order. | OPEN |
| [C053](sigconf.tex#L238) | 167–168 | Document-wide writing guidance | Retain this feedback as future writing guidance. Avoid one-off, low-relevance technical clarifications, especially artificial binary contrasts. Keep the requested removals as examples in the review log. | OPEN |

## Standing guidance for future revisions

- No semicolons in manuscript prose. Use natural sentences rather than artificial binary contrasts.
- Keep the abstract focused on the contribution and results. Avoid unexplained platform names, baseline implementation detail and emphasis on future work.
- Use descriptive implementation names. Keep OPT IDs, campaign names and experiment dates in internal evidence records.
- Explain unfamiliar terms briefly and make the motivation explicit. Introduce the input-selection method instead of repeatedly emphasizing that inputs are real.
- Remove low-relevance technical asides. Preserve necessary measurement definitions and limitations in concise, relevant prose without making unsupported claims.
- Use the removal requests as a regression checklist. Examples include the HLS-estimate disclaimer (C022), PCIe-switch-layout disclaimer (C029), XDMA contrast (C031), batch-size clarification (C035), coherence-proof aside (C041), and cross-campaign subtraction caveat (C046).

## Import verification — 2026-11-16

- Rebuilt `sigconf.pdf` successfully with Tectonic.
- Verified all 53 unique IDs appear in the LaTeX source, rendered PDF text and register.
- Verified that removing the imported comments reproduces the pre-import manuscript content, allowing only whitespace differences.
- Verified the original feedback snapshot and source hash match the unchanged Markdown file.
- Visually checked the abstract, the annotated defenses table and the optimization section. Notes wrap within the page and remain readable.
- Existing small overfull-box warnings in the defenses table remain. No figure assets or scientific content were edited.

## Original feedback — verbatim snapshot

The following is the complete source as imported on 2026-11-16, including original spelling and quoted text.

````markdown
High-Level Feedback (getting to that 80%):

### Abstract
- We don't want to single=-out just ring-scillators
- We can't mention Coyote in the abstract, since it's not introduced
- We shouldn't emphasize the optimization
- We shouldn't mention the baseline mechanism for queuing, the baseline is not a contribution and is just a comparuson
- We shouldn't emphaszie future work in the abstract

### Introductioon
- What do we mean by "payload footprints", let's try to make this clearer
- instead of "per-layer arithmetic reuse" let's say we optimize our design by using hls4ml's native configurations
- Against "GPU offloading" -> "Against a GPU-peer baseline" - we shouldn't emphasize the CPU.


### Background
- "Decoupling FPGA workers from CPU servers allows accelerator capacity to be
provisioned independently" -> we should motivate this more, i.e. we increase CPU time in things that are useful as well
- What is "shared link" in figure 1? 
- Inspection requires access to the plaintext configuration bytes. If deployment uses encryption, a
trusted component must expose the decrypted bytes to the checker. Authentication and integrity
checks remain separate requirements; an authenticated tenant can still submit a malicious circuit. -> remove this
- Please let's make Fig 2 more centered, a bit more detailed, and more engaging
- We need to mark Table 1 as TODO and provisional: let's make it color red. I'm not happy with it
- Let's please quicjly clarify what ICAP is in 2.3
- > These checks establish origin and integrity; they do not analyze the configured circuit for mali-
cious structures or behavior. The design trusts a configuration authenticated as coming from its
distributor. Our threat model additionally considers a malicious submitting tenant. Content-based
inspection therefore complements secure delivery rather than replacing it.
  - A few comments and rules that we need to start using: 
    - NEVER use semi-colons
    - Stop using this AI-like binary contrast, make it more natural
- > YNQ-
Z1 platform without external computation [26]. 
   - Let's not single out PYNQ-Z1, let's just mention SoCs

### Dataset and Preprocessing
- We are missing some figures for the dataset and preprocessing part. Let's please create a figure where we show our dataset generation flow:
  - Different Coyote applications and variants (e.g. ILA vs no ILA)
  - Different amounts of ring oscillators
  - Different floorplans
  - Size N of dataset
  - For training: preprocessing + augmentation (vertical and horizontal flipping)


### ML-Based Bitstream Inspecction
- Let's please add a figure detailing the architecture of our ML: preprocessing +  the CNN layers (in the usual style that is done in these papers) + dense output + malicious score. 
  - We should also mention the quantization and pruning in the figure
- > igure 3 summarizes the software exploration. 
  - This is an understatement: mention that this is one of our results for the exploration - and we show F1. 
  - Also, let's replace this F1 plot with the corresponding AUC-ROC figure

### On-FPGA Checker
- > The final models use quantization-aware training, so the weight and
activation precision used during training already reflects the quantized representation targeted by
the generated hardware.
  - Let's try to cite QAT here
> ; HLS latency estimates are not substituted for these measurements.
  - Remove this
>  The first-pixel launch guard
also prevents padding logic from advancing the CNN before a new frame starts.
  - Remove this
- Let's please adda  note on 5.2 that's visible in the PDF: I think it is unnecessary, since we have section 7 as well
- > We propose placing the checker in
this trusted deployment path on a standalone, network-attached FPGA, as shown in Figure 5. A
remote client submits a partial bitstream through Coyote’s networking interface. The implemented
checker receives network input and produces a verdict in FPGA logic. An enforcing admission
controller is the remaining step toward this standalone deployment.
  - We should mention that this is the same FPGA that we are deploying to
- > The measured
completion endpoint is not execution of partial reconfiguration
  - Remove this


### Evaluation
- > and GPU offloading 
  - Let's just say the "GPU-offloading baseline"
- >  The network clock is 250 MHz, the application clock is 200 MHz and the HBM clock is 350 MHz.
  - We should mention that this is because using HBM at higher clock frequencies remains a challenge
- > The diagram represents logical data paths, not an asserted
PCIe-switch layout.
  - remove this, stop it with the obvious technical statements that aren't relevant to the paper, and stop it with the binary contrast
- Figure 5: the spacing is a bit uneven in the dynamic services box, let's please fix it
- > Submission uses networking rather than the
shell’s XDMA core
  - Remove this
- > The two implementations execute in separate programmed sessions.
  - Remove this

- >  Before measurement, the host prepares a finite batch of complete GPU sequences. Each
sequence waits for FPGA readiness, executes preprocessing and inference, and publishes the result
in a GPU mailbox.
  - We should mention that this was to simplify the set-up of the experiment, that the idea is to not contaminate the baseline by having the CPU have to invoke the GPU kernel for every bitstream, and that this way we can get realistic results

- Please, throughout the doc, do not mention specific OPT_XX numbers
- > Each inference processes one input; prequeuing multiple
sequences does not increase the model batch size.
  - Remove this
- For our "real bitstreams" we should not emphasize that they are "real" - that is obvious. We should first state how we derived them: we took 8 bitstreams that were equally spaced out in terms of their size (we should also mention the mean and std of our bitstream sizes to give an idea of where the bitstreams usually are) and then we state the results across these sizes. The idea is to share how our pipeline can handle different types of bitstreams and how these compare
- Fig 6: Instead of Ring, let's say Ring buffer

- . Complete input reception
and HBM storage have separate timestamps. They can overlap inspection and are not added to
the verdict interval. This is an application network-to-verdict measurement, not sender-to-verdict
latency.
  -Remove this 

- > network submission
uses host software, and PR enforcement is outside this benchmark
  - Remove this 

- The primary interval begins at the first accepted application payload inside the FPGA and ends
when the verdict is available there. It includes network reception after that first event, prepro-
cessing, inference and, for the GPU, P2P forwarding and result retrieval. Sender preparation, file
access, GPU compilation, warmup and queue preparation are excluded. 
  - Please simplify this wording, also use something other than "primary interval" 

GPU numerical tolerance is un-
changed from the accepted runtime. All four sessions passed beginning validation, collection and
cleanup. An additional 32-case audit varied input data, buffer reuse, request sizes and submission
delays; exact acquired GPU bytes and result publication checks passed. These checks support the
measured configuration. They do not assert a universal PCIe/external-DMA coherence proof, and
instrumented audit timing is excluded from the latency results
  - remove this

- This compares complete inspection
paths with different numerical implementations, not isolated CNN arithmetic on identical kernels.
 - remvoe this

- Remove the repeatability paragraph and fold in the numbers (without mentioning "the two programming rounds" and just mention "between programming rounds") with the "Real bitstreams" paragraph

- 6.4 Implications for Deployment
The network implementation stages the full bitstream while inspecting it, so reception, storage
and checking do not form three serial delays. In the measured calls, HBM storage completed by
verdict availability. A deployment controller could therefore use this endpoint to decide whether
the staged input is eligible for PR. We have not implemented that enforcing controller or measured
the subsequent reconfiguration operation.
We do not add the complete network-to-verdict interval to a published invocation time: doing so
can count input delivery twice and ignores the measured overlap. Likewise, the interval after recep-
tion is a remaining wait, not the total work of the checker. Establishing incremental deployment
overhead requires a matched end-to-end deployment baseline with the same network, storage and
PR path
   - remove this


### Checker Optimizations: Straeming + Latency
- NEVER mention "the X campaign" or any specific dates
- Remove this
  - We compare changes within each experiment; we do not subtract its latencies from the 200 MHz net-
work measurements
- NEVER mention "NET" path etc, these are acronyms that aren't used elsewhere in the paper really
- > , but the ablation does not assign a
numerical streaming speedup to the NET path without a buffered NET control. A short interval
after reception is also not the CNN’s total execution time.
  - Remove this
- Let's please create a figure where we explain and contrast the buffering + streaming implementation 


### Checker Optimizations: Resources
This section needs to be overhauled. We need to present it more like in the hls4ml presentation:
  1. We realize through our plots (which we also show) e.g. in the report in Coyote/ml_deep_bitstream_inspection/hls4ml/optimize/reports/optimizations/D_I_resource_analysis_and_optimization_proposals.pdf that some layers we have lots of resources but contribute very very little to the overall latency
    - Let's show plot 3b for now in the paper, we can adapt it or simplify it later
  2. We also realize that some layers, even if they contribtue a lot to the latency, we don't need as large FIFO bufffers, as the simulations assume the data is arriving at line rate through the FPGA, but it's actually arriving over the network
  3. We then perform the optimizations and show the resutls


### Additional Notes
- Let's use this feedback as future guides for our paper writing. In particular, for all of the statements where I've said "remove this" - it's because you had a one-off clarification sentence about a low-relevance technical detail that usually also had binary contrast. Let's stop doing this - and let's also store these as examples for future references on what not to do
````
