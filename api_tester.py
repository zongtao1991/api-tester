#!/usr/bin/env python3
"""接口批量测试与报告生成器 v1.0"""

import json
import sys
import time
import asyncio
import argparse
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass, field, asdict
from typing import Optional

import httpx

# ── 数据结构 ──────────────────────────────────────────────

@dataclass
class TestCase:
    name: str
    url: str
    method: str = "GET"
    headers: dict = field(default_factory=dict)
    body: Optional[dict] = None
    expect_status: int = 200
    timeout: float = 10
    group: str = "默认"

@dataclass
class TestResult:
    name: str
    group: str
    url: str
    method: str
    expect_status: int
    actual_status: Optional[int] = None
    elapsed_ms: float = 0
    passed: bool = False
    error: Optional[str] = None
    response_headers: dict = field(default_factory=dict)
    response_body: str = ""
    request_headers: dict = field(default_factory=dict)
    request_body: Optional[str] = None

# ── 加载用例 ──────────────────────────────────────────────

def load_cases(path: str) -> list[TestCase]:
    p = Path(path)
    if not p.exists():
        print(f"✗ 文件不存在: {path}")
        sys.exit(1)
    raw = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        print("✗ 用例文件必须是 JSON 数组")
        sys.exit(1)
    cases = []
    for i, item in enumerate(raw):
        if "url" not in item or "method" not in item:
            print(f"✗ 用例 #{i+1} 缺少 url 或 method")
            sys.exit(1)
        cases.append(TestCase(
            name=item.get("name", f"用例-{i+1}"),
            url=item["url"],
            method=item["method"].upper(),
            headers=item.get("headers", {}),
            body=item.get("body"),
            expect_status=item.get("expect_status", 200),
            timeout=item.get("timeout", 10),
            group=item.get("group", "默认"),
        ))
    return cases

# ── 执行引擎 ──────────────────────────────────────────────

async def run_case(client: httpx.AsyncClient, case: TestCase) -> TestResult:
    result = TestResult(
        name=case.name, group=case.group, url=case.url,
        method=case.method, expect_status=case.expect_status,
        request_headers=case.headers,
        request_body=json.dumps(case.body, ensure_ascii=False) if case.body else None,
    )
    t0 = time.perf_counter()
    try:
        kwargs = dict(
            method=case.method, url=case.url,
            headers=case.headers, timeout=case.timeout,
            follow_redirects=False,
        )
        if case.body and case.method in ("POST", "PUT", "PATCH"):
            ct = case.headers.get("Content-Type", "")
            if "json" in ct or not ct:
                kwargs["json"] = case.body
            else:
                kwargs["data"] = case.body

        resp = await client.request(**kwargs)
        elapsed = (time.perf_counter() - t0) * 1000

        result.actual_status = resp.status_code
        result.elapsed_ms = round(elapsed, 1)
        result.response_headers = dict(resp.headers)
        try:
            result.response_body = resp.text[:2000]
        except Exception:
            result.response_body = f"[binary {len(resp.content)} bytes]"
        result.passed = resp.status_code == case.expect_status

    except httpx.TimeoutException:
        result.elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        result.error = f"超时 (>{case.timeout}s)"
    except httpx.ConnectError as e:
        result.elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        result.error = f"连接失败: {e}"
    except Exception as e:
        result.elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
        result.error = f"{type(e).__name__}: {e}"
    return result


async def run_all(cases: list[TestCase], concurrency: int = 5) -> list[TestResult]:
    sem = asyncio.Semaphore(concurrency)
    results = []

    async def _run(case: TestCase):
        async with sem:
            return await run_case(client, case)

    async with httpx.AsyncClient() as client:
        tasks = [_run(c) for c in cases]
        total = len(tasks)
        done = 0
        for coro in asyncio.as_completed(tasks):
            r = await coro
            done += 1
            icon = "✓" if r.passed else ("⚠" if r.error else "✗")
            status_str = str(r.actual_status) if r.actual_status else r.error or "N/A"
            print(f"  [{done}/{total}] {icon} {r.name} → {status_str} ({r.elapsed_ms}ms)")
            results.append(r)

    # 按原始顺序排序
    order = {c.name: i for i, c in enumerate(cases)}
    results.sort(key=lambda r: order.get(r.name, 999))
    return results

# ── 报告生成 ──────────────────────────────────────────────

def gen_stats(results: list[TestResult]) -> dict:
    total = len(results)
    passed = sum(1 for r in results if r.passed)
    failed = sum(1 for r in results if not r.passed and not r.error)
    errored = sum(1 for r in results if r.error)
    times = [r.elapsed_ms for r in results]
    times_sorted = sorted(times)
    avg = sum(times) / total if total else 0
    p95 = times_sorted[int(total * 0.95)] if total else 0
    p99 = times_sorted[int(total * 0.99)] if total else 0
    return dict(
        total=total, passed=passed, failed=failed, errored=errored,
        pass_rate=round(passed / total * 100, 1) if total else 0,
        avg_ms=round(avg, 1), p95_ms=round(p95, 1), p99_ms=round(p99, 1),
        min_ms=round(min(times), 1) if times else 0,
        max_ms=round(max(times), 1) if times else 0,
    )


def gen_html(results: list[TestResult], stats: dict, output: str):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    groups = {}
    for r in results:
        groups.setdefault(r.group, []).append(r)

    rows = ""
    for group, items in groups.items():
        rows += f'<tr class="group-row"><td colspan="7">📁 {group} ({len(items)})</td></tr>\n'
        for r in items:
            if r.passed:
                cls, icon = "pass", "✅"
            elif r.error:
                cls, icon = "error", "⚠️"
            else:
                cls, icon = "fail", "❌"
            actual = str(r.actual_status) if r.actual_status else "-"
            note = r.error or ""
            rows += f'''<tr class="{cls}" onclick="toggleDetail(this)">
  <td>{icon}</td><td>{r.name}</td><td><code>{r.method}</code></td>
  <td class="mono">{r.expect_status}</td><td class="mono">{actual}</td>
  <td class="mono">{r.elapsed_ms}ms</td><td class="note">{note}</td>
</tr>
<tr class="detail hidden"><td colspan="7"><div class="detail-box">
  <b>URL:</b> <code>{r.url}</code><br>
  <b>请求 Headers:</b> <pre>{json.dumps(r.request_headers, indent=2, ensure_ascii=False)}</pre>
  {"<b>请求 Body:</b> <pre>" + r.request_body + "</pre>" if r.request_body else ""}
  <b>响应 Headers:</b> <pre>{json.dumps(r.response_headers, indent=2, ensure_ascii=False)}</pre>
  <b>响应 Body:</b> <pre>{r.response_body[:1000]}</pre>
</div></td></tr>\n'''

    fail_summary = ""
    failed_items = [r for r in results if not r.passed]
    if failed_items:
        fail_summary = "<h2>❌ 失败详情</h2><div class='fail-list'>"
        for r in failed_items:
            reason = r.error if r.error else f"期望 {r.expect_status}，实际 {r.actual_status}"
            fail_summary += f'''<div class="fail-card">
  <div class="fail-title">{r.name}</div>
  <div class="fail-meta"><code>{r.method} {r.url}</code></div>
  <div class="fail-reason">原因：{reason}</div>
  <div class="fail-time">耗时：{r.elapsed_ms}ms</div>
</div>\n'''
        fail_summary += "</div>"

    html = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>接口测试报告 - {ts}</title>
<style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ background:#0d1117; color:#c9d1d9; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; padding:24px; }}
h1 {{ color:#58a6ff; margin-bottom:8px; font-size:24px; }}
.ts {{ color:#8b949e; font-size:13px; margin-bottom:24px; }}
.stats {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(140px,1fr)); gap:12px; margin-bottom:24px; }}
.stat {{ background:#161b22; border:1px solid #30363d; border-radius:8px; padding:16px; text-align:center; }}
.stat .val {{ font-size:28px; font-weight:700; }}
.stat .lbl {{ font-size:12px; color:#8b949e; margin-top:4px; }}
.stat.green .val {{ color:#3fb950; }}
.stat.red .val {{ color:#f85149; }}
.stat.yellow .val {{ color:#d29922; }}
.stat.blue .val {{ color:#58a6ff; }}
.bar {{ background:#161b22; border-radius:8px; height:32px; margin-bottom:24px; overflow:hidden; display:flex; border:1px solid #30363d; }}
.bar .pass-bar {{ background:#238636; height:100%; transition:width .5s; }}
.bar .fail-bar {{ background:#da3633; height:100%; }}
.bar .err-bar {{ background:#9e6a03; height:100%; }}
table {{ width:100%; border-collapse:collapse; background:#161b22; border-radius:8px; overflow:hidden; border:1px solid #30363d; }}
th {{ background:#21262d; padding:10px 12px; text-align:left; font-size:13px; color:#8b949e; border-bottom:1px solid #30363d; }}
td {{ padding:8px 12px; border-bottom:1px solid #21262d; font-size:13px; }}
tr:hover {{ background:#1c2128; cursor:pointer; }}
tr.group-row {{ background:#0d1117; }}
tr.group-row td {{ font-weight:700; color:#58a6ff; font-size:14px; padding:12px; }}
tr.pass td:first-child {{ color:#3fb950; }}
tr.fail td:first-child {{ color:#f85149; }}
tr.error td:first-child {{ color:#d29922; }}
.mono {{ font-family:"JetBrains Mono",monospace; }}
.note {{ color:#f85149; font-size:12px; }}
.hidden {{ display:none; }}
.detail-box {{ background:#0d1117; padding:16px; border-radius:6px; margin:4px 0; font-size:12px; }}
.detail-box pre {{ background:#161b22; padding:8px; border-radius:4px; overflow-x:auto; margin:4px 0 8px; color:#8b949e; font-size:11px; max-height:200px; }}
.detail-box code {{ color:#79c0ff; }}
h2 {{ color:#f85149; margin:32px 0 16px; font-size:18px; }}
.fail-list {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:12px; }}
.fail-card {{ background:#161b22; border:1px solid #da3633; border-radius:8px; padding:16px; }}
.fail-title {{ font-weight:700; color:#f85149; margin-bottom:6px; }}
.fail-meta {{ font-size:12px; color:#8b949e; margin-bottom:6px; }}
.fail-meta code {{ color:#79c0ff; }}
.fail-reason {{ font-size:13px; color:#ffa657; margin-bottom:4px; }}
.fail-time {{ font-size:12px; color:#8b949e; }}
.footer {{ margin-top:32px; text-align:center; color:#484f58; font-size:12px; }}
</style>
</head>
<body>
<h1>📊 接口测试报告</h1>
<div class="ts">{ts} | 共 {stats["total"]} 个用例 | 并发执行</div>

<div class="stats">
  <div class="stat green"><div class="val">{stats["pass_rate"]}%</div><div class="lbl">通过率</div></div>
  <div class="stat green"><div class="val">{stats["passed"]}</div><div class="lbl">通过</div></div>
  <div class="stat red"><div class="val">{stats["failed"]}</div><div class="lbl">失败</div></div>
  <div class="stat yellow"><div class="val">{stats["errored"]}</div><div class="lbl">异常</div></div>
  <div class="stat blue"><div class="val">{stats["avg_ms"]}ms</div><div class="lbl">平均耗时</div></div>
  <div class="stat blue"><div class="val">{stats["p95_ms"]}ms</div><div class="lbl">P95</div></div>
  <div class="stat blue"><div class="val">{stats["p99_ms"]}ms</div><div class="lbl">P99</div></div>
  <div class="stat"><div class="val">{stats["min_ms"]}~{stats["max_ms"]}ms</div><div class="lbl">耗时范围</div></div>
</div>

<div class="bar">
  <div class="pass-bar" style="width:{stats["passed"]/stats["total"]*100 if stats["total"] else 0}%"></div>
  <div class="fail-bar" style="width:{stats["failed"]/stats["total"]*100 if stats["total"] else 0}%"></div>
  <div class="err-bar" style="width:{stats["errored"]/stats["total"]*100 if stats["total"] else 0}%"></div>
</div>

<table>
<thead><tr><th></th><th>用例名</th><th>方法</th><th>期望</th><th>实际</th><th>耗时</th><th>备注</th></tr></thead>
<tbody>
{rows}
</tbody>
</table>

{fail_summary}

<div class="footer">API Tester v1.0 | 生成于 {ts}</div>

<script>
function toggleDetail(row) {{
  const next = row.nextElementSibling;
  if (next && next.classList.contains('detail')) {{
    next.classList.toggle('hidden');
  }}
}}
</script>
</body>
</html>'''

    Path(output).write_text(html, encoding="utf-8")


def gen_json(results: list[TestResult], stats: dict, output: str):
    data = {
        "generated_at": datetime.now().isoformat(),
        "stats": stats,
        "results": [asdict(r) for r in results],
    }
    Path(output).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

# ── CLI 入口 ──────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="接口批量测试与报告生成器")
    parser.add_argument("cases", nargs="?", default="test_cases.json", help="用例文件路径 (默认 test_cases.json)")
    parser.add_argument("-c", "--concurrency", type=int, default=5, help="并发数 (默认 5)")
    parser.add_argument("-o", "--output", default="report.html", help="HTML报告路径 (默认 report.html)")
    parser.add_argument("--json", dest="json_out", default=None, help="同时输出 JSON 报告")
    parser.add_argument("--no-color", action="store_true", help="禁用终端颜色")
    args = parser.parse_args()

    print(f"\n🚀 加载用例: {args.cases}")
    cases = load_cases(args.cases)
    print(f"   找到 {len(cases)} 个用例，并发={args.concurrency}\n")

    print("── 执行中 ──")
    results = asyncio.run(run_all(cases, args.concurrency))

    stats = gen_stats(results)
    print(f"\n── 结果 ──")
    print(f"   总计: {stats['total']} | ✅ 通过: {stats['passed']} | ❌ 失败: {stats['failed']} | ⚠️ 异常: {stats['errored']}")
    print(f"   通过率: {stats['pass_rate']}%")
    print(f"   耗时: avg={stats['avg_ms']}ms  P95={stats['p95_ms']}ms  P99={stats['p99_ms']}ms")

    gen_html(results, stats, args.output)
    print(f"\n📄 HTML 报告: {args.output}")

    if args.json_out:
        gen_json(results, stats, args.json_out)
        print(f"📄 JSON 报告: {args.json_out}")

    print()
    sys.exit(0 if stats["failed"] + stats["errored"] == 0 else 1)


if __name__ == "__main__":
    main()
