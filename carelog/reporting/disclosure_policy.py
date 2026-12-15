"""Trusted, restrictive server-side disclosure policy."""

from dataclasses import dataclass

from carelog.reporting.metrics import METRIC_REGISTRY
from carelog.reporting.privacy import AGGREGATED_BUSINESS, CONFIDENTIAL_BUSINESS


PURPOSES = ("business_summary", "operational_planning")


@dataclass(frozen=True)
class DisclosurePolicy:
    version: str = "1"
    allowed_purposes: tuple[str, ...] = ()
    allowed_metrics: tuple[str, ...] = ()
    allowed_classifications: tuple[str, ...] = ()
    minimum_group_size: int = 5
    minimum_period_days: int = 7
    temporal_precision: str = "period_type"
    max_metrics: int = 1
    max_comparisons: int = 0
    max_history: int = 0
    max_payload_bytes: int = 4096
    decimal_places: int = 2
    external_enabled: bool = False

    def __post_init__(self):
        if type(self.version) is not str or not self.version or len(self.version) > 32:
            raise ValueError("Invalid disclosure policy version")
        for character in self.version:
            if not character.isascii() or not (character.isalnum() or character in ("-", "_", ".")):
                raise ValueError("Invalid disclosure policy version")
        for values, allowed, limit in ((self.allowed_purposes, PURPOSES, len(PURPOSES)),
                                       (self.allowed_metrics, METRIC_REGISTRY, len(METRIC_REGISTRY)),
                                       (self.allowed_classifications,
                                        (AGGREGATED_BUSINESS, CONFIDENTIAL_BUSINESS), 2)):
            if type(values) is not tuple or len(values) > limit:
                raise ValueError("Invalid disclosure policy selection")
            seen = set()
            for value in values:
                if type(value) is not str or value not in allowed or value in seen:
                    raise ValueError("Invalid disclosure policy selection")
                seen.add(value)
        if type(self.minimum_group_size) is not int or not 5 <= self.minimum_group_size <= 100000:
            raise ValueError("Invalid minimum group size")
        if type(self.minimum_period_days) is not int or not 7 <= self.minimum_period_days <= 366:
            raise ValueError("Invalid minimum period")
        if self.temporal_precision != "period_type" or type(self.temporal_precision) is not str:
            raise ValueError("Invalid temporal precision")
        if type(self.max_metrics) is not int or self.max_metrics != 1:
            raise ValueError("Invalid metric limit")
        if type(self.max_comparisons) is not int or not 0 <= self.max_comparisons <= 1:
            raise ValueError("Invalid comparison limit")
        if type(self.max_history) is not int or not 0 <= self.max_history <= 30:
            raise ValueError("Invalid history limit")
        if self.max_comparisons > self.max_history:
            raise ValueError("Invalid history limit")
        if type(self.max_payload_bytes) is not int or not 128 <= self.max_payload_bytes <= 16384:
            raise ValueError("Invalid payload limit")
        if type(self.decimal_places) is not int or not 0 <= self.decimal_places <= 2:
            raise ValueError("Invalid disclosure precision")
        if type(self.external_enabled) is not bool:
            raise ValueError("Invalid external processing setting")
