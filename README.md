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
