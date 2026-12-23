"""Local synthetic workload, private temporary DB. Run from 05_app."""

import json, sys, statistics, time, gc, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db import init_db
from service import VDQSService


def bench(svc, history):
    u = svc.get_user_by_role("dqe")
    oid = "obj_biw_cmm"
    is_new = hasattr(svc, "get_playback_frame")
    opts = {"compact": True} if is_new else {}
    for case, func in [
        ("scene", lambda: svc.get_scene_state(u, oid, window_n=30, **opts)),
        ("batch", lambda: svc.get_batch_spc(u, oid, window_n=30, **opts)),
        ("carpet", lambda: svc.get_carpet_plot(u, oid, limit_vins=30, **opts)),
        (
            "frame",
            lambda: (
                svc.get_playback_frame(u, oid, vin, window_n=30)
                if is_new
                else svc.get_scene_state(u, oid, vin=vin, window_n=30)
            ),
        ),
    ]:
        times = []
        for _ in range(3):
            gc.collect()
            start = time.perf_counter()
            data = func()
            end = time.perf_counter()
            payload = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
            times.append(((end - start) * 1000, (time.perf_counter() - end) * 1000, len(payload)))
            if case == "scene":
                vin = data["vins"][-2]["vin"]
                assert len(data["points"]) == 500 and len(data["vins"]) == 30
            del data
        print(history, case, *(round(statistics.median(col), 1) for col in zip(*times)), flush=True)


with tempfile.TemporaryDirectory() as tmp:
    c = init_db(Path(tmp) / "perf.db", seed=True)
    svc = VDQSService(c)
    bench(svc, 30)
    cols = ",".join(
        x[1] for x in c.execute("pragma table_info(measurement_values)") if x[1] not in ("id", "vin", "measure_time")
    )
    with c:
        for i in range(1, 10):
            c.execute(
                f"""INSERT INTO measurement_values({cols},vin,measure_time) SELECT {cols},?||vin,datetime(measure_time,?)
            FROM measurement_values WHERE object_id='obj_biw_cmm' AND vin LIKE 'XDM%'""",
                (f"P{i}-", f"+{i*45} days"),
            )
        if hasattr(svc, "refresh_sample_index"):
            svc.refresh_sample_index("obj_biw_cmm")
        svc.recompute_object_func_dims("obj_biw_cmm")
    assert (
        c.execute("select count(distinct vin) from current_values where object_id='obj_biw_cmm'").fetchone()[0] == 300
    )
    bench(svc, 300)
    c.close()
