create_pblock pblock_inst_rdma_flow
add_cells_to_pblock [get_pblocks pblock_inst_rdma_flow] [get_cells -quiet [list inst_shell/inst_network_top/inst_network_stack/inst_roce_stack/inst_rdma_flow]]
resize_pblock [get_pblocks pblock_inst_rdma_flow] -add {SLICE_X118Y260:SLICE_X147Y331}
resize_pblock [get_pblocks pblock_inst_rdma_flow] -add {DSP48E2_X16Y98:DSP48E2_X19Y127}
resize_pblock [get_pblocks pblock_inst_rdma_flow] -add {RAMB18_X8Y104:RAMB18_X10Y133}
resize_pblock [get_pblocks pblock_inst_rdma_flow] -add {RAMB36_X8Y52:RAMB36_X10Y66}
resize_pblock [get_pblocks pblock_inst_rdma_flow] -add {URAM288_X2Y68:URAM288_X2Y91}
set_property SNAPPING_MODE NESTED [get_pblocks pblock_inst_rdma_flow]
set_property IS_SOFT FALSE [get_pblocks pblock_inst_rdma_flow]