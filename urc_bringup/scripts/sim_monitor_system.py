"""Linux CPU and memory sampling without starting profiling subprocesses."""

import os
from pathlib import Path


def gazebo_command(arguments):
    for index, token in enumerate(arguments):
        name = os.path.basename(token)
        if name.startswith(('gz-sim-', 'ign-gazebo-')):
            return True
        if (name in ('ign', 'gz') and index + 1 < len(arguments)
                and arguments[index + 1] in ('gazebo', 'sim')):
            return True
    return False


def process_ticks(text):
    # The parenthesized process name can contain spaces and parentheses.
    fields = text.rsplit(')', 1)[1].split()
    return int(fields[11]) + int(fields[12]), int(fields[19])


class SystemSampler:
    def __init__(self, proc=Path('/proc')):
        self.proc = proc
        self.ticks_per_second = os.sysconf('SC_CLK_TCK')
        self.previous_cpu = None
        self.previous_processes = {}

    def sample(self, wall_delta):
        result = {'host_cpu_pct': None, 'gazebo_cpu_pct': None,
                  'monitor_cpu_pct': None, 'memory_used_pct': None}
        try:
            self._cpu(result)
            self._memory(result)
            self._processes(result, wall_delta)
        except (OSError, ValueError, IndexError):
            # /proc may be absent or restricted on the host running the observer.
            pass
        return result

    def _cpu(self, result):
        first_line = (self.proc / 'stat').read_text().splitlines()[0]
        values = [int(value) for value in first_line.split()[1:]]
        total = sum(values[:8])
        idle = values[3] + values[4]
        if self.previous_cpu is not None:
            delta = total - self.previous_cpu[0]
            if delta > 0:
                result['host_cpu_pct'] = 100 * (1 - (idle - self.previous_cpu[1]) / delta)
        self.previous_cpu = total, idle

    def _memory(self, result):
        values = {line.split(':')[0]: int(line.split()[1])
                  for line in (self.proc / 'meminfo').read_text().splitlines()}
        if values.get('MemTotal', 0) > 0 and 'MemAvailable' in values:
            result['memory_used_pct'] = 100 * (1 - values['MemAvailable'] / values['MemTotal'])

    def _processes(self, result, wall_delta):
        current = {}
        totals = {'gazebo': 0, 'monitor': 0}
        observed = set()
        for entry in self.proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                arguments = (entry / 'cmdline').read_bytes().decode(errors='replace').split('\0')
                kind = 'monitor' if int(entry.name) == os.getpid() else 'gazebo'
                if kind == 'gazebo' and not gazebo_command(arguments):
                    continue
                ticks, started = process_ticks((entry / 'stat').read_text())
                key = (entry.name, started)
                current[key] = ticks
                if key in self.previous_processes:
                    observed.add(kind)
                    totals[kind] += max(0, ticks - self.previous_processes[key])
            except (OSError, ValueError, IndexError):
                continue
        for kind in observed:
            # Process CPU uses one logical CPU as 100%; multithreaded totals can exceed 100%.
            result[kind + '_cpu_pct'] = 100 * totals[kind] / self.ticks_per_second / wall_delta
        self.previous_processes = current
