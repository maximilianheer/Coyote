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