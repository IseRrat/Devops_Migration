# 示例 C 项目（E12 A/B 联调用）

这是一个最小可构建的 C 项目，用来配合 E11–E12 的「A/B 分机联调」。它只有一个目标 `app`，由 `main.o` + `helper.o` 链接而成，运行输出 `1`。

## 1. 目录内容

```
Makefile      构建规则（显式规则，非模式规则）
main.c        主程序，包含 config.h / extra.h
helper.c      辅助函数，返回 0
config.h      项目头文件，#define VALUE 1
extra.h       另一个项目头文件（空内容）
unused.h      一个"被声明但没被使用"的头文件
expected-output.txt   期望输出（1）
```

## 2. 先自己构建一次

```bash
make            # 生成 main.o、helper.o、app
./app           # 输出 1
make clean      # 清理
```

## 3. 这个项目里故意留了两个"依赖声明问题"

| 目标 | 实际依赖（gcc -MM） | Makefile 声明 | 问题 |
|---|---|---|---|
| `main.o` | `main.c config.h extra.h` | `main.c unused.h` | 缺 `config.h`、`extra.h`（MISSING）；多 `unused.h`（REDUNDANT） |

也就是说：**能构建成功，但依赖声明是错的**。这正是 BuildChecker / EChecker 要报出来的东西，也是 MDFixer 要修的东西。

## 4. 联调时你（B 组）需要做的事

不需要改这个项目，只要：

1. 建 SSH 隧道：`ssh -N -L 18080:127.0.0.1:8080 <账号>@<A 组服务器>`
2. `curl -s http://127.0.0.1:18080/health` → 期望 `{"status":"ok","schema_version":"e11e12-1"}`
3. 用 A 组给的 `request.json` 发 `POST /v1/jobs`（两次，验幂等）
4. 轮询 `GET /v1/jobs/<job_id>` 到 `SUCCEEDED`
5. 下载 `candidate.patch`，核对 `sha256` 与响应头 `X-Content-SHA256` 一致
6. 把 4 项证据（两次 submit、job-final、patch 哈希、一句话结论）回传给 A 组

## 5. 如果你想让它变成"你自己的项目"

改一个函数体、或加一行 `#include`、或改一个变量名都算，但请**保持**下面三条约束，否则会被判 `UNSUPPORTED`：

- Makefile 用**显式规则**，每条规则恰好一个 `.c`，recipe 里用 `-o <目标>`；
- `CFLAGS` 只能是 空、`-O0`、`-O1`、`-O0 -DMODE=1` 之一；
- `make` 能成功构建（需要 `gcc` 与 `make`）。

## 6. 为什么不能用 CMake 项目

本实验的扫描器只解析 `Makefile` 里的显式规则（跳过含 `%` 的模式规则）。cJSON、libuv 这类 CMake 项目会被判 `UNSUPPORTED_PROJECT`。如果你有自己的 C 项目，请确认它有手写的、显式的 Makefile 规则。
