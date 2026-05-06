"""
PDF 图片提取工具
使用 PyMuPDF 从 PDF 原始论文中提取图表
"""
import os
import re
import fitz  # PyMuPDF
from pathlib import Path
from config import settings


def extract_figures_from_pdf(
    pdf_path: str,
    md_content: str,
    output_dir: str,
    max_figures: int = None,
) -> list[dict]:
    """
    从 PDF 中提取图片并匹配 MD 中的图注。

    返回: [{"fig_id": "Fig.1", "image_path": "...", "caption": "...", "page": 3}, ...]
    """
    if max_figures is None:
        max_figures = settings.FIGURE_MAX_COUNT

    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        return []

    os.makedirs(output_dir, exist_ok=True)
    paper_id = pdf_path.stem[:8]

    # 1. 解析 MD 中的图注
    figure_captions = _parse_figure_captions(md_content)

    # 2. 从 PDF 提取图片
    extracted = []
    doc = fitz.open(str(pdf_path))

    for page_num in range(len(doc)):
        if len(extracted) >= max_figures:
            break
        page = doc[page_num]
        images = page.get_images(full=True)

        for img_idx, img_info in enumerate(images):
            if len(extracted) >= max_figures:
                break

            xref = img_info[0]
            base_image = doc.extract_image(xref)
            image_bytes = base_image["image"]
            image_ext = base_image["ext"]

            # 跳过太小的图（可能是图标、logo等）
            if base_image["width"] < 200 or base_image["height"] < 200:
                continue

            img_filename = f"{paper_id}_p{page_num+1}_img{img_idx+1}.{image_ext}"
            img_path = os.path.join(output_dir, img_filename)

            with open(img_path, "wb") as f:
                f.write(image_bytes)

            # 尝试匹配图注
            caption = _match_caption(page_num + 1, figure_captions)
            # --- 补丁：防报错 + 智能前缀推断 ---
            # 1. 防止 caption 为 None
            safe_caption = caption if caption is not None else {}
            
            # 2. 默认前缀
            prefix = "Fig." 
            
            # 3. 如果前面已经成功提取过图注，就“抄”前面图注的格式
            if len(extracted) > 0:
                first_fig_id = extracted[0].get("fig_id", "")
                if first_fig_id.lower().startswith("figure"):
                    prefix = "Figure "
                elif first_fig_id.lower().startswith("scheme"):
                    prefix = "Scheme "

            # 4. 组装结果
            extracted.append({
                "fig_id": safe_caption.get("fig_id", f"{prefix}{len(extracted)+1}"),
                "image_path": img_path,
                "caption": safe_caption.get("text", ""),
                "page": page_num + 1,
            })

    doc.close()
    return extracted


def _parse_figure_captions(md_content: str) -> list[dict]:
    """从 MD 文本中解析图注"""
    captions = []

    # 匹配模式: "Fig. 1." / "Figure 1." / "Fig.1." 开头的段落
    fig_pattern = re.compile(
        r'(?:^|\n)\s*(?:Fig(?:ure)?\.?\s*(\d+[A-Za-z]?)|'
        r'Fig\.?\s*S(\d+[A-Za-z]?))\s*[\.\s:：](.+?)(?=\n\n|\n(?:Fig|Figure|Table|Supp|$))',
        re.IGNORECASE | re.DOTALL
    )

    for match in fig_pattern.finditer(md_content):
        fig_num = match.group(1) or f"S{match.group(2)}"
        caption_text = match.group(3).strip()
        # 清理caption中的多余空白
        caption_text = re.sub(r'\s+', ' ', caption_text)[:300]
        captions.append({
            "fig_id": f"Fig.{fig_num}",
            "text": caption_text,
        })

    # 也检测 HTML 注释中的中文图表描述
    html_comment_pattern = re.compile(
        r'<!--\s*(?:摘要|类别|描述|分析)[：:](.*?)-->',
        re.DOTALL
    )
    for i, match in enumerate(html_comment_pattern.finditer(md_content)):
        if i < len(captions):
            cn_desc = match.group(1).strip()[:200]
            if cn_desc:
                captions[i]["cn_description"] = cn_desc

    return captions


def _match_caption(page_num: int, captions: list[dict]) -> dict | None:
    """根据页码和图片顺序匹配图注"""
    # 简单策略：按顺序匹配（假设PDF中图片顺序与MD中图注顺序一致）
    # 更精确的匹配可以基于 PyMuPDF 提取的页面文本
    for cap in captions:
        # 检查是否已被匹配
        if not cap.get("matched"):
            cap["matched"] = True
            return cap
    return None


def extract_figure_by_page(pdf_path: str, page_num: int, output_dir: str) -> str | None:
    """将指定PDF页面渲染为高清图片（用于矢量图/复杂排版）"""
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        return None

    doc = fitz.open(str(pdf_path))
    if page_num < 1 or page_num > len(doc):
        doc.close()
        return None

    page = doc[page_num - 1]
    # 300 DPI 渲染
    mat = fitz.Matrix(2.0, 2.0)
    pix = page.get_pixmap(matrix=mat)
    img_path = os.path.join(output_dir, f"page_{page_num}.png")
    pix.save(img_path)
    doc.close()
    return img_path
