#!/usr/bin/env python3
"""补全 SUSFS 关闭 CONFIG_KSU_SUSFS_ENABLE_LOG 时缺失的空宏。

上游 kernel_patches/fs/susfs.c 的日志宏只有 #ifdef 分支定义了四个，
#else 分支漏掉 SUSFS_LOGI_RL 与 SUSFS_LOGE_RL，而第 82、153 行无条件调用
SUSFS_LOGI_RL。一旦把 CONFIG_KSU_SUSFS_ENABLE_LOG 关掉，这两处就变成
隐式声明，在 -Werror 下直接编译失败。

这里在 #else 分支补两枚空宏，让关闭日志后仍能通过编译。
"""
import pathlib
import re
import sys

TARGET = pathlib.Path("fs/susfs.c")

EMPTY_MACROS = (
    "#define SUSFS_LOGI_RL(fmt, ...) \n"
    "#define SUSFS_LOGE_RL(fmt, ...) \n"
)

# 匹配 #else 分支里 SUSFS_LOGE 空宏之后、紧接着的 #endif
PATTERN = re.compile(
    r"(#define SUSFS_LOGE\(fmt, \.\.\.\)[ \t]*\n)(#endif[^\n]*\n)",
    re.M,
)


def main() -> int:
    if not TARGET.exists():
        print(f"::error::找不到 {TARGET}，SUSFS 补丁可能未应用", file=sys.stderr)
        return 1

    text = TARGET.read_text(encoding="utf-8", errors="surrogateescape")

    # 只看 #else 分支，_RL 在 #ifdef 分支里本来就有定义，按全文判断会误认为已补齐
    else_block = re.search(
        r"#ifdef CONFIG_KSU_SUSFS_ENABLE_LOG\n.*?#else\n(.*?)#endif", text, re.S
    )
    if else_block and "define SUSFS_LOGI_RL" in else_block.group(1):
        print("SUSFS 空宏已完整，跳过")
        return 0

    new_text, hits = PATTERN.subn(lambda m: m.group(1) + EMPTY_MACROS + m.group(2), text, count=1)
    if hits != 1:
        print("::error::未找到 #else 分支插入点，上游宏定义结构可能已变化", file=sys.stderr)
        print("::error::请检查 fs/susfs.c 里 SUSFS_LOGE 空宏与 #endif 的相对位置", file=sys.stderr)
        return 1

    TARGET.write_text(new_text, encoding="utf-8", errors="surrogateescape")

    for line_no, line in enumerate(new_text.splitlines(), 1):
        if "SUSFS_LOGI_RL(fmt" in line or "SUSFS_LOGE_RL(fmt" in line:
            print(f"fs/susfs.c:{line_no}:{line.strip()}")
    print("SUSFS 关闭日志所需的空宏已补齐")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())