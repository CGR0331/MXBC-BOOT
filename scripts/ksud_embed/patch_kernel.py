#!/usr/bin/env python3
"""把内嵌 ksud 的写入逻辑注入 KernelSU 内核树（零暴露版）。

用法: patch_kernel.py <KernelSU/kernel 目录>

设计约束：
1. blob 编进 .rodata，写入全程在内核内存里完成
2. 不注册任何 proc/sysfs 节点
3. 不往 /data/local/tmp 或任何可枚举目录落明文中间文件
4. 只覆盖已存在的 /data/adb/ksud，O_TRUNC 复用 inode，ksu_file 标签原样保留
5. 写盘瞬间 override_creds(ksu_cred)，避开 SUSFS sus_path 的 EROFS 伪装，
   写完立即 revert_creds，用户态观察不到任何差异
"""
import pathlib
import sys

root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else 'KernelSU/kernel')

kb = root / 'Kbuild'
s = kb.read_text()
if 'ksud_embed.o' not in s:
    s += '\nkernelsu-y += ksud_embed.o\nasflags-y += -I$(src)\n'
    kb.write_text(s)

p = root / 'runtime/boot_event.c'
s = p.read_text()
if 'ksu_install_embedded_ksud' in s:
    print('already patched')
    sys.exit(0)

if '#include <linux/cred.h>' not in s:
    s = s.replace('#include <linux/err.h>',
                  '#include <linux/err.h>\n#include <linux/cred.h>', 1)

helper = """
extern const char ksu_ksud_blob_start[];
extern const char ksu_ksud_blob_end[];
extern struct cred *ksu_cred;

/* 直接把编进 .rodata 的 ksud 覆盖回 /data/adb/ksud。
 * SUSFS 的 sus_path 会把非 su 上下文对该路径的访问伪装成 EROFS，
 * 因此只在这条 write 上切到 ksu_cred，结束后立刻还原。
 * O_TRUNC 复用 inode，ksu_file 标签与 stat 结果都不变。 */
void ksu_install_embedded_ksud(void)
{
	static bool installed = false;
	struct file *fp;
	const struct cred *saved;
	loff_t pos = 0;
	ssize_t w;
	size_t len = (size_t)(ksu_ksud_blob_end - ksu_ksud_blob_start);

	if (installed)
		return;

	saved = override_creds(ksu_cred);
	fp = filp_open(KSUD_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0755);
	if (IS_ERR(fp)) {
		revert_creds(saved);
		pr_err("ksud embed: open failed %ld\\n", PTR_ERR(fp));
		return;
	}
	w = kernel_write(fp, ksu_ksud_blob_start, len, &pos);
	filp_close(fp, NULL);
	revert_creds(saved);
	pr_info("ksud embed: wrote %zd/%zu\\n", w, len);
	if (w == (ssize_t)len)
		installed = true;
}
"""

anchors = [
    ('void on_post_fs_data(void)\n{\n\tstatic bool done = false;\n', '\n\tksu_install_embedded_ksud();\n'),
    ('void on_module_mounted(void)\n{\n', '\tksu_install_embedded_ksud();\n'),
    ('void on_boot_completed(void)\n{\n', '\tksu_install_embedded_ksud();\n'),
]

s = s.replace('void on_post_fs_data(void)\n{\n',
              helper + '\n' + 'void on_post_fs_data(void)\n{\n', 1)

hits = 0
for anchor, call in anchors:
    if anchor in s:
        s = s.replace(anchor, anchor + call, 1)
        hits += 1
    else:
        print('missing anchor:', anchor.split('(')[0])

p.write_text(s)
print('anchors patched:', hits)

# sucompat：用户执行 su 时已经 escape_with_root_profile，凭据是 su，
# 且 current 的挂载视图是 app 的真实 /data，这是成功概率最高的落点
sp = root / 'feature/sucompat.c'
ss = sp.read_text()
if 'ksu_install_embedded_ksud' not in ss:
    a3 = 'pr_info("ksu_handle_execveat_sucompat: su->ksud!\\n");'
    if a3 in ss:
        ss = ss.replace('int ksu_handle_execveat_sucompat(',
                        'extern void ksu_install_embedded_ksud(void);\n\nint ksu_handle_execveat_sucompat(', 1)
        ss = ss.replace(a3, a3 + '\n\tksu_install_embedded_ksud();', 1)
        sp.write_text(ss)
        print('sucompat anchor installed')
    else:
        print('sucompat anchor missing')

