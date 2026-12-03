import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from calib.anonymize import kanon_check, KanonError, industry_category_of
from tests.fixtures import BALANCED_COMBOS, K3_COMBOS, make_rows


def _prepared(rows):
    out = []
    for r in rows:
        out.append(dict(
            site_code=r['site_code'], industry_code=r['industry_code'],
            stage=r['stage'], membership_level=r['membership_level'],
        ))
    return out


def test_ac2_k3_generalized_to_k5():
    recs = _prepared(make_rows(K3_COMBOS, per=3))  # 构造 k=3 的输入
    assert len(recs) == 12
    result = kanon_check(recs, k=5)
    print('K3 input -> tier=%d generalization_events=%d min_bucket=%d classes=%d'
          % (result.tier, result.generalization_events, result.min_bucket, len(result.class_counts)))
    assert all(v >= 5 for v in result.class_counts.values()), result.class_counts
    assert result.min_bucket >= 5
    assert result.generalization_events > 0  # 确实发生了泛化
    assert result.tier >= 1


def test_ac2_balanced_needs_no_generalization():
    recs = _prepared(make_rows(BALANCED_COMBOS, per=5))
    result = kanon_check(recs, k=5)
    print('balanced -> tier=%d events=%d min_bucket=%d' % (result.tier, result.generalization_events, result.min_bucket))
    assert result.tier == 0
    assert result.generalization_events == 0
    assert result.min_bucket >= 5


def test_ac2_industry_category_mapping():
    assert industry_category_of('A.01') == 'A'
    assert industry_category_of('B-02') == 'B'
    assert industry_category_of('C') == 'C'


def test_ac2_reverse_control_unreachable_raises():
    # 四个不同门类各 1 条、同一 site/stage/level：tier2 后每个组合仍为 1 < 5
    recs = [
        dict(site_code='S01', industry_code='A.01', stage='S1', membership_level='L1'),
        dict(site_code='S01', industry_code='B.01', stage='S1', membership_level='L1'),
        dict(site_code='S01', industry_code='C.01', stage='S1', membership_level='L1'),
        dict(site_code='S01', industry_code='D.01', stage='S1', membership_level='L1'),
    ]
    with pytest.raises(KanonError) as ei:
        kanon_check(recs, k=5)
    print('reverse control raised: ' + str(ei.value))
    assert 'k' in str(ei.value)
