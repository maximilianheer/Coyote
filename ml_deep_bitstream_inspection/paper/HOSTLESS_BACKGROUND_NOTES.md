# Hostless background editorial notes — 2026-11-15

## Internal architectural reference

- **fRAC is our primary conceptual FPGA deployment model.** This is an internal
  editorial choice, not a claim to insert explicitly into the paper.
- We implement on Coyote; we have not integrated the checker into fRAC or Strega.
- Use fRAC for network-facing workers, remote orchestration and reconfigurable
  accelerator slots. Its complete-request buffering concerns service invocations;
  it does not imply our incoming deployment inspection must wait for full reception.
- Strega motivates direct hardware service invocation. Do not attribute completed
  remote PR integration to it; its paper describes provisioning/warmup and discusses
  Coyote PR integration as future work.
- cloudFPGA provides concrete management/configuration precedent. Its existing
  request validity, CRC and privileged-shell protection must be acknowledged.
- Hostless does not mean the absence of remote control software, management cores,
  setup CPUs or a network sender. Our experiment measures the network-to-verdict
  path, not an implemented complete hostless deployment stack.
- Admission must bind the inspected bytes to the exact staged configuration and
  wait for complete input and platform checks. PR enforcement is still proposed.
- The checker requires plaintext bytes. Integrating decryption/authentication is
  a separate deployment concern, not an implemented feature of the NET experiment.

## Added to the manuscript

- Hostless FPGA Deployment Model subsection before Threat Model.
- fRAC, Strega and cloudFPGA citations; two-panel editable architecture figure.
- Secure Remote Reconfiguration discussion in Existing Defenses and Research Gap.
- Four bibliography entries. Secure Remote Reconfiguration uses the 2015 TRETS
  issue, not the placeholder 2013 TECS metadata in the author manuscript.
- Prior manuscript, bibliography, compiled PDF and figure index preserved under
  `archive/2026-11-15_before_hostless_background_163848/`.

Source checks: fRAC §§2.2–2.3, 3.7, 4; Strega §§3.3, 5; cloudFPGA §§III–IV;
Vliegen et al. §5.2.2. The latter explicitly verifies per-chunk and whole-bitstream
MACs before ICAP and trusts the authenticated distributor. It checks bytes
cryptographically, but does not analyze circuit content for malicious behavior.

## Additional sentences proposed, not yet inserted

Prioritize Lynx to position the GPU comparison. Mantle is useful for deployment
management; F3 and FiC are optional contrasts if space permits. BALBOA has now
been incorporated as an enabling component of the deployment model instead.

### RoCE BALBOA — incorporated as deployment infrastructure

- User-approved framing: BALBOA supplies Coyote's hardware RoCE path, enabling
  direct network input to programmable inspection logic and demonstrating the
  FPGA's ability to combine communication, storage and computation.
- Added to Hostless FPGA Deployment Model and Proposed Coyote Integration,
  citing Coyote v2 and the published OSDI 2026 BALBOA paper (`heer2026balboa`).
- BALBOA enables the data path; it does not supply the complete hostless
  orchestration/admission/PR controller. Do not equate it with our checker or
  describe its packet inspection as malicious-configuration detection.
- Sources: Coyote v2 networking service description and
  [published BALBOA paper](https://www.usenix.org/system/files/osdi26-heer.pdf).

### Lynx — GPU execution methodology

> Lynx demonstrates SmartNIC-driven request handling through accelerator-resident
> queues after CPU initialization. Our GPU comparison similarly avoids per-request
> CPU dispatch during measurement, using a finite prequeued batch rather than an
> indefinitely running accelerator service.

Source: [ASPLOS 2020 paper](https://networks.cs.northwestern.edu/CS497-s24/papers/asplos20-lynx.pdf), §§4–5.
Its GPU visibility workaround was disabled in its evaluation; do not cite Lynx
as proof of our implementation's ordering or visibility guarantees.

### Mantle — deployment-model background

> Mantle separates static platform services, adaptable infrastructure, and
> application logic to support function deployment on disaggregated FPGAs.
> Such architectures provide a natural setting for inspection within the trusted
> configuration path.

Source: [IEEE CLOUD 2021 paper](https://0xcaffee.blog/posts/attachments/CLOUD2021.pdf).
The proposed inspection placement is our interpretation, not Mantle's contribution.

### F3 — contrast with host-managed FPGA FaaS

> F3 integrates FPGA acceleration into a software-managed FaaS framework using
> function virtual machines and a host-side FPGA manager. Our deployment model
> instead places the inspection data path at the network-attached FPGA while
> retaining remote software orchestration.

Source: [HPDC 2025 paper](https://dse.in.tum.de/wp-content/uploads/2025/06/F3-HPDC-2025.pdf).
The existing bibliography key is `mainas2025f3`; it is not yet cited in the text.

### FiC — lightweight node-management alternative

> FiC demonstrates remote partial reconfiguration with a Raspberry Pi providing
> management services at each FPGA node. This illustrates that lightweight local
> control can coexist with FPGA execution without requiring a full server CPU
> to relay the inspection data path.

Source: [IEICE 2021 paper](https://www.jstage.jst.go.jp/article/transinf/E104.D/8/E104.D_2020EDP7165/_pdf).
The second sentence describes the architectural alternative, not evidence that
FiC implements our inspection path or uses RoCE.

## Verification

- Rebuilt `sigconf.pdf` with cached Tectonic resources: 19 pages.
- No undefined citations or references in the final TeX log.
- The existing defense-table overfull boxes remain unchanged (7.19, 1.93 and 1.92 pt).
- Inspected both diagram previews and their rendered manuscript page.
- Checked all 61 editable shapes remain within their slide canvases.
- Confirmed manuscript changes are confined to Background, Threat Model, and Related Work; evaluation text and measured data are unchanged.
