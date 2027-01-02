<div align="center">

<div style="margin: 20px 0;">
  <img src="./assets/logo.png" width="120" height="120" alt="RAG-Anything Logo" style="border-radius: 20px; box-shadow: 0 8px 32px rgba(0, 217, 255, 0.3);">
</div>

# 🚀 RAG-Anything: All-in-One RAG System

<div align="center">
  <div style="width: 100%; height: 2px; margin: 20px 0; background: linear-gradient(90deg, transparent, #00d9ff, transparent);"></div>
</div>

<div align="center">
  <div style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); border-radius: 15px; padding: 25px; text-align: center;">
    <p>
      <a href='https://github.com/HKUDS/RAG-Anything'><img src='https://img.shields.io/badge/🔥项目-主页-00d9ff?style=for-the-badge&logo=github&logoColor=white&labelColor=1a1a2e'></a>
      <a href='https://arxiv.org/abs/2510.12323'><img src='https://img.shields.io/badge/📄arXiv-2510.12323-ff6b6b?style=for-the-badge&logo=arxiv&logoColor=white&labelColor=1a1a2e'></a>
      <a href='https://github.com/HKUDS/LightRAG'><img src='https://img.shields.io/badge/⚡基于-LightRAG-4ecdc4?style=for-the-badge&logo=lightning&logoColor=white&labelColor=1a1a2e'></a>
    </p>
    <p>
      <a href="https://github.com/HKUDS/RAG-Anything/stargazers"><img src='https://img.shields.io/github/stars/HKUDS/RAG-Anything?color=00d9ff&style=for-the-badge&logo=star&logoColor=white&labelColor=1a1a2e' /></a>
      <img src="https://img.shields.io/badge/🐍Python-3.10-4ecdc4?style=for-the-badge&logo=python&logoColor=white&labelColor=1a1a2e">
      <a href="https://pypi.org/project/raganything/"><img src="https://img.shields.io/pypi/v/raganything.svg?style=for-the-badge&logo=pypi&logoColor=white&labelColor=1a1a2e&color=ff6b6b"></a>
    </p>
    <p>
      <a href="https://discord.gg/yF2MmDJyGJ"><img src="https://img.shields.io/badge/💬Discord-社区-7289da?style=for-the-badge&logo=discord&logoColor=white&labelColor=1a1a2e"></a>
      <a href="https://github.com/HKUDS/RAG-Anything/issues/7"><img src="https://img.shields.io/badge/💬微信群-交流-07c160?style=for-the-badge&logo=wechat&logoColor=white&labelColor=1a1a2e"></a>
    </p>
    <p>
      <a href="README_zh.md"><img src="https://img.shields.io/badge/🇨🇳中文版-1a1a2e?style=for-the-badge"></a>
      <a href="README.md"><img src="https://img.shields.io/badge/🇺🇸English-1a1a2e?style=for-the-badge"></a>
    </p>
  </div>
</div>

</div>

<div align="center" style="margin: 30px 0;">
  <img src="https://user-images.githubusercontent.com/74038190/212284100-561aa473-3905-4a80-b561-0d28506553ee.gif" width="800">
</div>

<div align="center">
  <a href="#-快速开始" style="text-decoration: none;">
    <img src="https://img.shields.io/badge/快速开始-立即开始使用-00d9ff?style=for-the-badge&logo=rocket&logoColor=white&labelColor=1a1a2e">
  </a>
</div>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="assets/stargazers/stargazer-affiliations.png">
    <img src="assets/stargazers/stargazer-affiliations.gif" width="900" alt="RAG-Anything 的 GitHub Star 账号自报归属。图中机构选自 2026 年 11 月 23 日识别到的 225 家机构。Star 为个人行为。">
  </picture>
</p>

---

## 🎉 新闻
- [X] [2026.06]🎯📢 🎉 [LightRAG](https://github.com/HKUDS/LightRAG) 通过原生集成 RAG-Anything 实现多模态 RAG。
- [X] [2025.10]🎯📢 🚀 我们已发布 [RAG-Anything] 的技术报告（[http://arxiv.org/abs/2510.12323](http://arxiv.org/abs/2510.12323)），立即访问以了解我们的最新研究成果。
- [X] [2025.08.12]🎯📢 🔍 RAGAnything 现在支持 **VLM增强查询** 模式！当文档包含图片时，系统可以自动将图片与文本上下文一起直接传递给VLM进行综合多模态分析。
- [X] [2025.07.05]🎯📢 RAGAnything 新增[上下文配置模块](docs/context_aware_processing.md)，支持为多模态内容处理添加相关上下文信息。
- [X] [2025.07.04]🎯📢 RAGAnything 现在支持多模态内容查询，实现了集成文本、图像、表格和公式处理的增强检索生成功能。
- [X] [2025.07.03]🎯📢 RAGAnything 在GitHub上达到了1K星标🌟！感谢您的支持和贡献。

---

## 🌟 系统概述

*下一代多模态智能*

<div style="background: linear-gradient(135deg, #1a1a2e 0%, #16213e 50%, #0f3460 100%); border-radius: 15px; padding: 25px; margin: 20px 0; border: 2px solid #00d9ff; box-shadow: 0 0 30px rgba(0, 217, 255, 0.3);">

**RAG-Anything**是一个综合性多模态文档处理RAG系统。该系统能够无缝处理和查询包含文本、图像、表格、公式等多模态内容的复杂文档，提供完整的检索增强(RAG)生成解决方案。

<img src="assets/rag_anything_framework.png" alt="RAG-Anything" />

</div>

### 🎯 核心特性

<div style="background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%); border-radius: 15px; padding: 25px; margin: 20px 0;">

- **🔄 端到端多模态处理流水线** - 提供从文档解析到多模态查询响应的完整处理链路，确保系统的一体化运行
- **📄 多格式文档支持** - 支持PDF、Office文档（DOC/DOCX/PPT/PPTX/XLS/XLSX）、图像等主流文档格式的统一处理和解析
- **🧠 多模态内容分析引擎** - 针对图像、表格、公式和通用文本内容部署专门的处理器，确保各类内容的精准解析
- **🔗 基于知识图谱索引** - 实现自动化实体提取和关系构建，建立跨模态的语义连接网络
- **⚡ 灵活的处理架构** - 支持基于MinerU的智能解析模式和直接多模态内容插入模式，满足不同应用场景需求
- **📋 直接内容列表插入** - 跳过文档解析，直接插入来自外部源的预解析内容列表，支持多种数据来源整合
- **🎯 跨模态检索机制** - 实现跨文本和多模态内容的智能检索，提供精准的信息定位和匹配能力

</div>

---

## 🏗️ 算法原理与架构

<div style="background: linear-gradient(135deg, #0f0f23 0%, #1a1a2e 100%); border-radius: 15px; padding: 25px; margin: 20px 0; border-left: 5px solid #00d9ff;">

### 核心算法

**RAG-Anything** 采用灵活的分层架构设计，实现多阶段多模态处理流水线，将传统RAG系统扩展为支持异构内容类型的综合处理平台。

</div>

<div align="center">
  <div style="width: 100%; max-width: 600px; margin: 20px auto; padding: 20px; background: linear-gradient(135deg, rgba(0, 217, 255, 0.1) 0%, rgba(0, 217, 255, 0.05) 100%); border-radius: 15px; border: 1px solid rgba(0, 217, 255, 0.2);">
    <div style="display: flex; justify-content: space-around; align-items: center; flex-wrap: wrap; gap: 20px;">
      <div style="text-align: center;">
        <div style="font-size: 24px; margin-bottom: 10px;">📄</div>
        <div style="font-size: 14px; color: #00d9ff;">文档解析</div>
      </div>
      <div style="font-size: 20px; color: #00d9ff;">→</div>
      <div style="text-align: center;">
        <div style="font-size: 24px; margin-bottom: 10px;">🧠</div>
        <div style="font-size: 14px; color: #00d9ff;">内容分析</div>
      </div>
      <div style="font-size: 20px; color: #00d9ff;">→</div>
      <div style="text-align: center;">
        <div style="font-size: 24px; margin-bottom: 10px;">🔍</div>
        <div style="font-size: 14px; color: #00d9ff;">知识图谱</div>
      </div>
      <div style="font-size: 20px; color: #00d9ff;">→</div>
      <div style="text-align: center;">
        <div style="font-size: 24px; margin-bottom: 10px;">🎯</div>
        <div style="font-size: 14px; color: #00d9ff;">智能检索</div>
      </div>
    </div>
  </div>
</div>

### 1. 文档解析阶段

<div style="background: linear-gradient(90deg, #1a1a2e 0%, #16213e 100%); border-radius: 10px; padding: 20px; margin: 15px 0; border-left: 4px solid #4ecdc4;">

该系统构建了高精度文档解析平台，通过结构化提取引擎实现多模态元素的完整识别与提取。系统采用自适应内容分解机制，智能分离文档中的文本、图像、表格、公式等异构内容，并保持其语义关联性。同时支持PDF、Office文档、图像等主流格式的统一处理，提供标准化的多模态内容输出。

**核心组件：**

- **⚙️ 结构化提取引擎**：集成 [MinerU](https://github.com/opendatalab/MinerU) 文档解析框架，实现精确的文档结构识别与内容提取，确保多模态元素的完整性和准确性。

- **🧩 自适应内容分解机制**：建立智能内容分离系统，自动识别并提取文档中的文本块、图像、表格、公式等异构元素，保持元素间的语义关联关系。

- **📁 多格式兼容处理**：部署专业化解析器矩阵，支持PDF、Office文档系列（DOC/DOCX/PPT/PPTX/XLS/XLSX）、图像等主流格式的统一处理与标准化输出。

</div>

### 2. 多模态内容理解与处理

<div style="background: linear-gradient(90deg, #16213e 0%, #0f3460 100%); border-radius: 10px; padding: 20px; margin: 15px 0; border-left: 4px solid #ff6b6b;">

该多模态内容处理系统通过自主分类路由机制实现异构内容的智能识别与优化分发。系统采用并发多流水线架构，确保文本和多模态内容的高效并行处理，在最大化吞吐量的同时保持内容完整性，并能完整提取和保持原始文档的层次结构与元素关联关系。

**核心组件：**

- **🎯 自主内容分类与路由**：自动识别、分类并将不同内容类型路由至优化的执行通道。

- **⚡ 并发多流水线架构**：通过专用处理流水线实现文本和多模态内容的并发执行。这种方法在保持内容完整性的同时最大化吞吐效率。

- **🏗️ 文档层次结构提取**：在内容转换过程中提取并保持原始文档的层次结构和元素间关系。

</div>

### 3. 多模态分析引擎

<div style="background: linear-gradient(90deg, #0f3460 0%, #1a1a2e 100%); border-radius: 10px; padding: 20px; margin: 15px 0; border-left: 4px solid #00d9ff;">

系统部署了面向异构数据模态的模态感知处理单元：

**专用分析器：**

- **🔍 视觉内容分析器**：
  - 集成视觉模型进行图像分析和内容识别
  - 基于视觉语义生成上下文感知的描述性标题
  - 提取视觉元素间的空间关系和层次结构

- **📊 结构化数据解释器**：
  - 对表格和结构化数据格式进行系统性解释
  - 实现数据趋势分析的统计模式识别算法
  - 识别多个表格数据集间的语义关系和依赖性

- **📐 数学表达式解析器**：
  - 高精度解析复杂数学表达式和公式
  - 提供原生LaTeX格式支持以实现与学术工作流的无缝集成
  - 建立数学方程与领域特定知识库间的概念映射

- **🔧 可扩展模态处理器**：
  - 为自定义和新兴内容类型提供可配置的处理框架
  - 通过插件架构实现新模态处理器的动态集成
  - 支持专用场景下处理流水线的运行时配置

</div>

### 4. 多模态知识图谱索引

<div style="background: linear-gradient(90deg, #1a1a2e 0%, #16213e 100%); border-radius: 10px; padding: 20px; margin: 15px 0; border-left: 4px solid #4ecdc4;">

多模态知识图谱构建模块将文档内容转换为结构化语义表示。系统提取多模态实体，建立跨模态关系，并保持层次化组织结构。通过加权相关性评分实现优化的知识检索。

**核心功能：**

- **🔍 多模态实体提取**：将重要的多模态元素转换为结构化知识图谱实体。该过程包括语义标注和元数据保存。

- **🔗 跨模态关系映射**：在文本实体和多模态组件之间建立语义连接和依赖关系。通过自动化关系推理算法实现这一功能。

- **🏗️ 层次结构保持**：通过"归属于"关系链维护原始文档组织结构。这些关系链保持逻辑内容层次和章节依赖关系。

- **⚖️ 加权关系评分**：为关系类型分配定量相关性分数。评分基于语义邻近性和文档结构内的上下文重要性。

</div>

### 5. 模态感知检索

<div style="background: linear-gradient(90deg, #16213e 0%, #0f3460 100%); border-radius: 10px; padding: 20px; margin: 15px 0; border-left: 4px solid #ff6b6b;">

混合检索系统结合向量相似性搜索与图遍历算法，实现全面的内容检索。系统实现模态感知排序机制，并维护检索元素间的关系一致性，确保上下文集成的信息传递。

**检索机制：**

- **🔀 向量-图谱融合**：集成向量相似性搜索与图遍历算法。该方法同时利用语义嵌入和结构关系实现全面的内容检索。

- **📊 模态感知排序**：实现基于内容类型相关性的自适应评分机制。系统根据查询特定的模态偏好调整排序结果。

- **🔗 关系一致性维护**：维护检索元素间的语义和结构关系。确保信息传递的连贯性和上下文完整性。

</div>

---

## 🚀 快速开始

*启动您的AI之旅*

<div align="center">
  <img src="https://user-images.githubusercontent.com/74038190/212284158-e840e285-664b-44d7-b79b-e264b5e54825.gif" width="400">
</div>

### 安装

> **Python 版本：** RAG-Anything 支持 Python 3.10 及以上版本，但默认的 MinerU 解析器依赖 MinerU 3.x，而 MinerU 3.x 仅支持 Python 3.10 至 3.13。在 Python 3.14 上安装 RAG-Anything 时不会安装 MinerU：请改用 Docling 解析器（`pip install docling`，然后设置 `RAGAnythingConfig(parser="docling")`），或使用 Python 3.13 创建环境以使用 MinerU。

#### 选项1：从PyPI安装（推荐）

```bash
# 基础安装
pip install raganything

# 安装包含扩展格式支持的可选依赖：
pip install 'raganything[all]'              # 所有可选功能（不含 Docling）
pip install 'raganything[image]'            # 图像格式转换 (BMP, TIFF, GIF, WebP)
pip install 'raganything[text]'             # 文本文件处理 (TXT, MD)
pip install 'raganything[image,text]'       # 多个功能组合
```

#### 选项2：从源码安装

```bash
git clone https://github.com/HKUDS/RAG-Anything.git
cd RAG-Anything
pip install -e .

# 安装可选依赖
pip install -e '.[all]'
```

#### 可选依赖

- **`[image]`** - 启用BMP、TIFF、GIF、WebP图像格式处理（需要Pillow）
- **`[text]`** - 启用TXT和MD文件处理（需要ReportLab）
- **`[all]`** - 包含所有Python可选依赖

> **⚠️ Office文档处理配置要求：**
> - Office文档 (.doc, .docx, .ppt, .pptx, .xls, .xlsx) 需要安装 **LibreOffice**
> - 从[LibreOffice官网](https://www.libreoffice.org/download/download/)下载安装
> - **Windows**：从官网下载安装包
> - **macOS**：`brew install --cask libreoffice`
> - **Ubuntu/Debian**：`sudo apt-get install libreoffice`
> - **CentOS/RHEL**：`sudo yum install libreoffice`

**检查MinerU安装：**

在 Python 3.10 至 3.13 上，RAG-Anything 会将 MinerU 3.x 作为依赖一并安装（`mineru[core]>=3.4.1,<4`）。MinerU 3.x 不支持 Python 3.14，因此在 Python 3.14 上不会安装 MinerU，MinerU 解析器不可用（见上方的 Python 版本说明）。暂不支持 MinerU 4.x：它替换了 RAG-Anything 所调用的命令行接口。安装了 MinerU 4.x 时，`check_parser_installation()` 返回 `False`，使用 MinerU 解析器的 `RAGAnything` 实例会初始化失败，错误信息会提示安装 3.x 版本。如果 `mineru --version` 显示 4.x，请在同一环境（Python 3.10 至 3.13）中安装 3.x 版本：

```bash
pip install -U "mineru[core]>=3.4.1,<4"
# 可选：移除两个仅 MinerU 4.x 使用的包；否则 docvortex 会让 `pip check`
# 报告 pypdfium2 冲突。请保留 mineru-magika：它提供 MinerU 3.x 所导入的
# `magika` 模块。也可以改用全新的虚拟环境。
pip uninstall -y docvortex mineru-llama-cpp
```

在精简的 Linux 或 Docker 镜像（例如 `python:3.12-slim`）中，MinerU 3.x 还需要 OpenCV 所用的系统库。缺少这些库时，`mineru --version` 会因 `libxcb.so.1` 或 `libGL.so.1: cannot open shared object file` 而失败，安装检查也会报告该错误。在 Debian 或 Ubuntu 上：

```bash
apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0
```

```bash
# 验证安装（应显示 3.x 版本）
mineru --version

# 检查是否正确配置
python -c "from raganything import RAGAnything; rag = RAGAnything(); print('✅ MinerU安装正常' if rag.check_parser_installation() else '❌ MinerU安装有问题')"
```

模型在首次使用时自动下载。手动下载参考[MinerU模型源配置](https://github.com/opendatalab/MinerU/blob/mineru-3.4.5-released/docs/zh/usage/model_source.md)（MinerU 3.x 文档；MinerU 当前文档针对的是 RAG-Anything 暂不支持的 MinerU 4.x）。

### 使用示例

#### 1. 端到端文档处理

```python
import asyncio
import base64
from functools import partial
from raganything import RAGAnything, RAGAnythingConfig
from raganything.image_signature import image_mime_type
from lightrag.llm.openai import openai_complete_if_cache, openai_embed
from lightrag.utils import EmbeddingFunc

async def main():
    # 设置 API 配置
    api_key = "your-api-key"
    base_url = "your-base-url"  # 可选

    # 创建 RAGAnything 配置
    config = RAGAnythingConfig(
        working_dir="./rag_storage",
        parser="mineru",  # 选择解析器：mineru、docling 或 paddleocr
        parse_method="auto",  # 解析方法：auto, ocr 或 txt
        enable_image_processing=True,
        enable_table_processing=True,
        enable_equation_processing=True,
    )

    # 定义 LLM 模型函数
    def llm_model_func(prompt, system_prompt=None, history_messages=[], **kwargs):
        return openai_complete_if_cache(
            "gpt-4o-mini",
            prompt,
            system_prompt=system_prompt,
            history_messages=history_messages,
            api_key=api_key,
            base_url=base_url,
            **kwargs,
        )

    # 定义视觉模型函数用于图像处理
    def vision_model_func(
        prompt, system_prompt=None, history_messages=[], image_data=None, messages=None, **kwargs
    ):
        # 如果提供了messages格式（用于多模态VLM增强查询），直接使用
        if messages:
            return openai_complete_if_cache(
                "gpt-4o",
                "",
                system_prompt=None,
                history_messages=[],
                messages=messages,
                api_key=api_key,
                base_url=base_url,
                **kwargs,
            )
        # 传统单图片格式
        elif image_data:
            # 按图像的真实媒体类型（PNG、GIF、WebP 等）标注，
            # 由其开头字节（24 个 base64 字符）识别
            mime_type = image_mime_type(base64.b64decode(image_data[:24])) or "image/jpeg"
            return openai_complete_if_cache(
                "gpt-4o",
                "",
                system_prompt=None,
                history_messages=[],
                messages=[
                    {"role": "system", "content": system_prompt}
                    if system_prompt
                    else None,
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{mime_type};base64,{image_data}"
                                },
                            },
                        ],
                    }
                    if image_data
                    else {"role": "user", "content": prompt},
                ],
                api_key=api_key,
                base_url=base_url,
                **kwargs,
            )
        # 纯文本格式
        else:
            return llm_model_func(prompt, system_prompt, history_messages, **kwargs)

    # 定义嵌入函数
    embedding_func = EmbeddingFunc(
        embedding_dim=3072,
        max_token_size=8192,
        func=partial(
            openai_embed.func,
            model="text-embedding-3-large",
            api_key=api_key,
            base_url=base_url,
        ),
    )

    # 初始化 RAGAnything
    rag = RAGAnything(
        config=config,
        llm_model_func=llm_model_func,
        vision_model_func=vision_model_func,
        embedding_func=embedding_func,
    )

    # 处理文档
    await rag.process_document_complete(
        file_path="path/to/your/document.pdf",
        output_dir="./output",
        parse_method="auto"
    )

    # 查询处理后的内容
    # 纯文本查询 - 基本知识库搜索
    text_result = await rag.aquery(
        "文档的主要内容是什么？",
        mode="hybrid"
    )
    print("文本查询结果:", text_result)

    # 多模态查询 - 包含具体多模态内容的查询
    multimodal_result = await rag.aquery_with_multimodal(
        "分析这个性能数据并解释与现有文档内容的关系",
        multimodal_content=[{
            "type": "table",
            "table_data": """系统,准确率,F1分数
                            RAGAnything,95.2%,0.94
                            基准方法,87.3%,0.85""",
            "table_caption": "性能对比结果"
        }],
        mode="hybrid"
    )
    print("多模态查询结果:", multimodal_result)

if __name__ == "__main__":
    asyncio.run(main())
```

> **文本索引**：`process_document_complete()` 和 `insert_content_list()` 会在 LightRAG 完成该文档的文本索引后才返回；若另一个插入正在运行 LightRAG 的 pipeline，会等待那次运行处理完它。若 LightRAG 处理文本失败（例如 LLM 不可用）且没有后续运行会重试，则抛出 `RuntimeError`，文档在 `doc_status` 中保持 `failed`；LightRAG 会在下一次 pipeline 运行时（例如再次处理该文件）重试。详见[多模态摄入并发](docs/batch_processing.md#multimodal-ingestion-concurrency)。

> **多模态重试**：若批量和逐项多模态处理均未能存储某个项目，上述入口会抛出异常，文档保持 `failed`。普通重试会重新执行多模态处理，强制重处理失败后也一样；已经成功存储的 chunk 仍关联该文档。解析缓存引用的本地媒体文件丢失时，也会重新解析。

#### 2. 直接多模态内容处理

```python
import asyncio
import base64
from functools import partial
from lightrag import LightRAG
from lightrag.llm.openai import openai_complete_if_cache, openai_embed
from lightrag.utils import EmbeddingFunc
from raganything.modalprocessors import ImageModalProcessor, TableModalProcessor
from raganything.image_signature import image_mime_type

def image_data_url(image_data):
    # 按图像的真实媒体类型（PNG、GIF、WebP 等）标注，
    # 由其开头字节（24 个 base64 字符）识别
    mime_type = image_mime_type(base64.b64decode(image_data[:24])) or "image/jpeg"
    return f"data:{mime_type};base64,{image_data}"


async def process_multimodal_content():
    # 设置 API 配置
    api_key = "your-api-key"
    base_url = "your-base-url"  # 可选

    # 初始化 LightRAG
    rag = LightRAG(
        working_dir="./rag_storage",
        llm_model_func=lambda prompt, system_prompt=None, history_messages=[], **kwargs: openai_complete_if_cache(
            "gpt-4o-mini",
            prompt,
            system_prompt=system_prompt,
            history_messages=history_messages,
            api_key=api_key,
            base_url=base_url,
            **kwargs,
        ),
        embedding_func=EmbeddingFunc(
            embedding_dim=3072,
            max_token_size=8192,
            func=partial(
                openai_embed.func,
                model="text-embedding-3-large",
                api_key=api_key,
                base_url=base_url,
            ),
        )
    )
    await rag.initialize_storages()

    # 处理图像
    image_processor = ImageModalProcessor(
        lightrag=rag,
        modal_caption_func=lambda prompt, system_prompt=None, history_messages=[], image_data=None, **kwargs: openai_complete_if_cache(
            "gpt-4o",
            "",
            system_prompt=None,
            history_messages=[],
            messages=[
                {"role": "system", "content": system_prompt} if system_prompt else None,
                {"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": image_data_url(image_data)}}
                ]} if image_data else {"role": "user", "content": prompt}
            ],
            api_key=api_key,
            base_url=base_url,
            **kwargs,
        ) if image_data else openai_complete_if_cache(
            "gpt-4o-mini",
            prompt,
            system_prompt=system_prompt,
            history_messages=history_messages,
            api_key=api_key,
            base_url=base_url,
            **kwargs,
        )
    )

    image_content = {
        "img_path": "path/to/image.jpg",
        "image_caption": ["图1：实验结果"],
        "image_footnote": ["数据收集于2024年"]
    }

    description, entity_info, _ = await image_processor.process_multimodal_content(
        modal_content=image_content,
        content_type="image",
        file_path="research_paper.pdf",
        entity_name="实验结果图表"
    )

    # 处理表格
    table_processor = TableModalProcessor(
        lightrag=rag,
        modal_caption_func=lambda prompt, system_prompt=None, history_messages=[], **kwargs: openai_complete_if_cache(
            "gpt-4o-mini",
            prompt,
            system_prompt=system_prompt,
            history_messages=history_messages,
            api_key=api_key,
            base_url=base_url,
            **kwargs,
        )
    )

    table_content = {
        "table_body": """
        | 方法 | 准确率 | F1分数 |
        |------|--------|--------|
        | RAGAnything | 95.2% | 0.94 |
        | 基准方法 | 87.3% | 0.85 |
        """,
        "table_caption": ["性能对比"],
        "table_footnote": ["测试数据集结果"]
    }

    description, entity_info, _ = await table_processor.process_multimodal_content(
        modal_content=table_content,
        content_type="table",
        file_path="research_paper.pdf",
        entity_name="性能结果表格"
    )

if __name__ == "__main__":
    asyncio.run(process_multimodal_content())
```

#### 3. 批量处理

使用 MinerU 时，批量解析会沿用配置中的 `mineru_backend`、`mineru_vlm_url` 和 `mineru_source`。调用时显式传入的参数优先。递归扫描会跳过输入目录下的输出目录，避免下次批处理重复读取生成的文件。

```python
# 处理多个文档
await rag.process_folder_complete(
    folder_path="./documents",
    output_dir="./output",
    file_extensions=[".pdf", ".docx", ".pptx"],
    recursive=True,
    max_workers=4
)
```

使用 `BatchParser` 时，每个文件默认限时 300 秒，超时会停止 MinerU。大文件或首次下载模型时，可用 `BatchParser(timeout_per_file=900)` 延长时限。单次调用的覆盖方式见[批量处理指南](docs/batch_processing.md)。此限制不适用于 `process_folder_complete()`。

递归处理文件夹时，同一文档的文本块和多模态块都保留相对于输入目录的路径，检索结果中可以区分 `2023/report.pdf` 和 `2024/report.pdf`。使用[增量批量解析](docs/batch_processing.md#incremental-folder-scans)时，没有解析出内容块的文件会标记为失败，下次扫描会重试。

使用增强批量解析器 `BatchParser` 时，每个输入文件都会在 `output_dir` 下分配独立的输出目录，格式为 `<文件名>_<路径哈希>/`。路径哈希取自输入文件的绝对路径，因此不同目录中的同名文件不会共享批处理输出目录；同一个文件重复处理时也会使用稳定的位置。目录名过长时，只会截短文件名部分，保留完整的 8 位路径哈希。

使用 MinerU 解析缓存时，返回的图片链接会按当前的 `RAGANYTHING_PUBLIC_ASSET_BASE_URL` 和 `RAGANYTHING_PUBLIC_ASSET_STRIP_PREFIX` 重新生成。移除映射后，再次读取时不再返回旧链接。本地路径和文档 ID 保持不变。直接读取的 Markdown 图片继续使用本地路径。

#### 4. 自定义模态处理器

```python
from raganything.modalprocessors import GenericModalProcessor

class CustomModalProcessor(GenericModalProcessor):
    async def process_multimodal_content(self, modal_content, content_type, file_path, entity_name):
        # 你的自定义处理逻辑
        enhanced_description = await self.analyze_custom_content(modal_content)
        entity_info = self.create_custom_entity(enhanced_description, entity_name)
        return await self._create_entity_and_chunk(enhanced_description, entity_info, file_path)
```

#### 5. 查询选项

用 `aquery_with_multimodal` 查询表格时，可通过 `table_footnote` 传入一条脚注或多条脚注组成的列表。例如，营收一栏写着 `42`，脚注可以写 `单位为千美元`。生成表格描述时，提示词会要求模型保留原始数字和单位。

公式查询同时传入 `latex` 和单独的 `text` 说明时，模型会收到公式和说明。旧答案未使用这段说明，升级后首次发起此类查询可能会重新调用模型。

图片查询可以用 `image_path` 代替 `img_path`。两个字段都有值时优先使用 `img_path`。多模态查询的缓存键现在包含当前使用的 `QUERY_*` 提示词模板。升级或修改这些模板后，再次查询可能会重新调用模型。

如果媒体描述生成失败或只返回空白，`aquery_with_multimodal` 仍可使用已有上下文回答。此时答案不会写入查询缓存，再次查询时会重试生成描述。

在检索模式下，`aquery_with_multimodal` 设置 `only_need_context=True` 或 `only_need_prompt=True` 时，每次都会查询当前索引。开启缓存后，相同输入和选项可以复用媒体描述。

RAG-Anything 提供三种类型的查询方法：

**纯文本查询** - 使用LightRAG直接进行知识库搜索：
```python
# 文本查询的不同模式
text_result_hybrid = await rag.aquery("你的问题", mode="hybrid")
text_result_local = await rag.aquery("你的问题", mode="local")
text_result_global = await rag.aquery("你的问题", mode="global")
text_result_naive = await rag.aquery("你的问题", mode="naive")

# 同步版本
sync_text_result = rag.query("你的问题", mode="hybrid")
```

如需在生成回答前对检索到的文本块重新排序，请参阅[配置重排序器](docs/configuration_extensions.md#reranking-retrieved-chunks)。

要分别设置实体抽取和回答的语言，请参阅[中文问答示例](docs/configuration_extensions.md#answer-language-for-text-queries)。

**VLM增强查询** - 使用VLM自动分析检索上下文中的图像：
```python
# VLM增强查询（当提供vision_model_func时自动启用）
vlm_result = await rag.aquery(
    "分析文档中的图表和数据",
    mode="hybrid"
    # vlm_enhanced=True 当vision_model_func可用时自动设置
)

# 手动控制VLM增强
vlm_enabled = await rag.aquery(
    "这个文档中的图片显示了什么内容？",
    mode="hybrid",
    vlm_enhanced=True  # 强制启用VLM增强
)

vlm_disabled = await rag.aquery(
    "这个文档中的图片显示了什么内容？",
    mode="hybrid",
    vlm_enhanced=False  # 强制禁用VLM增强
)

# 当文档包含图片时，VLM可以直接查看和分析图片
# 系统将自动：
# 1. 检索包含图片路径的相关上下文
# 2. 加载图片并编码为base64格式
# 3. 将文本上下文和图片一起发送给VLM进行综合分析
```

> **流式输出**：使用 `stream=True` 时，若 VLM 增强查询发送了检索到的图片，返回的是视觉模型的异步迭代器而不是字符串（没有图片时回退到 LightRAG 的流式回答）。此时 `vision_model_func` 会收到 `stream=True`，因此自定义函数必须接受 `**kwargs` 并将其传给支持流式输出的客户端（如上面的示例）；不接受 `**kwargs` 的函数会抛出 `TypeError`。

**多模态查询** - 包含特定多模态内容分析的增强查询：
```python
# 包含表格数据的查询
table_result = await rag.aquery_with_multimodal(
    "比较这些性能指标与文档内容",
    multimodal_content=[{
        "type": "table",
        "table_data": """方法,准确率,速度
                        LightRAG,95.2%,120ms
                        传统方法,87.3%,180ms""",
        "table_caption": "性能对比"
    }],
    mode="hybrid"
)

# 包含公式内容的查询
equation_result = await rag.aquery_with_multimodal(
    "解释这个公式及其与文档内容的相关性",
    multimodal_content=[{
        "type": "equation",
        "latex": "P(d|q) = \\frac{P(q|d) \\cdot P(d)}{P(q)}",
        "equation_caption": "文档相关性概率"
    }],
    mode="hybrid"
)
```

#### 6. 加载已存在的LightRAG实例

```python
import asyncio
import base64
from functools import partial
from raganything import RAGAnything
from raganything.image_signature import image_mime_type
from lightrag import LightRAG
from lightrag.llm.openai import openai_complete_if_cache, openai_embed
from lightrag.kg.shared_storage import initialize_pipeline_status
from lightrag.utils import EmbeddingFunc
import os

async def load_existing_lightrag():
    # 设置 API 配置
    api_key = "your-api-key"
    base_url = "your-base-url"  # 可选

    # 首先，创建或加载已存在的 LightRAG 实例
    lightrag_working_dir = "./existing_lightrag_storage"

    # 检查是否存在之前的 LightRAG 实例
    if os.path.exists(lightrag_working_dir) and os.listdir(lightrag_working_dir):
        print("✅ 发现已存在的 LightRAG 实例，正在加载...")
    else:
        print("❌ 未找到已存在的 LightRAG 实例，将创建新实例")

    # 使用您的配置创建/加载 LightRAG 实例
    lightrag_instance = LightRAG(
        working_dir=lightrag_working_dir,
        llm_model_func=lambda prompt, system_prompt=None, history_messages=[], **kwargs: openai_complete_if_cache(
            "gpt-4o-mini",
            prompt,
            system_prompt=system_prompt,
            history_messages=history_messages,
            api_key=api_key,
            base_url=base_url,
            **kwargs,
        ),
        embedding_func=EmbeddingFunc(
            embedding_dim=3072,
            max_token_size=8192,
            func=partial(
                openai_embed.func,
                model="text-embedding-3-large",
                api_key=api_key,
                base_url=base_url,
            ),
        )
    )

    # 初始化存储（如果有现有数据，这将加载它们）
    await lightrag_instance.initialize_storages()
    await initialize_pipeline_status()

    # 定义视觉模型函数用于图像处理
    def vision_model_func(
        prompt, system_prompt=None, history_messages=[], image_data=None, messages=None, **kwargs
    ):
        # 如果提供了messages格式（用于多模态VLM增强查询），直接使用
        if messages:
            return openai_complete_if_cache(
                "gpt-4o",
                "",
                system_prompt=None,
                history_messages=[],
                messages=messages,
                api_key=api_key,
                base_url=base_url,
                **kwargs,
            )
        # 传统单图片格式
        elif image_data:
            # 按图像的真实媒体类型（PNG、GIF、WebP 等）标注，
            # 由其开头字节（24 个 base64 字符）识别
            mime_type = image_mime_type(base64.b64decode(image_data[:24])) or "image/jpeg"
            return openai_complete_if_cache(
                "gpt-4o",
                "",
                system_prompt=None,
                history_messages=[],
                messages=[
                    {"role": "system", "content": system_prompt}
                    if system_prompt
                    else None,
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{mime_type};base64,{image_data}"
                                },
                            },
                        ],
                    }
                    if image_data
                    else {"role": "user", "content": prompt},
                ],
                api_key=api_key,
                base_url=base_url,
                **kwargs,
            )
        # 纯文本格式
        else:
            return lightrag_instance.llm_model_func(prompt, system_prompt, history_messages, **kwargs)

    # 现在使用已存在的 LightRAG 实例初始化 RAGAnything
    rag = RAGAnything(
        lightrag=lightrag_instance,  # 传入已存在的 LightRAG 实例
        vision_model_func=vision_model_func,
        # 注意：working_dir、llm_model_func、embedding_func 等都从 lightrag_instance 继承
    )

    # 查询已存在的知识库
    result = await rag.aquery(
        "这个 LightRAG 实例中处理了哪些数据？",
        mode="hybrid"
    )
    print("查询结果:", result)

    # 向已存在的 LightRAG 实例添加新的多模态文档
    await rag.process_document_complete(
        file_path="path/to/new/multimodal_document.pdf",
        output_dir="./output"
    )

if __name__ == "__main__":
    asyncio.run(load_existing_lightrag())
```

#### 7. 直接插入内容列表

使用 `insert_content_list` 导入预解析的内容块时，无需安装文档解析器，仍需配置相应的处理模型。文本写入或多模态处理失败时会触发 `on_document_error`。如果最终处理状态写入失败，调用会抛出异常，便于重试。

处理音频时，自定义转写回调可以返回单个带时间戳的片段或片段列表。转写文本超过分块预算时，拆分后的各段沿用原片段的时间范围。若转写依赖缺失，补齐后即可重试入库。

```python
import asyncio
import base64
from functools import partial
from raganything import RAGAnything, RAGAnythingConfig
from raganything.image_signature import image_mime_type
from lightrag.llm.openai import openai_complete_if_cache, openai_embed
from lightrag.utils import EmbeddingFunc

async def insert_content_list_example():
    # 设置 API 配置
    api_key = "your-api-key"
    base_url = "your-base-url"  # 可选

    # 创建 RAGAnything 配置
    config = RAGAnythingConfig(
        working_dir="./rag_storage",
        enable_image_processing=True,
        enable_table_processing=True,
        enable_equation_processing=True,
    )

    # 定义模型函数
    def llm_model_func(prompt, system_prompt=None, history_messages=[], **kwargs):
        return openai_complete_if_cache(
            "gpt-4o-mini",
            prompt,
            system_prompt=system_prompt,
            history_messages=history_messages,
            api_key=api_key,
            base_url=base_url,
            **kwargs,
        )

    def vision_model_func(prompt, system_prompt=None, history_messages=[], image_data=None, messages=None, **kwargs):
        # 如果提供了messages格式（用于多模态VLM增强查询），直接使用
        if messages:
            return openai_complete_if_cache(
                "gpt-4o",
                "",
                system_prompt=None,
                history_messages=[],
                messages=messages,
                api_key=api_key,
                base_url=base_url,
                **kwargs,
            )
        # 传统单图片格式
        elif image_data:
            # 按图像的真实媒体类型（PNG、GIF、WebP 等）标注，
            # 由其开头字节（24 个 base64 字符）识别
            mime_type = image_mime_type(base64.b64decode(image_data[:24])) or "image/jpeg"
            return openai_complete_if_cache(
                "gpt-4o",
                "",
                system_prompt=None,
                history_messages=[],
                messages=[
                    {"role": "system", "content": system_prompt} if system_prompt else None,
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{image_data}"}}
                        ],
                    } if image_data else {"role": "user", "content": prompt},
                ],
                api_key=api_key,
                base_url=base_url,
                **kwargs,
            )
        # 纯文本格式
        else:
            return llm_model_func(prompt, system_prompt, history_messages, **kwargs)

    embedding_func = EmbeddingFunc(
        embedding_dim=3072,
        max_token_size=8192,
        func=partial(
            openai_embed.func,
            model="text-embedding-3-large",
            api_key=api_key,
            base_url=base_url,
        ),
    )

    # 初始化 RAGAnything
    rag = RAGAnything(
        config=config,
        llm_model_func=llm_model_func,
        vision_model_func=vision_model_func,
        embedding_func=embedding_func,
    )

    # 示例：来自外部源的预解析内容列表
    content_list = [
        {
            "type": "text",
            "text": "这是我们研究论文的引言部分。",
            "page_idx": 0  # 此内容出现的页码
        },
        {
            "type": "image",
            "img_path": "/absolute/path/to/figure1.jpg",  # 重要：使用绝对路径
            "image_caption": ["图1：系统架构"],
            "image_footnote": ["来源：作者原创设计"],
            "page_idx": 1  # 此图像出现的页码
        },
        {
            "type": "table",
            "table_body": "| 方法 | 准确率 | F1分数 |\n|------|--------|--------|\n| 我们的方法 | 95.2% | 0.94 |\n| 基准方法 | 87.3% | 0.85 |",
            "table_caption": ["表1：性能对比"],
            "table_footnote": ["测试数据集结果"],
            "page_idx": 2  # 此表格出现的页码
        },
        {
            "type": "equation",
            "latex": "P(d|q) = \\frac{P(q|d) \\cdot P(d)}{P(q)}",
            "text": "文档相关性概率公式",
            "page_idx": 3  # 此公式出现的页码
        },
        {
            "type": "text",
            "text": "总之，我们的方法在所有指标上都表现出优越的性能。",
            "page_idx": 4  # 此内容出现的页码
        }
    ]

    # 直接插入内容列表
    await rag.insert_content_list(
        content_list=content_list,
        file_path="research_paper.pdf",  # 用于引用的参考文件名
        split_by_character=None,         # 可选的文本分割
        split_by_character_only=False,   # 可选的文本分割模式
        doc_id=None,                     # 可选的自定义文档ID（如果未提供将自动生成）
        display_stats=True               # 显示内容统计信息
    )

    # 查询插入的内容
    result = await rag.aquery(
        "研究中提到的主要发现和性能指标是什么？",
        mode="hybrid"
    )
    print("查询结果:", result)

    # 您也可以使用不同的文档ID插入多个内容列表
    another_content_list = [
        {
            "type": "text",
            "text": "这是来自另一个文档的内容。",
            "page_idx": 0  # 此内容出现的页码
        },
        {
            "type": "table",
            "table_body": "| 特性 | 值 |\n|------|----|\n| 速度 | 快速 |\n| 准确性 | 高 |",
            "table_caption": ["特性对比"],
            "page_idx": 1  # 此表格出现的页码
        }
    ]

    await rag.insert_content_list(
        content_list=another_content_list,
        file_path="another_document.pdf",
        doc_id="custom-doc-id-123"  # 自定义文档ID
    )

if __name__ == "__main__":
    asyncio.run(insert_content_list_example())
```

**内容列表格式：**

图片使用 `images/figure.png` 等相对路径时，在 `file_path` 传入文档路径，入库时会以该文档所在目录定位图片。内容列表的页索引从 0 开始。新入库的多模态片段带有已知页码时，会显示从 1 开始的标签，如 `[Page 1]` 或 `[Page 2-3]`。

`content_list` 应遵循标准格式，每个项目都是包含以下内容的字典：

- **文本内容**: `{"type": "text", "text": "内容文本", "page_idx": 0}`
- **图像内容**: `{"type": "image", "img_path": "/absolute/path/to/image.jpg", "image_caption": ["标题"], "image_footnote": ["注释"], "page_idx": 1}`
- **表格内容**: `{"type": "table", "table_body": "markdown表格", "table_caption": ["标题"], "table_footnote": ["注释"], "page_idx": 2}`
- **公式内容**: `{"type": "equation", "latex": "LaTeX公式", "text": "描述", "page_idx": 3}`
- **通用内容**: `{"type": "custom_type", "content": "任何内容", "page_idx": 4}`
- **音频内容**: `{"type": "audio", "audio_path": "/绝对路径/talk.wav", "audio_caption": ["说明"], "page_idx": 5}` — faster-whisper 本地转写（带时间戳分段），长录音自动切分为有序分块
- **视频内容**: `{"type": "video", "video_path": "/绝对路径/demo.mp4", "video_caption": ["说明"], "page_idx": 6}` — SceneDetect 场景边界 + 关键帧 VLM 描述 + 音轨转写，按时间戳合并

**重要说明：**
- **`img_path`**: 必须是图像文件的绝对路径（例如：`/home/user/images/chart.jpg` 或 `C:\Users\user\images\chart.jpg`）
- **`page_idx`**: 表示内容在原始文档中出现的页码（从0开始的索引）
- **文本块页码**: 文本块会先拼接再由 LightRAG 切分；LightRAG 处理完该文档后，其每个文本 chunk 会标注来源块的 `page_idx`（跨页时另有 `page_idx_end`）。位置通过重放 LightRAG 默认切块器得出，从不按 chunk 文本搜索：`split_by_character` 切出的片段对任何 tokenizer 都能定位，token 窗口则要求 tokenizer 能逐位置无损解码（LightRAG 默认的 tiktoken 满足）。无法确定时 chunk 宁可不带 `page_idx` 也不猜测：自定义 `chunking_func` 或其他 tokenizer、文档已被 LightRAG 登记（重复插入或失败重试）、排在其他插入之后且由那次 pipeline 以不同的 `split_by_character` 设置切分，或经 `process_document_complete_lightrag_api`（不等待 LightRAG 处理）插入时仍在排队、chunk 文本在其他页重复出现。LightRAG 对相同 chunk 文本只存一条记录，因此多个文档共享的 chunk 带的是其 `full_doc_id` 所指文档的页码（在 MongoDB 等合并式更新的后端上，若 chunk 被一个未标注页码的文档重新写入，可能保留前一个文档的页码）。这些字段是 `text_chunks` 记录上的额外字段：默认的 JSON KV 存储及其他无固定 schema 的后端会保留，PostgreSQL 等固定 schema 的后端可能会丢弃
- **内容顺序**: 项目按照在列表中出现的顺序进行处理

此方法在以下情况下特别有用：
- 您有来自外部解析器的内容（非MinerU/Docling）
- 您想要处理程序化生成的内容
- 您需要将来自多个源的内容插入到单个知识库中
- 您有想要重用的缓存解析结果

#### 8. 切换存储后端后重新处理多模态内容

默认情况下，`process_document_complete` 和 `insert_content_list` 会跳过已标记为"完全处理完成"文档的多模态（图像/表格/公式）处理，以避免重复的 LLM 调用。如果您切换到了**新的**图/向量存储后端（例如从默认的文件存储迁移到 Neo4j），新后端中还不会包含之前写入旧后端的多模态实体/关系——详见 [#154](https://github.com/HKUDS/RAG-Anything/issues/154)。

传入 `force_multimodal_reprocess=True` 可以显式地重新运行多模态处理，将数据重新写入当前存储后端：

```python
# 重新运行多模态处理，让当前存储后端拥有图像/表格/公式的实体和关系
# （默认值为 False，即对尚未切换后端的文档不改变原有行为）
await rag.process_document_complete(
    file_path="path/to/your/document.pdf",
    doc_id="doc-already-processed-id",
    force_multimodal_reprocess=True,
)

# insert_content_list 也支持相同的参数
await rag.insert_content_list(
    content_list=content_list,
    doc_id="doc-already-processed-id",
    force_multimodal_reprocess=True,
)
```

该参数只影响多模态内容处理，是纯可选（opt-in）参数，默认值为 `False`，因此不会改变任何现有行为，除非您显式设置它。

多模态图谱抽取默认使用 `multimodal_kg_extraction_mode="legacy"`，保留完整 chunk
模板和 `belongs_to` 关系。可将该配置设为 `"packed"`，合并描述以减少抽取调用；
合并后的来源 chunk 会入库并登记，供检索和删除使用。该模式会增加检索候选且省略
`belongs_to`，请根据自己的数据验证检索质量。`"per_item"` 逐项抽取精简描述；
`"skip"` 只存储描述、chunk 和多模态主实体，不做后续抽取。
`max_parallel_modal_items` 可独立控制描述生成并发，不影响 LightRAG 的文档插入并发。
详见[调用次数配置](docs/batch_processing.md#reducing-multimodal-llm-call-count)。

#### 8b. 仅写入向量索引

新文档入库时设置 `extract_knowledge_graph=False`，系统会保存文本和多模态片段供向量检索，跳过图谱节点和关系的创建。图片描述和语音转写仍会执行。查询时使用 `mode="naive"` 检索这些片段。

```python
await rag.process_document_complete("report.pdf", extract_knowledge_graph=False)
answer = await rag.aquery("报告的结论是什么？", mode="naive")
```

`insert_content_list`、`process_folder_complete` 和 `process_documents_with_rag_batch` 也支持该参数。新文档默认构建图谱。仅写入向量的设置会在自动重试、工作区重启和强制重跑多模态处理时保留。若要更改设置，请删除该文档后重新入库。使用此功能需要 LightRAG 1.4.x 的 `_process_extract_entities` 接口，存储后端需保留文档状态中的元数据。

仅写入向量时，系统会先保存多模态片段和对应向量，再将文档标记为已完成。保存失败后，可使用相同的文档 ID 重试。

#### 8c. 取消单份文档的入库

在另一个任务中调用 `cancel_document`，传入文档 ID 或文件完整路径，可以取消排队中或正在入库的文档。解析前如尚未分配文档 ID，请使用完整路径。

```python
accepted = rag.cancel_document("doc-report")
```

返回 `True` 表示已接受取消请求，返回 `False` 表示没有匹配的可取消任务。如果仅传文件名且匹配多个路径，方法会抛出 `ValueError`。被取消的单文档入库调用会抛出 `raganything.DocumentCancelledError`。批量入库时，其余文件继续处理，详见[取消批次中的单个任务](docs/batch_processing.md#cancelling-a-batch-item)。

如果取消请求已被接受，随后调用方超时，入库任务会先完成清理，再向调用方抛出 `asyncio.CancelledError`。单独发生超时不会触发文档删除。

取消后，入库任务会停止等待解析器或模型。已启动的解析线程或 LightRAG 已发出的实体抽取请求可能在后台执行完毕，返回结果会被丢弃。其他阶段会在下一个检查点停止。

取消已入库文档的重复提交会保留原有索引。若首次入库失败，重试时又取消，与其他文档共用的文本片段会归还给原文档，检索引用也会恢复。保留的取消记录会标为失败并注明 `Cancelled by user`，重启后不会自动重试。可以显式删除记录或重新提交文件。

如果同时提交两份 `doc_id` 相同的文档，其中一次失败，调用方会收到相应的错误。另一次提交成功后，文档仍标为已完成。

#### 9. 删除文档

多个文档共用图表实体时，请使用 `RAGAnything.adelete_by_doc_id`。删除其中一份文档后，实体、向量和其余文档的引用仍可检索。删除最后一份文档时，实体也会删除。新入库的多模态片段按文档 ID 区分，内容完全相同的图表可以分别删除。

对旧索引，删除操作从文档登记的片段恢复实体归属。如果旧文档共用同一个图表片段 ID，请先用原始资料在新工作区重建这些文档。若核心删除已经完成、共享实体刷新失败，可用同一文档 ID 重试。修复前已经删除文档而留下的节点需要单独修复索引。

使用 `adelete_by_doc_id` 可以在 LightRAG 与 RAG-Anything 中对指定文档执行级联删除。该方法会首先调用 `LightRAG.adelete_by_doc_id` 删除核心知识图谱、向量分块与文档状态，仅当核心删除确认成功后，才会继续清理 RAG-Anything 内部的多模态完成状态缓存、预注册占位符（`doc-pre-<file_name>`）以及可选的磁盘解析输出目录：

```python
# 从 LightRAG（知识图谱、向量分块、doc_status）及 RAG-Anything 多模态状态缓存中删除文档
result = await rag.adelete_by_doc_id("doc-12345")

# 可选：同时删除磁盘上的解析输出/媒体目录以及缓存的 LLM 抽取结果
result = await rag.adelete_by_doc_id(
    "doc-12345",
    delete_media_files=True,
    delete_llm_cache=True,
)
print(result["status"], result["media_files_deleted"])
```

两份文档含有相同正文时，`RAGAnything.adelete_by_doc_id` 会为保留的文档留下共享文本块及其向量，并更新图谱实体和关系的来源文件。如果剩下的文档都只写向量，它们会保留正文和向量，不会继承被删文档的图谱记录。如果来源更新失败，可用同一文档 ID 重试删除。

共享文本块改归另一份文件时，原文件的页码范围会被清空。写入多模态块关联失败时，入库任务会报错。失败记录保存后，即使后续自动重试只处理正文，也会保留这些关联，删除文档时仍可清理相应的多模态块。

只有核心删除明确成功后才清理附属数据；返回值缺失或状态不明时，媒体和完成状态保持原样。
解析输出按文档 ID 和已记录路径匹配，支持单次调用指定的输出目录。仅保存文件名的旧记录
无法可靠定位媒体目录：核心数据仍会删除，无法定位的媒体保留，`media_files_deleted`
返回 `False`。
其他已入库文档仍引用的输出目录也会保留。只有磁盘清理成功时媒体删除标记才为 `True`；
即使核心文档已删除，磁盘清理失败时该标记仍为 `False`。

---

## 🛠️ 示例

*实际应用演示*

<div align="center">
  <img src="https://user-images.githubusercontent.com/74038190/212257455-13e3e01e-d6a6-45dc-bb92-3ab87b12dfc1.gif" width="300">
</div>

`examples/` 目录包含完整的使用示例：

- **`raganything_example.py`**：基于MinerU的端到端文档处理
- **`modalprocessors_example.py`**：直接多模态内容处理
- **`office_document_test.py`**：Office文档解析测试（无需API密钥）
- **`image_format_test.py`**：图像格式解析测试（无需API密钥）
- **`text_format_test.py`**：文本格式解析测试（无需API密钥）

**运行示例：**

```bash
# 端到端处理（包含解析器选择）
python examples/raganything_example.py path/to/document.pdf --api-key YOUR_API_KEY --parser mineru

# 直接模态处理
python examples/modalprocessors_example.py --api-key YOUR_API_KEY

# Office文档解析测试（仅MinerU功能）
python examples/office_document_test.py --file path/to/document.docx

# 图像格式解析测试（仅MinerU功能）
python examples/image_format_test.py --file path/to/image.bmp

# 文本格式解析测试（仅MinerU功能）
python examples/text_format_test.py --file path/to/document.md

# 检查LibreOffice安装
python examples/office_document_test.py --check-libreoffice --file dummy

# 检查PIL/Pillow安装
python examples/image_format_test.py --check-pillow --file dummy

# 检查ReportLab安装
python examples/text_format_test.py --check-reportlab --file dummy
```

> **注意**：API密钥仅在完整RAG处理和LLM集成时需要。解析测试文件（`office_document_test.py`、`image_format_test.py` 和 `text_format_test.py`）仅测试MinerU功能，无需API密钥。

---

## 🔧 配置

*系统优化参数*

### 环境变量

创建 `.env` 文件（参考 `.env.example`）：

```bash
OPENAI_API_KEY=your_openai_api_key
OPENAI_BASE_URL=your_base_url  # 可选
OUTPUT_DIR=./output             # 解析文档的默认输出目录
PARSER=mineru                   # 解析器选择：mineru、docling 或 paddleocr
PARSE_METHOD=auto              # 解析方法：auto, ocr 或 txt
```

**注意：** 为了向后兼容，旧的环境变量名称仍然有效：
- `MINERU_PARSE_METHOD` 已弃用，请使用 `PARSE_METHOD`

### 解析器配置

解析器在创建 `RAGAnything` 时确定：将 `RAGAnythingConfig(parser=...)` 设为 `"mineru"`（默认）、`"docling"` 或 `"paddleocr"`，或使用 `PARSER` 环境变量（命令行工具：`--parser`）。不能在单次 `process_document_complete()` 调用中切换解析器。

RAGAnything 现在支持多种解析器，每种解析器都有其特定的优势：

#### MinerU 解析器
- 支持PDF、图像、Office文档等多种格式
- 强大的OCR和表格提取能力
- 支持GPU加速

#### Docling 解析器
- 专门优化Office文档和HTML文件的解析
- 唯一接受 HTML（.html、.htm、.xhtml）的内置解析器；MinerU 和 PaddleOCR 会拒绝 HTML（见[文档格式](#文档格式)）
- 更好的文档结构保持
- 表格 chunk 将单元格文字渲染为 Markdown 行，并解析关联的标题说明和脚注；`content_list` 保留原始表格数据，保持文档 ID 稳定
- 原生支持多种Office格式

安装 Docling（不包含在 `raganything[all]` 中）：

```bash
pip install docling
```

#### PaddleOCR 解析器
- 对图片和 PDF 执行 OCR，返回与 `content_list` 兼容的文本块
- 直接读取 TXT 和 Markdown 文件，处理 Office 文档时先转换为 PDF

从源码安装时，运行 `pip install -e ".[paddleocr]"` 或 `uv sync --extra paddleocr`，并按 [PaddlePaddle 安装指南](https://www.paddlepaddle.org.cn/install/quick) 选择适合当前平台的 CPU 或 GPU 版本。

### MinerU配置

```bash
# MinerU 3.x使用命令行参数而不是配置文件（暂不支持 MinerU 4.x）
# 查看可用选项：
mineru --help

# 常用配置：
mineru -p input.pdf -o output_dir -m auto    # 自动解析模式
mineru -p input.pdf -o output_dir -m ocr     # OCR重点解析
mineru -p input.pdf -o output_dir -b pipeline --device cuda  # GPU加速
```

你也可以通过RAGAnything参数配置解析：

```python
# 解析器来自 RAGAnythingConfig（或 PARSER），而不是 process_document_complete()
config = RAGAnythingConfig(parser="mineru")  # "mineru"、"docling" 或 "paddleocr"
rag = RAGAnything(config=config, llm_model_func=llm_model_func, embedding_func=embedding_func)

# 基础解析配置
await rag.process_document_complete(
    file_path="document.pdf",
    output_dir="./output/",
    parse_method="auto"           # 或 "ocr", "txt"
)

# 高级解析配置（包含特殊参数）
await rag.process_document_complete(
    file_path="document.pdf",
    output_dir="./output/",
    parse_method="auto",          # 解析方法："auto", "ocr", "txt"

    # MinerU特殊参数 - 支持的所有kwargs：
    lang="ch",                   # 文档语言优化（如："ch", "en", "ja"）
    device="cuda:0",             # 推理设备："cpu", "cuda", "cuda:0", "npu", "mps"
    start_page=0,                # 起始页码（0为基准，适用于PDF）
    end_page=10,                 # 结束页码（0为基准，适用于PDF）
    formula=True,                # 启用公式解析
    table=True,                  # 启用表格解析
    backend="pipeline",          # 解析后端：pipeline|hybrid-auto-engine|hybrid-http-client|vlm-auto-engine|vlm-http-client
    source="huggingface",        # 模型源："huggingface", "modelscope", "local"
    # vlm_url="http://127.0.0.1:3000" # 当backend=vlm-http-client时，需指定服务地址
    include_layout_blocks=False,  # 仅在确有需要时保留 MinerU v2 的页眉、页脚和页码

    # RAGAnything标准参数
    display_stats=True,          # 显示内容统计信息
    split_by_character=None,     # 可选的文本分割字符
    doc_id=None                  # 可选的文档ID
)
```

> **注意**：MinerU 2.0不再使用 `magic-pdf.json` 配置文件。所有设置现在通过命令行参数或函数参数传递。RAG-Anything现在支持多种文档解析器 - 你可以根据需要在MinerU和Docling之间选择。

#### MinerU 3.x Content List v2

当 MinerU 3.x 产出 `*_content_list_v2.json` 或 `content_list_v2.json` 时，RAG-Anything 会优先读取它们，而不是旧的扁平 content list。文件发现遵循确定性优先级：文档专属目录优先于共享根目录；同一 bundle 内 v2 优先于 legacy，同一 schema 内精确文件名优先于 generic 文件名。v2 按页分组的结构会被转换为现有的扁平 `content_list` 契约，同时保留页码、边界框、锚点、标题层级、视觉元数据、标题说明和脚注。算法块会兼容归一为 `type="code", sub_type="algorithm"`。

带有 `img_path` 的图表在入库和多模态查询时使用图像处理器，保留标题说明、脚注和抽取的文字；没有图片的图表继续按普通文本处理。原始解析数据和文档 ID 保持不变。已入库的图表可通过 `force_multimodal_reprocess=True` 重新处理。

默认会排除页眉、页脚、页码、旁注和页脚注，避免重复版面噪声进入语义检索或图谱构建。只有这些信息确实有业务意义时，才开启 `include_layout_blocks=True`：

```python
await rag.process_document_complete(
    file_path="document.pdf",
    include_layout_blocks=True,
)
```

MinerU 将 v2 标记为持续演进的输出 schema。RAG-Anything 会记录并跳过未来的未知块；当 v2 文件损坏、结构无效，或没有生成任何可支持的语义块且存在旧版文件时，会自动回退到 legacy content list。

### 处理要求

不同内容类型需要特定的可选依赖：

- **Office文档** (.doc, .docx, .ppt, .pptx, .xls, .xlsx): 安装并配置 [LibreOffice](https://www.libreoffice.org/download/download/)
- **扩展图像格式** (.bmp, .tiff, .gif, .webp): 使用 `pip install "raganything[image]"` 安装
- **音频** (.mp3, .wav, .flac, .m4a, .ogg): 使用 `pip install "raganything[audio]"` 安装，并设置 `enable_audio_processing=True`（环境变量 `ENABLE_AUDIO_PROCESSING`）；由 faster-whisper 本地转写（`WHISPER_MODEL` 选模型；默认 `base`，中文等非拉丁语音建议 `medium` 及以上并设置 `WHISPER_LANGUAGE=zh`，小模型会写错专有名词），长音频自动切分为有序分块
- **视频** (.mp4, .mov, .webm, .avi, .mkv): 使用 `pip install "raganything[video]"` 安装（另需系统 ffmpeg），并设置 `enable_video_processing=True`（环境变量 `ENABLE_VIDEO_PROCESSING`）；双通道处理：SceneDetect 场景切分 + 关键帧 VLM 描述 + 音轨转写，按时间戳合并。媒体文件可以直接传给 `process_document_complete()` / 文件夹批处理，也可以作为 content list 项插入

> 直接构造 `VideoModalProcessor` 时，`max_windows` 必须是正整数或 `None`。窗口大小估算会同时计入显式音频文字和视觉描述。单个超长片段会保持完整；限制窗口数量时，片段可能被重新分配到更大的窗口。
- **文本文件** (.txt, .md): 使用 `pip install "raganything[text]"` 安装。直接解析，不再经过 PDF/OCR 中转；markdown 中指向本地图片文件（扩展名为图片格式且文件内容确为图片）的引用（`![alt](path)`）会生成图像块，与 PDF 中提取的图片走同一条多模态管线——URL、不存在的文件和其他文件保持为纯文本。被引用的图片无论位于磁盘何处都会发送给配置的视觉模型，因此只摄入图片引用可信的 Markdown
  - 对于 `![图表](fig.png?v=2#preview)` 这样的本地图片引用，解析器先查找完整文件名，再尝试 `fig.png`。文件名本身包含井号时，可以用 `%23` 表示。

> **📋 快速安装**: 使用 `pip install "raganything[all]"` 启用所有格式支持（仅Python依赖 - LibreOffice仍需单独安装，HTML需要Docling：`pip install docling`）

---

### 补充配置

[模型、解析与导入配置](docs/configuration_extensions.md#模型解析与导入配置)介绍了本地、在线和
自定义转写、远程 MinerU、已有解析结果导入、可选跨页表格合并、实例提示词及检索素材引用。
[Ollama 示例](examples/ollama_integration_example.py)支持 `--multimodal`；
CPU 批处理镜像的运行方式见[容器文档](docs/docker_deployment.md#容器使用)。

## 🧪 支持的内容类型

### 文档格式

- **PDF** - 研究论文、报告、演示文稿
- **Office文档** - DOC、DOCX、PPT、PPTX、XLS、XLSX
- **图像** - JPG、PNG、BMP、TIFF（多页扫描件会解析所有页面）、GIF、WebP
- **文本文件** - TXT、MD
- **HTML** - HTML、HTM、XHTML（仅 Docling 解析器：使用 `pip install docling` 安装，并通过 `RAGAnythingConfig(parser="docling")` 或 `PARSER=docling` 选择）。MinerU 和 PaddleOCR 遇到这些文件会直接报错，而不是用 LibreOffice 转成 PDF，因为该转换会请求网页引用的远程 URL 并嵌入其引用的本地文件。HTML 按文件扩展名识别：以 Office 扩展名（如 `.doc`、`.xls`）保存的 HTML 内容仍会交给 LibreOffice 转换。Docling 会把同一页内因行内样式变化而拆开的纯文本拼回原段落，保留单词和空格。公式和分页仍会分隔内容块。

### 多模态元素

- **图像** - 照片、图表、示意图、截图
- **表格** - 数据表、对比图、统计摘要
- **公式** - LaTeX格式的数学公式
- **通用内容** - 通过可扩展处理器支持的自定义内容类型

*格式特定依赖的安装说明请参见[配置](#-配置)部分。*

---

## 📖 引用

*学术参考*

<div align="center">
  <div style="width: 60px; height: 60px; margin: 20px auto; position: relative;">
    <div style="width: 100%; height: 100%; border: 2px solid #00d9ff; border-radius: 50%; position: relative;">
      <div style="position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%); font-size: 24px; color: #00d9ff;">📖</div>
    </div>
    <div style="position: absolute; bottom: -5px; left: 50%; transform: translateX(-50%); width: 20px; height: 20px; background: white; border-right: 2px solid #00d9ff; border-bottom: 2px solid #00d9ff; transform: rotate(45deg);"></div>
  </div>
</div>

```bibtex
@misc{guo2025raganythingallinoneragframework,
      title={RAG-Anything: All-in-One RAG Framework},
      author={Zirui Guo and Xubin Ren and Lingrui Xu and Jiahao Zhang and Chao Huang},
      year={2025},
      eprint={2510.12323},
      archivePrefix={arXiv},
      primaryClass={cs.AI},
      url={https://arxiv.org/abs/2510.12323},
}
```

---

## 🔗 相关项目

*生态系统与扩展*

<div align="center">
  <table>
    <tr>
      <td align="center">
        <a href="https://github.com/HKUDS/LightRAG">
          <div style="width: 100px; height: 100px; background: linear-gradient(135deg, rgba(0, 217, 255, 0.1) 0%, rgba(0, 217, 255, 0.05) 100%); border-radius: 15px; border: 1px solid rgba(0, 217, 255, 0.2); display: flex; align-items: center; justify-content: center; margin-bottom: 10px;">
            <span style="font-size: 32px;">⚡</span>
          </div>
          <b>LightRAG</b><br>
          <sub>简单快速的RAG系统</sub>
        </a>
      </td>
      <td align="center">
        <a href="https://github.com/HKUDS/VideoRAG">
          <div style="width: 100px; height: 100px; background: linear-gradient(135deg, rgba(0, 217, 255, 0.1) 0%, rgba(0, 217, 255, 0.05) 100%); border-radius: 15px; border: 1px solid rgba(0, 217, 255, 0.2); display: flex; align-items: center; justify-content: center; margin-bottom: 10px;">
            <span style="font-size: 32px;">🎥</span>
          </div>
          <b>VideoRAG</b><br>
          <sub>超长上下文视频RAG系统</sub>
        </a>
      </td>
      <td align="center">
        <a href="https://github.com/HKUDS/MiniRAG">
          <div style="width: 100px; height: 100px; background: linear-gradient(135deg, rgba(0, 217, 255, 0.1) 0%, rgba(0, 217, 255, 0.05) 100%); border-radius: 15px; border: 1px solid rgba(0, 217, 255, 0.2); display: flex; align-items: center; justify-content: center; margin-bottom: 10px;">
            <span style="font-size: 32px;">✨</span>
          </div>
          <b>MiniRAG</b><br>
          <sub>极简RAG系统</sub>
        </a>
      </td>
    </tr>
  </table>
</div>

---

## 🤝 贡献者

*加入创新*

<div align="center">
  感谢所有贡献者！
</div>

<div align="center">
  <a href="https://github.com/HKUDS/RAG-Anything/graphs/contributors">
    <img src="https://contrib.rocks/image?repo=HKUDS/RAG-Anything" style="border-radius: 15px; box-shadow: 0 0 20px rgba(0, 217, 255, 0.3);" />
  </a>
</div>

---

<div align="center" style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); border-radius: 15px; padding: 30px; margin: 30px 0;">
  <div>
    <img src="https://user-images.githubusercontent.com/74038190/212284100-561aa473-3905-4a80-b561-0d28506553ee.gif" width="500">
  </div>
  <div style="margin-top: 20px;">
    <a href="https://github.com/HKUDS/RAG-Anything" style="text-decoration: none;">
      <img src="https://img.shields.io/badge/⭐%20在GitHub上为我们点星-1a1a2e?style=for-the-badge&logo=github&logoColor=white">
    </a>
    <a href="https://github.com/HKUDS/RAG-Anything/issues" style="text-decoration: none;">
      <img src="https://img.shields.io/badge/🐛%20报告问题-ff6b6b?style=for-the-badge&logo=github&logoColor=white">
    </a>
    <a href="https://github.com/HKUDS/RAG-Anything/discussions" style="text-decoration: none;">
      <img src="https://img.shields.io/badge/💬%20讨论交流-4ecdc4?style=for-the-badge&logo=github&logoColor=white">
    </a>
  </div>
</div>

<div align="center">
  <div style="width: 100%; max-width: 600px; margin: 20px auto; padding: 20px; background: linear-gradient(135deg, rgba(0, 217, 255, 0.1) 0%, rgba(0, 217, 255, 0.05) 100%); border-radius: 15px; border: 1px solid rgba(0, 217, 255, 0.2);">
    <div style="display: flex; justify-content: center; align-items: center; gap: 15px;">
      <span style="font-size: 24px;">⭐</span>
      <span style="color: #00d9ff; font-size: 18px;">感谢您访问RAG-Anything!</span>
      <span style="font-size: 24px;">⭐</span>
    </div>
    <div style="margin-top: 10px; color: #00d9ff; font-size: 16px;">构建多模态AI的未来</div>
  </div>
</div>

<div align="center">
  <img src="https://readme-typing-svg.herokuapp.com?font=Orbitron&size=20&duration=3000&pause=1000&color=00D9FF&center=true&vCenter=true&width=600&lines=感谢您访问RAG-Anything!;构建多模态AI的未来;如果觉得有用请点星⭐!" alt="Closing Animation" />
</div>

<style>
@keyframes pulse {
  0% { transform: scale(1); }
  50% { transform: scale(1.05); }
  100% { transform: scale(1); }
}

@keyframes glow {
  0% { box-shadow: 0 0 5px rgba(0, 217, 255, 0.5); }
  50% { box-shadow: 0 0 20px rgba(0, 217, 255, 0.8); }
  100% { box-shadow: 0 0 5px rgba(0, 217, 255, 0.5); }
}
</style>
