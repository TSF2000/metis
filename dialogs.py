"""Modal engine settings and a standard chess position editor."""
import tkinter as tk

from analyze import MODES, check_resources
from board import BG, INK, MINT, MUTED, PANEL, FONT, button, square, draw_board, sprites
from fen import START, CASTLES, pieces, layout, validate_fen


def row(parent, pad=4):
    frame = tk.Frame(parent, bg=BG)
    frame.pack(fill="x", pady=pad)
    return frame


def label(parent, text, title=False):
    return tk.Label(parent, text=text, bg=BG, fg=INK if title else MUTED,
                    font=(FONT, 13, "bold") if title else (FONT, 10), anchor="w")


def entry(parent, var, width=7):
    return tk.Entry(parent, textvariable=var, width=width, font=("Consolas", 11),
                    bg=PANEL, fg=INK, insertbackground=INK, relief="flat")


class Dialog(tk.Toplevel):
    def __init__(self, parent, title, finish):
        super().__init__(parent, bg=BG, padx=16, pady=14)
        self.withdraw()
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.finish = finish
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", lambda _: self.cancel())
        self.error = tk.StringVar(self)

    def show(self):
        self.update_idletasks()
        if self.master.state() == "withdrawn":  # Hidden-window UI tests
            return
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = self.master.winfo_rootx() + (self.master.winfo_width()-w)//2
        y = self.master.winfo_rooty() + (self.master.winfo_height()-h)//2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.deiconify()
        self.grab_set()
        self.focus_set()

    def actions(self, text, reset=None):
        bar = row(self)
        if reset:
            button(bar, "恢复档位默认值", reset).pack(side="left")
        button(bar, text, self.apply, True, width=12).pack(side="right")
        button(bar, "取消", self.cancel, width=8).pack(side="right", padx=6)
        if not reset:
            tk.Label(bar, textvariable=self.error, fg="#ffac95", bg=BG,
                     anchor="w", font=(FONT, 10)).pack(side="left", fill="x", expand=True)

    def cancel(self):
        self.done(None)

    def done(self, value):
        self.destroy()
        self.finish(value)


class Settings(Dialog):
    def __init__(self, parent, game, finish):
        super().__init__(parent, "高级设置", finish)
        self.profile = MODES[game.mode]
        self.threads, self.memory = [tk.StringVar(self, str(n)) for n in game.limits]
        self.ponder = tk.BooleanVar(self, bool(game.ponder_preference))
        self.limit = tk.StringVar(self, str(max(0, game.ponder_preference or 30)))
        self.dynamic = tk.BooleanVar(self, game.dynamic)
        self.dual = tk.BooleanVar(self, game.dual)
        self.pace = tk.StringVar(self, "clock" if game.clock else "quick" if game.quick
                                 else "fixed" if game.seconds else "normal")
        self.base = tk.StringVar(self, str(game.clock.base // 1000 if game.clock else 300))
        self.inc = tk.StringVar(self, str(game.clock.inc // 1000 if game.clock else 2))
        self.seconds = tk.StringVar(self, str(game.seconds or 3))
        label(self, f"{self.profile.label}  /  引擎资源", True).pack(anchor="w", pady=(0, 8))
        for name, var, hint in (("线程数", self.threads, "1 – 12"),
                                ("Hash 缓存 (MiB)", self.memory, "1 – 8192")):
            bar = row(self)
            label(bar, name).pack(side="left")
            field = entry(bar, var, 10)
            field.pack(side="right", ipady=5)
            label(bar, hint).pack(side="right", padx=15)
        bar = row(self, 1)
        button(bar, "轻载 2 线程 / 256 MiB", lambda: self.preset(2, 256, 0)).pack(side="left")
        button(bar, "6 线程 / 1024 MiB", lambda: self.preset(6, 1024, 3)).pack(side="right")
        def toggle(parent, text, var, action=None):
            tk.Checkbutton(parent, text=text, variable=var, bg=BG, fg=MINT,
                           activebackground=BG, activeforeground=INK, selectcolor=PANEL,
                           command=action, font=(FONT, 10)).pack(side="left")

        bar = row(self)
        self.cap_field = entry(bar, self.limit)
        toggle(bar, "后台预判", self.ponder, self.sync)
        self.cap_field.pack(side="right", ipady=4)
        label(bar, "上限（秒）").pack(side="right")
        label(self, "1–600 秒，0 表示不限时。到时保留预测结果。").pack(anchor="w")
        toggle(row(self, 1), "双引擎增强实战 · Stockfish 19 + Lc0 BT4 (GPU)", self.dual)
        label(self, "思考节奏  /  所有档位", True).pack(anchor="w", pady=(14, 2))
        bar = row(self)
        self.time_field = entry(bar, self.seconds)
        for key, name in (("normal", "渐进"), ("quick", "均衡"), ("fixed", "固定")):
            tk.Radiobutton(bar, text=name, variable=self.pace, value=key, command=self.sync,
                           bg=BG, fg=MINT, selectcolor=PANEL, font=(FONT, 10)).pack(side="left")
        self.time_field.pack(side="right", ipady=4)
        label(bar, "秒（1–300）").pack(side="right")
        bar = row(self)
        tk.Radiobutton(bar, text="棋钟", variable=self.pace, value="clock", command=self.sync,
                       bg=BG, fg=MINT, selectcolor=PANEL, font=(FONT, 10)).pack(side="left")
        self.clock_fields = []
        for text, var in (("每方秒数", self.base), ("每步加秒", self.inc)):
            label(bar, text).pack(side="left", padx=5)
            field = entry(bar, var, 5)
            field.pack(side="left", ipady=4)
            self.clock_fields.append(field)
        label(self, "棋钟模式关闭预判，双方超时判负。更改时限重置余时。").pack(anchor="w")
        label(self, "从第 1、6、11、21、31、41 回合起，按段用时（秒）").pack(anchor="w")
        label(self, "渐进   0.6 / 1.5 / 3 / 5 / 7 / 9").pack(anchor="w")
        label(self, "均衡   0.8 / 1.6 / 2.8 / 3.6 / 4.2 / 5").pack(anchor="w")
        toggle(row(self, 1), "动态加时（仅渐进、均衡，被将军或可升变）", self.dynamic)
        tk.Label(self, textvariable=self.error, fg="#ffac95", bg=BG,
                 font=(FONT, 10)).pack(anchor="w", pady=3)
        self.actions("应用", self.reset)
        self.bind("<Return>", lambda _: self.apply())
        self.sync()
        self.show()

    def sync(self):
        for field in self.clock_fields:
            field.config(state="normal" if self.pace.get() == "clock" else "disabled")
        self.cap_field.config(state="normal" if self.ponder.get() else "disabled")
        self.time_field.config(state="disabled" if self.pace.get() != "fixed" else "normal")

    def preset(self, threads, memory, cap):
        self.threads.set(threads)
        self.memory.set(memory)
        self.ponder.set(bool(cap))
        self.limit.set(str(cap or 30))
        self.sync()

    def reset(self):
        self.threads.set(self.profile.threads)
        self.memory.set(self.profile.hash_mib)
        self.ponder.set(self.profile.ponder)
        self.dual.set(False)
        self.limit.set("30")
        self.sync()
        self.error.set("")

    def apply(self):
        try:
            values = (int(self.threads.get()), int(self.memory.get()))
            cap = int(self.limit.get()) if self.ponder.get() else 0
            seconds = None if self.pace.get() != "fixed" else int(self.seconds.get())
            clock = (int(self.base.get()), int(self.inc.get())) if self.pace.get() == "clock" else None
        except ValueError:
            self.error.set("请填写整数")
            return
        try:
            check_resources(*values)
            if clock and not (1 <= clock[0] <= 7200 and 0 <= clock[1] <= 60):
                raise ValueError("每方 1–7200 秒，每步加 0–60 秒")
            if not 0 <= cap <= 600:
                raise ValueError("预判上限应为 0–600 秒")
            if seconds is not None and not 1 <= seconds <= 300:
                raise ValueError("每步固定用时应为 1–300 秒")
        except ValueError as exc:
            self.error.set(str(exc))
            return
        self.done((values, cap if cap or not self.ponder.get() else -1, seconds,
                   self.pace.get() == "quick", clock, self.dynamic.get(), self.dual.get()))


class Editor(Dialog):
    def __init__(self, parent, fen, human, finish):
        super().__init__(parent, "自定义棋局", finish)
        self.current = fen
        self.size = min(68, (parent.winfo_screenheight()-210)//8,
                        (parent.winfo_screenwidth()-430)//8)
        self.icons = sprites(self.size)
        self.small = sprites(35)
        self.side = tk.StringVar(self)
        self.human = tk.StringVar(self, human)
        self.rights = {k: tk.BooleanVar(self) for k in CASTLES}
        self.ep, self.half, self.full, self.fen = (tk.StringVar(self) for _ in range(4))
        body = row(self, 0)
        self.canvas = tk.Canvas(body, width=self.size*8, height=self.size*8,
                                bg=PANEL, highlightthickness=0)
        self.canvas.pack(side="left")
        self.canvas.bind("<Button-1>", self.place)
        self.canvas.bind("<Button-3>", lambda e: self.place(e, erase=True))
        tools = tk.Frame(body, bg=BG)
        tools.pack(side="left", padx=(16, 0), fill="both", expand=True)
        label(tools, "摆放棋子", True).pack(anchor="w")
        label(tools, "选棋后点击棋盘放置，右键清除。白方在下。").pack(anchor="w")
        self.palette = {}
        for name, army in (("白", "KQRBNP"), ("黑", "kqrbnp")):
            bar = row(tools, 2)
            label(bar, name).pack(side="left", padx=(0, 4))
            for p in army:
                w = button(bar, "", lambda key=p: self.pick(key), image=self.small[p])
                w.pack(side="left", fill="x", expand=True, padx=1)
                self.palette[p] = w
        bar = row(tools)
        self.palette[""] = button(bar, "橡皮擦", lambda: self.pick(""))
        self.palette[""].pack(side="left", fill="x", expand=True)
        button(bar, "清空棋盘", self.clear).pack(side="left", fill="x", expand=True, padx=4)
        button(bar, "标准开局", lambda: self.load(START)).pack(side="left", fill="x", expand=True)
        self.pick("K")
        for name, var in (("轮到谁走", self.side), ("你执哪方", self.human)):
            bar = row(tools, 2)
            label(bar, name).pack(side="left")
            for key, text in (("w", "白方"), ("b", "黑方")):
                tk.Radiobutton(bar, text=text, variable=var, value=key, indicatoron=False,
                               font=(FONT, 10), bd=0, bg=PANEL, fg=INK, selectcolor="#387561",
                               activebackground="#387561", activeforeground=INK, width=9,
                               pady=4).pack(side="left", expand=True, padx=(6, 0), fill="x")
        label(tools, "王车易位权").pack(anchor="w", pady=(7, 0))
        bar = row(tools, 1)
        for key, text in zip(CASTLES, ("白短", "白长", "黑短", "黑长")):
            tk.Checkbutton(bar, text=text, variable=self.rights[key], bg=BG, fg=INK,
                           selectcolor=PANEL, activebackground=BG, activeforeground=MINT,
                           font=(FONT, 10)).pack(side="left", expand=True)
        bar = row(tools)
        for name, var in (("过路格", self.ep), ("半回合", self.half), ("回合号", self.full)):
            field = tk.Frame(bar, bg=BG)
            field.pack(side="left", expand=True, fill="x", padx=(0, 5))
            label(field, name).pack(anchor="w")
            entry(field, var).pack(fill="x", ipady=3)
        label(tools, "无吃过路兵目标格时填 -").pack(anchor="w")
        button(tools, "还原到当前对局", lambda: self.load(self.current)).pack(fill="x", pady=6)
        label(tools, "开始后将替换原对局，取消可返回。").pack(anchor="w")
        bar = row(self, 7)
        label(bar, "FEN").pack(side="left")
        self.input = entry(bar, self.fen, 45)
        self.input.pack(side="left", fill="x", expand=True, padx=8, ipady=6)
        self.input.bind("<Return>", lambda _: self.import_fen())
        self.input.bind("<Control-a>", self.select_all)
        button(bar, "载入", self.import_fen, width=6).pack(side="left")
        button(bar, "复制", self.copy, width=6).pack(side="left", padx=(4, 0))
        self.actions("开始对弈")
        self.load(fen)
        for var in (self.side, *self.rights.values(), self.ep, self.half, self.full):
            var.trace_add("write", self.refresh)
        self.show()

    def select_all(self, event):
        self.input.select_range(0, "end")
        return "break"

    def pick(self, piece):
        self.selected = piece
        for key, w in self.palette.items():
            w.config(bg=MINT if key == piece else "#93a6ad" if key else PANEL,
                     fg=BG if key == piece else INK)

    def load(self, fen):
        placement, side, rights, ep, half, full = fen.split()
        self.board = pieces(placement)
        self.side.set(side)
        for key, var in self.rights.items():
            var.set(key in rights)
        self.ep.set(ep)
        self.half.set(half)
        self.full.set(full)
        self.redraw()

    def clear(self):
        self.load("8/8/8/8/8/8/8/8 w - - 0 1")
        self.pick("K")

    def place(self, event, erase=False):
        if not (0 <= event.x < 8*self.size and 0 <= event.y < 8*self.size):
            return
        sq = square(event.x//self.size, event.y//self.size)
        p = "" if erase else self.selected
        if p in ("k", "K"):
            self.board = {s: v for s, v in self.board.items() if v != p}
        if p:
            self.board[sq] = p
        else:
            self.board.pop(sq, None)
        for key, (king, rook) in CASTLES.items():
            if sq in (king, rook) or p == ("K" if key.isupper() else "k"):
                self.rights[key].set(False)
        self.ep.set("-")
        self.half.set(0)
        self.redraw()

    def redraw(self):
        draw_board(self.canvas, self.size, self.icons, self.board)
        self.refresh()

    def refresh(self, *_):
        flags = "".join(k for k, v in self.rights.items() if v.get()) or "-"
        self.fen.set(" ".join((layout(self.board), self.side.get(), flags,
                               self.ep.get(), self.half.get(), self.full.get())))
        self.error.set("")

    def import_fen(self):
        try:
            value = validate_fen(self.fen.get())
        except ValueError as exc:
            self.error.set(str(exc))
            return
        self.load(value)
        return value

    def copy(self):
        value = self.import_fen()
        if value:
            self.clipboard_clear()
            self.clipboard_append(value)
            self.error.set("已复制 FEN")

    def apply(self):
        value = self.import_fen()
        if value:
            self.done((self.human.get(), value))
