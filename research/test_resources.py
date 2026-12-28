"""Isolated supervisor checks. Run with the F: research interpreter on Windows."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import time
import unittest
import uuid

import psutil
import standby as s
from metis_priority import FOREGROUND, STANDBY, foreground, present
from unittest.mock import patch
from resource_manager import capacity, pressure


class Policy(unittest.TestCase):
    def test_limits(self):
        sample = dict(cpu_pct=6, logical_cpu=12, ram_available_mib=16000,
                      gpu_pct=0, vram_free_mib=12000, watts=20, temp_c=40)
        cfg = dict(max_temp=82, max_watts=240)
        self.assertEqual(capacity(sample, 4), 4)
        self.assertEqual(capacity(dict(sample, ram_available_mib=4096), 4), 1)
        self.assertEqual(capacity(sample, 2), 2)
        self.assertFalse(pressure(sample, cfg))
        for key, high, cause in (("cpu_pct", 96, "cpu"), ("temp_c", 82, "temperature"),
                                 ("watts", 245, "power"), ("ram_available_mib", 512, "ram"),
                                 ("vram_free_mib", 256, "vram")):
            self.assertEqual(pressure(dict(sample, **{key:high}), cfg, True), cause)
        busy = dict(sample, gpu_pct=99)
        self.assertEqual(pressure(busy, cfg), "gpu")
        self.assertFalse(pressure(busy, cfg, True))
        self.assertFalse(pressure(dict(sample,watts=300), dict(cfg,max_watts=0), True))

    def test_review_priority(self):
        from scoring import Analysis
        from opinions import Opinions
        seen = []
        with patch("scoring.Engine", side_effect=lambda *a: seen.append(present(FOREGROUND))):
            with patch("scoring.closing"):
                Analysis(None, [], 1).run()
        with patch("opinions.EXE") as exe:
            exe.is_file.side_effect = lambda: seen.append(present(FOREGROUND)) or False
            Opinions().compare(None)
        self.assertEqual(seen, [True, True])
        self.assertFalse(present(FOREGROUND))

    def test_signals(self):
        with foreground():
            with foreground():
                self.assertTrue(present(FOREGROUND))
            self.assertTrue(present(FOREGROUND))
        self.assertFalse(present(FOREGROUND))


# The disposable snapshot uses the real scheduler, a short CUDA allocation and
# sleeping CPU children. It cannot enter the original research queue.
FIXTURE = """
from pathlib import Path
import sys, time
SHARDS = 4
if __name__ == "__main__":
    mode, out = sys.argv[1:]
    if mode == "gpu":
        import torch
        data = torch.ones(1024*1024, device="cuda")
        assert data.sum().item() == 1024*1024
        print(torch.cuda.get_device_name(), flush=True)
    Path(out, mode+".ready").touch()
    time.sleep(60)
"""
ENTRY = """
import standby as s
s.ROOT = s.PROJECT.parent
s.CONTROL = s.ROOT/"owner.json"
s.main()
"""


class Supervisor(unittest.TestCase):
    def setUp(self):
        if present(FOREGROUND) or present(STANDBY):
            self.skipTest("Close Play and claim standby first")
        self.folder = Path("F:/Metis/runs")/("s6-"+uuid.uuid4().hex[:10])
        src = self.folder/"src"
        (src/"research").mkdir(parents=True)
        for name in s.FILES:
            shutil.copyfile(s.PROJECT/(name+".py"), src/(name+".py"))
        (src/"research/standby_study.py").write_text(FIXTURE)
        (src/"research/check.py").write_text(ENTRY)
        self.entry = src/"research/check.py"
        self.cfg = dict(token="check", project=str(src), start=0, quiet_seconds=0,
                        stop=time.time()+(5 if self._testMethodName=="test_deadline" else 50), max_temp=82, max_watts=0, cpu_workers=2)
        s.save(self.folder/"owner.json", self.cfg)
        self.log = (self.folder/"worker.log").open("w")
        self.addCleanup(self.log.close)
        self.worker = subprocess.Popen([sys._base_executable,"-B",str(self.entry),"worker","check"],
                        env=dict(os.environ,__PYVENV_LAUNCHER__=sys.executable),
                        cwd=src, stdout=self.log, stderr=subprocess.STDOUT,
                        creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(self.stop)
        print(self.folder, flush=True)

    def stop(self):
        if self.worker.poll() is None:
            self.worker.kill()
        self.worker.wait(timeout=5)

    def wait(self, condition, seconds=16):
        end = time.monotonic()+seconds
        while time.monotonic()<end:
            if condition():
                return
            if self.worker.poll() is not None:
                break
            time.sleep(.05)
        self.fail(str(self.folder)+" "+(self.folder/"worker.log").read_text()[-800:])

    def children(self):
        ids = {s.read(self.folder/(name+".pid.json"))["pid"]
               for name in ("gpu", "0", "1") if (self.folder/(name+".pid.json")).exists()}
        return [p for p in psutil.Process(self.worker.pid).children() if p.pid in ids]

    def test_play_resume_and_claim(self):
        self.wait(lambda: any(self.folder.glob("robust-*/gpu.ready")) and len(self.children())==3)
        self.wait(lambda: s.read(self.folder/"status.json").get("resources",{}).get("worker_rss_mib"))
        first = self.children()
        start = time.monotonic()
        from match import Player, Game
        player = Player()
        player.handle = lambda game, new: player.emit("board",game,None,"","idle")
        player.start()
        player.requests.put((1,Game(),True))
        try:
            self.wait(lambda: present(FOREGROUND) and not present(STANDBY), 3)
            self.assertTrue(all(not p.is_running() for p in first))
            print("Play preemption seconds",round(time.monotonic()-start,3),flush=True)
            self.wait(lambda: s.read(self.folder/"status.json").get("reason")=="foreground", 2)
            player.requests.put((2,Game(paused=True),False))
            self.wait(lambda: not present(FOREGROUND), 2)
            self.wait(lambda: len(self.children())==3)
        finally:
            player.requests.put(None)
            player.join(3)
        self.wait(lambda: len(self.children())==3)
        second = self.children()
        self.assertTrue(set(first).isdisjoint(second))
        subprocess.run([sys.executable,"-B",str(self.entry),"claim"],check=True,timeout=12)
        self.worker.wait(timeout=5)
        self.assertEqual(s.read(self.folder/"status.json")["state"],"yielded")
        self.assertFalse(any(p.is_running() for p in second))

    def test_deadline(self):
        self.wait(lambda: len(self.children())==3)
        group = self.children()
        self.worker.wait(timeout=8)
        result = s.read(self.folder/"status.json")
        self.assertEqual(result["state"], "yielded")
        self.assertFalse(any(p.is_running() for p in group))
        delay = result["time"]-self.cfg["stop"]
        print("deadline delay",round(delay,3),flush=True)
        self.assertTrue(0 <= delay < 2)

    def test_abrupt_exit(self):
        self.wait(lambda: len(self.children())==3)
        group = self.children()
        self.stop()
        _, survivors = psutil.wait_procs(group,timeout=4)
        self.assertEqual(survivors, [])
        self.assertFalse(present(STANDBY))


if __name__ == "__main__":
    unittest.main(verbosity=2)
