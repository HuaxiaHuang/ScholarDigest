"""
图表提取节点 — 从 PDF 原文中提取图表
输出结构: output/<标题>/Figure/Figure 1.png, Figure 2.png, ...
纯 Python 操作，无 LLM 调用
"""
import os
import shutil
from config import settings
from tools.file_utils import sanitize_filename
from tools.pdf_utils import extract_figures_from_pdf, extract_figure_by_page


async def extract_figures(state: dict) -> dict:
    """
    从 PDF 提取图表。输出到 output/<标题>/Figure/ 并以 Figure N 命名。
    """
    if not state.get("assess_passed"):
        return {**state, "figures": [], "figure_paths": []}

    paper = state.get("current_paper", {})
    pdf_path = paper.get("pdf_path")
    md_content = state.get("md_content", "")

    if not pdf_path or not os.path.exists(pdf_path):
        print(f"  [图表] PDF 不存在，跳过图表提取")
        return {**state, "figures": [], "figure_paths": []}

    print(f"  [图表提取] 从 PDF 提取图表...")

    # 输出: output/<标题>/Figure/
    title = state.get("title", "") or paper.get("stem", "unknown")
    paper_dir_name = sanitize_filename(title[:80])
    paper_dir = os.path.join(str(settings.OUTPUT_DIR), paper_dir_name)
    fig_dir = os.path.join(paper_dir, "Figure")
    os.makedirs(fig_dir, exist_ok=True)

    figures = []
    try:
        figures = extract_figures_from_pdf(
            pdf_path=pdf_path,
            md_content=md_content,
            output_dir=fig_dir,
            max_figures=settings.FIGURE_MAX_COUNT,
        )

        # 重命名为 Figure 1.png, Figure 2.png, ...
        renamed = []
        for i, fig in enumerate(figures, 1):
            old_path = fig.get("image_path", "")
            if old_path and os.path.exists(old_path):
                ext = os.path.splitext(old_path)[1] or ".png"
                new_name = f"Figure {i}{ext}"
                new_path = os.path.join(fig_dir, new_name)
                if old_path != new_path:
                    shutil.move(old_path, new_path)
                renamed.append({
                    **fig,
                    "image_path": new_path,
                    "fig_id": f"Figure {i}",
                    "figure_number": i,
                })
            else:
                renamed.append({**fig, "figure_number": i})
        figures = renamed

        # 如果嵌入图片太少，尝试渲染整页
        if len(figures) < 2:
            print(f"  [图表] 嵌入图片不足，尝试页面渲染...")
            for page_num in [1, 2, 3]:
                try:
                    page_img = extract_figure_by_page(pdf_path, page_num, fig_dir)
                    if page_img:
                        # 重命名页面渲染图
                        n = len(figures) + 1
                        ext = os.path.splitext(page_img)[1] or ".png"
                        new_name = f"Figure {n}{ext}"
                        new_path = os.path.join(fig_dir, new_name)
                        if page_img != new_path:
                            shutil.move(page_img, new_path)
                        figures.append({
                            "fig_id": f"Figure {n}",
                            "image_path": new_path,
                            "caption": f"论文第{page_num}页",
                            "page": page_num,
                            "is_page_render": True,
                            "figure_number": n,
                        })
                except Exception as e:
                    print(f"  [图表] 第{page_num}页渲染失败: {e}")
    except Exception as e:
        print(f"  [图表] PDF 提取异常: {e}，跳过图表，继续处理")

    print(f"  [图表完成] 共提取 {len(figures)} 张图表 → {fig_dir}")

    return {
        **state,
        "figures": figures,
        "figure_paths": [f["image_path"] for f in figures],
        "_paper_dir": paper_dir,
    }
