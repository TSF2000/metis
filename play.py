"""Offline desktop chess. Run with python play.py."""
from dataclasses import replace
from queue import Empty
import sqlite3
import time
import tkinter as tk

from match import Clock, Game, Player, MODES
from fen import START, pieces
from board import BG, PANEL, MINT, INK, MUTED, DARK, FONT, button, sprites, square, draw_board
from dialogs import Settings, Editor
import history
from review import Review
import session


class App:
    def __init__(self, root, path=None):
        self.root = root
        self.path = path
        self.history_path = path.with_name("history.sqlite3") if path else None
        self.review = None
        self.saved = None
        try:
            self.game, self.overrides, self.caps = session.load(path)
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            self.game, self.overrides, self.caps = Game(), {}, {}
            self.path = None  # Preserve a damaged file for manual recovery.
        self.dialog = None
        self.rev = 0
        self.started = None
        self.pos = self.selected = self.drag = None
        self.resize_job = self.animation = None
        self.busy = True
        self.result = ""
        self.state = "idle"
        self.last_stats = None
        self.last_search = "搜索"
        self.dragged_move = None
        self.root.title("Metis   /   Stockfish 19")
        root.configure(bg=BG)
        self.size = min(88, (root.winfo_screenheight()-125)//8,
                        (root.winfo_screenwidth()-380)//8)
        self.icons = sprites(self.size)
        n = self.size*8
        side = tk.Frame(root, bg=BG, width=304, height=n)
        side.pack(side="right", fill="y", padx=(0, 16), pady=14)
        side.pack_propagate(False)
        area = tk.Frame(root, width=n, height=n, bg=BG)
        area.pack(side="left", fill="both", expand=True, padx=16, pady=14)
        self.canvas = tk.Canvas(area, width=n, height=n, highlightthickness=0, bg=PANEL)
        self.canvas.place(relx=.5, rely=.5, anchor="center")
        area.bind("<Configure>", self.resize)
        self.canvas.bind("<Button-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.drag_piece)
        self.canvas.bind("<ButtonRelease-1>", self.release)

        def label(title, size=10, color=MUTED, bold=False):
            w = tk.Label(side, text=title, anchor="w", bg=BG, fg=color,
                         font=(FONT, size, "bold" if bold else "normal"))
            w.pack(fill="x")
            return w

        def group(items, action):
            row = tk.Frame(side, bg=BG)
            row.pack(fill="x", pady=(3, 7))
            buttons = {}
            for key, name in items:
                w = button(row, name, lambda k=key: action(k), width=1)
                w.pack(side="left", fill="x", expand=True, padx=1)
                buttons[key] = w
            return buttons

        header = tk.Frame(side, bg=BG)
        header.pack(fill="x", pady=(0, 2))
        self.brand = tk.Label(header, bg=BG, fg=MINT, font=(FONT, 10, "bold"))
        self.brand.pack(side="left")
        self.browse = button(header, "对局历史", self.open_history)
        self.archive = button(header, "保存本局", self.save_game)
        self.browse.pack(side="right")
        self.archive.pack(side="right", padx=4)
        if not self.history_path:
            self.browse.config(state="disabled")
        self.status = label("", 16, INK, True)
        self.detail = label("")
        self.origin = label("", 9)
        self.colors = group([("w", "执白新局"), ("b", "执黑新局")], self.restart)
        self.profile = label("")
        self.modes = group([(k, p.label) for k, p in MODES.items()], self.mode)
        self.tempo = label("", 9)
        self.times = group([(None, "渐进"), ("quick", "均衡"), (1, "1 秒"), (3, "3 秒"), (10, "10 秒"), (30, "30 秒")],
                           self.seconds)
        self.controls = group([("now", "立即走棋"), ("stop", "停止搜索"), ("new", "重新开局")], self.control)
        self.tools = group([("undo", "回退"), ("editor", "自定义棋局"), ("settings", "高级设置")],
                           self.tool)
        root.bind("<Control-z>", lambda event: self.tools["undo"].invoke())
        self.search_label = label("引擎性能", 9, MINT, True)
        self.metrics = tk.Label(side, bg=PANEL, fg=INK, padx=9, pady=6, anchor="w",
                                font=(FONT, 10), justify="left", text="深度  —      速度  —\n节点  —      Hash  —")
        self.metrics.pack(fill="x", pady=(3, 6))
        label("着法记录          白方              黑方", 9)
        self.log = tk.Listbox(side, font=("Consolas", 11), bg=PANEL, fg=INK,
                              selectbackground=DARK, bd=0, highlightthickness=0, height=3)
        self.footer = tk.Label(side, text="", font=(FONT, 9), fg=MUTED, bg=BG, anchor="w")
        self.footer.pack(side="bottom", fill="x", pady=(4, 0))
        if path and not self.path:
            self.footer.config(text="存档损坏，已保留原文件并停用保存", fg="#ffac95")
        self.log.pack(fill="both", expand=True, pady=(3, 0))
        root.minsize(805, 610)
        self.worker = Player()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.worker.start()
        self.submit(self.game, True)
        self.poll_job = root.after(15, self.poll)

    def resize(self, event):
        if self.resize_job:
            self.root.after_cancel(self.resize_job)
        size = max(24, min(event.width, event.height)//8)
        self.resize_job = self.root.after(90, self.fit, size)

    def fit(self, size):
        self.resize_job = None
        if size != self.size:
            self.size = size
            self.icons = sprites(size)
            self.canvas.config(width=size*8, height=size*8)
            self.draw()

    def open_history(self):
        if self.review is None or not self.review.winfo_exists():
            self.review = Review(self.root, self.history_path)
        else:
            self.review.deiconify()
            self.review.lift()
        self.review.focus_set()

    def save_game(self):
        try:
            ident = history.save(self.history_path, self.game, self.pos, self.result)
        except (OSError, sqlite3.Error, ValueError):
            self.footer.config(text="历史保存失败，请检查目录或稍后重试", fg="#ffac95")
            return
        self.footer.config(text=f"已保存至对局历史   ·   #{ident}", fg=MINT)
        if self.review is not None and self.review.winfo_exists():
            self.review.refresh()

    def autosave(self):
        if not self.path or self.saved == self.game:
            return
        try:
            session.save(self.path, self.game, self.overrides, self.caps)
            self.saved = self.game
            self.footer.config(text="已自动保存   ·   Ctrl+Z 回退", fg=MUTED)
        except OSError:
            self.footer.config(text="保存失败，请检查目录和磁盘空间", fg="#ffac95")

    def elapsed(self):
        return round((time.monotonic() - self.started)*1000) if self.started is not None else 0

    def settle(self, game):
        if self.started is not None and game.clock is self.game.clock:
            return replace(game, clock=game.clock.charge(self.pos.side, self.elapsed()))
        return game

    def submit(self, game, new=False):
        if not new:
            game = self.settle(game)
        self.started = None
        self.game = game
        self.rev += 1
        self.busy = True
        self.selected = None
        self.status.config(text="正在恢复…" if game.moves and not game.previous else "准备中…")
        self.detail.config(text="")
        self.controls["now"].config(state="disabled")
        if new:
            self.pos = None
            self.result = ""
            self.log.delete(0, "end")
            self.stats(None)
        threads, memory = game.limits
        cap = game.ponder_seconds
        hint = f"{cap} 秒" if cap > 0 else "不限" if cap else "关"
        self.profile.config(text=f"{threads} 线程   /   {memory} MiB   /   预判 {hint}",
                            fg=MINT if game.resources or game.ponder_limit is not None else MUTED)
        self.brand.config(text="SF 19 + BT4" if game.dual else "STOCKFISH  /  19")
        self.origin.config(text="双引擎 · 准备中" if game.dual else
                           "标准开局" if game.start == START else "自定义棋局 · 重新开局可重试",
                           fg=MUTED)
        self.tools["undo"].config(state="normal" if game.undo_index is not None else "disabled")
        self.archive.config(state="disabled")
        self.tools["editor"].config(state="disabled")
        for buttons, active in ((self.colors, game.human), (self.modes, game.mode),
                                (self.times, "clock" if game.clock else "quick" if game.quick else game.seconds)):
            for k, w in buttons.items():
                w.config(bg=MINT if k == active else PANEL, fg=BG if k == active else INK)
        self.controls["stop"].config(text="继续对弈" if game.paused else "停止搜索")
        self.worker.requests.put((self.rev, game, new))
        self.draw()

    def restart(self, human, start=START):
        clock = self.game.clock
        self.submit(Game(self.game.mode, human, self.game.seconds, quick=self.game.quick, dynamic=self.game.dynamic, start=start,
                         dual=self.game.dual, clock=Clock.fresh(clock.base, clock.inc) if clock else None,
                         resources=self.game.resources, ponder_limit=self.game.ponder_limit), True)

    def mode(self, key):
        if key != self.game.mode:
            self.submit(replace(self.game, mode=key, resources=self.overrides.get(key),
                                ponder_limit=self.caps.get(key)))

    def seconds(self, value):
        if self.game.clock and self.game.clock.result:
            self.detail.config(text="请先重新开局或回退，再切换用时")
            return
        quick = value == "quick"
        updated = replace(self.game, seconds=None if quick else value, quick=quick, clock=None)
        if updated != self.game:
            self.submit(updated)

    def control(self, key):
        if key == "new":
            self.restart(self.game.human, self.game.start)
        elif key == "now":
            self.worker.force_revision = self.rev
            self.controls["now"].config(state="disabled")
        elif self.state == "error":
            self.submit(self.game)
        else:
            self.submit(replace(self.game, paused=not self.game.paused))

    def tool(self, key):
        if self.dialog:
            return
        if key == "undo":
            self.submit(self.game.undo())
        elif key == "settings":
            self.dialog = Settings(self.root, self.game, self.apply_limits)
        elif key == "editor":
            original = self.game

            def finish(setup):
                self.dialog = None
                if setup:
                    self.restart(*setup)
                elif not original.paused:
                    self.submit(replace(self.game, paused=False))

            self.dialog = Editor(self.root, self.pos.fen, original.human, finish)
            if not original.paused:
                self.submit(replace(original, paused=True))

    def apply_limits(self, values):
        self.dialog = None
        if values is None:
            return
        limits, cap, seconds, quick, control, dynamic, dual = values
        clock = None
        if control:
            clock = self.game.clock
            base, inc = (x * 1000 for x in control)
            if not clock or (clock.base, clock.inc) != (base, inc):
                clock = Clock.fresh(base, inc)
        if self.game.clock and self.game.clock.result and clock != self.game.clock:
            self.detail.config(text="请先重新开局或回退，再切换用时")
            return
        mode = self.game.mode
        default = Game(mode)
        for mapping, value, preset in ((self.overrides, limits, default.limits),
                                       (self.caps, cap, default.ponder_seconds)):
            if value == preset:
                mapping.pop(mode, None)
            else:
                mapping[mode] = value
        game = replace(self.game, resources=self.overrides.get(mode),
                       ponder_limit=self.caps.get(mode), seconds=seconds, quick=quick, clock=clock,
                       dynamic=dynamic, dual=dual)
        if game != self.game:
            self.submit(game)

    def stats(self, data):
        self.last_stats = data
        if data:
            depth, nps, nodes, hashfull, ms = data
            line = (f"深度  {depth}      速度  {nps/1e6:.2f} 百万节点/秒\n"
                    f"节点  {nodes/1e6:.2f} M      Hash  {hashfull/10:.1f}%")
            self.search_label.config(text=f"引擎性能    /    {self.last_search}用时 {ms/1000:.2f} 秒")
        else:
            line = "深度  —      速度  —\n节点  —      Hash  —"
            self.search_label.config(text="引擎性能")
        self.metrics.config(text=line)

    def poll(self):
        while True:
            try:
                rev, kind, *data = self.worker.events.get_nowait()
            except Empty:
                break
            if rev != self.rev:
                continue
            if kind == "error":
                self.game = self.settle(self.game)
                self.started = None
                self.state = "error"
                self.busy = True
                self.status.config(text="引擎错误")
                self.detail.config(text=data[0], wraplength=295)
                self.controls["now"].config(state="disabled")
                self.controls["stop"].config(state="normal", text="重试")
            elif kind == "recovering":
                self.status.config(text="正在重启引擎…")
            elif kind == "dual":
                self.origin.config(text=data[0], fg="#edc573" if data[1] else MINT)
            elif kind == "depth":
                self.stats(data)
            elif kind == "capped":
                self.state = "capped"
                self.detail.config(text="预判已达上限 · 结果已保留")
            elif kind == "board":
                self.render(*data)
        if self.started is not None:
            clock = self.settle(self.game).clock
            self.show_clock(clock)
            if clock.result and self.pos.side == self.game.human:
                self.submit(replace(self.game, clock=clock))
        self.poll_job = self.root.after(15 if self.state in ("thinking", "hit") else 35, self.poll)

    def show_clock(self, clock):
        w, b = clock.remaining
        self.tempo.config(text=f"白 {w/1000:.1f} 秒   黑 {b/1000:.1f} 秒   +{clock.inc//1000}")

    def render(self, game, pos, result, state):
        old = self.pos
        self.game, self.pos, self.result, self.state = game, pos, result, state
        self.started = time.monotonic() if game.clock and not result and not game.paused else None
        self.last_search = "预判" if state == "ponder" else "搜索"
        self.busy = bool(result or game.paused or pos.side != game.human)
        title = result or ("已暂停" if game.paused else "引擎思考中" if self.busy
                           else "轮到你 · 被将军" if pos.check else "轮到你走")
        self.status.config(text=title)
        if game.dual and (game.paused or result):
            self.origin.config(text="双引擎 · 已结束" if result else "双引擎 · 已暂停", fg=MUTED)
        hints = {"book": "开局库命中", "capped": "已保留预判结果", "idle": "点击或拖动棋子", "ponder": "正在后台预判",
                 "hit": "预判命中", "thinking": "正在搜索", "forced": "唯一合法走法"}
        self.detail.config(text="点击重新开局或回退" if result else
                           "点击继续对弈恢复棋局" if game.paused else hints[state])
        number = int(pos.fen.split()[5])
        pacing = "均衡" if game.quick else "渐进" if game.seconds is None else "固定"
        if game.clock:
            self.show_clock(game.clock)
        else:
            if game.dynamic and not game.seconds and game.budget_ms(pos) > replace(game, dynamic=False).budget_ms(pos):
                pacing += "加时"
            self.tempo.config(text=f"第 {number} 回合   /   {pacing}用时   {game.budget_ms(pos)/1000:g} 秒")
        self.controls["stop"].config(state="disabled" if result else "normal")
        self.controls["now"].config(state="normal" if state in ("thinking", "hit") else "disabled")
        if self.history_path:
            self.archive.config(state="normal")
        self.tools["editor"].config(state="normal")
        self.tools["undo"].config(state="normal" if game.undo_index is not None else "disabled")
        self.log.delete(0, "end")
        for row in game.move_rows():
            self.log.insert("end", row)
        self.log.yview_moveto(1)
        if state in ("thinking", "forced", "book"):
            self.stats(None)
        self.draw()
        if old and game.moves and game.previous and game.previous[-1] == old.key:
            last = game.moves[-1]
            if last != self.dragged_move:
                self.animate(last)
        self.dragged_move = None
        self.autosave()

    def square(self, x, y):
        return square(x, y, self.game.human == "b")

    def draw(self):
        if self.animation:
            self.root.after_cancel(self.animation)
            self.animation = None
        self.drag = None
        if not self.pos:
            self.canvas.delete("all")
            return
        last = self.game.moves[-1] if self.game.moves else ""
        targets = {m[2:4] for m in self.pos.legal if m[:2] == self.selected}
        king = "K" if self.pos.side == "w" else "k"
        draw_board(self.canvas, self.size, self.icons, pieces(self.pos.fen),
                   self.game.human == "b", last, self.selected, targets,
                   king if self.pos.check else None)

    def animate(self, move):
        tag = "piece-"+move[2:4]
        coords = self.canvas.coords(tag)
        if not coords:
            return
        x, y = coords
        scale = self.size * (1 if self.game.human == "w" else -1)
        dx = (ord(move[0])-ord(move[2]))*scale
        dy = (int(move[3])-int(move[1]))*scale
        start = time.monotonic()
        self.canvas.tag_raise(tag)

        def frame():
            left = max(0, 1-(time.monotonic()-start)/.115)**2
            self.canvas.coords(tag, x+dx*left, y+dy*left)
            self.animation = self.root.after(12, frame) if left else None
        frame()

    def press(self, event):
        self.click(event)
        if not self.busy and self.selected:
            self.drag = (event.x, event.y, self.selected)

    def drag_piece(self, event):
        if self.drag:
            x, y, sq = self.drag
            if abs(event.x-x)+abs(event.y-y) > 4:
                tag = "piece-"+sq
                self.canvas.tag_raise(tag)
                self.canvas.coords(tag, event.x, event.y)

    def release(self, event):
        if not self.drag:
            return
        _, _, sq = self.drag
        self.draw()
        if (0 <= event.x < self.size*8 and 0 <= event.y < self.size*8 and
                self.square(event.x//self.size, event.y//self.size) != sq):
            self.dragged_move = sq + self.square(event.x//self.size, event.y//self.size)
            self.click(event)
            if not self.busy:
                self.dragged_move = None

    def click(self, event):
        if self.busy or self.dialog:
            return
        sq = self.square(event.x//self.size, event.y//self.size)
        legal = self.pos.legal
        choices = [m for m in legal if m[:2] == self.selected and m[2:4] == sq]
        if len(choices) > 1:
            menu = tk.Menu(self.root, tearoff=False, font=(FONT, 12))
            for suffix, name in zip("qrbn", "后车象马"):
                move = self.selected + sq + suffix
                menu.add_command(label="升变为"+name, command=lambda m=move: self.play(m))
            menu.tk_popup(event.x_root, event.y_root)
        elif choices:
            self.play(choices[0])
        else:
            self.selected = sq if sq != self.selected and any(m.startswith(sq) for m in legal) else None
            self.draw()

    def play(self, move):
        if not self.busy:
            self.submit(self.game.play(self.pos, move, self.elapsed()))

    def close(self):
        self.root.withdraw()
        self.root.after_cancel(self.poll_job)
        if self.resize_job:
            self.root.after_cancel(self.resize_job)
        if self.animation:
            self.root.after_cancel(self.animation)
        if not self.game.moves or self.game.previous:
            self.game = self.settle(self.game)
            self.autosave()
        self.worker.requests.put(None)
        self.worker.join()
        self.root.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    App(window, session.SESSION)
    window.mainloop()
