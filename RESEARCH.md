# 压缩软件调研 · GitHub + 网页

日期：2026-12-21

## 他们是怎么做的

### 1. 7-Zip：引擎强，界面朴素
- 核心是自己的压缩引擎，7z 格式用 LZMA/LZMA2，压缩率通常比 ZIP 好。
- 能创建 7z、ZIP、TAR、GZIP、BZIP2、XZ、WIM，能打开 RAR、ISO 等很多格式。
- AES-256 加密，7z 还能加密文件名；有命令行，方便脚本调用。
- 弱点：界面老，设置项偏技术化。

### 2. NanaZip：站在 7-Zip 肩膀上做现代 Windows 体验
- GitHub 开源项目，fork 自 7-Zip，目标是现代 Windows 体验。
- 继承 7-Zip / 7-Zip ZS 的格式和编解码，再加 Smart Extraction、解压后打开文件夹、更多哈希算法。
- 默认传播 Mark-of-the-Web，下载来的压缩包解压后仍保留来源标记，Windows 会继续对里面的程序做安全提醒。
- 启示：引擎和界面分层，体验细节（右键菜单、智能解压、深色模式）决定用户愿不愿意用。

### 3. PeaZip：跨平台 + 文件管理器
- GitHub 开源，Windows/macOS/Linux/BSD 都能跑，还有免安装便携版。
- 能打开 200+ 种格式，处理分卷；能转换格式、拆分/合并、包内搜索、批量分别压缩。
- 安全功能全：强加密、双因素（密码+密钥文件）、加密密码管理器、安全删除、哈希校验。
- 还能把 GUI 操作导出成命令行脚本，方便自动化备份。
- 启示：功能全是优势，但界面容易变拥挤；我们要分层，常用功能放前面，高级功能收起来。

### 4. Bandizip / Keka：速度、简洁、平台原生感
- Bandizip 主打多核压缩、干净界面、包内图片预览；免费版有广告，密码管理器、修复、预览等在付费版。
- Keka 是 Mac 原生体验：拖到窗口或 Dock 就压缩，支持 AES-256 和分卷，官网免费、App Store 付费。
- 启示：拖拽、预览、右键菜单、系统集成，比多支持几个冷门格式更影响日常体验。

## Python 生态怎么选库

| 需求 | 选型 | 说明 |
|---|---|---|
| ZIP/TAR 基础 | 标准库 zipfile/tarfile | 零依赖，我们 v1 已用 |
| ZIP AES 密码 | pyzipper | zipfile 的分支，支持 WinZip AES 和旧 ZipCrypto |
| 7z 创建/解压/加密 | py7zr | 纯 Python 7z，支持 AES；注意版本和路径穿越漏洞修复 |
| RAR 解压 | rarfile + unrar | RAR 是专有格式，创建受许可证限制；只做解压也要处理外部工具依赖 |
| 多格式安全读取 | archivey / libarchive | 统一接口、安全解压、资源限制，但创建能力或依赖成本要评估 |

许可证提醒：RAR 创建不能随便做，WinRAR 的许可证限制用 RAR/UnRAR 代码重造压缩算法。我们只做 ZIP/7z/TAR 创建，RAR 最多做解压并明确依赖。

## 安全清单（解压比压缩更危险）

- Zip Slip：`../` 路径穿越写到目标目录外——v1 已拦截
- 绝对路径、符号链接/硬链接指向外部——v1 已拦截链接，待加强
- 压缩炸弹：小包解出巨大文件——待加总大小/压缩比/文件数上限
- 设备文件、setuid 位、重复文件名、大小写冲突——待加检查报告
- 加密包：AES-256 优先，旧 ZipCrypto 只做兼容并提醒弱
- 解压前先列表和安全检查，再真正写盘；失败不留半成品

## 我们的 v2 路线（按优先级）

### P0 日常好用
1. 拖拽界面：拖文件进来压缩，拖压缩包进来解压
2. 智能解压：单个顶层文件直接解，多个文件自动建同名文件夹
3. 包内浏览：不解压先看文件列表、大小、图片/文本预览
4. 进度条、取消、解压后打开文件夹
5. 右键菜单/文件关联（按平台分别做）

### P1 格式和密码
1. 7z 创建/解压（py7zr）
2. ZIP AES-256 密码（pyzipper），密码不进日志
3. 分卷压缩与合并（.001/.002 或独立分卷）
4. 压缩等级、字典大小等高级选项默认收起

### P2 安全和专业功能
1. 解压前安全报告：路径、链接、炸弹、重复名检查
2. 哈希校验 SHA-256、测试压缩包完整性
3. 格式转换：RAR/7z/ZIP 互转（受许可证和依赖约束）
4. 批量任务、命令行导出、自动化备份脚本

## 架构决定

- 核心层：纯 Python 压缩/解压/列表/安全检查，不依赖界面，可测试
- 格式层：标准库打底，pyzipper/py7zr 作为可选插件，缺了就明确提示，不假装支持
- 界面层：先桌面拖拽界面，后考虑网页版；界面只调用核心层
- 安全层：所有解压先过安全检查，统一限额和路径校验

## v5.3 调研（2026-12-22）：推荐小软件功能契合评估

来源（网络 + GitHub）：
- Bandizip：包内浏览/选中解压、ZIP/RAR 注释、Pro 版密码管理器与修复；命令行有 -cmt 写 ZIP 注释。免费版带广告横幅——只学功能，绝不学广告。https://alternativeto.net/software/bandizip/about/ 、https://es.bandisoft.com/bandizip.mac/help/parameter/
- 7-Zip：文件管理器双栏、把压缩包当文件夹浏览、注释、收藏/历史。https://www.softpedia.com/reviews/windows/7-Zip-Review-455548.shtml 、https://howtogeek.com/1436/stupid-geek-tricks-using-7-zip-as-a-blazing-fast-file-browser/
- PeaZip（GitHub 开源）：文件管理器（书签/搜索/即时过滤）、编辑注释、加密密码管理器、包内搜索。https://github.com/peazip/PeaZip
- NanaZip（GitHub 开源，7-Zip fork）：内置文件管理器、深色模式、智能解压、右键菜单。https://github.com/M2Team/NanaZip
- WinRAR：剪贴板复制/粘贴文件进压缩包、压缩包注释、默认密码。https://www.getwinrar.com/blog/winrar-keyboard-shortcuts-tips
- Python zipfile：ZipFile.comment / ZipInfo.comment，注释上限 65535 字节。https://docs.python.org/release/3.12.8/library/archiving.html

契合结论：文件管理器→双栏浏览+选中压缩/解压（加）；剪贴板历史→只做粘贴文件列表压缩，不记录历史（加变体）；笔记→压缩包注释/条目注释（加变体）；密码箱→只管压缩包密码的加密密码箱+强密码生成（加变体）；截图录屏、桌面宠物与压缩无关（不加）。

## v5.4 调研（2026-12-22）：逐家抽优点

来源（网络 + GitHub）：
- 7-Zip：高压缩率、AES-256、右键菜单、双栏文件管理、哈希。抽：即时过滤体验（包内浏览过滤框）；引擎/格式已有。https://howtozipafile.com/best-zip-software/ 、https://www.softreco.com/compare/best-file-compression-tools/
- NanaZip（GitHub，7-Zip fork）：Windows 11 右键菜单、深色模式、Smart Extraction、更多编解码（Zstd/Brotli/LZ4）与更多哈希算法、Mark-of-the-Web。抽：多哈希（md5/sha1/sha512/blake2b/crc32）；深色/智能解压/Brotli 已有。https://github.com/M2Team/NanaZip
- PeaZip（GitHub 开源）：200+ 格式、转换、包内搜索、分别压缩、排除过滤、重复文件查找、哈希/校验、密码管理器、GUI 导出命令行。抽：重复文件查找、包内搜索、分别压缩、排除过滤、校验清单；转换/密码箱已有。https://github.com/peazip/PeaZip 、https://peazip.github.io/duplicates-hash-checksum.html
- Bandizip：多核速度、清爽界面、包内预览、自动/智能解压、编码自动识别、Pro 修复与密码管理。抽：分组清爽界面延续；预览/修复/密码箱/GBK 修复已有。免费版广告横幅绝不学。https://www.bandizips.com/blog/399.html
- WinRAR：RAR 创建、恢复记录、注释、剪贴板粘贴、默认密码。抽：恢复/注释思路已有（ZIP 抢救+注释）；RAR 创建受专有许可限制不做。https://howtozipafile.com/best-zip-software/
- Keka：Mac 原生拖拽、AES-256、分卷、排除 .DS_Store/资源叉。抽：--clean-junk 排除系统垃圾；拖拽/分卷已有。https://macnative.io/apps/keka 、https://compresto.app/blog/keka-vs-the-unarchiver
- 好压（2345）：包内连续看图、包内文件查找、修复、MD5 校验、批量工具。抽：包内搜索（文件名+内容）、包内图片上一张/下一张连续翻页；修复/校验已有并加强。主界面广告绝不学。https://www.bulexiu.com/ys/3237.html

落地结论：本轮真做重复文件查找、包内搜索、多哈希+校验清单、分别压缩、排除/清垃圾五项核心 + 界面四入口/过滤框/连续看图/快捷键；不做 RAR 创建（许可）、不学任何广告捆绑弹窗。

## v5.5 轮换调研 2026-12-23
- 7-Zip 26.06 链接安全更新；NanaZip 7.0 Win11右键/深色/多编解码；PeaZip 11.5 200+格式/密钥文件双因素/双栏；Bandizip 7.47 包内编辑（广告不学）；Keka mac简洁；WinRAR 7.23 恢复记录。本轮落地包对比，密钥文件因兼容性暂缓诚实记录。
