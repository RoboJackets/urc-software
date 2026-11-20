"""Check arm reachability from URDF and estimate planar rover repositioning."""

from dataclasses import dataclass
import time
import xml.etree.ElementTree as ET

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation


# Numerical feedback tolerance in radians/meters; command limits stay unchanged.
JOINT_FEEDBACK_ROUNDOFF_TOLERANCE = 1e-8


def joint_feedback_within_limits(position, lower, upper):
    return (lower - JOINT_FEEDBACK_ROUNDOFF_TOLERANCE <= position
            <= upper + JOINT_FEEDBACK_ROUNDOFF_TOLERANCE)


def transform(xyz, quaternion):
    result = np.eye(4)
    result[:3, :3] = Rotation.from_quat(quaternion).as_matrix()
    result[:3, 3] = xyz
    return result


def pose_error(actual, target):
    return np.r_[actual[:3, 3] - target[:3, 3],
                 Rotation.from_matrix(target[:3, :3].T @ actual[:3, :3]).as_rotvec()]


@dataclass(frozen=True)
class Joint:
    name: str
    kind: str
    origin: np.ndarray
    axis: np.ndarray
    lower: float = 0.0
    upper: float = 0.0
    velocity: float = 0.0


class ArmKinematics:
    def __init__(self, description, base, tool, finger):
        robot = ET.fromstring(description)
        by_child = {joint.find('child').get('link'): joint
                    for joint in robot.findall('joint')}
        chain, visited = [], set()
        while tool != base:
            if tool in visited or tool not in by_child:
                raise ValueError('No serial URDF chain from arm base to grasp frame')
            visited.add(tool)
            element = by_child[tool]
            chain.append(self._joint(element))
            tool = element.find('parent').get('link')
        self.chain = list(reversed(chain))
        self.joints = [joint for joint in self.chain if joint.kind != 'fixed']
        if not self.joints:
            raise ValueError('Arm chain has no movable joints')
        self.lower = np.array([joint.lower for joint in self.joints])
        self.upper = np.array([joint.upper for joint in self.joints])
        self.names = [joint.name for joint in self.joints]
        element = robot.find(f"joint[@name='{finger}']")
        if element is None:
            raise ValueError('Gripper joint absent from URDF')
        self.finger = self._joint(element)
        if self.finger.kind != 'prismatic':
            raise ValueError('Symmetric gripper requires a prismatic finger joint')

    @staticmethod
    def _joint(element):
        kind = element.get('type')
        if kind not in ('fixed', 'revolute', 'prismatic') or element.find('mimic') is not None:
            raise ValueError('Grasp chain requires fixed or bounded independent joints')
        origin = element.find('origin')
        xyz = (np.fromstring(origin.get('xyz', '0 0 0'), sep=' ')
               if origin is not None else np.zeros(3))
        rpy = (np.fromstring(origin.get('rpy', '0 0 0'), sep=' ')
               if origin is not None else np.zeros(3))
        axis_element = element.find('axis')
        axis = (np.fromstring(axis_element.get('xyz', '1 0 0'), sep=' ')
                if axis_element is not None else np.array([1., 0., 0.]))
        if any(value.shape != (3,) or not np.isfinite(value).all() for value in (xyz, rpy, axis)):
            raise ValueError('Invalid URDF joint geometry')
        if np.linalg.norm(axis) == 0:
            raise ValueError('Zero URDF joint axis')
        matrix = transform(xyz, Rotation.from_euler('xyz', rpy).as_quat())
        if kind == 'fixed':
            return Joint(element.get('name'), kind, matrix, axis)
        limit = element.find('limit')
        if limit is None:
            raise ValueError('Missing URDF joint limit')
        lower, upper, velocity = [float(limit.get(key)) for key in ('lower', 'upper', 'velocity')]
        if not np.isfinite([lower, upper, velocity]).all() or lower >= upper or velocity <= 0:
            raise ValueError('Invalid URDF joint limits')
        return Joint(element.get('name'), kind, matrix, axis / np.linalg.norm(axis),
                     lower, upper, velocity)

    def forward(self, positions):
        result, index = np.eye(4), 0
        for joint in self.chain:
            result = result @ joint.origin
            if joint.kind == 'fixed':
                continue
            motion = np.eye(4)
            if joint.kind == 'revolute':
                motion[:3, :3] = Rotation.from_rotvec(joint.axis * positions[index]).as_matrix()
            else:
                motion[:3, 3] = joint.axis * positions[index]
            result = result @ motion
            index += 1
        return result


def plan_grasp(model, seed, targets, rover_in_arm, settings, cancelled):
    """Numerical failure is inconclusive; estimates exclude collisions and terrain."""
    deadline = time.monotonic() + settings['planning_timeout_s']

    def check_budget():
        if cancelled.is_set() or time.monotonic() > deadline:
            raise TimeoutError('Grasp planning cancelled or time budget exhausted')

    def solve(target, initial):
        def residual(q):
            check_budget()
            error = pose_error(model.forward(q), target)
            return error / scales
        result = least_squares(residual, np.clip(initial, model.lower, model.upper),
                               bounds=(model.lower, model.upper),
                               max_nfev=settings['ik_max_evaluations'])
        error = pose_error(model.forward(result.x), target)
        if (np.linalg.norm(error[:3]) <= settings['position_tolerance_m']
                and np.linalg.norm(error[3:]) <= settings['orientation_tolerance_rad']):
            return result.x
        return None

    def feasible(waypoints, initial):
        q = initial
        for target in waypoints:
            q = solve(target, q)
            if q is None:
                return False
        return True

    scales = np.array([settings['position_tolerance_m']] * 3
                      + [settings['orientation_tolerance_rad']] * 3)
    seeds = [seed, (model.lower + model.upper) / 2]
    for initial in seeds:
        if feasible(targets, initial):
            return None
    # Deterministic bounded search: nearest tested translation, never a global optimum.
    directions = settings['reposition_directions']
    for radius in np.arange(settings['reposition_step_m'],
                            settings['reposition_max_m'] + 1e-9,
                            settings['reposition_step_m']):
        for angle in np.linspace(0, 2 * np.pi, directions, endpoint=False):
            check_budget()
            displacement = np.array([radius * np.cos(angle), radius * np.sin(angle), 0.])
            arm_displacement = rover_in_arm[:3, :3] @ displacement
            shifted = [target.copy() for target in targets]
            for target in shifted:
                target[:3, 3] -= arm_displacement
            if any(feasible(shifted, initial) for initial in seeds):
                return displacement
    raise ValueError('No feasible pose found within the bounded planar search; '
                     'height, orientation or joint limits may prevent this grasp')
