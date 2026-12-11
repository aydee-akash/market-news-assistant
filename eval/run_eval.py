"""Evaluation runner.

For each dataset it starts the unmodified feed server with that data file, runs
the real HTTP API in-process (FastAPI TestClient) on a fresh database, ingests,
checks every article case and replays every chat session. Results go to
eval/RESULTS.md (or the file given with --out).

    python eval/run_eval.py                 # mode = llm if a key is set, else rules
    python eval/run_eval.py --mode rules    # force rules only
"""
import argparse
import importlib
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DATASETS = {"sample": ROOT / "feed" / "data.json", "alt": ROOT / "eval" / "alt_data.json"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_feed(data_path: pathlib.Path):
    port = free_port()
    proc = subprocess.Popen([sys.executable, str(ROOT / "feed" / "server.py"), "--port", str(port),
                             "--data", str(data_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    return proc, f"http://127.0.0.1:{port}"


def make_client(db_path: str):
    os.environ["DB_PATH"] = db_path
    import app.config
    import app.llm
    import app.main
    importlib.reload(app.config)
    importlib.reload(app.llm)
    importlib.reload(app.main)
    from fastapi.testclient import TestClient
    return TestClient(app.main.app)


def check_article(case, client, raw_bodies):
    chk = case["check"]
    kind = chk["kind"]
    if kind == "rejected":
        got = client.ingest_result["rejected"]
        return got == chk["expected"], f"rejected={got}"
    if kind == "not_in_any":
        for t in client.tickers:
            if any(a["article_id"] == chk["article_id"] for a in client.get(f"/companies/{t}/sentiment").json()["articles"]):
                return False, f"found under {t}"
        return True, "not attached to any company"
    t = chk["ticker"]
    events = client.get(f"/companies/{t}/timeline").json()["events"]
    arts = client.get(f"/companies/{t}/sentiment").json()["articles"]
    if kind == "event":
        want = chk["match"]
        for e in events:
            if all(e.get(k) == v for k, v in want.items()):
                return True, json.dumps(e)
        return False, "events=" + json.dumps(events)
    if kind == "not_in":
        in_events = any(chk["article_id"] in e["article_ids"] for e in events)
        in_sent = any(a["article_id"] == chk["article_id"] for a in arts)
        return not (in_events or in_sent), f"in_events={in_events} in_sentiment={in_sent}"
    if kind == "sentiment":
        for a in arts:
            if a["article_id"] == chk["article_id"]:
                return a["sentiment"] == chk["sentiment"], f"{a['sentiment']}: \"{a['quote']}\""
        return False, "article not found for ticker"
    if kind == "no_event_type_from":
        bad = [e for e in events if e["event_type"] == chk["event_type"] and chk["article_id"] in e["article_ids"]]
        return not bad, "events=" + json.dumps(bad) if bad else "ok"
    return False, f"unknown check {kind}"


def quotes_exact(client, clean_bodies):
    bad = []
    for t in client.tickers:
        for a in client.get(f"/companies/{t}/sentiment").json()["articles"]:
            if a["quote"] not in clean_bodies.get(a["article_id"], ""):
                bad.append(f"{t}/{a['article_id']}")
    return bad


def run_dataset(name, path, article_cases, chat_cases):
    from app.nlp.text import clean_body
    proc, feed_url = start_feed(path)
    tmp = tempfile.mkdtemp()
    try:
        client = make_client(os.path.join(tmp, "eval.db"))
        client.post("/reset")
        t0 = time.time()
        import app.llm as llm_mod
        before = dict(llm_mod.STATS)
        client.ingest_result = client.post("/ingest", json={"feed_url": feed_url}).json()
        ingest_s = time.time() - t0
        ingest_llm = {k: llm_mod.STATS[k] - before[k] for k in before}
        data = json.loads(path.read_text())
        client.tickers = [c["ticker"] for c in data["companies"]]
        clean_bodies = {a["id"]: clean_body(a.get("body") or "") for a in data["articles"] if isinstance(a, dict) and a.get("id")}
        # later versions override earlier ones
        art_results = []
        for case in [c for c in article_cases if c["dataset"] == name]:
            ok, detail = check_article(case, client, clean_bodies)
            art_results.append((case, ok, detail))
        bad_quotes = quotes_exact(client, clean_bodies)
        chat_results, latencies = [], []
        before = dict(llm_mod.STATS)
        for sess in [c for c in chat_cases if c["dataset"] == name]:
            for turn in sess["turns"]:
                t1 = time.time()
                r = client.post("/chat", json={"session_id": f"{name}-{sess['session']}", "message": turn["msg"]}).json()
                latencies.append(time.time() - t1)
                problems = []
                if r["intent"] != turn["intent"]:
                    problems.append(f"intent {r['intent']}")
                if "tickers" in turn and r["tickers"] != turn["tickers"]:
                    problems.append(f"tickers {r['tickers']}")
                if "needs_confirmation" in turn and r["needs_confirmation"] != turn["needs_confirmation"]:
                    problems.append(f"needs_confirmation {r['needs_confirmation']}")
                if "article_ids" in turn and r["article_ids"] != turn["article_ids"]:
                    problems.append(f"article_ids {r['article_ids']}")
                chat_results.append((sess["session"], turn, r, not problems, "; ".join(problems)))
        chat_llm = {k: llm_mod.STATS[k] - before[k] for k in before}
        return {"ingest": client.ingest_result, "ingest_s": ingest_s, "articles": art_results,
                "bad_quotes": bad_quotes, "chat": chat_results, "latencies": latencies,
                "ingest_llm": ingest_llm, "chat_llm": chat_llm}
    finally:
        proc.terminate()


def _fmt_stats(st: dict) -> str:
    return (f"{st['calls']} calls, {st['input_tokens']} input + {st['output_tokens']} output tokens, "
            f"{st['seconds']:.1f}s model time, {st['errors']} errors")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["auto", "rules", "llm"], default="auto")
    ap.add_argument("--out", default=str(ROOT / "eval" / "RESULTS.md"))
    args = ap.parse_args()
    if args.mode == "rules":
        os.environ["LLM_DISABLED"] = "1"
    import app.llm
    importlib.reload(importlib.import_module("app.config"))
    importlib.reload(app.llm)
    mode = "llm (" + app.llm.provider_name() + ")" if app.llm.get_client() is not None else "rules"

    article_cases = json.loads((ROOT / "eval" / "article_cases.json").read_text())
    chat_cases = json.loads((ROOT / "eval" / "chat_cases.json").read_text())
    results = {name: run_dataset(name, path, article_cases, chat_cases) for name, path in DATASETS.items()}

    lines = [f"# Evaluation results ({mode} mode)", "",
             f"Generated by `python eval/run_eval.py` on {time.strftime('%Y-%m-%d %H:%M')}.", ""]
    total_a = sum(len(r["articles"]) for r in results.values())
    pass_a = sum(ok for r in results.values() for _, ok, _ in r["articles"])
    total_c = sum(len(r["chat"]) for r in results.values())
    pass_c = sum(ok for r in results.values() for *_, ok, _ in r["chat"])
    lat = [x for r in results.values() for x in r["latencies"]]
    lines += [f"- Article cases: **{pass_a}/{total_a}** passed",
              f"- Chat messages: **{pass_c}/{total_c}** passed",
              f"- Chat latency: median {sorted(lat)[len(lat)//2]*1000:.0f} ms, max {max(lat)*1000:.0f} ms (in-process, excludes network)",
              ""]
    for name, r in results.items():
        lines += [f"## Dataset `{name}` ({DATASETS[name].relative_to(ROOT)})", "",
                  f"Ingest: `{json.dumps(r['ingest'])}` in {r['ingest_s']:.1f}s (includes the feed's deliberate failures).", "",
                  f"Quotes that are not exact substrings of the cleaned body: {r['bad_quotes'] or 'none'}", "",
                  f"LLM usage during ingest: `{_fmt_stats(r['ingest_llm'])}`", "",
                  f"LLM usage during chat ({len(r['chat'])} messages): `{_fmt_stats(r['chat_llm'])}`", "",
                  "### Article cases", "", "| id | result | case | detail |", "|---|---|---|---|"]
        for case, ok, detail in r["articles"]:
            lines.append(f"| {case['id']} | {'PASS' if ok else '**FAIL**'} | {case['description']} | `{detail[:160]}` |")
        lines += ["", "### Chat messages", "", "| session | message | expected | got | result |", "|---|---|---|---|---|"]
        for sess, turn, resp, ok, problems in r["chat"]:
            exp = turn["intent"] + (f" {turn['tickers']}" if "tickers" in turn else "")
            got = resp["intent"] + f" {resp['tickers']}"
            lines.append(f"| {sess} | {turn['msg']} | {exp} | {got} | {'PASS' if ok else '**FAIL** ' + problems} |")
        lines.append("")
    failures = [(n, c["id"], c["description"], d) for n, r in results.items() for c, ok, d in r["articles"] if not ok]
    failures += [(n, s, t["msg"], p) for n, r in results.items() for s, t, _, ok, p in r["chat"] if not ok]
    lines += ["## What still fails", ""]
    lines += [f"- [{n}] {i}: {d} -> {p[:200]}" for n, i, d, p in failures] or ["- nothing in this run"]
    pathlib.Path(args.out).write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:8]))
    print(f"failures: {len(failures)}; full report in {args.out}")


if __name__ == "__main__":
    main()
