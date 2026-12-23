"""Local-only HTTP burst. No deployment database, external endpoint or third-party packages."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import gzip
from http.client import HTTPConnection
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from time import perf_counter
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from engine_demo import OBJECT, features
from server import create_server
from service import VDQSService

BIW = "obj_biw_cmm"


def setup(path, readers, writers):
    with closing(db.get_connection(path)) as c, c:
        svc = VDQSService(c, initialize=False)
        for i in range(readers + writers):
            c.execute("""INSERT INTO users (username,emp_no,display_name,role_id,password_hash,scope_label,
                          allowed_object_ids_json,status,created_at)
                         SELECT ?,?,display_name,role_id,password_hash,scope_label,allowed_object_ids_json,status,created_at
                         FROM users WHERE role_id=? LIMIT 1""",
                      (f"bench{i}", f"load-{i}", "dqe" if i < readers else "cmm"))
        c.execute("""INSERT INTO measurement_values(batch_id,object_id,point_id,vin,remeasure_seq,measure_time,
                      shift,device_code,actual_val,deviation)
                     SELECT batch_id,object_id,point_id,'BENCH-'||vin,1,datetime(measure_time,'-30 days'),
                            shift,device_code,actual_val,deviation
                     FROM measurement_values WHERE object_id=? AND vin IN
                      (SELECT DISTINCT vin FROM measurement_values WHERE object_id=? ORDER BY vin LIMIT 20)""",
                  (BIW, BIW))
        svc.refresh_sample_index(BIW)
        svc.recompute_object_func_dims(BIW)
        return [r[0] for r in c.execute("SELECT id FROM measurement_points WHERE object_id=? ORDER BY id", (BIW,))]


def request(port, route, cookie="", body=None):
    headers = {"Accept-Encoding": "gzip", "Content-Type": "application/json", "Cookie": cookie}
    with closing(HTTPConnection("127.0.0.1", port, timeout=90)) as client:
        client.request("POST" if body else "GET", "/api/v1/" + route,
                       json.dumps(body).encode() if body else None, headers)
        res = client.getresponse()
        raw = res.read()
        if res.getheader("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        if res.status not in (200, 201):
            raise ValueError(f"HTTP {res.status}: {raw[:100]!r}")
        return json.loads(raw), res.getheader("Set-Cookie", "").split(";")[0]


def job(i, readers, ids, wave, varied):
    if i >= readers:
        vin = f"LOAD-{wave}-{i}"
        content = "vin,point_code,deviation,measure_time\n" + "\n".join(
            f"{vin},{pt[0]},0.001,2027-01-01 08:00:00" for pt in features())
        return ("upload", "uploads/measurements",
                dict(object_id=OBJECT, file_name=vin+".csv", interface_type="STANDARD_CSV", content=content),
                lambda d: d["record_count"] == 48 and d["status"] == "Committed")
    window = 30 - i//5 if varied else 30
    limit = window + 20
    pid = ids[(i//5 + wave*20) % len(ids)]
    base = f"objects/{BIW}/"
    query = f"?object_id={BIW}&compact=1"
    return [
        ("card", base+"card-details?"+urlencode(dict(ids=json.dumps([pid]),window_n=30)), None,
         lambda d: len(d["points"][pid]["recent_trend"]) == 30),
        ("six", f"analytics/six-pack?target_type=point&target_id={pid}&window_n=30", None,
         lambda d: d["spc"]["n"] == 30),
        ("scene", base+f"scene-state?compact=1&window_n={window}", None,
         lambda d: len(d["points"]) == 500 and len(d["vins"]) == window),
        ("spc", "analytics/spc-batch"+query+f"&window_n={window}", None,
         lambda d: len(d["items"]) == 500 and len(d["sample_vins"]) == window),
        ("carpet", "analytics/carpet-plot"+query+f"&limit_vins={limit}", None,
         lambda d: sum(r["type"] == "point" for r in d["rows"]) == 500 and len(d["vins"]) == limit),
    ][i % 5]


def run(path, port, readers, writers, rounds, varied):
    ids = setup(path, readers, writers)
    total = readers + writers

    def login(i):
        return request(port, "auth/login", body=dict(username=f"bench{i}", password="dqms2026"))[1]

    with ThreadPoolExecutor(max_workers=6) as pool:
        cookies = list(pool.map(login, range(total)))
    if len(set(cookies)) != total or "" in cookies:
        raise RuntimeError("session setup failed")

    results = []
    for wave in range(rounds):
        gate = Barrier(total, timeout=30)

        def execute(i):
            key, route, body, valid = job(i, readers, ids, wave, varied)
            gate.wait()
            start = perf_counter()
            try:
                data, _ = request(port, route, cookies[i], body)
                error = "" if valid(data) else "unexpected data"
            except Exception as exc:
                error = str(exc)
            return key, round((perf_counter()-start)*1000, 1), error

        with ThreadPoolExecutor(max_workers=total) as pool:
            results.extend(pool.map(execute, range(total)))

    with closing(db.get_connection(path)) as c:
        count, vins, batches = c.execute("""SELECT count(*),count(DISTINCT vin),count(DISTINCT batch_id)
            FROM current_values WHERE object_id=? AND vin LIKE 'LOAD-%'""", (OBJECT,)).fetchone()
        consistent = (count, vins, batches) == (48*writers*rounds, writers*rounds, writers*rounds)
        consistent = consistent and not c.execute("PRAGMA foreign_key_check").fetchone()
    print(f"varied={varied} readers={readers} writers={writers} rounds={rounds} rows={count} batches={batches} consistent={consistent}")
    for key in sorted({row[0] for row in results}):
        times = sorted(ms for k, ms, error in results if k == key and not error)
        errors = [e for k, ms, e in results if k == key and e]
        quantiles = [times[math.ceil(len(times)*q)-1] if times else None for q in (.5, .95, 1)]
        print(key, "ok", len(times), "failed", len(errors), "p50/p95/max ms", quantiles, errors[:1])
    return consistent and not any(error for _, _, error in results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--readers", type=int, default=100)
    parser.add_argument("--writers", type=int, default=10)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--varied", action="store_true", help="每组分析请求选不同的样本窗口")
    args = parser.parse_args()
    if not (1 <= args.readers <= 100 and 0 <= args.writers <= 10 and 1 <= args.rounds <= 20):
        parser.error("readers 1..100, writers 0..10, rounds 1..20")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "load.db"
        with create_server(port=0, db_path=path, quiet=True, demo=True) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                ok = run(path, server.server_port, args.readers, args.writers, args.rounds, args.varied)
            finally:
                server.shutdown()
                thread.join()
        sys.exit(0 if ok else 1)
