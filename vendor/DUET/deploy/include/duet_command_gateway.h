#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <mutex>
#include <optional>

namespace duet_gateway
{

struct CommandState
{
    std::mutex mutex;
    bool control_lease = false;
    bool velocity_active = false;
    bool arm_target_active = false;
    bool arm_reset_requested = false;
    int requested_fsm_source = 0;
    int requested_fsm_target = 0;
    std::chrono::steady_clock::time_point fsm_transition_deadline{};
    std::array<float, 3> velocity{0.0f, 0.0f, 0.0f};
    std::array<float, 10> arm_target{};
    std::chrono::steady_clock::time_point velocity_deadline{};
    std::chrono::steady_clock::time_point arm_target_deadline{};
};

inline CommandState & state()
{
    static CommandState instance;
    return instance;
}

inline std::atomic<int> & current_fsm_id()
{
    static std::atomic<int> instance{0};
    return instance;
}

inline std::atomic<int64_t> & current_fsm_entered_ms()
{
    static std::atomic<int64_t> instance{0};
    return instance;
}

inline int64_t current_fsm_age_ms()
{
    const auto now = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now().time_since_epoch()
    ).count();
    const auto entered = current_fsm_entered_ms().load(std::memory_order_acquire);
    return entered > 0 ? std::max<int64_t>(0, now - entered) : 0;
}

inline void update_current_fsm_id(int fsm_id)
{
    const int previous = current_fsm_id().exchange(fsm_id, std::memory_order_acq_rel);
    if (previous != fsm_id) {
        const auto now = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now().time_since_epoch()
        ).count();
        current_fsm_entered_ms().store(now, std::memory_order_release);
    }
    auto & shared = state();
    std::lock_guard<std::mutex> lock(shared.mutex);
    if (shared.requested_fsm_source != fsm_id) {
        shared.requested_fsm_source = 0;
        shared.requested_fsm_target = 0;
    }
}

inline bool is_configured_fsm_transition(int source, int target)
{
    return (source == 4 && (target == 1 || target == 2))
        || (source == 1 && target == 2)
        || (source == 2 && (target == 1 || target == 3))
        || (source == 3 && (target == 1 || target == 2));
}

inline bool consume_fsm_transition(int source, int target)
{
    auto & shared = state();
    std::lock_guard<std::mutex> lock(shared.mutex);
    if (shared.requested_fsm_source != source
        || std::chrono::steady_clock::now() >= shared.fsm_transition_deadline) {
        if (shared.requested_fsm_source != 0
            && std::chrono::steady_clock::now() >= shared.fsm_transition_deadline) {
            shared.requested_fsm_source = 0;
            shared.requested_fsm_target = 0;
        }
        return false;
    }
    if (shared.requested_fsm_target != target) return false;
    shared.requested_fsm_source = 0;
    shared.requested_fsm_target = 0;
    return true;
}

inline std::optional<std::array<float, 3>> velocity_override()
{
    auto & shared = state();
    std::lock_guard<std::mutex> lock(shared.mutex);
    if (!shared.control_lease) return std::nullopt;
    if (!shared.velocity_active || std::chrono::steady_clock::now() >= shared.velocity_deadline) {
        shared.velocity_active = false;
        shared.velocity = {0.0f, 0.0f, 0.0f};
        // Acquiring the app lease does not commandeer the handheld controller.
        // Fall back to the normal joystick mapping until a bounded remote MOVE
        // is explicitly active.
        return std::nullopt;
    }
    return shared.velocity;
}

inline std::optional<std::array<float, 10>> arm_target_override()
{
    auto & shared = state();
    std::lock_guard<std::mutex> lock(shared.mutex);
    if (!shared.control_lease || !shared.arm_target_active
        || std::chrono::steady_clock::now() >= shared.arm_target_deadline) {
        shared.arm_target_active = false;
        return std::nullopt;
    }
    return shared.arm_target;
}

inline bool control_lease_active()
{
    auto & shared = state();
    std::lock_guard<std::mutex> lock(shared.mutex);
    return shared.control_lease;
}

inline bool consume_arm_reset_request()
{
    auto & shared = state();
    std::lock_guard<std::mutex> lock(shared.mutex);
    const bool requested = shared.arm_reset_requested;
    shared.arm_reset_requested = false;
    return requested;
}

} // namespace duet_gateway
