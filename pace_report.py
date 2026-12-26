"""Regenerate CSV and Markdown from completed raw searches, without running an engine."""
import csv
import json
from statistics import mean
from pace_test import ARMS, OUT, STAGES


NAMES = dict(fixed="固定",current="渐进",trial="候选")


def rank(s):
    if s["unit"] == "cp":
        return 0, s["value"]
    assert s["unit"] == "mate" and s["value"]
    return (1 if s["value"]>0 else -1), -s["value"]


def fmt(s):
    return ("M" if s["unit"]=="mate" else "") + f'{s["value"]:+d}'


def records(case):
    scores = case["scores"]
    best = max(scores, key=lambda m:rank(scores[m]))
    top = rank(scores[best])
    ref = case["results"]["ref"]
    fields = case["fen"].split()
    for a in ARMS:
        r = case["results"][a]
        m = r["best"]
        v = rank(scores[m])
        loss = top[1]-v[1] if v[0]==top[0]==0 else None
        yield dict(stage=case["stage"], id=case["id"], side=fields[1], move=int(fields[5]),
                   arm=a, order=case["order"].index(a)+1, budget_ms=r["budget"],
                   actual_ms=r["ms"], depth=r["depth"], nodes=r["nodes"], nps=r["nps"],
                   best=m, score=r.get("bound","")+fmt(r), reference=ref["best"], ref_score=fmt(ref),
                   ref_depth=ref["depth"], match=int(m==ref["best"]),
                   recheck=" ".join(k+"="+fmt(s) for k,s in scores.items()),
                   reviewed_best=best, loss_cp=loss, equivalent=int(loss<=10) if loss is not None else None,
                   error50=int(loss>=50) if loss is not None else None,
                   mate_class_drop=int(v[0]<top[0]), legal=case["legal"], fen=case["fen"])


def table(rows):
    lines = ["|回合|方案|样本|总秒|秒/步|平均深度|吻合数 (%)|CP 样本|平均损失|最大损失|≤10 cp 数 (%)|≥50 cp 数|将杀类别下降|",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for stage in ["总体"]+STAGES:
        for a in ARMS:
            group = [x for x in rows if x["arm"]==a and stage in ("总体",x["stage"])]
            if not group:
                continue
            n = len(group)
            ms = sum(x["actual_ms"] for x in group)
            matches = sum(x["match"] for x in group)
            cp = [x["loss_cp"] for x in group if x["loss_cp"] is not None]
            near = sum(c<=10 for c in cp)
            stats = (f"{mean(cp):.2f}|{max(cp)}|{near} ({near/len(cp):.1%})|{sum(c>=50 for c in cp)}"
                     if cp else "—|—|—|—")
            lines.append(f"|{stage}|{NAMES[a]}|{n}|{ms/1000:.2f}|{ms/n/1000:.3f}|"
                         f"{mean(x['depth'] for x in group):.1f}|{matches} ({matches/n:.1%})|"
                         f"{len(cp)}|{stats}|{sum(x['mate_class_drop'] for x in group)}|")
    return "\n".join(lines)


if __name__ == "__main__":
    cases = [json.loads(p.read_text(encoding="utf8")) for p in OUT.glob("*.json")]
    cases.sort(key=lambda c:(int(c["fen"].split()[5]), c["fen"].split()[1]=="b", c["id"]))
    assert len(cases)==48 and len({c["fen"] for c in cases})==48
    rows = [r for c in cases for r in records(c)]
    for stage in STAGES:
        assert sum(x["side"]=="w" and x["stage"]==stage for x in rows)==12
        assert sum(x["side"]=="b" and x["stage"]==stage for x in rows)==12
    with (OUT/"positions.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    summary = table(rows)
    close = [r for r in rows if "M" not in r["ref_score"] and abs(int(r["ref_score"]))<=100]
    summary += "\n\n## 参考评分在 ±100 cp 内（探索性）\n\n"+"\n".join(table(close).splitlines()[:5])
    audits = {}
    for p in (OUT/"audit").glob("*.json"):
        audits[p.stem] = json.loads(p.read_text())
    if audits:
        revised = [r for c in cases for r in records(dict(c,scores=audits.get(c["id"],c["scores"])))]
        summary += "\n\n## 仅对触发复核的局面代入 30 秒结果（敏感性检查）\n\n"+"\n".join(table(revised).splitlines()[:5])
        summary += "\n\n|局面|候选走法与 30 秒评分|固定损失|渐进损失|候选损失|\n|---|---|---:|---:|---:|"
        for k in sorted(audits):
            data = [x for x in revised if x["id"]==k]
            summary += "\n|"+k+"|"+data[0]["recheck"]+"|"+"|".join(str(x["loss_cp"]) for x in data)+"|"
    (OUT/"summary.md").write_text("# 配对实测统计\n\n"+summary+"\n",encoding="utf8")
    print(summary)
