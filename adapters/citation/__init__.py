"""DOI 存在性校验（b-425）：core 声明能力，网络实现放这里。"""

from .doi import HttpDoiChecker, check_doi

__all__ = ["HttpDoiChecker", "check_doi"]
