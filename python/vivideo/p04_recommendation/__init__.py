"""P04 推荐处理包：条件三态与硬校验、候选组织（<=20）、输出校验（<=3）、证据冻结与晚到补位发布。"""
from .conditions import Condition, NeedPatch, commit_need, matches, merge_need
from .publisher import publish_ready_recommendations
from .service import RecommendationService, result_limit

__all__ = [
    'Condition',
    'NeedPatch',
    'RecommendationService',
    'commit_need',
    'matches',
    'merge_need',
    'publish_ready_recommendations',
    'result_limit',
]
