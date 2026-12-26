"""Exercise Tk controls and clicks with the real engine in a hidden window."""
import time
import tkinter as tk
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from pathlib import Path
import session
from play import App


def smoke():
    root = tk.Tk()
    root.withdraw()
    temp = TemporaryDirectory()
    path = Path(temp.name)/"session.json"
    app = App(root, path)

    def wait(condition):
        deadline = time.monotonic()+15
        while not condition():
            root.update()
            if time.monotonic() > deadline:
                raise RuntimeError((app.status["text"], app.detail["text"]))
            time.sleep(.02)

    def click(i, j):
        app.click(SimpleNamespace(x=int((i+.5)*app.size), y=int((j+.5)*app.size)))

    try:
        wait(lambda: not app.busy)
        print("Layout", root.winfo_reqwidth(), root.winfo_reqheight(), app.size)
        assert len(app.canvas.find_all()) == 112
        assert app.game.seconds is None and "0.6" in app.tempo["text"]
        app.times["quick"].invoke()
        wait(lambda: not app.busy)
        assert app.game.quick and "0.8" in app.tempo["text"]
        app.fit(72)
        assert app.canvas.coords("piece-e2") == [324, 468]
        click(4,6)
        click(4,3)
        assert not app.game.moves
        app.times[1].invoke()
        wait(lambda: not app.busy)
        click(4,6)
        click(4,4)
        wait(lambda: not app.busy)
        assert app.game.moves[0] == "e2e4" and app.log.size() == 1
        app.controls["stop"].invoke()
        wait(lambda: app.status["text"] == "已暂停")
        app.controls["stop"].invoke()
        wait(lambda: not app.busy)
        app.colors["b"].invoke()
        wait(lambda: not app.busy)
        assert app.square(0,0) == "h1" and len(app.game.moves) == 1
        app.colors["b"].invoke()
        app.modes["daily"].invoke()
        app.colors["w"].invoke()
        wait(lambda: not app.busy)
        assert not app.game.moves and not app.log.size()
        app.tools["settings"].invoke()
        settings = app.dialog
        settings.threads.set("13")
        settings.apply()
        assert settings.error.get()
        settings.reset()
        assert settings.threads.get() == "6"
        settings.threads.set("2")
        settings.memory.set("64")
        settings.pace.set("fixed")
        settings.seconds.set("7")
        settings.ponder.set(True)
        settings.limit.set("5")
        settings.apply()
        wait(lambda: not app.busy)
        assert app.worker.engine.limits == (2, 64)
        assert app.game.seconds == 7 and app.game.ponder_seconds == 5
        assert app.worker.engine.ponder
        app.modes["high"].invoke()
        wait(lambda: not app.busy)
        assert app.game.limits == (10, 2048)
        app.modes["daily"].invoke()
        wait(lambda: not app.busy)
        assert app.worker.engine.limits == (2, 64)
        app.times[30].invoke()
        wait(lambda: not app.busy)
        click(4, 6)
        click(4, 4)
        wait(lambda: app.status["text"] == "引擎思考中")
        app.tools["undo"].invoke()
        wait(lambda: not app.busy)
        assert not app.log.size() and not app.worker.engine.active
        original = app.game
        app.tools["editor"].invoke()
        editor = app.dialog
        print("Editor", editor.winfo_reqwidth(), editor.winfo_reqheight())
        editor.clear()
        editor.apply()
        assert editor.error.get()
        editor.cancel()
        wait(lambda: not app.busy)
        assert app.game == original
        app.tools["editor"].invoke()
        editor = app.dialog
        editor.clear()
        for piece, i, j in [("K", 4, 7), ("k", 4, 0), ("p", 4, 1)]:
            editor.palette[piece].invoke()
            editor.place(SimpleNamespace(x=i*editor.size, y=j*editor.size))
        editor.human.set("b")
        editor.side.set("b")
        editor.full.set("23")
        assert editor.fen.get() == "4k3/4p3/8/8/8/8/8/4K3 b - - 0 23"
        editor.apply()
        wait(lambda: not app.busy)
        assert app.pos.side == "b" and app.game.human == "b"
        app.times[1].invoke()
        wait(lambda: not app.busy)
        click(3, 6)
        click(3, 4)
        wait(lambda: not app.busy)
        assert app.game.moves[0] == "e7e5" and app.log.size() == 2
        assert app.log.get(0).split() == ["23.", "e7e5"]
        app.tools["undo"].invoke()
        wait(lambda: not app.busy)
        assert not app.log.size() and app.pos.fen == app.game.start
        app.tools["editor"].invoke()
        editor = app.dialog
        editor.fen.set("bad")
        editor.apply()
        assert editor.error.get()
        custom = "7k/8/5KQ1/8/8/8/8/8 w - - 0 42"
        editor.fen.set(custom)
        editor.import_fen()
        editor.human.set("w")
        editor.apply()
        wait(lambda: not app.busy)
        assert app.pos.fen == custom
        click(6, 2)
        click(6, 1)
        wait(lambda: app.result.startswith("将死"))
        app.tools["undo"].invoke()
        wait(lambda: not app.busy)
        assert app.pos.fen == custom
        app.controls["new"].invoke()
        wait(lambda: not app.busy)
        assert app.pos.fen == custom
        app.colors["w"].invoke()
        wait(lambda: not app.busy)
        assert len(app.pos.legal) == 20 and app.game.limits == (2, 64)
        app.times[30].invoke()
        wait(lambda: not app.busy)

        def point(i, j):
            return SimpleNamespace(x=int((i+.5)*app.size), y=int((j+.5)*app.size))

        app.press(point(4, 6))
        app.drag_piece(point(4, 4))
        app.release(point(4, 4))
        wait(lambda: app.state == "thinking" and app.last_stats is not None)
        assert app.game.moves == ("e2e4",)
        assert "Hash" in app.metrics["text"]
        app.controls["now"].invoke()
        wait(lambda: not app.busy)
        assert len(app.game.moves) == 2
        previous = app.game
        app.close()
        restored, _, _ = session.load(path)
        assert restored.moves == previous.moves
        root = tk.Tk()
        root.withdraw()
        app = App(root, path)
        wait(lambda: app.status["text"] == "已暂停")
        assert app.game.previous == previous.previous
        assert app.game.seconds == 30 and app.game.ponder_seconds == 5
        assert app.game.limits == (2, 64)
        app.controls["stop"].invoke()
        wait(lambda: not app.busy)
        assert app.game == previous
        print("Tk smoke OK")
    finally:
        app.close()
        temp.cleanup()
        assert not app.worker.is_alive()


if __name__ == "__main__":
    smoke()
