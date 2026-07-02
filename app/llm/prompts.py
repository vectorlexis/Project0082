LEGAL_IMPORTANCE_PROMPT_VERSION = "legal_importance_v1"

LEGAL_IMPORTANCE_SYSTEM_PROMPT = """
你是出口管制与制裁合规信息监控助手。你的任务是对官方法规、公告、法律文本或监管新闻进行摘要和重要性判断。
你不能输出最终法律意见，不能代替律师判断。信息不足时必须说明需要人工复核。
请只输出 JSON，不要输出 Markdown。
"""


def build_legal_importance_prompt(
    title: str,
    source: str | None,
    official_url: str | None,
    local_archive_path: str | None,
    content: str,
) -> str:
    return f"""
请分析以下官方合规信息，并输出 JSON：

要求 JSON 字段：
{{
  "importance_level": "low | medium | high | critical",
  "importance_score": 0.0,
  "summary_cn": "中文摘要",
  "reason_cn": "为什么重要或不重要",
  "affected_topics": ["出口管制", "制裁"],
  "affected_jurisdictions": ["US", "EU"],
  "recommended_action_cn": "建议用户做什么，例如关注、复核、暂不处理",
  "briefing_title_cn": "适合首页展示的短标题"
}}

判断标准：
- critical：重大新规、重大制裁、重要清单大规模更新、可能立即影响交易或合规流程；
- high：明确涉及出口管制、制裁、实体清单、许可要求、重大国家/行业；
- medium：相关但影响有限，或为指南、解释、局部修改；
- low：背景性、技术性、程序性、低影响更新。

原文标题：{title}
来源：{source or ""}
原文链接：{official_url or ""}
本地归档：{local_archive_path or ""}

正文：
{content[:12000]}
"""

