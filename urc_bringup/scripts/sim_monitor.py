#!/usr/bin/env python3
"""Log simulation speed, delivered stream rates, arm tracking and Linux CPU usage."""

import argparse
import math
import platform
import sys
import time

from sim_monitor_report import MonitorReport, console_line
from sim_monitor_system import SystemSampler


def positive(value):
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise argparse.ArgumentTypeError('must be finite and positive')
    return result


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--label', default='sim', help='Experiment label for every CSV row')
    parser.add_argument('--output-dir', default='/tmp/urc_sim_monitor')
    parser.add_argument('--interval', type=positive, default=1.0, help='Wall seconds per report')
    parser.add_argument('--duration', type=positive, help='Stop after this many wall seconds')
    parser.add_argument('--skip-images', action='store_true',
                        help='Avoid receiving image payloads; leave camera metrics unavailable')
    parser.add_argument('--world', default='unspecified', help='World name for run metadata')
    parser.add_argument('--quiet', action='store_true',
                        help='Write files without periodic terminal output')
    # ROS remaps/parameters are parsed by rclpy, not by this command-line parser.
    ros_index = argv.index('--ros-args') if '--ros-args' in argv else len(argv)
    return parser.parse_args(argv[:ros_index]), argv[ros_index:]


def monitor(node, options, report):
    import rclpy

    system = SystemSampler()
    system.sample(options.interval)
    start = previous = time.monotonic()
    next_report = start + options.interval
    while rclpy.ok():
        rclpy.spin_once(node, timeout_sec=0.05)
        now = time.monotonic()
        node.poll_mode(now)
        stopping = options.duration is not None and now - start >= options.duration
        if now < next_report and not stopping:
            continue
        delta = now - previous
        row = dict(elapsed_wall_s=now - start, window_wall_s=delta, **node.sample(now, delta))
        row.update(system.sample(delta))
        report.write(row)
        if not options.quiet:
            print(console_line(row), flush=True)
        previous, next_report = now, now + options.interval
        if stopping:
            break


def main(argv=None):
    options, ros_args = arguments(sys.argv[1:] if argv is None else argv)
    import rclpy
    from rclpy.executors import ExternalShutdownException
    from sim_monitor_node import SimulationMonitor

    rclpy.init(args=ros_args)
    node = None
    report = None
    try:
        node = SimulationMonitor(skip_images=options.skip_images)
        report = MonitorReport(options.output_dir, options.label, {
            'world': options.world, 'platform': platform.platform(), 'topics': node.topics,
            'skip_images': options.skip_images, 'interval_wall_s': options.interval,
            'settle_dwell_s': node.dwell, 'stale_after_s': node.stale_after,
            'ik_position_tolerance_m': node.position_tolerance,
            'ik_orientation_tolerance_rad': node.orientation_tolerance,
            'fk_linear_tolerance_m': node.linear_tolerance,
            'fk_angular_tolerance_rad': node.angular_tolerance,
            'linear_joints': sorted(node.linear_joints),
        })
        print(f'CSV: {report.path}\nViewport FPS: see the Gazebo Camera FPS overlay.', flush=True)
        monitor(node, options, report)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if report is not None:
            report.close()
            print(f'Saved CSV and summary: {report.path.with_suffix(".json")}', flush=True)
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
