from setuptools import setup, find_packages

setup(
    name="lobster-shared",
    version="2.5.0",
    packages=find_packages(),          # 自动发现 shared 和 office
    install_requires=[
        "requests",
        "playwright",
        "pycryptodome",
        # office 包核心依赖（可运行 pip install -e . 后直接使用）
        "python-docx>=0.8.11",
        "lxml>=4.9.0",
        "Pillow>=9.0.0",
        "numpy>=1.21.0",
        "beautifulsoup4>=4.11.0",
        "Wand>=0.6.10",                # WMF/EMF 转换必须，需本机有 ImageMagick
    ],
)
#运行pip install -e .