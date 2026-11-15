#pragma once

#include <infiniband/verbs.h>
#include <arpa/inet.h>
#include <algorithm>
#include <cstring>
#include <fstream>
#include <stdexcept>
#include <string>

// One ordinary NIC RC QP. Application credits remain the receiver's responsibility.
class NicSender {
    ibv_context* context_ = nullptr;
    ibv_pd* domain_ = nullptr;
    ibv_cq* completion_ = nullptr;
    ibv_qp* queue_ = nullptr;
    ibv_mr* memory_ = nullptr;
    unsigned char* source_ = nullptr;
    size_t capacity_;
    unsigned gid_index_ = 0;
    uint64_t posted_ = 0;
    uint64_t completed_ = 0;

    static void require(bool condition, const std::string& message) {
        if (!condition) throw std::runtime_error(message);
    }

public:
    explicit NicSender(size_t capacity) : capacity_(capacity) {
        int count = 0;
        ibv_device** devices = ibv_get_device_list(&count);
        require(devices != nullptr, "Cannot list RDMA devices");
        for (int i = 0; i < count; ++i) {
            if (std::string(ibv_get_device_name(devices[i])) == "mlx5_0")
                context_ = ibv_open_device(devices[i]);
        }
        ibv_free_device_list(devices);
        require(context_ != nullptr, "Cannot open sender mlx5_0");
        ibv_port_attr port{};
        require(ibv_query_port(context_, 1, &port) == 0, "Cannot query NIC port");
        require(port.state == IBV_PORT_ACTIVE && port.active_mtu >= IBV_MTU_4096,
                "Sender port/4096-byte RDMA MTU unavailable");
        ibv_gid expected{};
        require(inet_pton(AF_INET6, "::ffff:10.253.74.110", expected.raw) == 1,
                "Invalid sender IP");
        bool found = false;
        for (int index = 0; index < port.gid_tbl_len; ++index) {
            ibv_gid current{};
            if (ibv_query_gid(context_, 1, index, &current) != 0) continue;
            std::ifstream type("/sys/class/infiniband/mlx5_0/ports/1/gid_attrs/types/" +
                               std::to_string(index));
            std::string name;
            std::getline(type, name);
            if (std::memcmp(current.raw, expected.raw, 16) == 0 &&
                name.find("RoCE v2") != std::string::npos) {
                gid_index_ = index;
                found = true;
                break;
            }
        }
        require(found, "No IPv4 RoCEv2 GID for data1 / 10.253.74.110");
        domain_ = ibv_alloc_pd(context_);
        require(domain_ != nullptr, "NIC PD allocation failed");
        require(posix_memalign(reinterpret_cast<void**>(&source_), 4096, capacity_) == 0,
                "NIC source allocation failed");
        // Allocate/register on the sender CPU/NUMA node before any timed trial.
        std::memset(source_, 0, capacity_);
        memory_ = ibv_reg_mr(domain_, source_, capacity_, IBV_ACCESS_LOCAL_WRITE);
        require(memory_ != nullptr, "NIC source registration failed");
        completion_ = ibv_create_cq(context_, 64, nullptr, nullptr, 0);
        require(completion_ != nullptr, "NIC CQ creation failed");
        ibv_qp_init_attr init{};
        init.send_cq = completion_;
        init.recv_cq = completion_;
        init.qp_type = IBV_QPT_RC;
        init.cap.max_send_wr = 16;
        init.cap.max_recv_wr = 1;
        init.cap.max_send_sge = 1;
        init.cap.max_recv_sge = 1;
        queue_ = ibv_create_qp(domain_, &init);
        require(queue_ != nullptr, "NIC RC QP creation failed");
    }

    ~NicSender() {
        if (queue_) ibv_destroy_qp(queue_);
        if (completion_) ibv_destroy_cq(completion_);
        if (memory_) ibv_dereg_mr(memory_);
        if (domain_) ibv_dealloc_pd(domain_);
        if (context_) ibv_close_device(context_);
        std::free(source_);
    }

    uint32_t qpn() const { return queue_->qp_num; }
    unsigned gid_index() const { return gid_index_; }
    uint64_t posted() const { return posted_; }
    uint64_t completed() const { return completed_; }

    void load(const void* input, size_t length) {
        require(posted_ == completed_, "NIC source still in use");
        require(length <= capacity_, "NIC source exceeds capacity");
        if (length) std::memcpy(source_, input, length);
    }

    void connect(uint32_t receiver_qpn, uint32_t sender_psn, uint32_t receiver_psn) {
        ibv_qp_attr attr{};
        attr.qp_state = IBV_QPS_INIT;
        attr.port_num = 1;
        attr.pkey_index = 0;
        attr.qp_access_flags = IBV_ACCESS_REMOTE_WRITE;
        require(ibv_modify_qp(queue_, &attr, IBV_QP_STATE | IBV_QP_PORT |
                             IBV_QP_PKEY_INDEX | IBV_QP_ACCESS_FLAGS) == 0, "NIC INIT failed");
        attr = {};
        attr.qp_state = IBV_QPS_RTR;
        attr.path_mtu = IBV_MTU_4096;
        attr.dest_qp_num = receiver_qpn;
        attr.rq_psn = receiver_psn;
        attr.max_dest_rd_atomic = 1;
        attr.min_rnr_timer = 12;
        attr.ah_attr.port_num = 1;
        attr.ah_attr.is_global = 1;
        require(inet_pton(AF_INET6, "::ffff:10.253.74.114", attr.ah_attr.grh.dgid.raw) == 1,
                "Invalid receiver IP");
        attr.ah_attr.grh.sgid_index = gid_index_;
        attr.ah_attr.grh.hop_limit = 64;
        require(ibv_modify_qp(queue_, &attr, IBV_QP_STATE | IBV_QP_AV | IBV_QP_PATH_MTU |
                             IBV_QP_DEST_QPN | IBV_QP_RQ_PSN | IBV_QP_MAX_DEST_RD_ATOMIC |
                             IBV_QP_MIN_RNR_TIMER) == 0, "NIC RTR failed");
        attr = {};
        attr.qp_state = IBV_QPS_RTS;
        attr.sq_psn = sender_psn;
        attr.timeout = 20;
        attr.retry_cnt = 3;
        attr.rnr_retry = 3;
        attr.max_rd_atomic = 1;
        require(ibv_modify_qp(queue_, &attr, IBV_QP_STATE | IBV_QP_SQ_PSN | IBV_QP_TIMEOUT |
                             IBV_QP_RETRY_CNT | IBV_QP_RNR_RETRY | IBV_QP_MAX_QP_RD_ATOMIC) == 0,
                "NIC RTS failed");
    }

    void post(size_t offset, size_t length, uint64_t remote_address, uint32_t remote_key) {
        require(offset + length <= capacity_, "NIC source range exceeded");
        ibv_sge segment{};
        segment.addr = reinterpret_cast<uint64_t>(source_ + offset);
        segment.length = length;
        segment.lkey = memory_->lkey;
        ibv_send_wr request{};
        request.wr_id = posted_;
        request.sg_list = &segment;
        request.num_sge = 1;
        request.opcode = IBV_WR_RDMA_WRITE;
        request.send_flags = IBV_SEND_SIGNALED;
        request.wr.rdma.remote_addr = remote_address;
        request.wr.rdma.rkey = remote_key;
        ibv_send_wr* bad = nullptr;
        require(ibv_post_send(queue_, &request, &bad) == 0, "NIC post_send failed");
        ++posted_;
    }

    void poll() {
        ibv_wc records[8]{};
        int count = ibv_poll_cq(completion_, 8, records);
        require(count >= 0, "NIC CQ polling failed");
        for (int i = 0; i < count; ++i) {
            require(records[i].status == IBV_WC_SUCCESS,
                    std::string("NIC completion failed: ") + ibv_wc_status_str(records[i].status) +
                    " vendor=" + std::to_string(records[i].vendor_err));
            require(records[i].wr_id == completed_, "NIC completion order mismatch");
            ++completed_;
        }
    }
};
