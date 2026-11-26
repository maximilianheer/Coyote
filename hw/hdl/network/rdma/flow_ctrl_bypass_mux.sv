module flow_ctrl_bypass_mux(
    input logic aclk, 
    input logic aresetn, 

    // PCC Status as input signal 
    input logic pcc_status_in_valid, 
    input pcc_status_t pcc_status_in_data,

    // Input: Single Command from host 
    metaIntf.s s_req_in, 

    // Output: Command to either the flow control or to the bypass
    metaIntf.m m_req_fc, 
    metaIntf.m m_req_bypass,

    // Input: ACK from either the flow control or the bypass 
    metaIntf.s s_ack_fc,
    metaIntf.s s_ack_bypass,

    // Output: ACK to the host 
    metaIntf.m m_ack_out
);

// Single toggle to select between flow control and bypass
logic current_pcc_reconfig;

always_ff @(posedge aclk) begin
    if (aresetn == 1'b0) begin
        current_pcc_reconfig <= 1'b0;
    end else begin 
        if (pcc_status_in_valid == 1'b1) begin
            current_pcc_reconfig <= pcc_status_in_data.ongoing_pcc_reconfig;
        end 
    end
end

// Muxing the req path 
assign m_req_fc.valid = s_req_in.valid & ~current_pcc_reconfig;
assign m_req_fc.data = s_req_in.data;
assign m_req_bypass.valid = s_req_in.valid & current_pcc_reconfig;
assign m_req_bypass.data = s_req_in.data;
assign s_req_in.ready = current_pcc_reconfig ? m_req_bypass.ready : m_req_fc.ready;

// Muxing the ACK path
assign m_ack_out.valid = current_pcc_reconfig ? s_ack_bypass.valid : s_ack_fc.valid;
assign m_ack_out.data = current_pcc_reconfig ? s_ack_bypass.data : s_ack_fc.data;
assign s_ack_fc.ready = ~current_pcc_reconfig ? m_ack_out.ready : 1'b0;
assign s_ack_bypass.ready = current_pcc_reconfig ? m_ack_out.ready : 1'b0;

endmodule 