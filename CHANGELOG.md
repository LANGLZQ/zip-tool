# 更新日志
## v5.5.0 · 2026-12-23
- 对比压缩包（学 PeaZip/WinRAR 包对比）：`compare 左包 右包 [--hash]` 列只左/只右/已变化/相同，有差异退出码1；--hash 同名同大小也算SHA-256抓同大小改内容；GUI新增「对比压缩包」按钮。调研：7-Zip 26.06、NanaZip 7.0、PeaZip 11.5、Bandizip 7.47、Keka、WinRAR 7.23（只学功能不学广告）。

## v5.4.0 · 2026-12-22
- 查找重复文件（学 PeaZip duplicate finder）：`duplicates 目录... [--min-size 字节/--algorithm]`，先按大小分组只对同大小文件算哈希，符号链接跳过、硬链接/重复传入不算重复，报告组数与只留一份可省空间；只报告绝不自动删除
- 包内搜索（学 PeaZip search in archives、好压包内文件查找）：`search 包 关键词 [--content/--regex/--case-sensitive/--password]`，搜文件名或连文本内容（命中带片段），超大（默认单条目 2MB）/二进制/加密读不了的跳过并计数，链接条目不读内容，没找到退出码 1
- 多哈希 + 校验清单（学 NanaZip 多哈希、PeaZip 哈希工具）：`hash 文件 --algorithm md5|sha1|sha256|sha512|blake2b|crc32`（可多文件）；`checksum-create 清单.sha256 输入...` 生成 GNU coreutils 兼容清单（sha256sum -c 可验，相对清单目录），`checksum-verify 清单` 逐个重算比对，改了/丢了逐个报告、有失败退出码 1；crc32 不许做清单
- 分别压缩（学 PeaZip add to separate archives）：`compress-separate 输出目录 输入... [--format zip|7z|tar.gz...]`，每个文件/文件夹各一个包，重名自动 -2/-3 不覆盖，单个失败不中断、不留半截包
- 排除过滤 + 清系统垃圾（学 PeaZip 排除规则、Keka 排除 macOS 资源叉）：`compress --exclude '*.log' --exclude 'build/'`（可重复）、`--clean-junk` 排除 .DS_Store/__MACOSX/._*/Thumbs.db/desktop.ini/__pycache__/*.pyc；zip/7z/tar/加密 zip/剪贴板压缩/分别压缩都生效，排除光了报错不留空包，不加选项行为不变
- 界面优化：新增「分别压缩/包内搜索/查找重复文件/校验清单」入口与「压缩时排除系统垃圾」勾选框（压缩/双栏选中/剪贴板/拖拽都生效）；包内文件浏览即时过滤框（学 7-Zip/PeaZip）；包内图片上一张/下一张+左右键连续翻页（学好压）；Ctrl+F 包内搜索、Ctrl+D 查找重复文件；主窗口间距压缩防按钮变多裁底部（离屏量测需求高度 930 < 窗口 960）
- 承诺不变：永远无广告、无捆绑、无弹窗

## v5.3.0 · 2026-12-22
- 文件管理器式双栏浏览（学 7-Zip/PeaZip/NanaZip 双栏与 PeaZip 即时过滤）：`browse 目录 [--hidden/--filter/--sort]` 列本地文件（文件夹优先、压缩包标记、大小/时间）；`extract-selected 包 输出目录 条目...` 只解压选中条目（选文件夹带其下全部，穿越/链接拒绝，zip/tar 流式）；界面「文件管理器（双栏）」左栏多选压缩、双击进文件夹/打开压缩包，右栏多选提取
- 剪贴板粘贴压缩（学 WinRAR 粘贴文件）：`clipboard-compress 输出.zip` 把文件管理器复制的文件列表直接压缩，`clipboard-list` 先看解析结果；Windows 读 CF_HDROP、Linux 读 text/uri-list（wl-paste/xclip/xsel）、macOS 读 pbpaste，解析认路径行/引号/file:// URI/GNOME 格式/JSON；`--list-file/--stdin` 可模拟剪贴板（脚本/无桌面）；不存在路径跳过并报告，全不存在报错不留空包；界面「粘贴剪贴板压缩」+ 主窗口 Ctrl+V。只粘贴当前文件列表，不做剪贴板历史记录
- 压缩包注释/笔记（学 Bandizip/PeaZip/WinRAR）：`comment 包.zip [--set 文本/--set-file/--clear/--entry 包内文件]` 读写 ZIP 包注释与条目注释，`compress --comment` 压缩时直接写，`info` 显示注释；上限 65535 字节超长报错不截断，非 zip 写注释明确报错（读支持 rar）；包内增删文件不再丢注释；界面「压缩包注释/笔记」编辑窗口带字节计数
- 压缩密码箱 + 强密码（学 Bandizip Pro/PeaZip 密码管理，只管压缩包密码）：`password-gen` 生成强随机密码；`vault-add/list/get/remove` 把压缩包密码加密存入 `~/.xiaogou-zip-vault.json`（PBKDF2-HMAC-SHA256 60 万次 + HMAC 流加密 + 完整性校验，主密码/明文不落盘，文件权限 0600，主密码丢了无法找回）；界面新增「密码工具」分组（生成强密码可复制/填入密码框、密码箱存取填回密码框）
- 评估后不加：截图录屏、桌面宠物与压缩无关不硬塞；通用笔记/剪贴板历史只做契合变体（包注释、粘贴文件列表）
- 界面优化：分组入口更清晰（新增密码工具组，奇数按钮横跨两列），状态栏醒目，深浅色对新窗口（文件管理器/注释/密码箱）一致生效
- 承诺不变：永远无广告、无捆绑、无弹窗

## v5.2.0 · 2026-12-22
- 包内图片预览（学 HoneyView 不解压看包内图、Bandizip 包内预览）：`images 包.zip` 不解压列出包内图片的格式/尺寸/大小（zip/tar/7z/rar/iso/单文件包都支持），`--extract-dir 目录` 把包内图片全部提取出来（平铺、同名自动加 -2/-3、不覆盖已有文件、单张失败不中断）；尺寸识别用标准库解析 PNG/GIF/JPEG/BMP/WebP/TIFF 文件头，没装 Pillow 也能列，加密/损坏读不到头的图片尺寸显示未知不崩溃
- 批量图片格式转换/压缩（学 HoneyView 批量转换+缩放、ImageGlass 缩放/压缩）：`image-convert 输出目录 图片或文件夹 --format webp --quality 85 --max-width 1920`，jpg/png/webp/bmp/gif/tiff 互转，文件夹递归收集，质量/最大宽高（只缩小不放大）/缩放百分比可调；透明图转 jpg 自动白底合成，按 EXIF 方向摆正且输出不带 EXIF/GPS，动图取第一帧并注明；单张失败不中断、绝不覆盖原图、失败不留半截文件；`image-info 图片` 看本地图片格式/尺寸/模式/帧数。转换需要可选依赖 Pillow（已加入 requirements.txt、pyproject full、build.py 打包收集和 GitHub Actions 安装列表），没装时明确提示 `pip install Pillow`
- 界面优化 + 补齐入口：按钮按「压缩与解压 / 查看与修复 / 图片工具 / 其他」分组两列等宽排布，新增 ZIP 修复抢救、批量解压、包内图片预览（可缩略看图、提取选中/全部）、批量图片转换/压缩四个入口；标题下加醒目状态栏，任务进行中禁用功能按钮防重复点击，深色/浅色主题对按钮/列表/输入框/状态栏一致生效，字号间距统一；拖多个压缩包进来直接批量解压
- 优化与修 bug：包内预览只读文件头（以前整文件读进内存，大文件预览会爆内存）；split/join 流式读写分卷（以前整卷读进内存）；info/界面查看包内内容不再重复扫描压缩包；加密包密码不对、不支持的压缩方法等错误给人话报错，不再抛 traceback；图片格式名统一显示（WebP）
- 承诺不变：永远无广告、无捆绑、无弹窗

## v5.1.0 · 2026-12-22
- ZIP 修复/抢救（学 Bandizip Pro 的压缩包修复）：`repair 损坏.zip 抢救.zip`，中央目录损坏/截断时扫描本地文件头逐个验证（解压+CRC+大小）抢救可读条目，损坏/加密/路径穿越/重复条目跳过并报告数量；无可抢救条目时写出合法空 zip 且退出码为 1。限制：整包读入内存，只抢救 stored/deflate/bzip2 条目，本地头本身损坏的条目救不回
- 批量解压（学 PeaZip）：`batch-extract 输出目录 包1 包2 ...`，每个包智能解压到各自子目录（同名冲突自动加 -2/-3），单个失败不中断其余，最后汇总成功/失败，有失败退出码为 1
- Brotli 单文件（学 NanaZip/PeaZip）：`.br` 压缩/解压/list/info/test/preview/convert（可选依赖 brotli，已加入 requirements.txt、pyproject full、build.py 打包收集和 GitHub Actions 安装列表；没装时明确提示 `pip install brotli`，不崩溃、不留空文件）
- 安全审计（学 PeaZip 的路径穿越防护）：zip/tar/7z/rar 的符号链接、硬链接条目统一在安全检查中拦截（此前只有 tar 拦），防链接逃逸输出目录；反斜杠 `..\` 穿越、输出目录内预置符号链接也已验证拦截
- 承诺不变：永远无广告、无捆绑、无弹窗

## v5.0.0 · 2026-12-21
- 速度：zip 多文件并行压缩（--workers 可配置，默认自动），进度/取消保持可用
- 界面：深色/浅色模式切换、包内文件列表浏览并选中预览
- 格式：新增 .gz/.bz2/.xz 单文件压缩解压，.zst（可选 zstandard）；新增 convert 格式转换命令
- 包内编辑：add 往 zip 加文件、remove 从 zip 删文件（同名覆盖）
- 中文乱码修复：zip 条目名 GBK 自动识别，列表/预览/解压都生效
- 承诺：永远无广告、无捆绑、无弹窗

## v4.0.0 · 2026-12-21
- 界面：进度条、取消任务、密码输入框；图片预览识别 PNG/GIF/JPEG 尺寸
- 格式：RAR 解压（rarfile+unrar）、ISO 查看/解压（pycdlib）
- 右键菜单：context-menu 生成 Windows .reg / Linux .desktop
- 密码安全：--password 不写值时隐藏输入，不进命令历史；界面密码框遮蔽
- 代码分层：zipcore/core.py、gui.py、cli.py，zip_tool.py 只做入口
- 打包验证：本地 PyInstaller 打包成功并运行 version 正常；GitHub Actions 自动打包三平台


## v3.0.0 · 2026-12-21
- 7z 格式：创建/解压/列表/测试，支持密码加密（py7zr）
- ZIP AES-256 密码加密（pyzipper），密码不进日志
- 包内文本预览：preview 不解压先看内容
- 图形界面拖拽：拖文件压缩、拖压缩包智能解压（tkinterdnd2，可选）
- 打包：build.py 一键打包，GitHub Actions 自动产出 Windows exe / macOS / Linux 版
- 可选依赖写进 requirements.txt，基础功能仍只用标准库


## v2.0.0 · 2026-12-21
- 智能解压：多个顶层文件自动建同名文件夹，单个直接解
- 包内浏览：info 查看文件数、大小、压缩率，不解压先看清
- 安全报告：路径穿越、重复名、文件数/总大小/压缩比异常检查，解压前自动拦截危险包
- 完整性测试：test 验证压缩包能完整读出
- SHA-256 哈希：hash 校验文件有没有被改
- 分卷切割与合并：split / join，大文件切小传输
- 压缩等级：compress --level 0-9
- 图形界面增加智能解压和查看包内内容

## v1.0.0 · 2026-12-21
- 压缩/解压/查看：zip、tar、tar.gz、tgz
- 解压路径穿越防护
- 命令行 + 简单图形界面
