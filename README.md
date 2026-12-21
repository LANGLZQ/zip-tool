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
