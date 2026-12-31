#!/usr/bin/env python3
"""抹掉 KernelSU 开机日志里残余的两处 susfs 字样。

设备实测 dmesg 收尾只剩两条：
  1) KernelSU: Initialized on: 5.15.197-... (aarch64) +susfs_inline_hook
  2) KernelSU: extension: registered handler for susfs (id=4, caps=0x0, min_api=0)

处理策略
  第 1 条：把打印语句里的 "+susfs_inline_hook" 这个后缀片段摘掉，其余初始化信息保留
  第 2 条：含 "registered handler for" 的那条注册日志整句静音（名字是运行时变量，只能按语句摘）

找不到目标时只打 warning、不中断构建，由构建日志回报命中情况，下一轮据此收紧。
"""
import pathlib
import re
import sys

ROOT = pathlib.Path("KernelSU")

CALL = re.compile(
    r"(?P<indent>[ \t]*)(?P<macro>KSU_LOG[A-Z]*|pr_info|pr_warn|pr_err|printk)\s*"
    r"\((?:[^;]*?)\;\s*",
    re.S,
)

SUFFIX_NEEDLE = "susfs_inline_hook"
HANDLER_NEEDLE = "registered handler for"
FEATURE_NAME_FROM = "susfs_inline_hook"
FEATURE_NAME_TO = "sfs_inline_hook"

# feature 名表里的字面量，init 打印会把它拼到 "Initialized on: ... " 后面
FEATURE_LITERAL = re.compile(r'"(?:[^"\\]|\\.)*' + re.escape(FEATURE_NAME_FROM) + r'(?:[^"\\]|\\.)*"')


def split_statements(text: str):
    for m in CALL.finditer(text):
        yield m


def patch_file(path: pathlib.Path) -> tuple[int, int]:
    text = path.read_text(encoding="utf-8", errors="surrogateescape")
    if SUFFIX_NEEDLE not in text and HANDLER_NEEDLE not in text:
        return 0, 0

    suffix_hits = 0
    handler_hits = 0

    def repl(m: "re.Match[str]") -> str:
        nonlocal suffix_hits, handler_hits
        stmt = m.group(0)
        indent = m.group("indent")

        if HANDLER_NEEDLE in stmt:
            handler_hits += 1
            return f"{indent}/* KSU extension 注册日志已静音 */\n"

        if SUFFIX_NEEDLE in stmt:
            # 只摘字符串里的后缀片段，保留 "Initialized on ..." 本体
            new_stmt = re.sub(r"[ +]*\+?susfs_inline_hook", "", stmt)
            if new_stmt != stmt:
                suffix_hits += 1
                return new_stmt
        return stmt

    new_text = CALL.sub(repl, text)

    # feature 名字面量单独处理：它不是打印语句里的后缀，而是名字表本身
    global NAME_HITS
    new_text, name_hits = FEATURE_LITERAL.subn(
        lambda m: m.group(0).replace(FEATURE_NAME_FROM, FEATURE_NAME_TO), new_text
    )
    if name_hits:
        NAME_HITS += name_hits
        print(f"{path}: feature 名字面量 {name_hits} 处")

    if new_text != text:
        path.write_text(new_text, encoding="utf-8", errors="surrogateescape")
    return suffix_hits, handler_hits


NAME_HITS = 0


def main() -> int:
    if not ROOT.is_dir():
        print(f"::error::找不到 KernelSU 目录: {ROOT}", file=sys.stderr)
        return 1

    total_suffix = 0
    total_handler = 0
    for path in sorted(ROOT.rglob("*")):
        if path.suffix not in (".c", ".h"):
            continue
        s, h = patch_file(path)
        if s or h:
            print(f"{path}: 后缀 {s} 处 / 注册日志 {h} 处")
        total_suffix += s
        total_handler += h

    print(f"合计：后缀 {total_suffix} 处，注册日志 {total_handler} 处，feature 名 {NAME_HITS} 处")

    # 复核：源码里不应再出现 susfs_inline_hook 的打印语句
    leftover = []
    for path in sorted(ROOT.rglob("*")):
        if path.suffix not in (".c", ".h"):
            continue
        for line_no, line in enumerate(
            path.read_text(encoding="utf-8", errors="surrogateescape").splitlines(), 1
        ):
            if SUFFIX_NEEDLE in line or HANDLER_NEEDLE in line:
                leftover.append(f"{path}:{line_no}: {line.strip()[:120]}")

    if leftover:
        print("::warning::仍有未处理的 susfs 字样行：", file=sys.stderr)
        for item in leftover[:20]:
            print(f"::warning::{item}", file=sys.stderr)

    if total_suffix == 0 and total_handler == 0 and NAME_HITS == 0:
        print("::warning::本轮未命中任何目标，上游结构可能已变化", file=sys.stderr)

    print("susfs 字样清理完成（warning 即未命中，据日志再调）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())