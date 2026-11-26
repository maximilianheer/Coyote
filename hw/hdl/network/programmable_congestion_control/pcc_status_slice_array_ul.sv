import lynxTypes::*;

`include "axi_macros.svh"
`include "lynx_macros.svh"

/**
 * @brief   RDMA slice array
 *
 * RDMA slicing
 *
 */
module pcc_status_slice_array_ul #(
    parameter integer       N_STAGES = 2  
) (
    // Network interfaces 
    metaIntf.m m_pcc_status_n, 
    metaIntf.s s_pcc_status_u, 

    // Clock and Reset 
    input wire             aclk,
    input wire             aresetn
); 

    // Definition of all intermediate signals for the pipeline stages 
    metaIntf #(.STYPE(pcc_status_t)) pcc_status_s [N_STAGES+1]();

    // Slaves
    `META_ASSIGN(s_pcc_status_u, pcc_status_s[0])

    // Masters
    `META_ASSIGN(pcc_status_s[N_STAGES], m_pcc_status_n)

    // Pipelining
    for(genvar i = 0; i < N_STAGES; i++) begin 

        // TX-path 
        axis_register_slice_pcc_data_8 inst_axis_register_slice_pcc_data_8 (
            .aclk(aclk),
            .aresetn(aresetn),
            .s_axis_tvalid(pcc_status_s[i].valid),
            .s_axis_tready(pcc_status_s[i].ready),
            .s_axis_tdata (pcc_status_s[i].data),
            .m_axis_tvalid(pcc_status_s[i+1].valid),
            .m_axis_tready(pcc_status_s[i+1].ready),
            .m_axis_tdata (pcc_status_s[i+1].data)
        );
    end 
endmodule 

// Yeah!