# G1 step-command reciprocity calibration

## Evidence and scope

Reviewed the local `uni-edu-studio/g1-motion-recordings` collections
`g1-recorded-motions (3).json` and `(2).json`. All recordings used for this
fit report `controller_version: "legacy"`. Pose samples are odometry (`odom`)
in meters/radians; command start/end UTC times are used to select the nearest
timestamped pose, not frame indices. These are odometry-derived estimates, not
externally verified physical ground truth.

The partial “Loco Cali - 03I” recording in the latest collection (480 frames)
does **not** contain `command_events`, despite other recordings in that same
collection having them. It is therefore not used for per-command calibration.
The event-segmented data used here is:

| Collection / recording | Command batch | Pose frames | Events | LowState |
|---|---|---:|---:|---|
| `(3)`, “Loco Cali 3 - 07 Progression” | forward/backward steps | 655 | 12 | partial, 536 samples, 2 failed polls |
| `(2)`, “Locomotive Calibration - 07 Progression” | forward/backward steps | 706 | 12 | recorded, 535 samples, 0 failed polls |
| `(3)`, “Loco Cali 3 - 10 Progression” | left/right sidesteps | 1006 | 12 | recorded, 843 samples, 0 failed polls |
| `(2)`, “Locomotive Calibration - 10 Progression” | left/right sidesteps | 1102 | 12 | recorded, 843 samples, 0 failed polls |

Across both step-progressions, the four matched 3-step forward/backward
odometry-distance ratios were 1.182, 1.129, 1.077, and 1.045. The four
5-step ratios were 1.166, 1.146, 1.085, and 1.082. Their pooled median is
1.107: forward commands over-traveled backward commands in these trials.
Single-step trials varied more with startup/transition conditions and were
not used to fit the continuous rate.

For lateral travel, same-count 3- and 5-step trials across the two progression
batches were close but not perfectly repeatable. Pooling the four matched
trials at each count, median 3-step distance was 1.030 m left versus 0.945 m
right (right/left ratio 0.917); median 5-step distance was 1.591 m left versus
1.519 m right (ratio 0.955). The newest batch was nearly even for 3 steps and
had the right slightly farther for 5 steps, while the prior batch had shorter
right travel at both counts. Across these noisy batches, the pooled 3- and
5-step medians indicate right sidesteps are about 6% shorter.

## Change

The calibrated forward step duration estimate is rounded from
`0.27 m/s × 1.107 = 0.299 m/s` to `0.30 m/s`. Only the duration/speed estimate
for `robot.walk(n)` changes; timed-walk estimates, the `0.345 m` nominal step,
backward rates, startup compensation, safety bounds, and stop paths remain
unchanged. The effective right-sidestep speed estimate is also reduced from
`0.13 m/s` to `0.12 m/s`, extending right-sidestep duration by about 8% to
counter the pooled 6% distance deficit.

For forward/backward step commands and sidesteps, the predicted target remains
`steps × 0.345 m`. Physical duration is calculated from that same target and
the gait-specific effective speed estimate. The simulator uses the same
step-command rates, so equal counts in opposite directions produce equal and
opposite nominal travel. The physical SDK velocity inputs remain unchanged;
these rates estimate measured locomotion response, not a change to SDK
velocity limits.

## Telemetry quality and limitations

For the latest forward/backward progression, the 536 sparse LowState samples
span about 56.3 s (median spacing about 0.1 s alongside 30 Hz pose/joint
frames). Timestamp/age-aware pairing matched 534 samples to ROS joint
observations; median LowState-to-pose timestamp separation was 21.5 ms
(P95 47 ms), with median reported ages of 44.0 ms for LowState and 0.7 ms for
pose. Two failed polls are reported in the capture metadata. The older
progression had 535/535 matched samples, no failed polls, and a 0.1 s median
sampling interval.

The recording's 23-entry motor mapping matches
`backend/ros/g1_joint_state.py`; 35 motors were present, but only mapped
indices were assigned joint names. In the latest progression, each mapped
joint had 534 timestamp-matched q comparisons. Per-joint median signed bias
was between -0.000703 and +0.000354 rad; median absolute difference ranged
from 0.000012 to 0.010446 rad. The largest mapped-joint P95 absolute
difference was 0.1136 rad (a knee joint during gait), plausibly including
asynchronous/transient motion; it is not used as a base-motion scale. The
older progression likewise showed near-zero median signed biases (range
-0.000341 to +0.000111 rad). `dq_rad_s` and `tau_est_nm` are diagnostic
signals only; they do not measure base displacement or establish torque
limits. During like-for-like forward/backward progression commands, median
absolute lower-limb `dq_rad_s` values were about 0.43–0.53 rad/s. Left-leg
median absolute `tau_est_nm` was higher than right in both recordings
(roughly 4.1–6.0 Nm versus 3.3–4.0 Nm across the gait groups); the P95 values
varied up to about 25 Nm. This is a repeatable diagnostic asymmetry, not
evidence of a torque limit or the cause of the pose-distance difference. IMU
signals were not used as translation ground truth.

The directional fit is based on small, odometry-only batches with variation
between recordings (latest forward/backward median 3/5-step ratio about 1.155;
prior about 1.08, while sidestep direction ratios varied by step count and
batch). The rounded 0.30 m/s forward and 0.12 m/s right-sidestep estimates are
bounded compromises, not claims of precision or hardware validation. A new
supervised recording with explicit command events is needed to validate
physical cancellation.
