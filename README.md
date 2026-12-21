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
