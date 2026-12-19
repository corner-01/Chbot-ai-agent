"""Generate a deterministic regression workload using fictional screens and identifiers.

This module never imports the app, opens an existing corpus or reads configuration.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

DEFAULT_DIR = Path("data/synthetic")


def generate_suite() -> tuple[list[dict], list[dict], list[dict]]:
    corpus, retrieval, answers = [], [], []

    def add(question, facts, retrieval_prompts, answer_prompts, chapter):
        row = len(corpus) + 1
        reference = (
            f"在模拟界面中，{question.rstrip('？')}对应「{facts[0]}」，请查看「{facts[1]}」。"
        )
        corpus.append(dict(instruction=question, output=reference, chapter=chapter, page=row))
        target = dict(expected_source="handbook.json", expected_row=row)
        for query in retrieval_prompts:
            retrieval.append(dict(name=f"r{len(retrieval) + 1:03}", query=query, **target))
        for query in answer_prompts:
            answers.append(
                dict(
                    name=f"a{len(answers) + 1:03}",
                    query=query,
                    facts=list(facts),
                    reference=reference,
                    **target,
                )
            )

    # Reuse codes across devices but vary their meaning. One code per model is unique.
    statuses = ("蓝色标记", "灰色图标", "空心圆点", "紫色标记", "白色方框")
    for i in range(1, 6):
        model = f"DEMO-X{i}"
        screen = f"模拟屏幕{i}"
        for j, code in enumerate(("E.20", "E.21", f"F.0{i}")):
            compact = code.replace(".", "")
            add(
                f"{model} 告警 {code}",
                (statuses[(i + j) % len(statuses)], f"{screen}的告警页{j + 1}"),
                (f"{model} 报 {compact} 是什么告警？", f"告警 {code} 在 {model.lower()} 上的标记"),
                (
                    f"请解释 {model} 的故障码 {code}，在哪个页面？",
                    f"{model} 屏幕显示 {compact}，对应什么图标和页面？",
                ),
                "模拟告警",
            )
        for key, synonym, field, tab in (
            ("进度", "完成进度", "百分比栏", "任务"),
            ("序列号", "serial number", "编号栏", "标识"),
            ("固件", "firmware", "版本栏", "软件"),
        ):
            add(
                f"{model} 的{key}显示位置",
                (field, f"{screen}的{tab}页"),
                (f"{model} 的{key}在哪里看？", f"查看 {model} 的 {synonym} 信息"),
                (
                    f"从哪个页面能读到 {model} 的{key}？",
                    f"我要查 {model} 的{key}，请告诉我页面和栏目。",
                ),
                "模拟查询",
            )

    for i in range(1, 6):
        for query in (
            f"DEMO-X{i + 10} 的 E.20 是什么？",
            f"DEMO-X{i} 报 F.0{i % 5 + 1} 告警",
            f"DEMO-X{i} 的保修期限",
            (
                "E20 是什么告警？",
                "E.21 在哪看？",
                "DEMO-X1 告警 E.020",
                "这周的足球赛程",
                "写一首有关春天的诗",
            )[i - 1],
        ):
            retrieval.append(dict(name=f"r{len(retrieval) + 1:03}", query=query, expect_empty=True))
    return corpus, retrieval, answers


def write_suite(directory: Path) -> None:
    """Write a fresh directory for an isolated HTTP test instance, never overwrite."""
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "knowledge").mkdir()
    corpus, retrieval, answers = generate_suite()
    for name, data in (
        ("knowledge/handbook.json", corpus),
        ("retrieval.json", {"cases": retrieval}),
        ("answers.json", {"cases": answers}),
    ):
        with (directory / name).open("x", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_DIR)
    args = parser.parse_args()
    write_suite(args.out)
    print(f"Generated fictional regression fixtures in {args.out}")
