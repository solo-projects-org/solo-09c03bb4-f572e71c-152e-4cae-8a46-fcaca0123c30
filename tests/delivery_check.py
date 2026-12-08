#!/usr/bin/env python3
"""交付前端到端核查脚本（Flask 测试客户端 + 临时 SQLite，不依赖外部服务）。

覆盖任务要求的主线：
  1. 样例播种 -> 网页渲染最低/最高峰值与两条 SVG 曲线；
  2. 显式峰值核查 API，结果与独立求解一致且满足全部不变量；
  3. 网页更正读数制造冲突 -> 409/冲突提示，原数据与原结论保留；
  4. 更正为可行值 -> 新结论写入；再恢复样例；
  5. 人工点数增/改/删的冲突与更正；
  6. 上传无解 CSV 被拒且不新增会话；上传合法新会话成功；
  7. 表单（非 JSON）冲突走 PRG + flash，页面仍显示原结论。

用法：python3 tests/delivery_check.py
退出码 0 表示全部通过。
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import create_app  # noqa: E402
from app.seed import seed_sample  # noqa: E402
from app.solver import solve  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        raise AssertionError(f"检查失败: {name} {detail}")


def db_counts(db_path: str) -> dict:
    conn = sqlite3.connect(db_path)
    try:
        return {
            "sessions": conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
            "in_rows": conn.execute(
                "SELECT COUNT(*) FROM readings WHERE gate='in'"
            ).fetchone()[0],
            "out_rows": conn.execute(
                "SELECT COUNT(*) FROM readings WHERE gate='out'"
            ).fetchone()[0],
            "manuals": conn.execute("SELECT COUNT(*) FROM manual_counts").fetchone()[0],
            "ok_results": conn.execute(
                "SELECT COUNT(*) FROM verifications WHERE status='ok'"
            ).fetchone()[0],
            "latest_peak": conn.execute(
                "SELECT peak_min, peak_max FROM verifications "
                "WHERE session_id=1 ORDER BY id DESC LIMIT 1"
            ).fetchone(),
        }
    finally:
        conn.close()


def db_reading(db_path: str, gate: str, minute: int) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT value FROM readings WHERE session_id=1 AND gate=? AND minute=?",
            (gate, minute),
        ).fetchone()[0]
    finally:
        conn.close()


def db_manual(db_path: str, minute: int):
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT count FROM manual_counts WHERE session_id=1 AND minute=?",
            (minute,),
        ).fetchone()
    finally:
        conn.close()


def db_manual_id(db_path: str, minute: int) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT id FROM manual_counts WHERE session_id=1 AND minute=?", (minute,)
        ).fetchone()[0]
    finally:
        conn.close()


def db_manual_id_generic(db_path: str, sid: int, minute: int) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT id FROM manual_counts WHERE session_id=? AND minute=?", (sid, minute)
        ).fetchone()[0]
    finally:
        conn.close()


def conn_count_video(db_path: str, sid: int) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM video_curves WHERE session_id=?", (sid,)
        ).fetchone()[0]
    finally:
        conn.close()


def main() -> int:
    tmpdir = tempfile.mkdtemp(prefix="venue-delivery-")
    db_path = os.path.join(tmpdir, "venue.db")
    print(f"== 临时数据库: {db_path}")

    sid, created = seed_sample(db_path, sample_dir=str(ROOT / "sample"))
    check("样例播种返回新会话 id=1", sid == 1 and created, f"sid={sid} created={created}")

    app = create_app({"VENUE_DB": db_path, "SECRET_KEY": "delivery-test", "TESTING": True})
    client = app.test_client()

    # ---- 1. 首页跳转与核查页渲染 ---------------------------------------
    r = client.get("/")
    check("GET / 重定向到最新会话", r.status_code == 302 and "/sessions/1" in r.headers["Location"],
          r.headers.get("Location", ""))

    r = client.get("/sessions/1")
    check("核查页 200", r.status_code == 200)
    html = r.data.decode("utf-8")
    check("页面含最低/最高峰值标题", "可达的最低峰值" in html and "可达的最高峰值" in html)
    check("页面渲染两条 SVG 曲线", html.count("<svg") == 2, f"svg={html.count('<svg')}")
    check("页面显示样例峰值 110 与 220", ">110<" in html and ">220<" in html)
    check("SVG 含人工点数菱形标记", "人工点数" in html and 'fill="#f59e0b"' in html)
    check("读数更正表单含开场行", 'name="val_in_0"' in html and 'value="1000"' in html)
    check("出闸结束行在表单中", 'name="val_out_120"' in html and 'value="5420"' in html)
    check("人工点数 45/75/100 已渲染",
          'name="minute" value="45"' in html and 'name="minute" value="75"' in html
          and 'name="minute" value="100"' in html)

    r = client.get("/healthz")
    check("健康检查 /healthz", r.status_code == 200 and r.get_json()["ok"] is True)

    # ---- 2. 显式核查 API + 不变量 --------------------------------------
    r = client.post("/sessions/1/verify?format=json")
    check("POST 核查返回 200", r.status_code == 200, str(r.status_code))
    j = r.get_json()
    res = j["result"]
    check("核查结果峰值 110/220", res["peak_min"] == 110 and res["peak_max"] == 220,
          f"pmin={res['peak_min']} pmax={res['peak_max']}")
    check("两条曲线长度均为 121", len(res["curve_min"]) == 121 and len(res["curve_max"]) == 121)
    for name, curve in (("min", res["curve_min"]), ("max", res["curve_max"])):
        check(f"{name} 曲线全整数且非负、开场为0",
              all(isinstance(x, int) and x >= 0 for x in curve) and curve[0] == 0)
    manuals = {45: 90, 75: 110, 100: 70}
    for t, h in manuals.items():
        check(f"曲线命中人工点 第{t}分钟={h}",
              res["curve_min"][t] == h and res["curve_max"][t] == h)
    check("最低曲线实际最大值=Pmin", max(res["curve_min"]) == 110)
    check("最高曲线实际最大值=Pmax", max(res["curve_max"]) == 220 and res["curve_max"][61] == 220)

    r = client.get("/api/sessions/1/result")
    api = r.get_json()
    check("结果 API 返回 last_ok", r.status_code == 200 and api["last_ok"]["peak_max"] == 220)

    counts = db_counts(db_path)
    check("库内样例行数 5/5/3",
          counts["in_rows"] == 5 and counts["out_rows"] == 5 and counts["manuals"] == 3,
          str({k: counts[k] for k in ("in_rows", "out_rows", "manuals")}))
    baseline_ok_results = counts["ok_results"]

    # ---- 3. 网页更正读数制造冲突：开场基线改动 -> 与人工点冲突 -----------
    r = client.post("/sessions/1/readings?format=json", json={
        "in": {"0": 500},  # 开场读数 1000->500：所有进闸增量整体 +500
    })
    check("冲突读数更正返回 409", r.status_code == 409, str(r.status_code))
    cj = r.get_json()
    check("409 响应含冲突原因", cj.get("ok") is False and len(cj.get("conflicts", [])) >= 1,
          json.dumps(cj, ensure_ascii=False)[:300])
    check("冲突诊断点名第75分钟人工区间",
          any("第 75 分钟" in c and "人工点数冲突" in c for c in cj["conflicts"]),
          cj["conflicts"][-1] if cj.get("conflicts") else "")
    counts = db_counts(db_path)
    check("冲突后开场读数仍为 1000（未写入）", db_reading(db_path, "in", 0) == 1000)
    check("冲突后结论仍为 110/220", counts["latest_peak"] == (110, 220), str(counts["latest_peak"]))
    check("冲突未新增成功结论快照", counts["ok_results"] == baseline_ok_results)

    # 表单方式提交递减读数（非 JSON），走 PRG + flash
    r = client.post("/sessions/1/readings", data={"val_in_60": "1100"}, follow_redirects=True)
    check("表单冲突提交后跟随重定向到核查页", r.status_code == 200 and "/sessions/1" in r.request.path)
    page = r.data.decode("utf-8")
    check("页面 flash 显示递减冲突原因",
          "累计读数递减" in page and "1120" in page and "1100" in page)
    check("页面仍保留原读数 1260 的输入值", 'name="val_in_60" value="1260"' in page)
    r = client.get("/api/sessions/1/result")
    check("API 结论未被冲突改动", r.get_json()["last_ok"]["peak_min"] == 110)

    # ---- 4. 可行的读数更正 -> 新结论；再恢复 -----------------------------
    r = client.post("/sessions/1/readings?format=json", json={
        "in": {"30": 1150},  # 第30分钟 1120->1150（仍单调，增量+30）
    })
    check("可行读数更正返回 200", r.status_code == 200, str(r.status_code))
    new_res = r.get_json()["result"]
    # 用独立求解对照候选数据
    from app.solver import Reading, ManualPoint
    cand_in = [Reading(0, 1000), Reading(30, 1150), Reading(60, 1260),
               Reading(90, 1400), Reading(120, 1480)]
    cand_out = [Reading(0, 5000), Reading(20, 5060), Reading(50, 5180),
                Reading(80, 5300), Reading(120, 5420)]
    cand_man = [ManualPoint(45, 90), ManualPoint(75, 110), ManualPoint(100, 70)]
    expect = solve(cand_in, cand_out, cand_man)
    check("更正后峰值与独立求解一致",
          new_res["peak_min"] == expect.peak_min and new_res["peak_max"] == expect.peak_max,
          f"web=({new_res['peak_min']},{new_res['peak_max']}) "
          f"solver=({expect.peak_min},{expect.peak_max})")
    counts = db_counts(db_path)
    check("更正已落库（第30分钟=1150）", db_reading(db_path, "in", 30) == 1150)
    check("新结论快照已保存", counts["latest_peak"] == (expect.peak_min, expect.peak_max))

    # 恢复样例原值
    r = client.post("/sessions/1/readings?format=json", json={"in": {"30": 1120}})
    check("恢复读数返回 200 且峰值回到 110/220",
          r.status_code == 200 and r.get_json()["result"]["peak_min"] == 110
          and r.get_json()["result"]["peak_max"] == 220)
    check("恢复后库内第30分钟=1120", db_reading(db_path, "in", 30) == 1120)

    # ---- 5. 人工点数：冲突新增被拒、可行新增生效、冲突修改被拒、删除恢复 ---
    r = client.post("/sessions/1/manuals?format=json", json={"minute": 75, "count": 500})
    check("冲突人工点(75,500)返回 409", r.status_code == 409)
    check("冲突人工点给出可达区间 [0,220]",
          any("[0, 220]" in c for c in r.get_json()["conflicts"]),
          json.dumps(r.get_json(), ensure_ascii=False)[:300])
    check("冲突人工点未入库（仍3个）", db_counts(db_path)["manuals"] == 3)

    r = client.post("/sessions/1/manuals?format=json", json={"minute": 60, "count": 80})
    check("可行人工点(60,80)新增返回 200", r.status_code == 200, str(r.status_code))
    mres = r.get_json()["result"]
    check("新增人工点后曲线第60分钟=80",
          mres["curve_min"][60] == 80 and mres["curve_max"][60] == 80)
    check("新增后最低峰值仍 >= 80 且结果自洽",
          mres["peak_min"] == max(mres["curve_min"]) and mres["peak_max"] == max(mres["curve_max"]))
    counts = db_counts(db_path)
    check("人工点已入库（共4个，第60分钟=80）",
          counts["manuals"] == 4 and db_manual(db_path, 60) == (80,))
    new_mid = db_manual_id(db_path, 60)

    r = client.post(f"/manuals/{new_mid}/update?format=json",
                    json={"minute": 60, "count": 9999})
    check("把人工点改成 9999 返回 409", r.status_code == 409)
    check("冲突修改未生效（第60分钟仍80）", db_manual(db_path, 60) == (80,))

    # 编辑既有第45分钟点数 90 -> 95（可行），再改回 90
    mid45 = db_manual_id(db_path, 45)
    r = client.post(f"/manuals/{mid45}/update?format=json",
                    json={"minute": 45, "count": 95})
    check("可行修改人工点 45->95 返回 200", r.status_code == 200, str(r.status_code))
    check("修改已落库", db_manual(db_path, 45) == (95,))
    r = client.post(f"/manuals/{mid45}/update?format=json",
                    json={"minute": 45, "count": 90})
    check("人工点 45 恢复 90", r.status_code == 200 and db_manual(db_path, 45) == (90,))

    r = client.post(f"/manuals/{new_mid}/delete?format=json")
    check("删除新增人工点返回 200", r.status_code == 200, str(r.status_code))
    check("删除后人工点恢复为3个且峰值回到 110/220",
          db_counts(db_path)["manuals"] == 3 and r.get_json()["result"]["peak_min"] == 110
          and r.get_json()["result"]["peak_max"] == 220)

    # 5b. 把第45分钟人工点改到已存在的第75分钟 -> 应按分钟合并，不得误删目标行
    mid45 = db_manual_id(db_path, 45)
    mid75_before = db_manual_id(db_path, 75)
    r = client.post(f"/manuals/{mid45}/update?format=json",
                    json={"minute": 75, "count": 110})
    check("人工点改到已占用分钟（合并）返回 200", r.status_code == 200, str(r.status_code))
    check("合并后人工点总数为 2（45 行消失，75/100 保留）",
          db_counts(db_path)["manuals"] == 2, str(db_counts(db_path)["manuals"]))
    check("合并目标行(第75分钟=110)仍存在且 id 未被误删",
          db_manual(db_path, 75) == (110,) and db_manual_id(db_path, 75) == mid75_before)
    check("被编辑的旧分钟45已移除", db_manual(db_path, 45) is None)
    # 恢复样例人工点集合
    r = client.post("/sessions/1/manuals?format=json", json={"minute": 45, "count": 90})
    check("重新加回第45分钟人工点返回 200", r.status_code == 200)
    check("人工点集合恢复为 3 个且峰值回到 110/220",
          db_counts(db_path)["manuals"] == 3
          and r.get_json()["result"]["peak_min"] == 110
          and r.get_json()["result"]["peak_max"] == 220)

    # ---- 6. 上传无解 CSV：拒绝且保留原会话 -------------------------------
    bad_in = "minute,reading\n0,0\n120,0\n".encode()
    bad_out = "minute,reading\n0,0\n120,100\n".encode()  # 结束在场差 = -100
    r = client.post("/upload", data={
        "name": "冲突上传应被拒绝",
        "in_file": (io.BytesIO(bad_in), "in.csv"),
        "out_file": (io.BytesIO(bad_out), "out.csv"),
    }, content_type="multipart/form-data", follow_redirects=True)
    check("无解上传后页面 200 且提示非负冲突",
          r.status_code == 200 and "非负" in r.data.decode("utf-8"))
    counts = db_counts(db_path)
    check("无解上传未创建会话（仍1个）", counts["sessions"] == 1, str(counts["sessions"]))
    check("原会话结论保持 110/220", counts["latest_peak"] == (110, 220))

    bad_fmt = "minute,reading\n0,x\n120,5\n".encode()
    good_out = "minute,reading\n0,0\n120,5\n".encode()
    r = client.post("/upload", data={
        "in_file": (io.BytesIO(bad_fmt), "bad.csv"),
        "out_file": (io.BytesIO(good_out), "out.csv"),
    }, content_type="multipart/form-data", follow_redirects=True)
    check("格式错误 CSV 给出中文解析错误", "不是整数" in r.data.decode("utf-8"))

    # 合法新会话上传（JSON 协商）
    ok_in = "minute,reading\n0,100\n10,140\n20,180\n30,200\n".encode()
    ok_out = "minute,reading\n0,0\n10,20\n20,60\n30,90\n".encode()
    r = client.post("/upload?format=json", data={
        "name": "合法新会话 T=30",
        "in_file": (io.BytesIO(ok_in), "in.csv"),
        "out_file": (io.BytesIO(ok_out), "out.csv"),
    }, content_type="multipart/form-data")
    check("合法上传返回 201", r.status_code == 201, str(r.status_code))
    up = r.get_json()
    check("新会话有核查结果", up["ok"] and up["session_id"] == 2 and up["result"]["T"] == 30)
    # 该数据结束差 = (200-100) - (90-0) = 10；稀疏区间允许的峰值范围由求解器给出且自洽
    ur = up["result"]
    check("新会话峰值自洽（min<=max 且曲线命中端点）",
          ur["peak_min"] <= ur["peak_max"]
          and ur["curve_min"][30] == 10 and ur["curve_max"][30] == 10,
          f"pmin={ur['peak_min']} pmax={ur['peak_max']} end={ur['curve_max'][30]}")
    counts = db_counts(db_path)
    check("数据库现有 2 个会话", counts["sessions"] == 2)
    r = client.get("/sessions/2")
    check("新会话页面可打开并含曲线", r.status_code == 200 and r.data.decode("utf-8").count("<svg") == 2)

    # 6b. 边界：仅第 0 分钟开场行的 T=0 空场会话，SVG 刻度不得除零、页面正常
    zero_in = "minute,reading\n0,5\n".encode()
    zero_out = "minute,reading\n0,3\n".encode()
    r = client.post("/upload?format=json", data={
        "name": "T=0 边界会话",
        "in_file": (io.BytesIO(zero_in), "in.csv"),
        "out_file": (io.BytesIO(zero_out), "out.csv"),
    }, content_type="multipart/form-data")
    check("T=0 上传返回 201 且峰值为 0",
          r.status_code == 201 and r.get_json()["result"]["peak_min"] == 0
          and r.get_json()["result"]["peak_max"] == 0, str(r.status_code))
    r = client.get("/sessions/3")
    check("T=0 会话页面 200 且渲染 2 张 SVG",
          r.status_code == 200 and r.data.decode("utf-8").count("<svg") == 2)

    # ---- 7. 安全/边界：未知会话 404 -------------------------------------
    check("未知会话返回 404", client.get("/sessions/999").status_code == 404)
    r = client.get("/api/sessions/999/result?format=json")
    check("未知会话 API 返回 404 JSON", r.status_code == 404 and r.get_json()["ok"] is False)

    # ---- 8. 录像逐分钟人数曲线：上传核对、首次无解分钟、更正后复核 -------
    # 8a. 新建一个密集 T=4 会话，每分钟都有抄表，N 被锚点完全锁定为 0,5,3,2,1
    dense_in = "minute,reading\n0,100\n1,110\n2,113\n3,114\n4,115\n".encode()
    dense_out = "minute,reading\n0,50\n1,55\n2,60\n3,62\n4,64\n".encode()
    r = client.post("/upload?format=json", data={
        "name": "录像核对·密集 T=4",
        "in_file": (io.BytesIO(dense_in), "in.csv"),
        "out_file": (io.BytesIO(dense_out), "out.csv"),
    }, content_type="multipart/form-data")
    check("密集 T=4 会话上传 201", r.status_code == 201, str(r.status_code))
    vsid = r.get_json()["session_id"]

    def video_csv(vals):
        return ("minute,count\n" + "\n".join(f"{t},{n}" for t, n in enumerate(vals)) + "\n").encode()

    def post_video(sid, vals, query="?format=json"):
        return client.post(f"/sessions/{sid}/video{query}", data={
            "video_file": (io.BytesIO(video_csv(vals)), "video.csv"),
        }, content_type="multipart/form-data")

    r = post_video(vsid, [0, 5, 3, 2, 1])
    check("相容录像曲线上传 200", r.status_code == 200, str(r.status_code))
    vj = r.get_json()["video"]
    check("相容录像状态 ok", vj["status"] == "ok" and vj["first_bad_minute"] is None)
    check("可行逐分钟进闸读数与抄表逐点一致",
          vj["feasible_in"] == [100, 110, 113, 114, 115], str(vj["feasible_in"]))
    check("可行逐分钟出闸读数与抄表逐点一致",
          vj["feasible_out"] == [50, 55, 60, 62, 64], str(vj["feasible_out"]))
    check("见证读数差减基线等于录像人数",
          all((vj["feasible_in"][t] - 100) - (vj["feasible_out"][t] - 50) == [0, 5, 3, 2, 1][t]
              for t in range(5)))
    check("见证读数均为整数且两路不递减",
          all(isinstance(x, int) for x in vj["feasible_in"] + vj["feasible_out"])
          and all(vj["feasible_in"][t] >= vj["feasible_in"][t - 1] for t in range(1, 5))
          and all(vj["feasible_out"][t] >= vj["feasible_out"][t - 1] for t in range(1, 5)))

    # 页面渲染相容徽章与逐分钟见证表
    page = client.get(f"/sessions/{vsid}").data.decode()
    check("录像页含核对相容徽章与见证表",
          "核对相容" in page and "可行进闸累计读数" in page and 'id="video"' in page)
    check("录像页新增第 3 张 SVG（录像曲线）", page.count("<svg") == 3, str(page.count("<svg")))

    # 8b. 格式不合格：缺分钟 / 开场非 0 / 负数 / 非整数 / 条数不足
    before = conn_count_video(db_path, vsid)
    r = post_video(vsid, [0, 5, 3, 2])  # 只有 4 条，缺第 4 分钟
    check("缺分钟录像返回 409", r.status_code == 409 and "每分钟一条" in r.get_json()["conflicts"][0])
    r = post_video(vsid, [3, 5, 3, 2, 1])  # 开场非 0
    check("开场非 0 返回 409", r.status_code == 409 and "开场空馆" in r.get_json()["conflicts"][0])
    r = post_video(vsid, [0, 5, -1, 2, 1])
    check("负人数返回 409", r.status_code == 409 and "负数" in r.get_json()["conflicts"][0])
    bad_text = (b"minute,count\n0,0\n1,x\n2,3\n3,2\n4,1\n")
    r = client.post(f"/sessions/{vsid}/video?format=json", data={
        "video_file": (io.BytesIO(bad_text), "v.csv"),
    }, content_type="multipart/form-data")
    check("非整数录像返回 409", r.status_code == 409 and "不是整数" in r.get_json()["conflicts"][0])
    check("格式不合格不替换留存曲线（仍为相容曲线）", conn_count_video(db_path, vsid) == before
          and client.get(f"/api/sessions/{vsid}/video").get_json()["video"]["status"] == "ok")

    # 8c. 对不上：密集锚点下 N[3] 被锁为 2，录像报 9 -> 首次无解分钟=3，标待重查
    r = post_video(vsid, [0, 5, 3, 9, 1])
    vj = r.get_json()["video"]
    check("冲突录像标记 pending_recheck", r.status_code == 200 and vj["status"] == "pending_recheck")
    check("首次无解分钟=3", vj["first_bad_minute"] == 3, str(vj["first_bad_minute"]))
    check("冲突时不给出见证读数", vj["feasible_in"] is None and vj["feasible_out"] is None)
    check("冲突原因点名第 3 分钟与录像/抄表约束",
          any("第 3 分钟" in x for x in vj["reasons"]))
    page = client.get(f"/sessions/{vsid}").data.decode()
    check("待重查页面显示首次无解分钟", "待重查" in page and "首次无解分钟" in page
          and "第 3 分钟末" in page)

    # 8d. 读数更正被退回（递减）-> 留存曲线判断不变
    r = client.post(f"/sessions/{vsid}/readings?format=json", json={"in": {"3": 100}})
    check("递减更正退回 409", r.status_code == 409)
    vj = client.get(f"/api/sessions/{vsid}/video").get_json()["video"]
    check("退回更正后录像仍待重查且首解分钟不变",
          vj["status"] == "pending_recheck" and vj["first_bad_minute"] == 3)

    # 8e. 读数更正生效使曲线重新相容：把第 3 分钟进闸 114->121、第 4 分钟 115->121
    #     （in 增量第3=21 -> N[3]=21-12=9；第4分钟增量仍21，N[4]=21-14=7，需同时改录像末点）
    #     先改回相容录像 [0,5,3,9,7] 再做读数更正，验证“生效后按新资料复核”
    r = post_video(vsid, [0, 5, 3, 9, 7])
    check("替换为待复核曲线（与旧现场冲突）",
          r.get_json()["video"]["status"] == "pending_recheck"
          and r.get_json()["video"]["first_bad_minute"] == 3)
    r = client.post(f"/sessions/{vsid}/readings?format=json",
                    json={"in": {"3": 121, "4": 121}})
    check("生效读数更正 200", r.status_code == 200)
    vj = client.get(f"/api/sessions/{vsid}/video").get_json()["video"]
    check("更正生效后录像自动复核为相容", vj["status"] == "ok", str(vj["status"]))
    check("复核见证命中新抄表锚点",
          vj["feasible_in"][3] == 121 and vj["feasible_in"][4] == 121
          and vj["feasible_out"] == [50, 55, 60, 62, 64])
    # 峰值仍只由现场资料计算（页面/API 的 peak 不引用录像）
    rr = client.get(f"/api/sessions/{vsid}/result").get_json()["last_ok"]
    check("峰值仍按现场抄表与人工点数计算",
          rr["peak_min"] == max(rr["curve_min"]) and rr["curve_min"][3] == 9)

    # 8f. 人工点更正生效后同样触发复核；被退回的人工点不改判断
    r = client.post(f"/sessions/{vsid}/manuals?format=json", json={"minute": 3, "count": 99})
    check("越界人工点退回 409", r.status_code == 409)
    check("退回人工点后录像仍相容",
          client.get(f"/api/sessions/{vsid}/video").get_json()["video"]["status"] == "ok")
    r = client.post(f"/sessions/{vsid}/manuals?format=json", json={"minute": 1, "count": 5})
    check("相容人工点 (1,5) 生效 200", r.status_code == 200)
    check("人工点生效后录像仍相容（重判未破坏）",
          client.get(f"/api/sessions/{vsid}/video").get_json()["video"]["status"] == "ok")
    mid1 = db_manual_id_generic(db_path, vsid, 1)
    r = client.post(f"/manuals/{mid1}/delete?format=json")
    check("删除人工点 200 且录像复核仍相容",
          r.status_code == 200
          and client.get(f"/api/sessions/{vsid}/video").get_json()["video"]["status"] == "ok")

    # 8g. 样例会话（sid=1，T=120）：用最低峰值见证曲线做录像必须相容；
    #     再上传篡改曲线验证首解分钟与“最近一份格式合格”留存语义
    r = client.get("/api/sessions/1/result")
    sample_curve = r.get_json()["last_ok"]["curve_min"]
    r = post_video(1, sample_curve)
    check("样例会话相容录像上传 200", r.status_code == 200
          and r.get_json()["video"]["status"] == "ok")
    check("样例见证读数长度 121 且命中全部抄表锚点",
          len(r.get_json()["video"]["feasible_in"]) == 121
          and r.get_json()["video"]["feasible_in"][120] == 1480
          and r.get_json()["video"]["feasible_out"][120] == 5420)
    tampered = list(sample_curve)
    tampered[40] = 900
    r = post_video(1, tampered)
    vj = r.get_json()["video"]
    check("篡改录像待重查且给出首解分钟",
          vj["status"] == "pending_recheck" and isinstance(vj["first_bad_minute"], int))
    check("每场只留存一份曲线（覆盖更新）", conn_count_video(db_path, 1) == 1)

    # 8h. 表单（非 JSON）上传走 PRG + flash
    r = client.post(f"/sessions/{vsid}/video", data={
        "video_file": (io.BytesIO(video_csv([0, 5, 3, 9, 7])), "v.csv"),
    }, content_type="multipart/form-data", follow_redirects=True)
    check("表单录像上传 PRG 到核查页", r.status_code == 200 and f"/sessions/{vsid}" in r.request.path)
    check("表单 flash 提示核对通过", "核对通过" in r.data.decode("utf-8"))

    # 8i. 录像查询 API 与未知会话 404
    r = client.get(f"/api/sessions/{vsid}/video")
    check("录像查询 API 200", r.status_code == 200 and r.get_json()["ok"] is True
          and r.get_json()["video"]["status"] == "ok")
    check("未知会话录像 API 返回 404",
          client.get("/api/sessions/999/video").status_code == 404)
    check("结果 API 内嵌 video 字段",
          "video" in client.get(f"/api/sessions/{vsid}/result").get_json())

    # ---- 汇总 ------------------------------------------------------------
    total = len(CHECKS)
    passed = sum(1 for _, ok, _ in CHECKS if ok)
    print(f"\n== 交付核查：{passed}/{total} 项通过；临时目录 {tmpdir}")
    if passed != total:
        failed = [n for n, ok, _ in CHECKS if not ok]
        print("失败项：", failed)
        return 1
    print("全部通过 ✅")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        print("交付核查脚本异常退出 ❌")
        raise SystemExit(2)
