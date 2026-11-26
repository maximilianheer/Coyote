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

#include <iostream>
#include <cstdlib>

// External library for easier parsing of CLI arguments by the executable
#include <boost/program_options.hpp>

// Coyote-specific includes
#include "cBench.hpp"
#include "cThread.hpp"
#include "constants.hpp"
#include "cRcnfg.hpp"

// Import a high precision clock 
#include <chrono>

constexpr bool const IS_CLIENT = true;

// Note, how the Coyote thread is passed by reference; to avoid creating a copy of 
// the thread object which can lead to undefined behaviour and bugs. 
double run_bench(
    coyote::cThread &coyote_thread, coyote::rdmaSg &sg, 
    int *mem, uint transfers, uint n_runs, bool operation
) {
    // When writing, the server asserts the written payload is correct (which the client sets)
    // When reading, the client asserts the read payload is correct (which the server sets)
    for (int i = 0; i < sg.len / sizeof(int); i++) {
        mem[i] = operation ? i : 0;         
    }
    
    // Before every benchmark, clear previous completion flags and sync with server
    // Sync is in a way equivalent to MPI_Barrier()
    auto prep_fn = [&]() {
        coyote_thread.clearCompleted();
        coyote_thread.connSync(IS_CLIENT);
    };
    
    /* Benchmark function; as eplained in the README
     * For RDMA_WRITEs, the client writes multiple times to the server and then the server writes the same content back
     * For RDMA READs, the client reads from the server multiple times
     * In boths cases, that means there will be n_transfers completed writes to local memory (LOCAL_WRITE)
     */
    coyote::CoyoteOper coyote_operation = operation ? coyote::CoyoteOper::REMOTE_RDMA_WRITE : coyote::CoyoteOper::REMOTE_RDMA_READ;
    auto bench_fn = [&]() {        
        for (int i = 0; i < transfers; i++) {
            coyote_thread.invoke(coyote_operation, sg);
        }

        while (coyote_thread.checkCompleted(coyote::CoyoteOper::LOCAL_WRITE) != transfers) {}
    };

    // Execute benchmark
    coyote::cBench bench(n_runs, 0);
    bench.execute(bench_fn, prep_fn);

    // Functional correctness check
    if (!operation) {
        for (int i = 0; i < sg.len / sizeof(int); i++) {
            assert(mem[i] == i);
        }
    }
    
    // For writes, divide by 2, since that is sent two ways (from client to server and then from server to client)
    // Reads are one way, so no need to scale
    return bench.getAvg() / (1. + (double) operation);
}

int main(int argc, char *argv[])  {
    // CLI arguments
    bool operation;
    std::string server_ip;
    unsigned int min_size, max_size, n_runs;
    std::string bitstream_path;

    boost::program_options::options_description runtime_options("Coyote Perf RDMA Options");
    runtime_options.add_options()
        ("ip_address,i", boost::program_options::value<std::string>(&server_ip), "Server's IP address")
        ("operation,o", boost::program_options::value<bool>(&operation)->default_value(false), "Benchmark operation: READ(0) or WRITE(1)")
        ("runs,r", boost::program_options::value<unsigned int>(&n_runs)->default_value(N_RUNS_DEFAULT), "Number of times to repeat the test")
        ("min_size,x", boost::program_options::value<unsigned int>(&min_size)->default_value(MIN_TRANSFER_SIZE_DEFAULT), "Starting (minimum) transfer size")
        ("max_size,X", boost::program_options::value<unsigned int>(&max_size)->default_value(MAX_TRANSFER_SIZE_DEFAULT), "Ending (maximum) transfer size")
        ("bitstream,b", boost::program_options::value<std::string>(&bitstream_path), "Path to the bitstream file");
    boost::program_options::variables_map command_line_arguments;
    boost::program_options::store(boost::program_options::parse_command_line(argc, argv, runtime_options), command_line_arguments);
    boost::program_options::notify(command_line_arguments);

    // Set max_size to 4096 Bytes, just for this test 
    max_size = 4096;

    HEADER("CLI PARAMETERS:");
    std::cout << "Server's TCP address: " << server_ip << std::endl;
    std::cout << "Benchmark operation: " << (operation ? "WRITE" : "READ") << std::endl;
    std::cout << "Number of test runs: " << n_runs << std::endl;
    std::cout << "Starting transfer size: " << min_size << std::endl;
    std::cout << "Ending transfer size: " << max_size << std::endl;
    std::cout << "Bitstream path: " << bitstream_path << std::endl << std::endl;

    /* Coyote completely abstracts the complexity behind exchanging QPs and setting up an RDMA connection
     * Instead, given a cThread, the target RDMA buffer size and the remote server's TCP address,
     * One can use the function initRDMA, which will allocate the buffer and 
     * Exchange the necessary information with the server; the server calls the equivalent function but without the IP address
     */
    coyote::cThread coyote_thread(1, getpid(), 0);
    int *mem = (int *) coyote_thread.initRDMA(max_size, coyote::DEF_PORT, server_ip.c_str());
    if (!mem) { throw std::runtime_error("Could not allocate memory; exiting..."); }

    // Get the reconfiguration device 
    coyote::cRcnfg cRcnfg(DEFAULT_DEVICE);

    printf("Created a QP, now starting some 4K RDMA WRITEs \n"); 

    // Print the number of outgoing WRITEs per loop 
    printf("Number of outgoing WRITEs per loop: %u \n", n_runs);

    coyote::rdmaSg sg = { .len = max_size };

    for (int i = 0; i < n_runs; i++) {
        coyote_thread.invoke(coyote::CoyoteOper::REMOTE_RDMA_WRITE, sg);
    }

    // Sleep for 1s to drain the network 
    sleep(1);

    // Write on the interface for a reset in the flow control 
    printf("Writing to the register \n"); 
    uint64_t setValue = 1; 
    uint32_t reg_selection = 0; 
    coyote_thread.setCSR(setValue, reg_selection); 

    // Start the high precision clock for measuring the reconfiguration time 
    auto begin_time = std::chrono::high_resolution_clock::now();

    // Do the PCC reconfiguration 
    cRcnfg.reconfigurePCC(bitstream_path); 

    // Stop the clock after reconfiguration is done
    auto end_time = std::chrono::high_resolution_clock::now();

    // Print out the time taken for reconfiguration in microseconds
    auto duration = std::chrono::duration_cast<std::chrono::microseconds>(end_time - begin_time).count();
    std::cout << "Time taken for PCC reconfiguration: " << duration << " microseconds" << std::endl;    

    // Set the value back to 0
    setValue = 0; 
    coyote_thread.setCSR(setValue, reg_selection); 
    printf("Finished writing to the register \n"); 

    // Sleep for 1s to allow the reconfiguration to complete and the network to stabilize before starting the benchmark
    sleep(1);   

    printf("PCC reconfiguration completed, starting RDMA again\n");

    // Run some more RDMA WRITEs after reconfiguration
    for (int i = 0; i < n_runs; i++) {
        coyote_thread.invoke(coyote::CoyoteOper::REMOTE_RDMA_WRITE, sg);
        printf("Completed loop %d of RDMA WRITEs after reconfiguration \n", i + 1);
    }

    printf("DONE! \n");

    // Final sync and exit
    coyote_thread.connSync(IS_CLIENT);
    return EXIT_SUCCESS;
}