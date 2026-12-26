"""Review large disagreements, then report both passes without overwriting raw files."""
import json
from pathlib import Path
import sys
from dynamic_test import KEYS
from pace_test import Engine, search


def losses(c, scores):
    if any(v["unit"]!="cp" or v["bound"] for v in scores.values()):
        raise ValueError("Inspect mate or bound manually")
    best = max(r["value"] for r in scores.values())
    return [best-scores[c["results"][a]["best"]]["value"] for a in ("trial","dynamic")]


def report(folder):
    rows = [json.loads((folder/(k+".json")).read_text("utf8")) for k in KEYS]
    lines = ["# 均衡与动态加时 · 单机探索", "",
             "Stockfish 19，1 线程，64 MiB，关闭预判。复用旧样本中段至后段各两个局面，含此前分歧局面。每局面各搜一次，交替先后，独立清 Hash。用时仅统计 go 到 bestmove。",
             "动态搜索从开始就设置均衡预算加 2 秒的硬上限（最多 7 秒）。达到均衡预算时，检查最近五层搜索的首选着法，跳过仅给出评分上下界的记录。若首选有变化则继续，否则立即 stop。系统调度会造成毫秒级偏差。",
             "另搜 8 秒参考。出现不同走法时，对所有候选各限根着搜 8 秒，以最高评分减所选评分。任一方案损失达到 50 厘兵时，逆序各搜 20 秒再比较。相同走法计零差，未发现的更优着法无法计入。", "",
             "|局面|均衡着法 / 秒|动态着法 / 秒|加时|参考|损失（均衡 / 动态）|20 秒复核损失|",
             "|---|---|---|---|---|---|---|"]
    raw, audited = [], []
    for c in rows:
        r = c["results"]
        a,b = r["trial"],r["dynamic"]
        pair = losses(c,c["scores"])
        raw.append(pair)
        detail = "—"
        if max(pair)>=50:
            path = folder/(c["id"]+".review.json")
            if not path.exists():
                e = Engine("daily",(1,64),False)
                try:
                    scores = {m:search(e,c,20000,[m]) for m in reversed(c["scores"])}
                    path.write_text(json.dumps(scores,indent=2),"utf8")
                finally:
                    e.close()
            pair = losses(c,json.loads(path.read_text("utf8")))
            detail = "%d / %d"%tuple(pair)
        audited.append(pair)
        lines.append(f'|{c["id"]}|{a["best"]} / {a["ms"]/1000:.3f}|{b["best"]} / {b["ms"]/1000:.3f}|'
                     f'{"是" if b["extended"] else "否"}|{r["ref"]["best"]}|{raw[-1][0]} / {raw[-1][1]}|{detail}|')
    lines.append("")
    for i,arm in enumerate(("trial","dynamic")):
        total = sum(c["results"][arm]["ms"] for c in rows)/1000
        hits = sum(c["results"][arm]["best"]==c["results"]["ref"]["best"] for c in rows)
        avg,review = [sum(p[i] for p in pairs)/len(rows) for pairs in (raw,audited)]
        lines.append(f'- {("均衡","动态")[i]}合计 {total:.3f} 秒，参考吻合 {hits}/{len(rows)}，平均损失 {avg:.2f} 厘兵，代入复核后 {review:.2f} 厘兵。')
    added = sum(c["results"]["dynamic"]["extended"] for c in rows)
    changed = sum(c["results"]["dynamic"]["best"]!=c["results"]["trial"]["best"] for c in rows)
    t,d = [sum(c["results"][a]["ms"] for c in rows) for a in ("trial","dynamic")]
    lines.append(f"- 共 {added} 次加时，两个方案有 {changed} 处着法不同，动态耗时变化 {100*(d/t-1):+.1f}%。")
    lines.extend(["","样本少且经过挑选，单线程结果不能与原 10 线程均值直接比较，也不能推算 Elo。复核只用于检查结果敏感性。"])
    (folder/"README.md").write_text("\n".join(lines)+"\n","utf8")
    print(*lines[-4:],sep="\n")


if __name__=="__main__":
    report(Path(sys.argv[1]))
