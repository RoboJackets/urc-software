"""Streaming CSV output and bounded summaries for a simulation monitoring run."""

import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re


def number(value, scale=1.0):
    return '--' if value is None else f'{value * scale:.2f}'


def console_line(row):
    mode = row['active_arm_mode']
    tracking = 'tracking=--'
    if mode == 'IK':
        tracking = 'IK error=' + number(row['ik_position_error_m'], 1000) + 'mm'
    elif mode == 'FK':
        tracking = ('FK error=' + number(row['fk_linear_error_m'], 1000) + 'mm/'
                    + number(row['fk_angular_error_rad']) + 'rad')
    return (
        f"RTF={number(row['rtf_from_clock'])} [{row['clock_state']}] "
        f"joints={number(row['joints_wall_hz'])}Hz "
        f"camera={number(row['camera_wall_hz'])}fps "
        f"lidar={number(row['lidar_wall_hz'])}Hz mode={mode} {tracking} "
        f"CPU host/Gazebo={number(row['host_cpu_pct'])}/{number(row['gazebo_cpu_pct'])}%"
    )


class MonitorReport:
    def __init__(self, directory, label, metadata):
        self.label = label
        directory = Path(directory).expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        started = datetime.now(timezone.utc)
        slug = re.sub(r'[^a-zA-Z0-9_-]+', '_', label)[:64] or 'sim'
        self.path = directory / (started.strftime('%Y%m%dT%H%M%S_%fZ_') + slug + '.csv')
        self.file = self.path.open('x', newline='')
        self.writer = None
        self.statistics = {}
        self.samples = 0
        self.metadata = dict(metadata, label=label, started_utc=started.isoformat(),
                             csv=str(self.path), limitations=[
                                 'Rates count received ROS messages, not publisher compute time.',
                                 'Camera FPS is delivered sensor data, not GUI viewport FPS.',
                                 'Viewport FPS is displayed by the CameraFps overlay, not logged.',
                                 'Arm settling measures observed changed target to feedback; '
                                 'it is not IK/FK solver compute time.',
                                 'Process CPU: one CPU is 100%. Host CPU: all CPUs are 100%.',
                             ])
        self._write_summary()

    def write(self, row):
        row = dict(utc=datetime.now(timezone.utc).isoformat(), label=self.label, **row)
        if self.writer is None:
            self.writer = csv.DictWriter(self.file, fieldnames=list(row))
            self.writer.writeheader()
        self.writer.writerow(row)
        self.file.flush()
        self.samples += 1
        for name, value in row.items():
            if not name.endswith(('_wall_hz', '_error_m', '_error_rad', '_cpu_pct')) \
                    and name != 'rtf_from_clock':
                continue
            if value is None:
                continue
            stats = self.statistics.setdefault(name, {'min': value, 'max': value,
                                                      'weighted_sum': 0.0, 'wall_s': 0.0})
            stats['min'], stats['max'] = min(stats['min'], value), max(stats['max'], value)
            stats['weighted_sum'] += value * row['window_wall_s']
            stats['wall_s'] += row['window_wall_s']

    def _write_summary(self):
        metrics = {name: {'mean': value['weighted_sum'] / value['wall_s'],
                          'min': value['min'], 'max': value['max']}
                   for name, value in self.statistics.items()}
        summary = dict(self.metadata, samples=self.samples, metrics=metrics)
        self.path.with_suffix('.json').write_text(json.dumps(summary, indent=2) + '\n')

    def close(self):
        self.file.close()
        self._write_summary()
