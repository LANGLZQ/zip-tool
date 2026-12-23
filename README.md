# 小狗压缩工具 🐶

压缩、解压、查看压缩包。只用 Python 标准库，不用安装任何包。

## 用法

```bash
# 压缩成 zip
python3 zip_tool.py compress 输出.zip 文件1 文件夹1

# 压缩成 tar.gz
python3 zip_tool.py compress 输出.tar.gz 文件1 文件夹1

# 解压
python3 zip_tool.py extract 压缩包.zip 输出目录

# 查看压缩包里有什么
python3 zip_tool.py list 压缩包.zip

# 图形界面（需要系统带 tkinter）
python3 zip_tool.py gui
```

## 支持格式

- 压缩/解压：`.zip`、`.tar`、`.tar.gz`、`.tgz`
- 解压带路径穿越防护，压缩包里的 `../` 逃逸路径会被拒绝

## 跑测试

```bash
python3 -m unittest discover -s tests -v
```

## v2 新功能

```bash
python3 zip_tool.py smart 压缩包.zip 输出目录   # 智能解压
python3 zip_tool.py info 压缩包.zip            # 大小/压缩率/安全报告
python3 zip_tool.py test 压缩包.zip            # 完整性测试
python3 zip_tool.py hash 文件                  # SHA-256
python3 zip_tool.py split 大文件.zip 10         # 按 10MB 分卷
python3 zip_tool.py join 大文件.zip.001 输出.zip
python3 zip_tool.py compress 输出.zip 文件 --level 6
python3 zip_tool.py version
```

## v3 新功能

先装可选依赖（基础功能不装也能跑）：

```bash
pip install -r requirements.txt
```

```bash
# 7z 压缩（可带密码）
python3 zip_tool.py compress 输出.7z 文件夹 --password 你的密码
python3 zip_tool.py extract 输出.7z 输出目录 --password 你的密码

# ZIP AES-256 密码加密
python3 zip_tool.py compress 输出.zip 文件 --password 你的密码
python3 zip_tool.py extract 输出.zip 输出目录 --password 你的密码

# 预览包内文本
python3 zip_tool.py preview 压缩包.zip 文件名.txt
```

- 图形界面支持拖拽（需 tkinterdnd2）：拖文件进来压缩，拖压缩包进来智能解压
- 打包成双击软件：`python3 build.py`（Windows 产出 exe）；GitHub Actions 也会自动打包 Windows/macOS/Linux 版，见 Actions 页面的成品下载

## v4 新功能

- 界面进度条、取消、密码框；图片尺寸预览
- RAR 解压、ISO 查看/解压（可选依赖）
- 右键菜单：`python3 zip_tool.py context-menu 输出目录 --platform windows`
- 密码隐藏输入：`--password` 后面不写值，运行时输入不回显
- 代码分层在 `zipcore/` 包里


## v5 新功能

永远无广告、无捆绑、无弹窗。

```bash
python3 zip_tool.py compress out.zip 文件夹 --workers 4   # 并行压缩
python3 zip_tool.py compress a.txt.xz a.txt              # 单文件 xz（还有 .gz/.bz2/.zst）
python3 zip_tool.py convert out.zip out.tar.gz           # 格式转换
python3 zip_tool.py add out.zip 新文件.txt                # 往包里加文件
python3 zip_tool.py remove out.zip 旧文件.txt             # 从包里删文件
```

- 界面支持深色模式和包内文件浏览预览
- 中文 GBK 文件名的旧 zip 自动修复乱码

## v5.1 新功能

```bash
python3 zip_tool.py repair 损坏.zip 抢救.zip          # 中央目录坏了也能抢救条目（学 Bandizip Pro）
python3 zip_tool.py batch-extract 输出目录 a.zip b.tar.gz c.7z  # 批量解压，各进各的子目录（学 PeaZip）
python3 zip_tool.py compress a.txt.br a.txt           # Brotli 单文件（学 NanaZip/PeaZip，需 pip install brotli）
python3 zip_tool.py extract a.txt.br 输出目录
```

- repair 报告抢救/跳过数量；损坏、加密、路径穿越、重复条目会跳过。限制：整包读入内存，只抢救 stored/deflate/bzip2 条目，本地头本身损坏的条目救不回；一个都没救出时退出码为 1
- batch-extract 单个包失败不中断其余，最后汇总；有失败退出码为 1；同名子目录自动加 -2/-3
- .br 没装 brotli 时会明确提示安装，不崩溃；list/info/test/preview/convert 都支持 .br
- 安全：zip/tar/7z/rar 里的符号链接/硬链接条目一律拒绝解压，防逃逸输出目录

## v5.2 新功能

学 HoneyView（不解压看包内图、批量转换缩放）、Bandizip（包内预览）、ImageGlass（缩放/压缩）：

```bash
python3 zip_tool.py images 包.zip                    # 不解压列出包内图片及尺寸
python3 zip_tool.py images 包.zip --extract-dir 图目录  # 把包内图片全部提取出来
python3 zip_tool.py image-info 照片.jpg               # 看本地图片格式/尺寸/大小
python3 zip_tool.py image-convert 输出目录 照片文件夹 --format webp --quality 85 --max-width 1920
python3 zip_tool.py image-convert 输出目录 a.png b.jpg --format jpg --scale 50
```

- `images` 支持 zip/tar/7z/rar/iso/单文件包；尺寸靠标准库解析文件头（PNG/GIF/JPEG/BMP/WebP/TIFF），没装 Pillow 也能列；提取时同名自动加 -2/-3，不覆盖已有文件
- `image-convert` 支持 jpg/png/webp/bmp/gif/tiff 互转（别名 `img-convert`），文件夹递归收集图片；`--quality 1-100` 主要影响 jpg/webp，webp 质量 100 为无损；`--max-width/--max-height` 只缩小不放大；透明图转 jpg 自动白底；按 EXIF 方向摆正、输出不带 EXIF/GPS；动图只转第一帧并注明；单张失败不中断其余，绝不覆盖原图
- 图片转换需要可选依赖 Pillow：`pip install Pillow`（或 `pip install -r requirements.txt`）；没装时会明确提示，不崩溃
- 图形界面按钮分组排布（压缩与解压 / 查看与修复 / 图片工具 / 其他），新增 ZIP 修复抢救、批量解压、包内图片预览（缩略看图、提取选中/全部）、批量图片转换/压缩入口；状态栏醒目显示进度，拖多个压缩包进来直接批量解压

## v5.3 新功能

评估「推荐小软件」功能（截图录屏、文件管理器、笔记、剪贴板历史、密码箱、桌面宠物）后，只加与压缩真正契合的：文件管理器式浏览、剪贴板粘贴压缩、压缩包注释/笔记、压缩密码箱。学 7-Zip/PeaZip/NanaZip 的双栏文件浏览与即时过滤、WinRAR 的剪贴板粘贴文件与压缩包注释、Bandizip/PeaZip 的注释编辑、Bandizip Pro/PeaZip 的密码管理（只学功能，不学广告/捆绑；Bandizip 免费版的广告横幅绝不学）。

```bash
python3 zip_tool.py browse 目录                    # 文件管理器式浏览（--hidden/--filter/--sort size|time）
python3 zip_tool.py extract-selected 包.zip 输出目录 包内文件.txt 文件夹  # 只解压选中的条目
python3 zip_tool.py clipboard-list                 # 看剪贴板文件列表解析出哪些路径
python3 zip_tool.py clipboard-compress 输出.zip    # 先在文件管理器复制文件，再粘贴压缩
python3 zip_tool.py clipboard-compress 输出.zip --list-file 列表.txt  # 模拟剪贴板（脚本/无桌面）
printf '/path/a.txt\n' | python3 zip_tool.py clipboard-compress 输出.zip --stdin
python3 zip_tool.py comment 包.zip                 # 读压缩包注释/笔记
python3 zip_tool.py comment 包.zip --set "2026 备份，密码在密码箱"   # 写注释
python3 zip_tool.py comment 包.zip --entry 说明.txt --set "重要"     # 包内文件注释
python3 zip_tool.py comment 包.zip --clear         # 清除注释
python3 zip_tool.py compress 输出.zip 文件 --comment "压缩时直接写注释"
python3 zip_tool.py password-gen --length 20       # 生成强随机密码
python3 zip_tool.py vault-add 工作备份包            # 把压缩包密码存进加密密码箱（隐藏输入）
python3 zip_tool.py vault-list                     # 列名称（不显示密码）
python3 zip_tool.py vault-get 工作备份包            # 取出密码
python3 zip_tool.py vault-remove 工作备份包
```

- 图形界面新增「文件管理器（双栏）」（左栏本地文件多选压缩、双击进文件夹/打开压缩包，右栏包内条目多选提取，带过滤框）、「粘贴剪贴板压缩」（主窗口也可按 Ctrl+V）、「压缩包注释/笔记」、「生成强密码」、「压缩密码箱」；按钮分组新增「密码工具」
- 剪贴板读取：Windows 读资源管理器复制文件的 CF_HDROP；Linux 读 text/uri-list（需 wl-paste/xclip/xsel 之一）；macOS 读 pbpaste。解析认每行路径、引号路径、file:// URI、GNOME 复制格式、JSON 数组；不存在的路径跳过并报告，全不存在时报错不留空包。注意：这是「粘贴文件列表压缩」，不是剪贴板历史记录（不记录、不保存你的剪贴板内容）
- 注释只支持 .zip 写入（ZIP 标准注释字段，上限 65535 字节，超长明确报错不截断；读也支持 .rar）。tar/7z 等没有标准注释字段，给它们写注释会明确报错，不静默丢弃。包内增删文件时注释不再丢失
- 选中解压：选文件夹连同其下文件一起解；路径穿越/链接条目拒绝。zip/tar 流式写盘，7z/rar/iso/单文件格式经内存读取，大条目请整包解压
- 压缩密码箱只管压缩包密码（不是通用密码管理器）：PBKDF2-HMAC-SHA256（60 万次）派生密钥 + HMAC 流加密 + 完整性校验，主密码不对或文件被改都会拒绝打开；默认文件 `~/.xiaogou-zip-vault.json`，权限尽量设为仅本人可读写。主密码不落盘、丢了无法找回（没有后门），请记牢并备份密码箱文件
- 没加的及理由：截图录屏、桌面宠物与压缩无关，硬塞只会臃肿，不做；通用笔记/剪贴板历史属于其他小软件，压缩工具只做契合变体（包注释、粘贴文件列表压缩）

## v5.4 新功能

全面加强一轮：逐家学同类优点（只学功能，绝不学广告/捆绑/弹窗）——
PeaZip 的重复文件查找、包内搜索、分别压缩、排除过滤；NanaZip 的多哈希；
Keka 的排除 macOS 系统垃圾；好压的包内文件查找与包内连续看图；
7-Zip 的即时过滤；Bandizip 的清爽分组；WinRAR 的恢复/注释思路（已有修复与注释，本轮不重复）。

```bash
python3 zip_tool.py duplicates 资料文件夹              # 查找重复文件（只报告，绝不自动删除）
python3 zip_tool.py duplicates 目录 --min-size 1048576 --algorithm sha512
python3 zip_tool.py search 包.zip 关键词               # 包内搜文件名
python3 zip_tool.py search 包.zip 关键词 --content     # 连文本内容一起搜（带命中片段）
python3 zip_tool.py search 包.zip '报告.*\.txt' --regex
python3 zip_tool.py hash 文件 --algorithm md5         # 多哈希：md5/sha1/sha256/sha512/blake2b/crc32
python3 zip_tool.py checksum-create 清单.sha256 文件夹 # 生成校验清单（sha256sum -c 也能验）
python3 zip_tool.py checksum-verify 清单.sha256       # 验证：改了/丢了逐个报告
python3 zip_tool.py compress-separate 输出目录 a.txt b.png 文件夹  # 每个各压一个包
python3 zip_tool.py compress 包.zip 文件夹 --clean-junk --exclude '*.log' --exclude 'build/'
```

- `duplicates` 先按大小分组、只对同大小文件算哈希（快）；符号链接跳过，硬链接/重复传入不算重复；报告每组几份、每份多大、只留一份可省多少。**只报告不删除**，删哪份主人决定
- `search` 默认搜文件名，`--content` 连内容搜：单条目默认上限 2MB，超大/二进制/加密读不了的跳过并计数报告，不崩溃；没找到退出码为 1（像 grep）。链接条目不读内容（防逃逸）
- `checksum-create` 用 GNU coreutils 兼容格式（`哈希 *相对路径`），相对清单所在目录；本工具验证时也按清单目录找文件（比 sha256sum 按当前目录更省心）；目录递归、清单本身不算进去、空目录报错不写空清单；crc32 太弱不许做清单
- `compress-separate` 支持 zip/7z/tar/tar.gz 等打包格式，重名自动加 -2/-3 不覆盖旧包，单个失败不中断其余、失败不留半截包，有失败退出码为 1
- `--clean-junk` 排除 `.DS_Store`/`__MACOSX`/`._*`/`Thumbs.db`/`desktop.ini`/`__pycache__`/`*.pyc` 等系统垃圾（发给 Windows 同事不再一堆无用文件）；`--exclude` 可重复，认 `*.log`、`build/`、`docs/*.tmp` 写法。zip/7z/tar/加密 zip/剪贴板压缩/分别压缩都生效；排除光了明确报错、不留空包；不加选项行为和以前完全一样，不偷偷删文件
- 图形界面新增「分别压缩」「包内搜索」「查找重复文件」「校验清单」按钮和「压缩时排除系统垃圾」勾选框；包内文件浏览加即时过滤框（学 7-Zip/PeaZip）；包内图片预览加「上一张/下一张」和左右方向键连续翻页（学好压）；快捷键 Ctrl+F 包内搜索、Ctrl+D 查找重复文件（Ctrl+V 粘贴压缩不变）；主窗口间距压缩，按钮变多也不裁底部

## v5.5 新功能
```bash
python3 zip_tool.py compare 旧.zip 新.zip --hash  # 对比两包新增/删除/变化
```
