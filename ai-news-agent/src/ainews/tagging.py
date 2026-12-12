"""Rule-based tagging: regions, companies, topics, tone, importance score.

Deliberately simple, transparent and free. Tune the dictionaries below as the news evolves.
An LLM-based tagger can replace `tag_article` later without touching the rest of the pipeline.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .config import SourceConfig

REGION_CODES = {"global", "us", "eu", "uk", "cn", "in", "jp", "kr", "me"}

COMPANIES: dict[str, list[str]] = {
    "OpenAI": [r"openai", r"chatgpt", r"\bgpt-?\d", r"\bsora\b"],
    "Anthropic": [r"anthropic", r"\bclaude\b"],
    "Google": [r"\bgoogle\b", r"deepmind", r"\bgemini\b", r"alphabet"],
    # "(?-i:...)" = case-sensitive: the company "Meta", not the word "meta".
    "Meta": [r"(?-i:\bMeta\b)", r"\bmeta (ai|platforms)\b", r"\bllama\b(?![.\-_]cpp)"],  # llama.cpp = a runtime, not Meta
    "Microsoft": [r"microsoft", r"copilot", r"azure"],
    "NVIDIA": [r"nvidia", r"\bcuda\b"],
    "Amazon": [r"\bamazon\b", r"\baws\b", r"bedrock"],
    "Apple": [r"apple intelligence", r"\bapple\b"],
    "xAI": [r"\bxai\b", r"\bgrok\b"],
    "Mistral": [r"mistral"],
    "DeepSeek": [r"deepseek"],
    "Alibaba": [r"alibaba", r"\bqwen\b"],
    "Baidu": [r"baidu", r"\bernie\b"],
    "Tencent": [r"tencent", r"hunyuan"],
    "ByteDance": [r"bytedance", r"doubao"],
    "Huawei": [r"huawei", r"\bascend \d{3}", r"(?-i:\bAscend\b) (ai|chips?|npus?)"],
    "Samsung": [r"samsung"],
    "Hugging Face": [r"hugging ?face"],
    "Moonshot": [r"moonshot", r"\bkimi\b"],
    "Zhipu": [r"zhipu", r"\bglm-?\d"],
    "Reliance": [r"reliance (jio|industries)"],
    "Sarvam": [r"sarvam"],
}

REGION_KEYWORDS: dict[str, list[str]] = {
    "us": [r"white house", r"congress", r"\bnist\b", r"u\.s\.", r"silicon valley", r"\bfcc\b", r"\bftc\b"],
    "eu": [r"european union", r"\beu\b", r"\bai act\b", r"brussels", r"european commission", r"\bai office\b"],
    "uk": [r"\buk\b", r"britain", r"british", r"ai security institute", r"ai safety institute", r"\blondon\b"],
    # Place names plus a few home-market companies, so "Samsung unveils..." counts as Korea news.
    "cn": [r"\bchina\b", r"chinese", r"beijing", r"shanghai", r"shenzhen", r"hangzhou", r"hong kong",
           r"alibaba", r"baidu", r"tencent", r"deepseek", r"huawei", r"bytedance", r"zhipu"],
    "in": [r"\bindia\b", r"indian", r"bengaluru", r"bangalore", r"hyderabad", r"meity", r"indiaai",
           r"mumbai", r"\bdelhi\b", r"chennai", r"\bpune\b", r"infosys", r"\bwipro\b", r"(?-i:\bTCS\b)"],
    "jp": [r"\bjapan\b", r"japanese", r"tokyo", r"osaka", r"softbank", r"rakuten", r"fujitsu", r"sakana ai",
           r"(?-i:\bNTT\b)"],
    "kr": [r"\bkorea\b", r"korean", r"seoul", r"samsung", r"sk hynix", r"\bnaver\b", r"kakao", r"upstage"],
    "me": [r"\buae\b", r"saudi", r"abu dhabi", r"\bg42\b", r"\bhumain\b", r"\bqatar\b", r"dubai", r"riyadh",
           r"\bdoha\b", r"bahrain", r"\boman\b", r"\begypt", r"middle east", r"(?-i:\bMENA\b)", r"mbzuai",
           r"aramco"],
}

TOPICS: dict[str, str] = {
    "policy": r"regulat|\blaw\b|(?-i:\bAct\b)|\bai act\b|\bbills?\b(?! gates)|\bban(s|ned)?\b|policy|government|executive order|lawsuit|copyright|compliance|legislat|tariff|export control|guidelines?|consultation|seeks views|watchdog|parliament|senate|congress|\bcourt\b|ministry|(?-i:\b(MHRA|TRAI|FTC|SEC|MeitY|CAC|EU Commission)\b)",
    "research": r"\bpaper\b|arxiv|\bstudy\b|researchers|benchmark|dataset|state-of-the-art",
    "models": r"\bmodel\b|\bllm\b|open-source|open weights|\brelease[sd]?\b|foundation model|fine-tun",
    "chips": r"\bgpu\b|\bchips?\b|semiconductor|data cent(er|re)|\btpu\b|\bhbm\b",
    "funding": r"\braises?\b|funding|series [a-e]\b|valuation|acquir|acquisition|\bipo\b|billion|investment|\$\d+(\.\d+)?\s?(b|bn|m|mn)\b",
    "safety": r"\bsafety\b|alignment|jailbreak|misuse|deepfake|\bbias\b|red[- ]team",
    "agents": r"\bagents?\b|agentic|\bmcp\b|computer use",
    "products": r"\bapp\b|feature|assistant|copilot|launch(es|ed)?|rollout|available|\bbrings\b|integrat|plugs into",
}

AI_FILTER = re.compile(
    r"\b(ai|a\.i\.|artificial intelligence|machine learning|deep learning|llms?|neural|gpt-?\d*|chatbots?|"
    r"generative|genai|openai|anthropic|deepmind|gemini|claude|llama|nvidia|agentic|copilot|diffusion|"
    r"transformer|foundation model)\b",
    re.I,
)

# (pattern on title, points). Transparent, easily tuned.
BOOSTS: list[tuple[re.Pattern, float]] = [
    (re.compile(p, re.I), pts)
    for p, pts in [
        (r"\b(launch(es|ed)?|releases?d?|unveil(s|ed)?|announces?|introduc(es|ing)|debuts?)\b", 1.0),
        (r"\bbillion\b|\$\d+(\.\d+)?\s?b\b", 1.5),
        (r"\b(ban(s|ned)?|law|regulat\w+|executive order|bill(?! gates)|fine[sd]?|sues?|lawsuit|probe)\b"
         r"|(?-i:\bAct\b)|\bai act\b", 1.0),
        (r"\b(open[- ]source|open weights)\b", 0.5),
        (r"\b(breakthrough|state-of-the-art|record|first)\b", 0.5),
        (r"\b(outage|breach|leak|layoffs?)\b", 0.5),
        # penalties for evergreen/clickbait content
        (r"\b(how to|best|top \d+|review|guide|tips|vs\.?)\b", -1.0),
    ]
]
KIND_BONUS = {"policy": 1.0, "company": 0.5, "research": 0.0, "news": 0.0}

_POS = re.compile(r"\b(launch\w*|unveil\w*|breakthrough|record|improv\w+|wins?|boosts?|partnership|open-source|releases?d?|growth)\b", re.I)
_NEG = re.compile(r"\b(bans?|lawsuit|sues?|fines?d?|breach|leaks?|outage|layoffs?|crackdown|risks?|threats?|fraud|deepfakes?|probe|investigation|fails?|cuts?)\b", re.I)

_COMPANY_RE = {k: [re.compile(p, re.I) for p in v] for k, v in COMPANIES.items()}
_REGION_RE = {k: [re.compile(p, re.I) for p in v] for k, v in REGION_KEYWORDS.items()}
_TOPIC_RE = {k: re.compile(p, re.I) for k, p in TOPICS.items()}


@dataclass
class Tags:
    regions: list
    companies: list
    topics: list
    tone: str
    score: float


def looks_like_ai(text: str) -> bool:
    return bool(AI_FILTER.search(text))


def match_company(name: str) -> str | None:
    low = name.strip().lower()
    for canonical in COMPANIES:
        if canonical.lower() == low:
            return canonical
    return None


def tag_article(title: str, text: str, source: SourceConfig) -> Tags:
    head = f"{title}. {text[:800]}"

    companies = list(source.companies)
    for name, pats in _COMPANY_RE.items():
        if name not in companies and any(p.search(head) for p in pats):
            companies.append(name)

    regions = [source.region]
    for code, pats in _REGION_RE.items():
        if code not in regions and any(p.search(head) for p in pats):
            regions.append(code)

    # A topic needs to be in the headline, or mentioned at least twice in the text: one passing word
    # deep in a story ("government", "available") made too many false hashtags.
    body = text[:800]
    topics = [t for t, rx in _TOPIC_RE.items() if rx.search(title) or len(rx.findall(body)) >= 2]
    if source.kind in ("policy", "research") and source.kind not in topics:
        topics.insert(0, source.kind)

    pos, neg = len(_POS.findall(head)), len(_NEG.findall(head))
    tone = "positive" if pos > neg else "negative" if neg > pos else "neutral"

    score = 2.0 * source.weight + KIND_BONUS.get(source.kind, 0.0)
    for rx, pts in BOOSTS:
        if rx.search(title):
            score += pts
    score += min(1.0, 0.35 * len(companies))
    return Tags(regions=regions, companies=companies, topics=topics[:4], tone=tone, score=max(0.0, round(score, 2)))
