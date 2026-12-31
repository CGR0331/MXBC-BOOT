# MXBC-BOOT

小米 13 Ultra（ishtar / SM8550）的内核构建编排仓库。仓库里只放**构建编排、补丁脚本与本地资源**，内核源码、KernelSU 源码、AnyKernel3、补丁集全部在构建时从各自上游拉取，仓库内不保存任何上游副本。

## 一、工作流

| 工作流 | 文件 | 触发 | 用途 |
|---|---|---|---|
| 小米13ultra内核构建 | `.github/workflows/mxbc-13ultra.yml` | workflow_dispatch（手动） | 出 boot-gz 与 vbmeta |
| 内核构建流程 | `.github/workflows/build.yml` | 被上面那个 `uses` 调用 | 实际构建步骤，63 段编排 |

### 手动触发时的选择

打开 Actions → 小米13ultra内核构建 → Run workflow，只有一个选项：

```
管理器构建版本
  最新正式版    对齐 v3.0.1（ksu_commit = 1c7a221d1b6fe8bc673376c7591b9b4cacf769e9）
                KSU_VERSION = 30000 + main 提交数 + 996 = 35203
                与已发布的正式管理器同一提交，版本号稳定

  最新版本      不钉提交（ksu_commit 置空）
                KSU_VERSION = 30000 + main HEAD 提交数 + 996
                跟随上游 main 最新提交，版本号随上游推进
```

两条路的 `build_channel` 分别写成 `正式 (Release)` 与 `最新 (HEAD)`，只用于摘要与标识。

## 二、固定项

| 项 | 值 | 落地方式 |
|---|---|---|
| 内核分支 | android13-5.15 | `android_version: android13` / `kernel_version: 5.15` |
| 子版本 | 内核代码取最新 LTS，`uname` 报串里的 197 | `sub_level: X` 让同步跟最新；`version` 有值时 `SUBLEVEL` 掰到 197，与伪装串一致 |
| UTS 版本串 | `5.15.197-android13-8-00017-g6a42d5ffa908-ab15936251` | `version` 输入 → `CLEAN_VERSION` + `KERNELVERSION`，并同步把 `SUBLEVEL` 掰到串里的 197 |
| 构建时间 | `Fri Jul 24 09:15:28 UTC 2026` | `build_time` → `KBUILD_BUILD_TIMESTAMP` 与 `UTS_VERSION` |
| 管理器 | SukiSU-Nova | `ksu_variant: SukiSU-Nova` |
| SUSFS | 开启 | `enable_susfs: true` → 分支走 `builtin` |
| KPM | 开启 | `use_kpm: true` → 构建期注入 kpimg |
| zram / BBG / 网络增强 | 开启 | `use_zram` / `use_bbg` / `use_net_enhance` 全 true |
| 产物 | 只有 boot-gz 与 vbmeta | 已裁掉 AnyKernel3 zip 与 AK3 包上传 |

## 三、构建时拉取的上游（仓库内不含这些副本）

| 上游 | 用途 |
|---|---|
| `https://github.com/LingLuo17/AnyKernel3` | AnyKernel3 主体（分支 `gki-2.0`，取不到回落默认分支） |
| `https://github.com/LingLuo17/susfs4ksu` | SUSFS 内核补丁 |
| `https://github.com/WildKernels/kernel_patches` | 内核补丁集 |
| `https://github.com/ShirkNeko/SukiSU_patch` | SukiSU 补丁集（zram 等回退来源） |
| `https://github.com/Numbersf/Action-Build` | 构建辅助脚本 |
| `https://git.nya.shirkneko.top:20003/shirkneko/SukiSU.git` | SukiSU-Nova 内核侧源码（main / builtin） |
| `https://android.googlesource.com/kernel/common` | GKI android13-5.15 源码，`repo init` 同步最新 LTS |
| `https://github.com/LineageOS/android_prebuilts_gcc_linux-x86_aarch64_aarch64-linux-gnu-6.4.1` | GCC 交叉编译器 |
| GKI 预编译工具链 | 构建工具链、avbtool、mkbootimg |

## 四、内核侧的全部修改（相对上游 GKI + 上游 KernelSU）

### 4.1 内嵌 ksud（零暴露）

`scripts/ksud_embed/patch_kernel.py` 在构建时改三份内核源码：

```
KernelSU/kernel/Kbuild                kernelsu-y += ksud_embed.o
KernelSU/kernel/runtime/boot_event.c  注入 ksu_install_embedded_ksud() 本体
                                      并在 on_post_fs_data / on_module_mounted /
                                      on_boot_completed 三个入口各加一次调用
KernelSU/kernel/feature/sucompat.c    在 pr_info("...su->ksud!") 之后加一次调用
```

```c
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
		pr_err("ksud embed: open failed %ld\n", PTR_ERR(fp));
		return;
	}
	w = kernel_write(fp, ksu_ksud_blob_start, len, &pos);
	filp_close(fp, NULL);
	revert_creds(saved);
	pr_info("ksud embed: wrote %zd/%zu\n", w, len);
	if (w == (ssize_t)len)
		installed = true;
}
```

设计约束：

```
1  ksud 二进制编进 .rodata（ksud_embed.S 的 .incbin），写入全程在内核内存完成
2  不注册任何 proc/sysfs 节点
3  不往 /data/local/tmp 或任何可枚举目录落中间文件
4  O_TRUNC 覆盖 /data/adb/ksud，inode 复用，ksu_file 标签与 stat 结果不变
5  写盘瞬间 override_creds(ksu_cred)，避开 SUSFS sus_path 的 EROFS 伪装，写完立即 revert_creds
6  init.rc 零注入：不写 /proc/ksu_install_ksud，不 exec sh 搬运
```

### 4.2 日志零写入

构建期断言，ksud 源码里 susfs 模块模板不再出现任何落盘路径：

```
grep -q  'LOG_FILE=/dev/null'   prelude.rs        必须命中
! grep   'catch_bootlog'        init_event.rs     必须不命中
! grep   'BOOTLOG_TIMEOUT'      defs.rs           必须不命中
! grep   'LOG_DIR/{'            prelude.rs        必须不命中
! grep -r 'LOG_FILE="$LOG_DIR'  susfs_module/     必须不命中
strings 编出来的 ksud 里 dmesg.log / logcat.log 计数为 0
```

结果：`/data/adb/ksu/log` 下不再生成 `dmesg.log`、`dmesg.old.log`、`logcat.log`、`logcat.old.log`、`susfs_boot_completed.log`、`susfs_post_fs_data.log`、`susfs_post_mount.log`、`susfs_service.log` 这八个文件。

### 4.3 KPM：构建期注入 kpimg

```
./scripts/kpm/kptools-x86_64 -p -s 123 -i ./Image -k scripts/kpm/kpimg -o ./Image.kp
test -s ./Image.kp
mv ./Image.kp ./Image
cp ./Image ./bootimgs/Image
```

```
kpimg             378,096 字节  magic "KP1158"
sha256            7c8a10c10d3968a5a24c2503cbd1e999dd7f3c2ec7fcf9c9625a7cbb690b27e5
kptools-x86_64  1,757,104 字节  KernelPatch 主机版
superkey          123
```

`kptools -p` 对同一 Image + kpimg 幂等，重复执行不会二次改写。

### 4.4 UTS 版本与构建时间钉死

```
version      → CLEAN_VERSION = -android13-8-00017-g6a42d5ffa908-ab15936251
               display_sub=197 → KERNELVERSION = 5.15.197
build_time   → KBUILD_BUILD_TIMESTAMP，UTS_VERSION 固定为
               #1 SMP PREEMPT Fri Jul 24 09:15:28 UTC 2026
```

### 4.5 其余内核侧适配（脚本已随仓库带入）

```
scripts/susfs_fixes/apply.sh          SUSFS 补丁归一化层：vfs_statx hunk 修补、
                                      sus_path_loop 回退、priority filter 归位
scripts/kleaf_fixes/                  Kleaf 构建约束绕过（defconfig 校验、KMI strict 剥离）
scripts/net_compat/add_tcp_snd_cwnd.py  TCP 拥塞窗口补丁位置适配
scripts/ntsync_compat/                ntsync lockdep 兼容头
scripts/bbg_fixes/fix_blkdev_helper.sh Baseband Guard 的 blkdev helper 修补
scripts/finasu_compat/                FinaSU 专用管理器证书与路径隐藏处理
scripts/sukisu_uapi_sync/sync.sh      SukiSU UAPI 版本同步，让内嵌 ksud 与内核侧一致
scripts/ksu_post_setup.sh             KSU 检出后的收尾（版本注入、目录挂载）
hmbird_patch.c                        内核树内 hmbird 补丁对象
zram/                                 zram 补丁与 lz4 NEON 应用脚本
security_patch/                       CVE-2026-43499 rtmutex 修复链（5.10/5.15/6.1/6.6/6.12）
config/config, config/zram.config     defconfig 片段
data/android13/                       设备与分支数据（分支名、工具链、defconfig 模板）
prebuilt/avbtool.py                   avbtool 1.4.0，支持 update_partition_descriptor
prebuilt/vbmeta_baseline.img          原厂 vbmeta 基线，按本次 boot 重算 boot descriptor
```

## 五、产物

每次成功构建产两个文件，同时作为 artifact 与 Release 附件：

```
android13-5.15.<实际子版本>-lts-boot-gz.img   boot 分区镜像（header v4，含 ksud ramdisk 与 kpimg）
vbmeta-android13-5.15-<实际子版本>.img        配套 vbmeta（boot descriptor 已按本次镜像重算）
```

```
boot-gz 构造
  Image（GKI 最新 LTS）→ ksud 内嵌（.rodata）→ SUSFS 打补丁
  → kpimg 注入 → gzip -9n
  → mkbootimg --header_version 4 --kernel Image.gz --ramdisk ramdisk.cpio.gz
  → avbtool add_hash_footer（64MB 分区，SHA256_RSA2048）

vbmeta 构造
  以 prebuilt/vbmeta_baseline.img 为基线
  avbtool update_partition_descriptor 按本次 boot-gz 重算 boot descriptor
```

## 六、刷入

```sh
fastboot flash boot android13-5.15.<子版本>-lts-boot-gz.img
fastboot flash vbmeta vbmeta-android13-5.15-<子版本>.img
fastboot reboot
```

## 七、构建后自检

```sh
su
cat /proc/version
# 期望：Linux version 5.15.197-android13-8-00017-g6a42d5ffa908-ab15936251 ... 
#       #1 SMP PREEMPT Fri Jul 24 09:15:28 UTC 2026

/data/adb/ksud kpm list
# 期望：空列表，无 os error 95

sha256sum /data/adb/ksud
# 与构建产物内 ksud blob 的 sha256 一致

ls -la /data/adb/ksu/log
# 期望：不存在，或只剩 modules_info / znctx
```

## 八、目录结构

```
.github/workflows/
  mxbc-13ultra.yml          小米13ultra内核构建（手动触发，管理器版本二选一）
  build.yml                 内核构建流程（被调用，63 段）
scripts/                    所有构建期补丁与适配脚本
config/                     defconfig 片段
data/                       设备与分支数据
prebuilt/                   avbtool 与 vbmeta 基线
security_patch/             CVE 修复链
zram/                       zram 补丁与 lz4 NEON
hmbird_patch.c              内核树内补丁对象
```

## 九、许可与来源

```
内核            Android GKI（android13-5.15），构建时从 googlesource 同步
KernelSU        SukiSU-Nova（shirkneko/SukiSU）
SUSFS           LingLuo17/susfs4ksu
AnyKernel3      LingLuo17/AnyKernel3
KernelPatch     kpimg 与 kptools 来自 KernelPatch
```
