`timescale 1ns / 1ps

import lynxTypes::*;

`include "axi_macros.svh"
`include "lynx_macros.svh"

/**
 * @brief   Host networking clock crossing
 *
 * The clock crossing from nclk -> aclk
 */
module pcc_status_ccross_ul (
    // Network 
    metaIntf.m              m_pcc_status_nclk,
    metaIntf.s              s_pcc_status_aclk,

    // Clock and Reset 
    input  wire             nclk,
    input  wire             nresetn,
    input  wire             aclk,
    input  wire             aresetn
); 

    // ---------------------------------------------------------------------------------------------------
    // Crossings
    // ---------------------------------------------------------------------------------------------------

    // TX-traffic clock crossing
    axis_data_fifo_pcc_ccross_data_8 inst_host_tx_traffic (
        .m_axis_aclk(nclk), 
        .s_axis_aclk(aclk), 
        .s_axis_aresetn(aresetn),
        .s_axis_tvalid(s_axis_host_tx_aclk.tvalid),
        .s_axis_tready(s_axis_host_tx_aclk.tready),
        .s_axis_tdata (s_axis_host_tx_aclk.tdata),
        .m_axis_tvalid(m_axis_host_tx_nclk.tvalid),
        .m_axis_tready(m_axis_host_tx_nclk.tready),
        .m_axis_tdata (m_axis_host_tx_nclk.tdata),
    ); 

endmodule