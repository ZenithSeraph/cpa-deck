# 离线核验安装材料

[English](OFFLINE_EN.md) · [安装](INSTALL.md) · [托管模式](MANAGED.md) · [升级与回滚](UPGRADE.md)

用 Python 3.11 或更高版本，在可信的发行源码目录中运行 [verify_release.py](../tools/verify_release.py)。普通用户即可执行。工具仅用标准库，逐项读取文件，不联网、不解压到磁盘、不安装或运行包内代码。

**先确认校验依据可信。** 从已核实的发布渠道获取对应版本的源码和 `SHA256SUMS`，或单独保留正式 wheel 的 SHA-256。若压缩包与摘要同时来自未经核实的来源，摘要一致也无法证明发布者身份。

## 检查单台主机的安装目录

沿用安装指南中的目录布局。将目标平台所需的依赖下载到空的 `wheelhouse`，主程序 wheel 单独放在源码目录上一级。

```bash
python3 -I -S -B tools/verify_release.py wheelhouse \
  --wheel ../cpa_deck-0.6.12-py3-none-any.whl --checksums ../SHA256SUMS
```

托管模式在命令末尾增加 `--managed`，使用 `requirements-managed.txt` 和它包含的 `requirements-linux.txt`。工具按当前文件读取版本和每项依赖的允许摘要，包括 pip。请为每个目标环境分别准备目录，同一依赖只保留一份。混入其他项目的包、错误版本、重复包或缺少依赖都会失败。

## 检查 ZIP 和额外文件

将 Deck 与各依赖 wheel 放在 ZIP 根目录。若包含依赖锁文件，内容需与可信源码中的同名文件一致。其他文件需逐项使用 `--require` 指定相对路径和可信摘要。下例有一个自选文件 `helpers/example.py`，没有该文件时去掉对应参数。请从独立保存的记录设置三个变量，值均为 64 位小写十六进制摘要。

```bash
python3 -I -S -B tools/verify_release.py offline.zip --managed \
  --wheel-sha256 "$DECK_SHA256" --archive-sha256 "$ZIP_SHA256" \
  --require helpers/example.py "$HELPER_SHA256" --json
```

`--archive-sha256` 可选，用于核对整个 ZIP。`--wheel-sha256` 与 `--checksums` 二选一。每个额外文件重复一次 `--require`。文件名只支持字母、数字、点、下划线、加号和连字符，子目录使用 `/`。拒绝绝对路径、路径穿越、链接、加密条目和重复文件名。目录或 ZIP 最多 1024 项，ZIP 和展开内容各不超过 256 MiB，压缩方式限存储或 Deflate。

## 核验上一版

恢复旧版本时配套使用旧版可信源码、原始校验清单和文件。示例目录 `previous` 中包含旧版的这三项与依赖目录。

```bash
python3 -I -S -B tools/verify_release.py previous/wheelhouse \
  --source previous/cpa-deck-0.3.0 --checksums previous/SHA256SUMS \
  --wheel previous/cpa_deck-0.3.0-py3-none-any.whl
```

成功时退出码为 0，显示版本、模式和依赖数量。`--json` 输出可供脚本读取。失败时退出码非零，请停在安装之前，重新取得匹配的文件。保留当前服务及原有数据。若需要向社区反馈，请只提供脱敏后的错误类别。

此检查核对文件集合与摘要，不判断 wheel 的 CPU 架构、Python ABI、系统库或主机配置是否兼容。还需在目标环境执行离线安装、`pip check`、Deck 预检和回滚演练。不要把私有配置、密钥或账本加入公开发行包。
