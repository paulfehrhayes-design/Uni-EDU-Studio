#include <ruckig/ruckig.hpp>
#include <nlohmann/json.hpp>

#include <cmath>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using Json = nlohmann::json;
constexpr std::size_t kMaxDegreesOfFreedom = 11;
constexpr std::size_t kMaxSamples = 100000;
constexpr double kMaxDurationSeconds = 600.0;
constexpr double kValidationPeriodSeconds = 0.004;

double positive_number(const Json& value, const char* field, double maximum) {
    if (!value.is_number()) {
        throw std::invalid_argument(std::string(field) + " must be a number.");
    }
    const double result = value.get<double>();
    if (!std::isfinite(result) || result <= 0.0 || result > maximum) {
        throw std::invalid_argument(std::string(field) + " is outside the supported range.");
    }
    return result;
}

std::vector<double> positions(const Json& value, const char* field) {
    if (!value.is_array() || value.empty() || value.size() > kMaxDegreesOfFreedom) {
        throw std::invalid_argument(std::string(field) + " must contain 1 to 11 joint positions.");
    }
    std::vector<double> result;
    result.reserve(value.size());
    for (const auto& entry : value) {
        if (!entry.is_number()) {
            throw std::invalid_argument(std::string(field) + " contains a non-numeric joint position.");
        }
        const double position = entry.get<double>();
        if (!std::isfinite(position)) {
            throw std::invalid_argument(std::string(field) + " contains a non-finite joint position.");
        }
        result.push_back(position);
    }
    return result;
}

Json run(const Json& request) {
    if (!request.is_object()) {
        throw std::invalid_argument("Request must be a JSON object.");
    }

    auto start = positions(request.at("start_positions_rad"), "start_positions_rad");
    auto target = positions(request.at("target_positions_rad"), "target_positions_rad");
    if (start.size() != target.size()) {
        throw std::invalid_argument("Start and target joint counts must match.");
    }

    const double sample_period = positive_number(
        request.at("sample_period_seconds"), "sample_period_seconds", 1.0
    );
    const double max_velocity = positive_number(
        request.at("max_velocity_rad_s"), "max_velocity_rad_s", 30.0
    );
    const double max_acceleration = positive_number(
        request.at("max_acceleration_rad_s2"), "max_acceleration_rad_s2", 100.0
    );
    const double max_jerk = positive_number(
        request.at("max_jerk_rad_s3"), "max_jerk_rad_s3", 1000.0
    );
    const double minimum_duration = request.contains("minimum_duration_seconds")
        ? positive_number(request.at("minimum_duration_seconds"), "minimum_duration_seconds", kMaxDurationSeconds)
        : 0.0;

    const auto dof = start.size();
    ruckig::Ruckig<ruckig::DynamicDOFs> otg(dof, sample_period);
    ruckig::InputParameter<ruckig::DynamicDOFs> input(dof);
    ruckig::Trajectory<ruckig::DynamicDOFs> trajectory(dof);

    input.current_position = std::move(start);
    input.current_velocity.assign(dof, 0.0);
    input.current_acceleration.assign(dof, 0.0);
    input.target_position = std::move(target);
    input.target_velocity.assign(dof, 0.0);
    input.target_acceleration.assign(dof, 0.0);
    input.max_velocity.assign(dof, max_velocity);
    input.max_acceleration.assign(dof, max_acceleration);
    input.max_jerk.assign(dof, max_jerk);
    input.synchronization = ruckig::Synchronization::Time;
    input.duration_discretization = ruckig::DurationDiscretization::Continuous;
    if (minimum_duration > 0.0) {
        input.minimum_duration = minimum_duration;
    }

    const auto result = otg.calculate(input, trajectory);
    if (result != ruckig::Result::Working && result != ruckig::Result::Finished) {
        throw std::runtime_error("Ruckig could not generate a trajectory (result " +
                                 std::to_string(static_cast<int>(result)) + ").");
    }

    const double duration = trajectory.get_duration();
    if (!std::isfinite(duration) || duration <= 0.0 || duration > kMaxDurationSeconds) {
        throw std::runtime_error("Generated trajectory duration is outside the supported range.");
    }
    const auto intervals = static_cast<std::size_t>(std::ceil(duration / sample_period));
    if (intervals + 1 > kMaxSamples) {
        throw std::runtime_error("Trajectory exceeds the sample limit; increase the sample period or shorten the movement.");
    }

    std::vector<double> time_steps;
    std::vector<std::vector<double>> positions_by_sample;
    time_steps.reserve(intervals + 1);
    positions_by_sample.reserve(intervals + 1);

    std::vector<double> position(dof);
    std::vector<double> velocity(dof);
    std::vector<double> acceleration(dof);
    std::vector<double> previous_acceleration(dof);
    std::vector<double> peak_velocity(dof, 0.0);
    std::vector<double> peak_acceleration(dof, 0.0);
    std::vector<double> peak_jerk(dof, 0.0);
    bool has_previous_acceleration = false;
    const auto validation_steps = static_cast<std::size_t>(
        std::ceil(duration / kValidationPeriodSeconds)
    );
    for (std::size_t index = 0; index <= validation_steps; ++index) {
        const double time = index == validation_steps
            ? duration
            : std::min(static_cast<double>(index) * kValidationPeriodSeconds, duration);
        trajectory.at_time(time, position, velocity, acceleration);
        for (std::size_t joint = 0; joint < dof; ++joint) {
            peak_velocity[joint] = std::max(peak_velocity[joint], std::abs(velocity[joint]));
            peak_acceleration[joint] = std::max(peak_acceleration[joint], std::abs(acceleration[joint]));
            if (has_previous_acceleration) {
                peak_jerk[joint] = std::max(
                    peak_jerk[joint],
                    std::abs(acceleration[joint] - previous_acceleration[joint]) / kValidationPeriodSeconds
                );
            }
        }
        previous_acceleration = acceleration;
        has_previous_acceleration = true;
    }

    for (std::size_t index = 0; index <= intervals; ++index) {
        const double time = index == intervals
            ? duration
            : std::min(static_cast<double>(index) * sample_period, duration);
        trajectory.at_time(time, position, velocity, acceleration);
        time_steps.push_back(time);
        positions_by_sample.push_back(position);
    }

    return Json{
        {"duration_seconds", duration},
        {"minimum_duration_seconds", minimum_duration},
        {"time_seconds", time_steps},
        {"positions_rad", positions_by_sample},
        {"peak_velocity_rad_s", peak_velocity},
        {"peak_acceleration_rad_s2", peak_acceleration},
        {"peak_jerk_rad_s3", peak_jerk},
    };
}

}  // namespace

int main() {
    try {
        const Json request = Json::parse(std::cin);
        std::cout << run(request).dump() << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
