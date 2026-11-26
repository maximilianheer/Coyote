/**
 * This file is part of the Coyote <https://github.com/fpgasystems/Coyote>
 *
 * MIT Licence
 * Copyright (c) 2021-2025, Systems Group, ETH Zurich
 * All rights reserved.
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:

 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.

 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */

`timescale 1ns / 1ps

import lynxTypes::*;

`include "axi_macros.svh"
`include "lynx_macros.svh"

/**
 * @brief   RDMA clock crossing
 *
 * The clock crossing from nclk -> aclk
 */
module pcc_ccross_net_late #(
    parameter integer       ENABLED = 0
) (
    metaIntf.m              m_pcc_status_nclk,
    metaIntf.s              s_pcc_status_aclk,

    input  wire             aclk,
    input  wire             aresetn,
    input  wire             nclk,
    input  wire             nresetn
);

if(ENABLED == 1) begin

// ---------------------------------------------------------------------------------------------------
// Crossings
// ---------------------------------------------------------------------------------------------------
    axis_data_fifo_pcc_ccross_data_8 inst_host_tx_traffic (
        .m_axis_aclk(nclk), 
        .s_axis_aclk(aclk), 
        .s_axis_aresetn(aresetn),
        .s_axis_tvalid(s_pcc_status_aclk.valid),
        .s_axis_tready(s_pcc_status_aclk.ready),
        .s_axis_tdata (s_pcc_status_aclk.data),
        .m_axis_tvalid(m_pcc_status_nclk.valid),
        .m_axis_tready(m_pcc_status_nclk.ready),
        .m_axis_tdata (m_pcc_status_nclk.data)
    );


end
else begin

//
// Decouple it a bit 
//
    axis_register_slice_pcc_status_data_8 inst_axis_register_slice_pcc_data_8 (
        .aclk(aclk),
        .aresetn(aresetn),
        .s_axis_tvalid(s_pcc_status_aclk.valid),
        .s_axis_tready(s_pcc_status_aclk.ready),
        .s_axis_tdata (s_pcc_status_aclk.data),
        .m_axis_tvalid(m_pcc_status_nclk.valid),
        .m_axis_tready(m_pcc_status_nclk.ready),
        .m_axis_tdata (m_pcc_status_nclk.data)
    );

end

endmodule
