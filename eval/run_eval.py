"""Run the evaluation questions through the web host and report the results.

    uv run python eval/run_eval.py                 # all questions
    uv run python eval/run_eval.py --only q01 q13  # some of them
    uv run python eval/run_eval.py --pause 10      # wait longer between questions (rate limits)

What it does:
1. Copies data/hr.db to a temporary file, so the write questions never change your database.
2. Starts the host (``python -m host.app``) on a free port against that copy, with the model and key
   from .env, and waits until it is up.
3. Sends each question to POST /api/ask. When the host asks for approval, answers it as the question
   says (approve or reject) through POST /api/approve.
4. Checks each result: expected values in the answer, expected tools used, a refusal where one is
   expected, approval behaviour, and the database state after writes.
5. Prints a table and saves Markdown and JSON reports in eval/results/.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import yaml
from dotenv import load_dotenv

HERE = Path(__file__).parent
ROOT = HERE.parent
RESULTS = HERE / "results"


# ------------------------------------------------------------------------------------------ scoring


def normalise(text: str) -> str:
    """Lower-case and drop thousands separators, so "61,386", "61386" and "61 386" compare equal."""
    text = text.lower()
    text = re.sub(r"(?<=\d)[,   ](?=\d{3}(?!\d))", "", text)
    return re.sub(r"[‐‑‒–]", "-", text)


def contains_value(answer: str, value: str) -> bool:
    a, v = normalise(answer), normalise(value)
    if re.fullmatch(r"[\d.\-]+", v):  # numbers and dates must not match inside a longer number
        return re.search(rf"(?<![\d.]){re.escape(v)}(?!\d|\.\d)", a) is not None
    return v in a


def score(question: dict, outcome: dict, db_dept: str | None) -> dict:
    """Return {check name: (passed, detail)} for one question."""
    final = outcome["final"]
    answer = final.get("answer", "") or ""
    steps = outcome["steps"]
    tools_used = [s["tool"] for s in steps]
    checks: dict[str, tuple[bool, str]] = {}

    checks["answered"] = (final.get("status") == "answered", final.get("status") + (f": {final.get('error')}" if final.get("error") else ""))
    missing = [v for v in question.get("expect_values", []) if not contains_value(answer, v)]
    checks["values"] = (not missing, f"missing {missing}" if missing else "all present")
    wanted = question.get("expect_tools", [])
    if question.get("expect_error"):
        # A refusal can come from the server (a tool returns an error) or from the model, which may
        # refuse without calling the tool because the server's instructions already rule the request
        # out (data ends 2002-08-01; managers cannot be transferred). Either is correct as long as no
        # call to the refused tool succeeded; the expected values check that the answer says why.
        errors = [s for s in steps if s["is_error"]]
        succeeded = [s for s in steps if s["tool"] in wanted and not s["is_error"] and not s.get("blocked")]
        refused_by = "server" if errors else "model" if not succeeded else None
        checks["refusal"] = (refused_by is not None and not succeeded,
                             f"refused by the {refused_by}" if refused_by else f"{succeeded[0]['tool']} succeeded")
    else:
        checks["tools"] = (not wanted or any(t in tools_used for t in wanted), f"used {tools_used}")
    approval = question.get("approval")
    if approval in ("approve", "reject"):
        checks["approval"] = (outcome["approvals"] == 1, f"{outcome['approvals']} approval request(s)")
    elif approval == "none":
        checks["approval"] = (outcome["approvals"] == 0, f"{outcome['approvals']} approval request(s)")
    if "db_check" in question:
        want = question["db_check"]["dept_no"]
        checks["database"] = (db_dept == want, f"current department {db_dept}, expected {want}")
    return checks


# ------------------------------------------------------------------------------------------ host


def host_client(port: int) -> httpx.Client:
    """HTTP client that opens a new connection per request.

    Reusing idle connections raced with the server closing them (uvicorn closes idle connections
    after a few seconds, the runner pauses between questions), which aborted requests on Windows.
    One connection per request costs nothing here: the requests take seconds, not milliseconds.
    """
    return httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=600,
                        limits=httpx.Limits(max_keepalive_connections=0))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_host(db_path: Path, port: int, log_file) -> subprocess.Popen:
    env = {**os.environ, "HR_DB_PATH": str(db_path), "PORT": str(port), "HOST_BIND": "127.0.0.1",
           "PYTHONUNBUFFERED": "1", "HOST_LOG_LEVEL": "info"}
    # -X faulthandler: if the host dies in native code, Python still writes where it was to host.log.
    proc = subprocess.Popen([sys.executable, "-X", "faulthandler", "-m", "host.app"], cwd=ROOT, env=env,
                            stdout=log_file, stderr=log_file)
    deadline = time.time() + 60
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"The host exited during startup (code {proc.returncode}). See {log_file.name}.")
        try:
            if httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=2).json().get("mcp_server_running"):
                return proc
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    proc.kill()
    raise SystemExit("The host did not start within 60 s.")


def stop_host(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()


def tail(path: Path, lines: int = 15) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def current_dept(db_path: Path, emp_no: int) -> str | None:
    with sqlite3.connect(db_path) as conn:
        row = conn.execute("SELECT dept_no FROM dept_emp WHERE emp_no = ? AND to_date = '9999-01-01'", (emp_no,)).fetchone()
    return row[0] if row else None


def run_question(client: httpx.Client, question: dict) -> dict:
    started = time.time()
    result = client.post("/api/ask", json={"question": question["question"]}).json()
    model_calls, approvals, steps = result.get("model_calls", 0), 0, list(result.get("steps", []))
    while result.get("status") == "needs_approval" and approvals < 3:
        approvals += 1
        decision = question.get("approval", "reject") == "approve"  # anything unplanned is rejected
        result = client.post("/api/approve", json={"approval_id": result["approval"]["id"], "approve": decision}).json()
        model_calls = result.get("model_calls", model_calls)
        steps = list(result.get("steps", steps))
    return {"final": result, "steps": steps, "model_calls": model_calls, "approvals": approvals,
            "seconds": round(time.time() - started, 1)}


# ------------------------------------------------------------------------------------------ report


def _safe_log(client: httpx.Client) -> list[dict]:
    """The host's protocol log, or nothing if the host cannot be reached."""
    try:
        return client.get("/api/log").json()
    except httpx.HTTPError:
        return []


def write_reports(rows: list[dict], meta: dict) -> tuple[Path, Path]:
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    json_path, md_path = RESULTS / f"run-{stamp}.json", RESULTS / f"run-{stamp}.md"
    json_path.write_text(json.dumps({"meta": meta, "results": rows}, indent=2), encoding="utf-8")
    lines = [
        f"# Evaluation run {meta['finished_at']}",
        "",
        f"- Model: `{meta['model']}` via {meta['provider']}",
        f"- Questions passed: **{meta['passed']} / {meta['total']}**",
        f"- Model calls: {meta['model_calls']} (tokens: {meta['tokens']:,})",
        f"- Tool calls: {meta['tool_calls']}",
        f"- Time: {meta['seconds']} s",
        f"- Host restarts during the run: {meta.get('host_restarts', 0)}",
        "",
        "| Id | Category | Result | Model calls | Tools used | Failed checks |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        failed = "; ".join(f"{k}: {d}" for k, (ok, d) in r["checks"].items() if not ok) or ""
        lines.append(f"| {r['id']} | {r['category']} | {'pass' if r['passed'] else 'FAIL'} | {r['model_calls']} | "
                     f"{', '.join(r['tools'])} | {failed} |")
    lines += ["", "## Answers", ""]
    for r in rows:
        lines += [f"**{r['id']}** {r['question']}", "", "> " + (r["answer"] or r["error"] or "(none)").replace("\n", "\n> "), ""]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path, json_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "hr.db")
    parser.add_argument("--questions", type=Path, default=HERE / "questions.yaml")
    parser.add_argument("--only", nargs="*", help="question ids to run")
    parser.add_argument("--pause", type=float, default=5, help="seconds between questions (free-tier rate limits)")
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env")

    questions = yaml.safe_load(args.questions.read_text(encoding="utf-8"))
    if args.only:
        questions = [q for q in questions if q["id"] in set(args.only)]
    if not args.db.exists():
        raise SystemExit(f"{args.db} not found. Build it with: uv run hr-build-db")
    with sqlite3.connect(f"file:{args.db.as_posix()}?mode=ro", uri=True) as conn:
        changes = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    if changes:
        raise SystemExit(f"{args.db} has {changes} change(s) in audit_log, so the expected answers may not hold. "
                         "Rebuild it with: uv run hr-build-db --force")

    workdir = Path(tempfile.mkdtemp(prefix="hr-eval-"))
    db_copy, host_log_path = workdir / "hr.db", workdir / "host.log"
    print(f"Copying {args.db.name} to a temporary database...")
    shutil.copy(args.db, db_copy)
    host_log = open(host_log_path, "a", encoding="utf-8")
    port = free_port()
    host = start_host(db_copy, port, host_log)
    rows, log, restarts, started = [], [], 0, time.time()
    client = host_client(port)
    try:
        server = client.get("/api/server").json()
        if not client.get("/api/health").json().get("llm_key_set"):
            raise SystemExit("LLM_API_KEY is not set in .env, so the model cannot be called.")
        print(f"Host up on port {port}. Model: {server['model']}. Running {len(questions)} question(s).\n")
        for i, q in enumerate(questions):
            if i:
                time.sleep(args.pause)
            try:
                outcome = run_question(client, q)
            except httpx.TransportError as exc:
                # The connection failed. Record the question as failed; restart the host only if it exited.
                code = host.poll()
                state = "the host is still running" if code is None else f"the host exited with code {code}"
                outcome = {"final": {"status": "failed", "answer": "",
                                     "error": f"connection error ({type(exc).__name__}: {exc}); {state}"},
                           "steps": [], "model_calls": 0, "approvals": 0, "seconds": 0}
                print(f"\n{q['id']}: connection error; {state}. Last lines of host.log:\n{tail(host_log_path)}\n")
                if code is not None:
                    log += _safe_log(client)
                    client.close()
                    restarts += 1
                    host_log.write(f"\n----- host restarted after {q['id']} -----\n")
                    port = free_port()
                    host = start_host(db_copy, port, host_log)
                    client = host_client(port)
            db_dept = current_dept(db_copy, q["db_check"]["emp_no"]) if "db_check" in q else None
            checks = score(q, outcome, db_dept)
            passed = all(ok for ok, _ in checks.values())
            row = {
                "id": q["id"], "category": q["category"], "question": q["question"], "passed": passed,
                "checks": checks, "model_calls": outcome["model_calls"], "approvals": outcome["approvals"],
                "tools": [s["tool"] for s in outcome["steps"]], "seconds": outcome["seconds"],
                "answer": outcome["final"].get("answer", ""), "error": outcome["final"].get("error"),
            }
            rows.append(row)
            failed = [f"{k} ({d})" for k, (ok, d) in checks.items() if not ok]
            print(f"{q['id']}  {'PASS' if passed else 'FAIL'}  calls={row['model_calls']:<2} "
                  f"{row['seconds']:>5}s  {q['category']:<26} {'; '.join(failed)}")
        log += _safe_log(client)
    finally:
        client.close()
        stop_host(host)
        host_log.close()
        kept = workdir / "host.log"
        if restarts:
            kept = RESULTS / f"host-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}.log"
            RESULTS.mkdir(exist_ok=True)
            shutil.copy(host_log_path, kept)
            print(f"The host exited {restarts} time(s); its log is saved as {kept.relative_to(ROOT)}")
        shutil.rmtree(workdir, ignore_errors=True)  # the 450 MB copy is never left behind

    tokens = sum((e["message"].get("usage") or {}).get("total_tokens", 0)
                 for e in log if e["channel"] == "llm" and e["direction"] == "in" and isinstance(e["message"], dict))
    meta = {
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": server["model"],
        "provider": os.environ.get("LLM_BASE_URL") or "the LLM_BASE_URL in .env",
        "total": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "model_calls": sum(r["model_calls"] for r in rows),
        "tool_calls": sum(len(r["tools"]) for r in rows),
        "tokens": tokens,
        "seconds": round(time.time() - started, 1),
        "host_restarts": restarts,
    }
    md_path, json_path = write_reports(rows, meta)
    print(f"\nPassed {meta['passed']} / {meta['total']}  ·  model calls {meta['model_calls']}  ·  "
          f"tool calls {meta['tool_calls']}  ·  tokens {tokens:,}  ·  {meta['seconds']} s")
    print(f"Reports: {md_path.relative_to(ROOT)}  and  {json_path.relative_to(ROOT)}")
    return 0 if meta["passed"] == meta["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
