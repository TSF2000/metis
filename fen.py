"""Standard chess setup and validation before sending FEN to Stockfish 19."""
import re

START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
FILES = "abcdefgh"
CASTLES = {"K": ("e1", "h1"), "Q": ("e1", "a1"),
           "k": ("e8", "h8"), "q": ("e8", "a8")}


def pieces(fen):
    rows = fen.split()[0].split("/")
    if len(rows) != 8:
        raise ValueError("棋盘需要 8 行")
    board = {}
    for rank, row in zip("87654321", rows):
        if not re.fullmatch("[1-8KQRBNPkqrbnp]+", row) or re.search(r"[0-9]{2}", row):
            raise ValueError(f"第 {rank} 横线的棋子或空格编码有误")
        file = 0
        for token in row:
            if token.isdigit():
                file += int(token)
            else:
                if file < 8:
                    board[FILES[file] + rank] = token
                file += 1
        if file != 8:
            raise ValueError(f"第 {rank} 横线需要恰好 8 格")
    return board


def layout(board):
    rows = []
    for rank in "87654321":
        row = "".join(board.get(f + rank, ".") for f in FILES)
        rows.append(re.sub(r"[.]+", lambda m: str(len(m[0])), row))
    return "/".join(rows)


def attacks(board, source, target):
    piece = board[source]
    x, y = FILES.index(source[0]), int(source[1])
    dx, dy = FILES.index(target[0]) - x, int(target[1]) - y
    a, b = abs(dx), abs(dy)
    if piece.lower() == "p":
        return a == 1 and dy == (1 if piece == "P" else -1)
    if piece.lower() == "n":
        return {a, b} == {1, 2}
    if piece.lower() == "k":
        return max(a, b) == 1
    diagonal = a == b and piece.lower() in "bq"
    straight = (not a or not b) and piece.lower() in "rq"
    if not (diagonal or straight):
        return False
    steps = max(a, b)
    return all(FILES[x+i*dx//steps] + str(y+i*dy//steps) not in board
               for i in range(1, steps))


def validate_fen(text):
    fields = text.split()
    if len(fields) != 6:
        raise ValueError("请输入完整的六段 FEN，含半回合数和回合号")
    placement, side, rights, ep, half, full = fields
    board = pieces(placement)
    if side not in ("w", "b"):
        raise ValueError("行棋方只能是 w 或 b")
    for white, name in ((True, "白方"), (False, "黑方")):
        army = "".join(p.lower() for p in board.values() if p.isupper() == white)
        if army.count("k") != 1:
            raise ValueError(f"{name}必须恰有一个王")
        extra = sum(max(0, army.count(p) - n) for p, n in zip("qrbn", (1, 2, 2, 2)))
        if army.count("p") + extra > 8:
            raise ValueError(f"{name}的兵或升变棋子过多")
    if any(p.lower() == "p" and s[1] in "18" for s, p in board.items()):
        raise ValueError("兵不能放在第 1 或第 8 横线")
    other = next(s for s, p in board.items() if p == ("k" if side == "w" else "K"))
    if any(attacks(board, s, other) for s, p in board.items() if p.isupper() == (side == "w")):
        raise ValueError("非行棋方的王不能被将军，请检查行棋方或王的位置")
    if rights != "-":
        if not re.fullmatch("K?Q?k?q?", rights):
            raise ValueError("易位权应按 KQkq 顺序填写，无易位权填 -")
        for flag in rights:
            king, rook = CASTLES[flag]
            if (board.get(king), board.get(rook)) != (("K", "R") if flag.isupper() else ("k", "r")):
                raise ValueError(f"易位权 {flag} 需要 {king} 的王和 {rook} 的车")
    if not re.fullmatch("[0-9]{1,5}", half) or int(half) > 32767:
        raise ValueError("半回合数范围为 0–32767")
    if not re.fullmatch("[0-9]{1,6}", full) or not 1 <= int(full) <= 100000:
        raise ValueError("回合号范围为 1–100000")
    if ep != "-":
        rank, end, origin, pawn = ("6", "5", "7", "p") if side == "w" else ("3", "4", "2", "P")
        if (not re.fullmatch("[a-h]" + rank, ep) or ep in board or ep[0]+origin in board
                or board.get(ep[0]+end) != pawn or int(half)):
            raise ValueError("吃过路兵目标格与上一步双进的兵或半回合数不符")
    return f"{placement} {side} {rights} {ep} {int(half)} {int(full)}"
