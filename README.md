# API Tester — 接口批量测试与报告生成器

读取 `test_cases.json`，批量并发请求，对比实际/预期状态码，生成 HTML 测试报告。

## 安装

```bash
pip install httpx
```

## 用例格式

`test_cases.json`：

```json
[
  {
    "name": "获取用户列表",
    "group": "用户模块",
    "url": "https://api.example.com/users",
    "method": "GET",
    "headers": {"Authorization": "Bearer xxx"},
    "body": null,
    "expect_status": 200,
    "timeout": 10
  }
]
```

| 字段 | 必填 | 说明 |
|------|------|------|
| `url` | ✅ | 请求地址 |
| `method` | ✅ | HTTP 方法 |
| `expect_status` | - | 期望状态码，默认 200 |
| `name` | - | 用例名称 |
| `group` | - | 分组名称 |
| `headers` | - | 请求头 JSON |
| `body` | - | 请求体（POST/PUT/PATCH） |
| `timeout` | - | 超时秒数，默认 10 |

## 使用

```bash
# 默认：读 test_cases.json → 输出 report.html
python api_tester.py

# 指定用例文件和输出
python api_tester.py my_cases.json -o my_report.html

# 设并发数 + 同时输出 JSON
python api_tester.py -c 10 --json result.json

# 查看帮助
python api_tester.py -h
```

## 报告内容

- **统计卡片**：通过率、通过/失败/异常数、平均耗时、P95/P99
- **进度条**：通过(绿)/失败(红)/异常(黄) 可视化
- **用例表格**：按分组折叠，点击展开请求/响应详情
- **失败详情**：单独列出所有失败用例及原因
