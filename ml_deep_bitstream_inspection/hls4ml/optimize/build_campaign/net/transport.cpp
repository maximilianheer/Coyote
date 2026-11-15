// Allocation, HBM placement, CSR timing and DLPack transport. TensorFlow runs
// the original FP32 model; no inference backend is implemented here.
#include "mailbox.hpp"
#include "nic.hpp"
#include <atomic>
#include <thread>
#include <sched.h>
#include <pybind11/pybind11.h>
#include <pybind11/numpy.h>
#include <chrono>
#include <cstring>
#include <functional>
#include <memory>

namespace py = pybind11;
struct DLDevice { int device_type, device_id; };
struct DLDataType { uint8_t code, bits; uint16_t lanes; };
struct DLTensor {
    void* data; DLDevice device; int ndim; DLDataType dtype;
    int64_t* shape; int64_t* strides; uint64_t byte_offset;
};
struct DLManagedTensor {
    DLTensor dl_tensor; void* manager_ctx; void (*deleter)(DLManagedTensor*);
};
static uint64_t now_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}

class NetTransport : public std::enable_shared_from_this<NetTransport> {
    std::unique_ptr<GpuThread> thread;
    std::vector<std::unique_ptr<coyote::cThread>> placeholders;
    std::unique_ptr<NicSender> nic;
    std::thread sender;
    std::atomic<bool> sender_done{true};
    std::atomic<bool> sender_stop{false};
    std::exception_ptr sender_error;
    unsigned window = 1;
    uint64_t send_begin = 0, send_end = 0, credit_waits = 0;
    uint64_t diagnostic_bytes = 0, diagnostic_completions = 0;

    static void pin(unsigned cpu) {
        cpu_set_t set;
        CPU_ZERO(&set);
        CPU_SET(cpu, &set);
        if (sched_setaffinity(0, sizeof(set), &set))
            throw std::runtime_error("Cannot pin benchmark worker");
    }

    void send_frame() {
        try {
            pin(2);
            const uint64_t nic_base = nic->posted();
            const uint64_t chunks = (uint64_t(length) + 65535) / 65536;
            uint64_t posted = 0;
            send_begin = now_ns();
            while (!sender_stop && (posted < chunks || nic->completed() < nic_base + chunks)) {
                nic->poll();
                const uint64_t released = variant ? thread->getCSR(55)
                    : nic->completed() - nic_base;
                // NIC ACKs bound verbs resources; only application-consumption
                // credits protect the two-reader ring in the production images.
                if (posted < chunks && posted < released + window &&
                    nic->posted() - nic->completed() < window) {
                    const uint64_t offset = posted * 65536;
                    nic->post(offset, std::min<uint64_t>(65536, length - offset),
                              uint64_t(host) + offset, thread->getQpair()->local.rkey);
                    ++posted;
                } else if (posted < chunks) {
                    ++credit_waits;
                }
                if ((variant && (thread->getCSR(0) & 4)) || now_ns() - started > 30000000000ULL)
                    throw std::runtime_error("NET sender receiver error or 30-second watchdog");
            }
            send_end = now_ns();
        } catch (...) {
            sender_error = std::current_exception();
        }
        sender_done.store(true, std::memory_order_release);
    }

    void check_sender() {
        if (sender_done.load(std::memory_order_acquire) && sender_error)
            std::rethrow_exception(sender_error);
    }

    unsigned char* host = nullptr;
    unsigned char* gpu = nullptr;
    unsigned long long* box = nullptr;
    hipStream_t stream = nullptr;
    uint32_t capacity, length = 0;
    unsigned variant;
    uint64_t trial = 0, started = 0, ready_seen = 0;
    bool armed = false;

    void wait_for(const std::function<bool()>& predicate) {
        while (!predicate()) {
            check_sender();
            if (variant && (thread->getCSR(0) & 4))
                throw std::runtime_error("ABI5 error; retain mappings and reset safely");
            if (now_ns() - started > 31000000000ULL)
                throw std::runtime_error("ABI5 timeout; retain mappings and reset safely");
        }
    }

public:
    explicit NetTransport(uint32_t bytes, unsigned device) : capacity(bytes) {
        if (!capacity || capacity > 134217728 || capacity % 2097152)
            throw std::runtime_error("capacity must be hugepage aligned and <=128MiB");
        // Reserved RC QPNs 0/1 must remain occupied while the real context lives.
        while (true) {
            auto candidate = std::make_unique<GpuThread>(device);
            if (candidate->getQpair()->local.qpn >= 2) {
                thread = std::move(candidate);
                break;
            }
            placeholders.push_back(std::move(candidate));
        }
        const uint64_t signature = thread->getCSR(4);
        if (thread->getCSR(0) == 0x4e45544400010000ULL) {
            variant = 0;
        } else {
            variant = signature & 0xffff;
            if ((signature & ~65535ULL) != 0x4342595400050000ULL ||
                (variant != 12 && variant != 13))
                throw std::runtime_error("Requires NET diagnostic or ABI5 OPT12/13");
        }
        host = static_cast<unsigned char*>(thread->getMem({coyote::CoyoteAllocType::HPF, capacity}));
        if (!host) throw std::runtime_error("HPF allocation failed");
        if (variant == 13) {
            hip_check(hipSetDevice(0));
            char gpu_bus[32] = {};
            hip_check(hipDeviceGetPCIBusId(gpu_bus, sizeof(gpu_bus), 0));
            if (std::string(gpu_bus) != "0000:03:00.0")
                throw std::runtime_error("GPU0 is not the reserved MI210 at 03:00.0");
            gpu = static_cast<unsigned char*>(thread->fine_alloc(capacity));
            box = static_cast<unsigned long long*>(thread->fine_alloc(4096));
            hip_check(hipStreamCreateWithFlags(&stream, hipStreamNonBlocking));
        }
        pin(2);
        nic = std::make_unique<NicSender>(capacity);
        pin(64);
        auto* endpoints = thread->getQpair();
        if (endpoints->local.ip_addr != 0x0afd4a72U)
            throw std::runtime_error("Receiver IP differs from device2 QSFP0 identity");
        endpoints->local.psn = 11;
        endpoints->local.vaddr = host;
        endpoints->local.size = capacity;
        endpoints->remote.ip_addr = 0x0afd4a6eU;
        endpoints->remote.qpn = nic->qpn();
        endpoints->remote.psn = 29;
        endpoints->remote.rkey = 0;
        endpoints->remote.vaddr = nullptr;
        endpoints->remote.size = capacity;
        for (int offset : {0, 8, 16, 24})
            endpoints->remote.uintToGid(offset, endpoints->remote.ip_addr);
        thread->writeQpContext(4791);
        thread->doArpLookup(endpoints->remote.ip_addr);
        nic->connect(endpoints->local.qpn, 11, 29);
    }

    ~NetTransport() {
        sender_stop = true;
        if (sender.joinable()) sender.join();
        nic.reset();
        if (!thread) return;
        if (variant && (thread->getCSR(0) & 1)) {
            // Unmapping a live device transaction is unsafe. Controller recovery
            // resets/quiesces hardware before the operating system reclaims it.
            thread.release();
            return;
        }
        if (stream) hipStreamDestroy(stream);
    }

    void offload() {
        coyote::syncSg placement = {.addr = host, .len = capacity};
        thread->invoke(coyote::CoyoteOper::LOCAL_OFFLOAD, placement);
    }

    void load(py::array_t<uint8_t, py::array::c_style> raw) {
        if (armed || raw.size() > capacity - 64)
            throw std::runtime_error("Invalid load or live frame");
        length = raw.size();
        std::memset(host, 0xa5, capacity);

        offload();
        nic->load(raw.data(), length);
        if (variant == 13) {
            unsigned char header[64] = {};
            uint64_t value = length;
            std::memcpy(header, &value, sizeof(value));
            hip_check(hipMemcpy(gpu, header, 64, hipMemcpyHostToDevice));
        }
    }

    bool verify(py::array_t<uint8_t, py::array::c_style> expected) {
        if (armed || expected.size() != length) throw std::runtime_error("Invalid verification");
        // Poison the host mirror so this verifies the actual HBM-to-host copy.
        if (length) std::memset(host, 0xa7, length);
        coyote::syncSg transfer = {.addr = host, .len = capacity};
        thread->invoke(coyote::CoyoteOper::LOCAL_SYNC, transfer);
        const bool matches = !length || std::memcmp(host, expected.data(), length) == 0;
        if (!matches) throw std::runtime_error("HBM readback differs from raw input");
        // Native card writes own complete 64-byte words. Protect the next
        // word; the unused tail of the final private word may contain wire pad.
        for (size_t index = (uint64_t(length) + 63) & ~63ULL;
             index < std::min<uint64_t>(capacity, ((uint64_t(length) + 63) & ~63ULL) + 64); ++index)
            if (host[index] != 0xa5) throw std::runtime_error("HBM guard beyond owned final word overwritten");
        // LOCAL_SYNC remaps pages to HOST_ACCESS. Restore card residency now,
        // outside timing, rather than accepting a page migration in the trial.
        offload();
        return true;
    }

    void set_window(unsigned credits) {
        if (armed || (credits != 1 && credits != 4))
            throw std::runtime_error("Only one/four credits while quiescent");
        window = credits;
    }

    py::dict endpoint() {
        auto* pair = thread->getQpair();
        py::dict result;
        result["variant"] = variant;
        result["context"] = thread->getCtid();
        result["fpga_qpn"] = pair->local.qpn;
        result["nic_qpn"] = nic->qpn();
        result["nic_gid_index"] = nic->gid_index();
        result["hbm_virtual_base"] = uint64_t(host);
        result["local_rkey"] = pair->local.rkey;
        result["udp_port"] = 4791;
        return result;
    }

    void start(uint64_t identifier) {
        if (armed || !identifier || !(identifier & 0xffffffffULL) ||
            (variant && (thread->getCSR(0) & 1)))
            throw std::runtime_error("Invalid trial/rearm");
        if (sender.joinable()) sender.join();
        check_sender();
        sender_error = nullptr;
        sender_stop = false;
        sender_done = false;
        credit_waits = 0;
        if (variant == 13) {
            hip_check(hipMemsetAsync(box, 0, 128, stream));
            hip_check(hipStreamSynchronize(stream));
        }
        trial = identifier;
        started = now_ns();
        armed = true;
        if (!variant) {
            diagnostic_bytes = thread->getCSR(3);
            diagnostic_completions = thread->getCSR(5);
            thread->setCSR(1, 2);
            if (thread->getCSR(2) != 1) throw std::runtime_error("Diagnostic mode not HBM");
        } else {
            thread->setCSR(length, 1);
            thread->setCSR(trial, 2);
            thread->setCSR(thread->getCtid(), 3);
            thread->setCSR(uint64_t(host), 8);
            if (variant == 13) {
                thread->setCSR(uint64_t(gpu), 9);
                thread->setCSR(uint64_t(box), 10);
                thread->setCSR(uint64_t(box + 8), 11);
            }
            // Accepted NET application clocks are 200 MHz, including timeout/gap.
            thread->setCSR(6000000000ULL, 12);
            thread->setCSR(200, 13);
            thread->setCSR(window, 15);
            const auto previous_arm = thread->getCSR(6);
            thread->setCSR(1, 0);
            wait_for([&] { return thread->getCSR(6) != previous_arm; });
        }
        sender = std::thread([this] { send_frame(); });
    }

    void wait_input() {
        if (variant != 13) throw std::runtime_error("GPU-only readiness wait");
        py::gil_scoped_release unlocked;
        wait_for([&] { return thread->getCSR(52) == (uint64_t(length) + 63) / 64 &&
            thread->getCSR(53) == (uint64_t(length) + 65535) / 65536 &&
            thread->getCSR(54) == thread->getCSR(53); });
        hip_check(hipDeviceSynchronize());
        ready_seen = now_ns();
    }

    py::capsule input_capsule() {
        if (variant != 13) throw std::runtime_error("GPU-only input");
        auto* tensor = new DLManagedTensor{};
        tensor->dl_tensor = {gpu + 64, {10, 0}, 1, {1, 8, 1},
                            new int64_t[1]{length}, nullptr, 0};
        tensor->manager_ctx = new std::shared_ptr<NetTransport>(shared_from_this());
        tensor->deleter = [](DLManagedTensor* value) {
            delete[] value->dl_tensor.shape;
            delete static_cast<std::shared_ptr<NetTransport>*>(value->manager_ctx);
            delete value;
        };
        return py::capsule(tensor, "dltensor", [](PyObject* object) {
            if (PyCapsule_IsValid(object, "dltensor")) {
                auto* value = static_cast<DLManagedTensor*>(PyCapsule_GetPointer(object, "dltensor"));
                value->deleter(value);
            }
        });
    }

    void publish(py::capsule capsule, uint64_t generation = 0) {
        auto* tensor = static_cast<DLManagedTensor*>(PyCapsule_GetPointer(capsule.ptr(), "dltensor"));
        if (!tensor) throw py::error_already_set();
        auto& data = tensor->dl_tensor;
        uint64_t elements = 1;
        for (int i = 0; i < data.ndim; ++i) elements *= data.shape[i];
        if (data.device.device_type != 10 || data.device.device_id != 0 ||
            data.dtype.bits != 32 || data.dtype.code != 2 || elements != 1)
            throw std::runtime_error("Expected scalar FP32 GPU0 result");
        const auto* score = reinterpret_cast<const float*>(static_cast<char*>(data.data) + data.byte_offset);
        const auto publication_trial = generation ? generation : trial;
        hipLaunchKernelGGL(publish_mailbox, dim3(1), dim3(1), 0, stream, box, score, publication_trial, 0x43565234U);
        hip_check(hipGetLastError());
        hip_check(hipStreamSynchronize(stream));
        PyCapsule_SetName(capsule.ptr(), "used_dltensor");
        if (tensor->deleter) tensor->deleter(tensor);
    }

    py::dict finish() {
        uint64_t observed;
        {
            py::gil_scoped_release unlocked;
            if (variant) {
                wait_for([&] { return thread->getCSR(0) & 8; });
                observed = now_ns();
                wait_for([&] { return (thread->getCSR(0) & 7) == 2; });
            } else {
                wait_for([&] { return thread->getCSR(3) == diagnostic_bytes + ((uint64_t(length) + 3) & ~3ULL) &&
                    thread->getCSR(5) >= diagnostic_completions + (uint64_t(length) + 65535) / 65536; });
                observed = now_ns();
            }
            wait_for([&] { return sender_done.load(std::memory_order_acquire); });
            if (sender.joinable()) sender.join();
            check_sender();
        }
        py::dict result;
        result["diagnostic_payload_bytes"] = variant ? 0 : thread->getCSR(3) - diagnostic_bytes;
        result["host_start_ns"] = started;
        result["host_verdict_seen_ns"] = observed;
        result["host_drained_ns"] = now_ns();
        result["gpu_input_ready_ns"] = ready_seen;
        result["sender_begin_ns"] = send_begin;
        result["sender_cq_complete_ns"] = send_end;
        result["sender_credit_wait_iterations"] = credit_waits;
        result["credit_window"] = window;
        result["nic_posted_cumulative"] = nic->posted();
        result["nic_completed_cumulative"] = nic->completed();
        for (unsigned i = 0; i < 64; ++i)
            result[py::str("csr_" + std::to_string(i))] = thread->getCSR(i);
        armed = false;
        return result;
    }

    py::list calibrate() {
        py::list result;
        for (int i = 0; i < 32; ++i) {
            auto before = now_ns();
            auto tick = thread->getCSR(variant ? 5 : 1);
            auto after = now_ns();
            result.append(py::make_tuple(before, tick, after));
        }
        return result;
    }

    py::dict snapshot() {
        py::dict result;
        for (unsigned i = 0; i < 64; ++i)
            result[py::str("csr_" + std::to_string(i))] = thread->getCSR(i);
        return result;
    }

    py::array_t<uint8_t> read_gpu() {
        if (variant != 13) throw std::runtime_error("GPU-only readback");
        py::array_t<uint8_t> result(length);
        if (length) hip_check(hipMemcpy(result.mutable_data(), gpu + 64, length, hipMemcpyDeviceToHost));
        return result;
    }
};

PYBIND11_MODULE(net_transport, module) {
    py::class_<NetTransport, std::shared_ptr<NetTransport>>(module, "Transport")
        .def(py::init<uint32_t, unsigned>())
        .def("set_window", &NetTransport::set_window)
        .def("endpoint", &NetTransport::endpoint)
        .def("load", &NetTransport::load)
        .def("verify", &NetTransport::verify)
        .def("start", &NetTransport::start)
        .def("wait_input", &NetTransport::wait_input)
        .def("input_capsule", &NetTransport::input_capsule)
        .def("publish", &NetTransport::publish, py::arg("capsule"), py::arg("generation") = 0)
        .def("finish", &NetTransport::finish)
        .def("snapshot", &NetTransport::snapshot)
        .def("read_gpu", &NetTransport::read_gpu)
        .def("calibrate", &NetTransport::calibrate);
}
