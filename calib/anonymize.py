# calib.anonymize: HMAC-SHA256 假名化 + k 匿名泛化。
from __future__ import annotations
import hashlib
import hmac
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Tuple

KEY_FIELDS = ('site_code', 'industry_code', 'stage', 'membership_level')
OTHER_LEVEL = '其他'


class KanonError(RuntimeError):
    '''无法在允许的泛化层级内把全部组合提升到 k>=k 阈值时抛出。'''
    pass


def pseudonymize(company_id: str, salt: bytes) -> str:
    '''用 HMAC-SHA256 把原始企业 id 转成不可逆的 company_pid。盐只取内存值。'''
    if not company_id:
        raise ValueError('company_id 不能为空')
    digest = hmac.new(salt, str(company_id).encode('utf-8'), hashlib.sha256).hexdigest()
    return 'pid_' + digest


def industry_category_of(code: str) -> str:
    '''把细分行业码泛化到门类：取码的首段（例如 A.01 / A.02 -> A）。'''
    if not code:
        return code
    head = code.split('.')[0].split('-')[0].strip()
    return head if head else code


def _class_counts(records: Iterable[dict], key_fields: Tuple[str, ...]) -> Dict[tuple, int]:
    counts: Dict[tuple, int] = {}
    for rec in records:
        key = tuple(rec[f] for f in key_fields)
        counts[key] = counts.get(key, 0) + 1
    return counts


def _min_k(counts: Dict[tuple, int]) -> int:
    return min(counts.values()) if counts else 0


@dataclass
class KanonResult:
    records: List[dict]
    tier: int
    generalization_events: int
    class_counts: Dict[tuple, int]
    min_bucket: int
    threshold: int
    detail: dict = field(default_factory=dict)


def kanon_check(records: List[dict], k: int = 5) -> KanonResult:
    '''对 (site_code, industry_code, stage, membership_level) 四字段组合做 k 匿名检查。

    分等级做全局重编码（global recoding，保证变换只依赖记录自身属性）：
      tier 0：不泛化，key=(site_code, industry_code, stage, membership_level)
      tier 1：行业码泛化到门类 industry_code -> industry_category
      tier 2：tier1 之上再把 membership_level 合并为「其他」
    取满足全部组合 k>=threshold 的最低等级；若 tier2 仍不满足则抛 KanonError。
    '''
    if k < 2:
        raise ValueError('k 阈值必须 >= 2')
    if not records:
        return KanonResult(records=[], tier=0, generalization_events=0, class_counts={}, min_bucket=0, threshold=k)

    for tier in (0, 1, 2):
        transformed = []
        for rec in records:
            out = dict(rec)
            if tier >= 1:
                out['industry_category'] = industry_category_of(rec.get('industry_code', ''))
                out['industry_code'] = out['industry_category']
            if tier >= 2:
                out['membership_level'] = OTHER_LEVEL
            transformed.append(out)
        counts = _class_counts(transformed, KEY_FIELDS)
        min_bucket = _min_k(counts)
        if min_bucket >= k:
            events = _generalization_events(records, transformed, tier)
            return KanonResult(
                records=transformed,
                tier=tier,
                generalization_events=events,
                class_counts=counts,
                min_bucket=min_bucket,
                threshold=k,
                detail={
                    'industry_generalized': sum(1 for r in records if str(r.get('industry_code','')) != str(industry_category_of(r.get('industry_code','')))),
                    'membership_merged': (sum(1 for r in records if r.get('membership_level') != OTHER_LEVEL) if tier >= 2 else 0),
                    'classes': len(counts),
                },
            )
    worst = _min_k(_class_counts([dict(r, industry_code=industry_category_of(r.get('industry_code','')), membership_level=OTHER_LEVEL) for r in records], KEY_FIELDS))
    raise KanonError(
        'k 匿名无法达标：tier2 后最小组合仍为 ' + str(worst) + ' < k=' + str(k)
        + '（可合并的识别维度已用尽，需扩大取样或调整准识别字段）'
    )


def _generalization_events(original: List[dict], transformed: List[dict], tier: int) -> int:
    '''统计实际发生泛化的记录数（行业泛化 + 等级合并）。'''
    events = 0
    for orig, out in zip(original, transformed):
        if tier >= 1 and str(orig.get('industry_code','')) != str(out.get('industry_code','')):
            events += 1
        if tier >= 2 and str(orig.get('membership_level','')) != str(out.get('membership_level','')):
            events += 1
    return events
