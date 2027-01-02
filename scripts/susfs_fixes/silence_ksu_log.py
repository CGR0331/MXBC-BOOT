#!/usr/bin/env python3
"""静音 KernelSU 侧 sucompat 的 susfs 日志。

设备实测：开机后 dmesg 里 317 条
    KernelSU: susfs: mark no sucompat checks for pid: '255', exec: '/system/bin/init'

这条不是 fs/susfs.c 那套宏打的，而是 KernelSU 自己的扩展/hook 里的打印，
所以 CONFIG_KSU_SUSFS_ENABLE_LOG 管不到它，关掉 kernel 侧那套宏之后它照旧输出。

这里在构建期把这条打印整句去掉（替换为空语句注释）。pr_debug 方案要依赖
CONFIG_DYNAMIC_DEBUG 的写法差异，直接去掉语句最稳，且不影响任何逻辑。
"""
import pathlib
import re
import sys

ROOT = pathlib.Path("KernelSU")
NEEDLE = "mark no sucompat checks"

# 匹配一整条打印语句（支持跨行）：KSU_LOGx("...susfs: mark no sucompat..." ...);
CALL = re.compile(
    r'(?P<indent>[ \t]*)(?P<macro>KSU_LOG[A-Z]*|pr_info|pr_warn|pr_err|printk)\s*'
    r'\(\s*"[^"]*' + re.escape(NEEDLE) + r'[^"]*"[^;]*?\;\s*',
    re.S,
)


def patch_file(path: pathlib.Path) -> int:
    text = path.read_text(encoding="utf-8", errors="surrogateescape")
    if NEEDLE not in text:
        return 0

    new_text, hits = CALL.subn(
        lambda m: f"{m.group('indent')}/* susfs sucompat 日志已静音 */\n", text
    )
    if hits == 0:
        print(f"::warning::{path} 命中关键串但未匹配到打印语句，可能是拼接写法", file=sys.stderr)
        return 0

    path.write_text(new_text, encoding="utf-8", errors="surrogateescape")
    print(f"{path}: 静音 {hits} 处")
    return hits


def main() -> int:
    if not ROOT.is_dir():
        print(f"::error::找不到 KernelSU 目录: {ROOT}", file=sys.stderr)
        return 1

    total = 0
    touched = []
    for path in sorted(ROOT.rglob("*")):
        if path.suffix not in (".c", ".h"):
            continue
        hits = patch_file(path)
        if hits:
            total += hits
            touched.append(path.as_posix())

    if total == 0:
        already = any(
            "susfs sucompat 日志已静音" in p.read_text(encoding="utf-8", errors="surrogateescape")
            for p in ROOT.rglob("*")
            if p.suffix in (".c", ".h")
        )
        if already:
            print("KernelSU 侧该日志已静音，跳过")
            return 0
        # release 标签的上游可能压根没有这条日志语句，那就没有可静音的对象。
        print("::warning::未找到 mark no sucompat checks 的打印语句，该版本无此日志，跳过", file=sys.stderr)
        return 0

    print(f"合计静音 {total} 处，涉及文件: {', '.join(touched)}")

    for path in (ROOT.rglob("*")):
        if path.suffix not in (".c", ".h"):
            continue
        for line_no, line in enumerate(
            path.read_text(encoding="utf-8", errors="surrogateescape").splitlines(), 1
        ):
            if NEEDLE in line:
                print(f"::error::残留未静音: {path}:{line_no}: {line.strip()}", file=sys.stderr)
                return 1
    print("复核通过：KernelSU 侧已无该日志的打印语句")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())