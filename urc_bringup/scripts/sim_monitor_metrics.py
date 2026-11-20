"""Bounded, wall-time measurements for simulation streams and arm tracking."""

import math


class StreamRate:
    def __init__(self):
        self.count = 0
        self.bytes = 0
        self.last = None
        self.max_gap = 0.0

    def receive(self, now, size=0):
        if self.last is not None:
            self.max_gap = max(self.max_gap, now - self.last)
        self.last = now
        self.count += 1
        self.bytes += size

    def sample(self, name, now, wall_delta, sim_delta):
        known = self.last is not None
        result = {
            name + '_wall_hz': self.count / wall_delta if known else None,
            name + '_sim_hz': self.count / sim_delta if known and sim_delta else None,
            name + '_age_s': now - self.last if known else None,
            name + '_max_gap_ms': 1000 * max(self.max_gap, now - self.last) if known else None,
            name + '_mb_s': self.bytes / wall_delta / 1e6 if known else None,
        }
        self.count, self.bytes, self.max_gap = 0, 0, 0.0
        return result


class SimulationClock:
    def __init__(self):
        self.sim = None
        self.received = None
        self.previous_sim = None
        self.reset = False

    def receive(self, sim, now):
        if self.sim is not None and sim < self.sim:
            self.reset = True
        self.sim, self.received = sim, now

    def sample(self, now, wall_delta, stale_after):
        delta = None
        age = now - self.received if self.received is not None else None
        state = 'waiting'
        if age is not None:
            state = 'clock_idle' if age > stale_after else 'running'
            if self.reset:
                state = 'clock_reset'
            elif self.previous_sim is not None and age <= stale_after:
                delta = max(0.0, self.sim - self.previous_sim)
                if delta == 0:
                    state = 'not_advancing'
        self.previous_sim = self.sim
        self.reset = False
        return {
            'clock_state': state, 'clock_age_s': age, 'sim_time_s': self.sim,
            'rtf_from_clock': delta / wall_delta if delta is not None else None,
        }, delta


class GoalResponse:
    """Settle time starts on a changed target and requires consecutive in-tolerance feedback."""

    def __init__(self, dwell, stale_after):
        self.dwell = dwell
        self.stale_after = stale_after
        self.goal = None
        self.goal_at = None
        self.feedback_at = None
        self.within_since = None
        self.settle_wall_s = None
        self.completed = 0
        self.errors = None

    def command(self, goal, now):
        if goal == self.goal:
            return
        self.goal, self.goal_at = goal, now
        self.feedback_at = self.within_since = self.settle_wall_s = None
        self.errors = None

    def feedback(self, errors, within, now):
        if self.goal is None:
            return
        gap = now - self.feedback_at if self.feedback_at is not None else 0
        if gap > self.stale_after:
            self.within_since = None
        self.feedback_at, self.errors = now, errors
        if not within:
            self.within_since = None
        elif self.within_since is None:
            self.within_since = now
        if (self.settle_wall_s is None and self.within_since is not None
                and now - self.within_since >= self.dwell):
            self.settle_wall_s = now - self.goal_at
            self.completed += 1

    def sample(self, name, now, error_names):
        fresh = self.feedback_at is not None and now - self.feedback_at <= self.stale_after
        result = {name + '_' + key: self.errors[i] if fresh else None
                  for i, key in enumerate(error_names)}
        result.update({
            name + '_goal_age_s': now - self.goal_at if self.goal_at is not None else None,
            name + '_settle_wall_s': self.settle_wall_s,
            name + '_settled_goals': self.completed,
        })
        return result


def pose_values(pose):
    position, rotation = pose.position, pose.orientation
    values = (position.x, position.y, position.z,
              rotation.x, rotation.y, rotation.z, rotation.w)
    if not all(math.isfinite(value) for value in values):
        return None
    norm = math.hypot(*values[3:])
    if norm < 1e-9:
        return None
    return values[:3] + tuple(value / norm for value in values[3:])


def pose_error(goal, feedback):
    distance = math.dist(goal[:3], feedback[:3])
    dot = abs(sum(a * b for a, b in zip(goal[3:], feedback[3:])))
    return distance, 2 * math.acos(min(1.0, dot))


def joint_errors(goal, actual, linear_joints):
    if not all(name in actual for name, _ in goal):
        return None
    linear = [abs(value - actual[name]) for name, value in goal if name in linear_joints]
    angular = [abs(value - actual[name]) for name, value in goal if name not in linear_joints]
    return max(linear, default=0.0), max(angular, default=0.0)
