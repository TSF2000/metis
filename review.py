"""Non-modal, read-only history viewer."""
from queue import Empty
import sqlite3
import tkinter as tk

from board import BG, PANEL, MINT, INK, DARK, FONT, button, sprites, draw_board
from fen import pieces
import history
from metis_priority import PLAY, present
from opinions import Opinions, Request
from score_cache import ScoreCache
from scoring import Analysis, FAST, DEEP


class Review(tk.Toplevel):
    def __init__(self, root, path):
        super().__init__(root, bg=BG)
        self.title("Metis   /   对局历史 · 只读复盘")
        self.path = path
        self.replay = None
        self.index = 0
        self.job = self.timer = None
        self.worker = self.request = self.opinion_timer = self.opinion = None
        self.cache = {}
        self.grades = {}
        self.size = min(76, (root.winfo_screenheight()-214)//8,
                        (root.winfo_screenwidth()-440)//8)
        self.icons = sprites(self.size)
        n = self.size * 8
        left = tk.Frame(self, bg=BG)
        left.pack(side="left", padx=14, pady=14)
        self.canvas = tk.Canvas(left, width=n, height=n, bg=PANEL, highlightthickness=0)
        self.canvas.pack()
        self.detail = tk.Label(left, bg=PANEL, fg=INK, anchor="w", justify="left",
                               padx=10, height=3, width=1, font=(FONT, 10))
        self.detail.pack(fill="x", pady=(8, 0))
        side = tk.Frame(self, bg=BG, width=380, height=n+70)
        side.pack(side="right", fill="y", padx=(0, 14), pady=14)
        side.pack_propagate(False)

        def label(title):
            w = tk.Label(side, text=title, bg=BG, fg=MINT, font=(FONT, 11, "bold"), anchor="w")
            w.pack(fill="x", pady=4)
            return w

        def listing(action):
            frame = tk.Frame(side, bg=PANEL)
            frame.pack(fill="both", expand=True)
            scroll = tk.Scrollbar(frame)
            scroll.pack(side="right", fill="y")
            box = tk.Listbox(frame, bg=PANEL, fg=INK, selectbackground=DARK,
                             selectforeground=BG, font=(FONT, 10), height=4, bd=0,
                             highlightthickness=0, exportselection=False, yscrollcommand=scroll.set)
            scroll.config(command=box.yview)
            box.pack(fill="both", expand=True)
            box.bind("<<ListboxSelect>>", lambda e: action(box.curselection()[0])
                     if box.curselection() else None)
            return box

        label("对局历史    /    最新保存优先")
        self.entries = listing(self.select)
        self.status = label("")
        self.moves = listing(self.show)
        row = tk.Frame(side, bg=BG)
        row.pack(fill="x", pady=(8, 0))
        self.nav = []

        def shortcut(widget):
            widget.invoke()
            return "break"

        for name, key, action in [
                ("起点", "Home", lambda: self.show(0)),
                ("上一手", "Left", lambda: self.show(self.index-1)),
                ("下一手", "Right", lambda: self.show(self.index+1)),
                ("末手", "End", lambda: self.show(len(self.replay.moves)))]:
            w = button(row, name, action, width=1)
            w.pack(side="left", expand=True, fill="x", padx=1)
            self.nav.append(w)
            for target in (self, self.entries, self.moves):
                target.bind("<"+key+">", lambda e, b=w: shortcut(b))
        actions = tk.Frame(side, bg=BG)
        actions.pack(fill="x", pady=(6, 0))
        self.run = button(actions, "整局评分", self.toggle, primary=True, width=1)
        self.deep = button(actions, "加深本手", lambda: self.start([self.index], DEEP), width=1)
        self.jump = button(actions, "下一处失误", self.next_issue, width=1)
        for w in (self.run, self.deep, self.jump):
            w.pack(side="left", fill="x", expand=True, padx=1)
        self.progress = tk.Label(side, bg=BG, fg=MINT, anchor="w", font=(FONT, 9))
        self.progress.pack(fill="x", pady=(4, 0))
        compare = tk.Frame(side, bg=PANEL)
        compare.pack(fill="x", pady=(5, 0))
        self.ask = button(compare, "对比本手", self.compare)
        self.ask.pack(side="left")
        self.verdict = tk.Label(compare, bg=PANEL, fg=INK, anchor="w", justify="left",
                                font=(FONT, 9), height=2)
        self.verdict.pack(side="left", padx=6)
        self.bind("<Escape>", lambda e: self.destroy())
        self.refresh()

    def reset_opinion(self):
        if self.request:
            self.request.cancel.set()
            self.request = None
        if self.opinion_timer is not None:
            self.after_cancel(self.opinion_timer)
            self.opinion_timer = None
        self.opinion = None

    def compare(self):
        if self.request:
            self.reset_opinion()
        elif self.replay and self.index:
            if not self.worker:
                self.worker = Opinions()
                self.worker.start()
            grade = self.grades.get(self.index)
            self.request = Request(self.replay, self.index, grade.best.move if grade else "")
            self.worker.pending.put(self.request)
            self.poll_opinion()
        self.display_opinion()

    def poll_opinion(self):
        self.opinion_timer = None
        try:
            self.opinion = self.request.result.get_nowait()
        except Empty:
            self.display_opinion()
            self.opinion_timer = self.after(80, self.poll_opinion)
            return
        self.request = None
        self.display_opinion()

    def display_opinion(self):
        enabled = self.replay and self.index
        self.ask.config(text="停止对比" if self.request else "对比本手",
                        state="normal" if enabled else "disabled")
        text = "Stockfish 19 与 Lc0 BT4\n" + ("比较落子前的首选" if enabled else "请先选择一手棋")
        color = INK
        if self.request:
            text = ("实战优先 · 暂停或终局后继续" if present(PLAY) else
                    "正在比较落子前的首选…\n首次加载 BT4 可能较慢")
        elif self.opinion:
            best, move, error = self.opinion
            grade = self.grades.get(self.index)
            if grade:
                best = grade.best.move
            if error:
                text = error + "\n仍可使用原评分功能"
                color = "#ffac95"
            else:
                color = MINT if best == move else "#edc573"
                text = f"Stockfish 19  {best}    Lc0 BT4  {move}\n"
                text += "落子前 · 首选一致" if best == move else "落子前 · 首选有分歧"
        self.verdict.config(text=text, fg=color)

    def cancel_job(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        if self.job:
            self.job.cancel.set()
            self.job = None

    def destroy(self):
        self.reset_opinion()
        if self.worker:
            self.worker.pending.put(None)
        self.cancel_job()
        super().destroy()

    def toggle(self):
        if self.job:
            self.job.cancel.set()
            self.run.config(text="停止中…", state="disabled")
            return
        pending = [i for i in range(1, len(self.labels)) if i not in self.grades]
        self.start(pending, FAST)

    def start(self, plies, nodes):
        if self.job or not plies:
            return
        self.job = Analysis(self.replay, plies, nodes, self.store)
        self.job.start()
        self.poll()

    def poll(self):
        self.timer = None
        job = self.job
        done = not job.is_alive()
        while True:
            try:
                i, grade = job.results.get_nowait()
            except Empty:
                break
            self.grades[i] = grade
            self.moves.delete(i)
            self.moves.insert(i, self.row_text(i))
            self.tint(i)
            if self.index == i:
                self.moves.selection_set(i)
                self.moves.activate(i)
        if done:
            self.job = None
        else:
            self.timer = self.after(80, self.poll)
        self.update_scores()
        if not done and present(PLAY):
            self.progress.config(text="实战优先 · 暂停或终局后继续")
        if done and job.error:
            self.progress.config(text="评分失败，可重试 · " + job.error, fg="#ffac95")
        elif done and job.cancel.is_set():
            self.progress.config(text="已停止 · " + self.progress["text"])

    def row_text(self, i):
        grade = self.grades.get(i)
        text = self.labels[i]
        if grade:
            text += "     " + grade.label
            if grade.loss:
                text += f"   −{grade.loss/100:.2f}"
        return text

    def tint(self, i):
        grade = self.grades.get(i)
        if grade and grade.flagged:
            color = "#edc573" if grade.label == "不精确" else "#ff9985"
            self.moves.itemconfig(i, fg=color)

    def next_issue(self):
        issues = sorted(i for i, grade in self.grades.items() if grade.flagged)
        if issues:
            self.show(next((i for i in issues if i > self.index), issues[0]))

    def update_scores(self):
        self.display_opinion()
        total = len(self.replay.moves)
        count = len(self.grades)
        first_is_human = self.replay.start.split()[1] == self.replay.human
        issues = [i for i, grade in self.grades.items() if grade.flagged]
        flagged = len(issues)
        own = sum((i % 2 == 1) == first_is_human for i in issues)
        self.jump.config(state="normal" if flagged else "disabled")
        self.deep.config(state="normal" if self.index and not self.job else "disabled")
        if self.job:
            prefix = "加深中 · 25 万" if self.job.nodes == DEEP else "分析中 · 2.5 万"
            if not self.job.cancel.is_set():
                self.run.config(text="停止评分", state="normal")
        else:
            prefix = "已评分" if count else "快速 2.5 万 / 加深 25 万"
            self.run.config(text="继续评分" if 0 < count < total else "整局评分",
                            state="normal" if count < total else "disabled")
        if self.store.failed:
            prefix = "缓存不可用·仅内存"
        self.progress.config(text=f"{prefix}   {count}/{total}   ·   标记  我方 {own}  对手 {flagged-own}",
                             fg="#ffac95" if self.store.failed else MINT)
        grade = self.grades.get(self.index)
        if not grade:
            self.detail.config(text="选择着法查看评分，或点「整局评分」分析双方。\n"
                                    "分数以落子方为准，正值有利。浅搜结果仅供参考。")
            return
        best, played = grade.best, grade.played
        loss = "" if grade.loss is None else f"   损失 {grade.loss/100:.2f} 兵"
        reply = "   对手可走 " + played.reply if played.reply else ""
        self.detail.config(text=f"{grade.label}{loss}   ·   {grade.nodes:,} 节点 / 搜索\n"
                           f"首选 {best.move}  {best.score}    实战 {played.move}  {played.score}{reply}\n"
                           "落子方视角   ·   正值有利，M+ 将杀对手，M− 被将杀")

    def clear(self, message):
        self.reset_opinion()
        self.cancel_job()
        self.grades = {}
        self.run.config(text="整局评分")
        for w in (self.run, self.deep, self.jump):
            w.config(state="disabled")
        self.detail.config(text="")
        self.progress.config(text="")
        self.replay = None
        self.display_opinion()
        self.canvas.delete("all")
        self.moves.delete(0, "end")
        self.status.config(text=message)
        for w in self.nav:
            w.config(state="disabled")

    def refresh(self):
        self.entries.delete(0, "end")
        try:
            self.rows = history.games(self.path)
        except (OSError, sqlite3.Error):
            self.clear("无法读取历史，请检查文件或稍后重试")
            return
        for ident, saved, human, count, result, custom in self.rows:
            side = "白" if human == "w" else "黑"
            kind = "自定义" if custom else "标准"
            outcome = str(result).split(" · ")[-1] if result else "未完"
            self.entries.insert("end", f"#{ident}  {str(saved)[2:16]}  执{side}  {kind}  {count} 手  {outcome}")
        if self.rows:
            self.select(0)
        else:
            self.clear("暂无记录，请在主窗口点「保存本局」")

    def select(self, i):
        self.entries.selection_clear(0, "end")
        self.entries.selection_set(i)
        self.entries.activate(i)
        self.entries.see(i)
        self.clear("该记录无法读取，请选择其他对局")
        try:
            self.replay = history.load(self.path, self.rows[i][0])
        except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError):
            return
        self.store = ScoreCache(self.path.with_name("review_scores.sqlite3"), self.replay)
        self.grades = self.cache.setdefault(self.store.key, {})
        for ply, grade in self.store.load().items():
            if ply not in self.grades or self.grades[ply].nodes <= grade.nodes:
                self.grades[ply] = grade
        self.labels = list(self.replay.labels())
        for j in range(len(self.labels)):
            self.moves.insert("end", self.row_text(j))
            self.tint(j)
        self.show(0)

    def show(self, i):
        game = self.replay
        if not game or not 0 <= i <= len(game.moves):
            return
        if self.index != i:
            self.reset_opinion()
        self.index = i
        self.update_scores()
        self.moves.selection_clear(0, "end")
        self.moves.selection_set(i)
        self.moves.activate(i)
        self.moves.see(i)
        last = game.moves[i-1] if i else ""
        draw_board(self.canvas, self.size, self.icons, pieces(game.layouts[i]), game.human == "b", last)
        detail = (game.result or "未完") if i == len(game.moves) else "← → 逐手查看"
        self.status.config(text=f"第 {i} / {len(game.moves)} 手    ·    {detail}")
        for w, enabled in zip(self.nav, (i, i, i < len(game.moves), i < len(game.moves))):
            w.config(state="normal" if enabled else "disabled")
