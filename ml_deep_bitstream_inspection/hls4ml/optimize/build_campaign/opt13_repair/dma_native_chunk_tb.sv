`timescale 1ns/1ps
// Wiring harness uses real generated Coyote types and interfaces. HLS port
// stubs only check integration; pixel semantics are checked by C-simulation.
module top_elaboration;
    import lynxTypes::*;
    logic aclk = 0, aresetn = 0;
    AXI4L axi_ctrl();
    AXI4SR axis_host_recv[2]();
    AXI4SR axis_host_send[2]();
    AXI4SR axis_card_recv[1]();
    AXI4SR axis_card_send[1]();
    AXI4SR axis_rreq_recv[1]();
    AXI4SR axis_rreq_send[1]();
    AXI4SR axis_rrsp_recv[1]();
    AXI4SR axis_rrsp_send[1]();
    metaIntf #(.STYPE(req_t)) sq_rd(.*), sq_wr(.*), rq_rd(.*), rq_wr(.*);
    metaIntf #(.STYPE(ack_t)) cq_rd(.*), cq_wr(.*);
    metaIntf #(.STYPE(irq_not_t)) notify(.*);
    `include "vfpga_top.svh"

    always #2.5 aclk = !aclk;
    // External transaction scoreboard: acknowledgements can only follow an
    // accepted descriptor and all of its independently checked payload bytes.
    // A simple addressed GPU/HBM memory model supplements stream checks.
    // Memory starts with poison, addresses are reused across frames, and
    // successful publication requires bytes written by accepted descriptors.
    logic [7:0] gpu_memory [1048704];
    logic [7:0] hbm_memory [1048704];
    integer gpu_address [4096], card_address [4096];
    integer gpu_payload_descriptor = 0, card_payload_descriptor = 0;
    integer gpu_payload_offset = 0, card_payload_offset = 0;
    integer frame_start_cycle = 0, checked_images = 0;
    logic image_checked = 0;
    logic inject_drop = 0;
    integer cycle = 0, frame_number = 0, length_bytes = 0, window_size = 1;
    integer mode = 0, net_bytes = 0, net_requested = 0;
    integer host_bytes = 0, card_bytes = 0, gpu_desc_bytes = 0, card_desc_bytes = 0;
    integer gpu_count = 0, card_count = 0, gpu_acked = 0, card_acked = 0;
    integer gpu_end [4096], card_end [4096];
    integer gpu_due [4096], card_due [4096];
    integer poll_requests_seen = 0, frames_passed = 0;
    integer poll_start_cycle = 0;
    logic transmit = 0, checking = 0, poll_pending = 0;
    logic poll_data_sent = 0, poll_ack_sent = 0;
    logic [511:0] poll_response;
    logic stalled_descriptor = 0;
    req_t held_descriptor;
    logic [63:0] HBM_BASE = 64'h200000;
    logic [63:0] GPU_BASE = 64'h10000000;
    localparam logic [63:0] READY_ADDRESS = 64'h30000000;
    localparam logic [63:0] RESULT_ADDRESS = 64'h30000040;

    function automatic logic [7:0] pattern(input integer offset);
        case (frame_number % 4)
            0: return 8'h00;
            1: return 8'hff;
            2: return 8'(offset);
            default: return 8'((offset * 17) ^ (offset >> 8) ^ (frame_number * 43));
        endcase
    endfunction

    function automatic integer minimum(input integer a, input integer b);
        return a < b ? a : b;
    endfunction

    task automatic check_word(input logic [511:0] data, input logic [63:0] keep,
                              input integer offset);
        integer n;
        n = minimum(64, length_bytes - offset);
        if (n <= 0 || keep !== (n == 64 ? ~64'b0 : (64'b1 << n) - 1))
            $fatal(1, "Invalid or excess payload frame=%0d offset=%0d keep=%h", frame_number, offset, keep);
        for (integer i = 0; i < n; i++) begin
            if (data[i * 8 +: 8] !== pattern(offset + i))
                $fatal(1, "Stale/corrupt payload frame=%0d offset=%0d", frame_number, offset + i);
        end
    endtask

    task automatic verify_images;
        for (integer i = 0; i < length_bytes; i++) begin
            if (gpu_memory[i + 64] !== pattern(i))
                $fatal(1, "GPU memory mismatch frame=%0d byte=%0d actual=%h expected=%h",
                       frame_number, i, gpu_memory[i + 64], pattern(i));
            if (hbm_memory[i] !== pattern(i))
                $fatal(1, "HBM memory mismatch frame=%0d byte=%0d", frame_number, i);
        end
        for (integer i = 0; i < 64; i++) begin
            if (gpu_memory[i] !== 8'ha5 || gpu_memory[length_bytes + 64 + i] !== 8'h5a ||
                hbm_memory[length_bytes + i] !== 8'h5a)
                $fatal(1, "Memory guard overwritten");
        end
        image_checked = 1;
        checked_images = checked_images + 1;
    endtask

    always @(posedge aclk) begin
        cycle = cycle + 1;
        if (aresetn && checking) begin
            if (start_frame && ((rq_wr.valid && rq_wr.ready) ||
                (gpu_request_valid && gpu_request_ready) ||
                (axis_rrsp_recv[0].tvalid && axis_rrsp_recv[0].tready)))
                $fatal(1, "Transaction escaped frame initialization");
            if (stalled_descriptor && (!sq_wr.valid || sq_wr.data !== held_descriptor))
                $fatal(1, "Descriptor changed while stalled");
            stalled_descriptor = sq_wr.valid && !sq_wr.ready;
            held_descriptor = sq_wr.data;
            if (rq_wr.valid && rq_wr.ready)
                net_requested = net_requested + rq_wr.data.len;
            if (axis_rrsp_recv[0].tvalid && axis_rrsp_recv[0].tready)
                net_bytes = net_bytes + minimum(64, length_bytes - net_bytes);
            if (sq_wr.valid && sq_wr.ready) begin
                if (sq_wr.data.pid != 2 || sq_wr.data.dest != 0 ||
                    sq_wr.data.host || !sq_wr.data.last || sq_wr.data.opcode != LOCAL_WRITE)
                    $fatal(1, "Bad write descriptor metadata");
                if (sq_wr.data.strm == STRM_HOST) begin
                    if (gpu_desc_bytes >= length_bytes ||
                        sq_wr.data.vaddr != GPU_BASE + 64 + gpu_desc_bytes ||
                        sq_wr.data.len != minimum(65536, length_bytes - gpu_desc_bytes))
                        $fatal(1, "Duplicated or incorrect GPU descriptor");
                    gpu_desc_bytes = gpu_desc_bytes + sq_wr.data.len;
                    gpu_address[gpu_count] = int'(sq_wr.data.vaddr - GPU_BASE);
                    gpu_end[gpu_count] = gpu_desc_bytes;
                    gpu_due[gpu_count] = cycle + 13 + mode * 17;
                    gpu_count = gpu_count + 1;
                    if (gpu_count - gpu_acked > window_size)
                        $fatal(1, "External outstanding window exceeded");
                end else if (sq_wr.data.strm == STRM_CARD) begin
                    if (card_desc_bytes >= length_bytes ||
                        sq_wr.data.vaddr != HBM_BASE + card_desc_bytes ||
                        sq_wr.data.len != minimum(65536, length_bytes - card_desc_bytes))
                        $fatal(1, "Duplicated or incorrect HBM descriptor");
                    card_desc_bytes = card_desc_bytes + sq_wr.data.len;
                    card_address[card_count] = int'(sq_wr.data.vaddr - HBM_BASE);
                    card_end[card_count] = card_desc_bytes;
                    card_due[card_count] = cycle + 9 + mode * 11;
                    card_count = card_count + 1;
                end else $fatal(1, "Unexpected descriptor stream");
            end
            if (axis_host_send[0].tvalid && axis_host_send[0].tready) begin
                check_word(axis_host_send[0].tdata, axis_host_send[0].tkeep, host_bytes);
                if (axis_host_send[0].tlast !== ((host_bytes + 64) % 65536 == 0 || host_bytes + 64 >= length_bytes))
                    $fatal(1, "Incorrect GPU chunk boundary");
                if (gpu_payload_descriptor >= gpu_count)
                    $fatal(1, "GPU data consumed without an accepted descriptor");
                for (integer i = 0; i < 64; i++) begin
                    if (axis_host_send[0].tkeep[i] && !(inject_drop && host_bytes == 0))
                        gpu_memory[gpu_address[gpu_payload_descriptor] + gpu_payload_offset + i] =
                            axis_host_send[0].tdata[i * 8 +: 8];
                end
                gpu_payload_offset = gpu_payload_offset + minimum(64, length_bytes - host_bytes);
                host_bytes = host_bytes + minimum(64, length_bytes - host_bytes);
                if (host_bytes == gpu_end[gpu_payload_descriptor]) begin
                    gpu_payload_descriptor = gpu_payload_descriptor + 1;
                    gpu_payload_offset = 0;
                end
            end
            if (axis_card_send[0].tvalid && axis_card_send[0].tready) begin
                check_word(axis_card_send[0].tdata, axis_card_send[0].tkeep, card_bytes);
                if (axis_card_send[0].tlast !== ((card_bytes + 64) % 65536 == 0 || card_bytes + 64 >= length_bytes))
                    $fatal(1, "Incorrect HBM packet boundary");
                if (card_payload_descriptor >= card_count)
                    $fatal(1, "HBM data consumed without an accepted descriptor");
                for (integer i = 0; i < 64; i++) begin
                    if (axis_card_send[0].tkeep[i])
                        hbm_memory[card_address[card_payload_descriptor] + card_payload_offset + i] =
                            axis_card_send[0].tdata[i * 8 +: 8];
                end
                card_payload_offset = card_payload_offset + minimum(64, length_bytes - card_bytes);
                card_bytes = card_bytes + minimum(64, length_bytes - card_bytes);
                if (card_bytes == card_end[card_payload_descriptor]) begin
                    card_payload_descriptor = card_payload_descriptor + 1;
                    card_payload_offset = 0;
                end
            end
            if (cq_wr.valid && cq_wr.ready) begin
                if (cq_wr.data.strm == STRM_HOST) gpu_acked = gpu_acked + 1;
                else card_acked = card_acked + 1;
            end
            if (sq_rd.valid && sq_rd.ready) begin
                if (poll_pending || gpu_acked != gpu_count || card_acked != card_count ||
                    host_bytes != length_bytes || card_bytes != length_bytes ||
                    gpu_desc_bytes != length_bytes || card_desc_bytes != length_bytes)
                    $fatal(1, "Mailbox read before actual transport drain");
                if (sq_rd.data.len != 64 || sq_rd.data.pid != 2 || sq_rd.data.dest != 1 ||
                    sq_rd.data.strm != STRM_HOST || sq_rd.data.host || !sq_rd.data.last)
                    $fatal(1, "Bad mailbox descriptor");
                if (!image_checked) verify_images();
                poll_response = '0;
                if (sq_rd.data.vaddr == READY_ADDRESS) begin
                    // First ready read deliberately sees a stale trial.
                    if (poll_requests_seen != 0 && cycle > poll_start_cycle + 1) begin
                        poll_response[31:0] = frame_number;
                        poll_response[63:32] = ~32'(frame_number);
                    end
                end else if (sq_rd.data.vaddr == RESULT_ADDRESS) begin
                    if (poll_requests_seen < 2) $fatal(1, "Result read before current trial");
                    poll_response[31:0] = 32'h3f400000;
                    poll_response[63:32] = 32'h43565234;
                    poll_response[127:64] = 64'(frame_number);
                end else $fatal(1, "Unexpected mailbox address");
                poll_requests_seen = poll_requests_seen + 1;
                poll_pending = 1;
                poll_data_sent = 0;
                poll_ack_sent = 0;
                poll_start_cycle = cycle;
            end
            if (axis_host_recv[1].tvalid && axis_host_recv[1].tready) poll_data_sent = 1;
            if (cq_rd.valid && cq_rd.ready) poll_ack_sent = 1;
            if (poll_pending && poll_data_sent && poll_ack_sent) poll_pending = 0;
            if (result_valid && (!image_checked || result_bits != 32'h3f400000 ||
                                poll_result_trial != 64'(frame_number)))
                $fatal(1, "Verdict preceded verified GPU data or has wrong trial/score");
        end
    end

    // Drive only on the falling edge; monitors sample actual interface fires.
    always @(negedge aclk) begin
        if (aresetn && checking) begin
            sq_wr.ready = mode == 0 || (cycle % 23 >= 9);
            sq_rd.ready = mode == 0 || (cycle % 11 >= 4);
            axis_host_send[0].tready = gpu_payload_descriptor < gpu_count &&
                cycle >= gpu_due[gpu_payload_descriptor] &&
                (mode == 0 || (cycle % 19 >= 12)) &&
                (mode != 2 || cycle - frame_start_cycle > 5000);
            axis_card_send[0].tready = card_payload_descriptor < card_count &&
                cycle >= card_due[card_payload_descriptor] && (mode == 0 || (cycle % 17 >= 8));
            rq_wr.valid = transmit && net_requested < length_bytes &&
                net_requested < ((minimum(host_bytes, card_bytes) >> 16) + window_size) * 65536;
            rq_wr.data = '0;
            rq_wr.data.opcode = LOCAL_WRITE;
            rq_wr.data.pid = 2;
            rq_wr.data.strm = STRM_CARD;
            rq_wr.data.vaddr = VADDR_BITS'(HBM_BASE + net_requested);
            rq_wr.data.len = LEN_BITS'(minimum(65536, length_bytes - net_requested));
            rq_wr.data.last = 1;
            axis_rrsp_recv[0].tvalid = transmit && net_bytes < length_bytes &&
                net_bytes < ((minimum(host_bytes, card_bytes) >> 16) + window_size) * 65536;
            for (integer i = 0; i < 64; i++)
                axis_rrsp_recv[0].tdata[i * 8 +: 8] = pattern(net_bytes + i);
            axis_rrsp_recv[0].tkeep = length_bytes - net_bytes >= 64 ? ~64'b0 :
                                     (64'b1 << (length_bytes - net_bytes)) - 1;
            axis_rrsp_recv[0].tlast = (net_bytes + 64) % 65536 == 0 || net_bytes + 64 >= length_bytes;
            cq_wr.valid = 0;
            cq_wr.data = '0;
            cq_wr.data.pid = 2;
            if (gpu_acked < gpu_count && host_bytes >= gpu_end[gpu_acked] &&
                cycle >= gpu_due[gpu_acked] && cycle % 5 == 0) begin
                cq_wr.valid = 1;
                cq_wr.data.strm = STRM_HOST;
            end else if (card_acked < card_count && card_bytes >= card_end[card_acked] &&
                         cycle >= card_due[card_acked] && cycle % 3 == 0) begin
                cq_wr.valid = 1;
                cq_wr.data.strm = STRM_CARD;
            end
            axis_host_recv[1].tvalid = poll_pending && !poll_data_sent &&
                cycle >= poll_start_cycle + (mode == 1 ? 11 : 3);
            axis_host_recv[1].tdata = poll_response;
            axis_host_recv[1].tkeep = '1;
            axis_host_recv[1].tlast = 1;
            axis_host_recv[1].tid = 2;
            cq_rd.valid = poll_pending && !poll_ack_sent &&
                cycle >= poll_start_cycle + (mode == 1 ? 3 : 11);
            cq_rd.data = '0;
            cq_rd.data.strm = STRM_HOST;
            cq_rd.data.dest = 1;
            cq_rd.data.pid = 2;
        end
    end

    task automatic write_register(input integer index, input logic [63:0] data);
        @(negedge aclk);
        axi_ctrl.awaddr = 64'(index * 8);
        axi_ctrl.awvalid = 1;
        @(negedge aclk);
        axi_ctrl.awvalid = 0;
        repeat (2) @(negedge aclk);
        axi_ctrl.wdata = data;
        axi_ctrl.wstrb = '1;
        axi_ctrl.wvalid = 1;
        @(negedge aclk);
        axi_ctrl.wvalid = 0;
        repeat (3) @(negedge aclk);
    endtask

    task automatic run_frame(input integer bytes_in, input integer window_in, input integer stalls);
        integer deadline;
        @(negedge aclk);
        #1;
        checking = 0;
        transmit = 0;
        frame_number = frame_number + 1;
        // Native pointers can be high 48-bit VAs and need not begin at a
        // hugepage boundary. Exercise descriptors spanning those boundaries.
        case (frame_number % 3)
            0: begin HBM_BASE = 64'h00007c1200200000; GPU_BASE = 64'h00007d34003fffc0; end
            1: begin HBM_BASE = 64'h00007c1200400000; GPU_BASE = 64'h00007d34005ff000; end
            2: begin HBM_BASE = 64'h00007c1200600000; GPU_BASE = 64'h00007d3400600040; end
        endcase
        length_bytes = bytes_in;
        gpu_payload_descriptor = 0;
        card_payload_descriptor = 0;
        gpu_payload_offset = 0;
        card_payload_offset = 0;
        frame_start_cycle = cycle;
        image_checked = 0;
        for (integer i = 0; i < length_bytes + 128; i++) begin
            gpu_memory[i] = 8'h5a;
            hbm_memory[i] = 8'h5a;
        end
        for (integer i = 0; i < 64; i++) gpu_memory[i] = 8'ha5;
        // Reproduce the observed zero-filled GPU destination for all-255 input.
        if (frame_number % 4 == 1)
            for (integer i = 0; i < length_bytes; i++) gpu_memory[i + 64] = 0;
        window_size = window_in;
        mode = stalls;
        net_bytes = 0;
        net_requested = 0;
        host_bytes = 0;
        card_bytes = 0;
        gpu_desc_bytes = 0;
        card_desc_bytes = 0;
        gpu_count = 0;
        card_count = 0;
        gpu_acked = 0;
        card_acked = 0;
        poll_requests_seen = 0;
        poll_pending = 0;
        stalled_descriptor = 0;
        write_register(1, bytes_in);
        write_register(2, frame_number);
        write_register(3, 2);
        write_register(8, HBM_BASE);
        write_register(9, GPU_BASE);
        write_register(10, READY_ADDRESS);
        write_register(11, RESULT_ADDRESS);
        write_register(13, 3);
        write_register(15, window_in);
        #1;
        checking = 1;
        transmit = 1;
        // Requests and payload are present before arm to stress the boundary.
        write_register(0, 1);
        deadline = cycle + 200000;
        while (busy && cycle < deadline) begin
            @(negedge aclk);
            #1;
            if (control.failed) $fatal(1, "Control rejected frame %0d", frame_number);
        end
        if (cycle >= deadline || !control.done) $fatal(1, "Frame did not complete");
        if (gpu_count != (length_bytes + 65535) / 65536 ||
            card_count != (length_bytes + 65535) / 65536 || gpu_acked != gpu_count ||
            card_acked != card_count || gpu_requests != gpu_count || gpu_completions != gpu_acked ||
            hbm_requests != card_count || hbm_completions != card_acked ||
            gpu_posted_bytes != length_bytes || received_bytes != length_bytes ||
            requested_bytes != length_bytes || host_bytes != length_bytes || card_bytes != length_bytes ||
            poll_pending || poll_active || arb_valid || store_valid || inspect_valid || !engine_ready)
            $fatal(1, "Drain/accounting mismatch in frame %0d", frame_number);
        repeat (25) begin
            @(negedge aclk);
            #1;
            if (sq_wr.valid || sq_rd.valid || axis_host_send[0].tvalid || axis_card_send[0].tvalid)
                $fatal(1, "Stale transaction survived successful drain");
        end
        frames_passed = frames_passed + 1;
        $display("FRAME_PASS id=%0d bytes=%0d window=%0d mode=%0d gpu=%0d hbm=%0d", frame_number,
                 bytes_in, window_in, stalls, gpu_count, card_count);
    endtask

    initial begin
        axi_ctrl.awaddr = 0;
        axi_ctrl.awvalid = 0;
        axi_ctrl.wvalid = 0;
        axi_ctrl.wdata = 0;
        axi_ctrl.wstrb = 0;
        axi_ctrl.bready = 1;
        axi_ctrl.araddr = 0;
        axi_ctrl.arvalid = 0;
        axi_ctrl.rready = 1;
        rq_wr.valid = 0;
        rq_wr.data = '0;
        rq_rd.valid = 0;
        rq_rd.data = '0;
        cq_wr.valid = 0;
        cq_wr.data = '0;
        cq_rd.valid = 0;
        cq_rd.data = '0;
        notify.ready = 1;
        sq_wr.ready = 1;
        sq_rd.ready = 1;
        axis_rrsp_recv[0].tvalid = 0;
        axis_rrsp_recv[0].tdata = 0;
        axis_rrsp_recv[0].tkeep = 0;
        axis_rrsp_recv[0].tlast = 0;
        axis_host_recv[1].tvalid = 0;
        axis_host_recv[1].tdata = 0;
        axis_host_recv[1].tkeep = 0;
        axis_host_recv[1].tlast = 0;
        axis_host_recv[1].tid = 0;
        axis_host_send[0].tready = 1;
        axis_card_send[0].tready = 1;
        repeat (5) @(negedge aclk);
        aresetn = 1;
        inject_drop = $test$plusargs("DROP_GPU_WORD");
        for (integer z = 0; z < 20; z++) run_frame(0, 1, 0);
        run_frame(64, 1, 0);
        for (integer w = 1; w <= 4; w = w + 3) begin
            for (integer m = 0; m < 3; m++) begin
                run_frame(0, w, m);
                run_frame(64, w, m);
                run_frame(64, w, m);
                run_frame(128, w, m);
                run_frame(65532, w, m);
                run_frame(65536, w, m);
                run_frame(65540, w, m);
                run_frame(131072, w, m);
                run_frame(262144, w, m);
                run_frame(1048576, w, m);
                run_frame(0, w, m);
                run_frame(64, w, m);
                checking = 0;
                transmit = 0;
                aresetn = 0;
                repeat (5) @(negedge aclk);
                aresetn = 1;
            end
        end
        $display("PASS native-chunk DMA memory regression frames=%0d images=%0d", frames_passed, checked_images);
        $finish;
    end
    initial begin
        #20000000;
        $fatal(1, "Watchdog");
    end
endmodule

module ila_benchmark_keepalive(input logic clk, input logic [0:0] probe0);
endmodule
