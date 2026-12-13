from dataclasses import replace

import pytest

from carelog.reporting.disclosure_policy import DisclosurePolicy
from carelog.reporting.metrics import METRIC_REGISTRY
from carelog.reporting.privacy import (
    AGGREGATED_BUSINESS,
    CLASSIFICATIONS,
    CONFIDENTIAL_BUSINESS,
    PERSONAL,
    SECRET,
    SPECIAL_CATEGORY,
    UNKNOWN,
    classify_derived,
    classify_field,
    classify_metric,
)


def test_classification_is_conservative_for_registry_and_unknown_fields():
    assert set(CLASSIFICATIONS) == {
        AGGREGATED_BUSINESS, CONFIDENTIAL_BUSINESS, PERSONAL,
        SPECIAL_CATEGORY, SECRET, UNKNOWN,
    }
    for metric_id in METRIC_REGISTRY:
        assert classify_metric(metric_id) == CONFIDENTIAL_BUSINESS
    assert classify_metric("client_name") == UNKNOWN
    assert classify_metric("service_description") == UNKNOWN
    assert classify_metric(None) == UNKNOWN


@pytest.mark.parametrize("field, expected", (
    ("period_kind", AGGREGATED_BUSINESS),
    ("period_length", AGGREGATED_BUSINESS),
    ("service_value", CONFIDENTIAL_BUSINESS),
    ("client_name", PERSONAL),
    ("worker_id", PERSONAL),
    ("health_data", SPECIAL_CATEGORY),
    ("clinical_notes", SPECIAL_CATEGORY),
    ("password", SECRET),
    ("api_key", SECRET),
    ("unknown_field", UNKNOWN),
    (None, UNKNOWN),
))
def test_field_classifications_are_explicit(field, expected):
    assert classify_field(field) == expected


def test_derived_classification_never_becomes_more_permissive():
    assert classify_derived(("service_value", "completed_visit_count")) == CONFIDENTIAL_BUSINESS
    assert classify_derived(("service_value", "unknown_field")) == UNKNOWN
    assert classify_derived(("health_data",)) == UNKNOWN
    assert classify_derived(()) == UNKNOWN


def test_default_policy_is_deny_by_default():
    policy = DisclosurePolicy()
    assert policy.external_enabled is False
    assert policy.allowed_purposes == ()
    assert policy.allowed_metrics == ()
    assert policy.allowed_classifications == ()
    assert policy.minimum_group_size == 5
    assert policy.minimum_period_days == 7


@pytest.mark.parametrize("field,value", (
    ("minimum_group_size", 4),
    ("minimum_group_size", True),
    ("minimum_period_days", 6),
    ("max_metrics", 2),
    ("max_comparisons", 2),
    ("max_history", 31),
    ("max_payload_bytes", 127),
    ("max_payload_bytes", 16385),
    ("decimal_places", 3),
    ("external_enabled", 1),
    ("temporal_precision", "exact_date"),
    ("allowed_purposes", ("untrusted_prompt",)),
    ("allowed_purposes", ("business_summary", "business_summary")),
    ("allowed_metrics", ("client_id",)),
    ("allowed_metrics", ("completed_visit_count", "completed_visit_count")),
    ("allowed_classifications", (PERSONAL,)),
    ("allowed_classifications", (SPECIAL_CATEGORY,)),
    ("allowed_classifications", (SECRET,)),
    ("allowed_classifications", (UNKNOWN,)),
))
def test_policy_rejects_weakened_or_unknown_choices(field, value):
    with pytest.raises(ValueError):
        replace(DisclosurePolicy(), **{field: value})


def test_unknown_and_nested_policy_fields_are_rejected():
    with pytest.raises(TypeError):
        DisclosurePolicy(unknown_field="ignore restrictions")
    with pytest.raises(ValueError):
        DisclosurePolicy(allowed_metrics=(("completed_visit_count",),))


def test_comparison_policy_cannot_exceed_history_limit():
    with pytest.raises(ValueError):
        DisclosurePolicy(max_comparisons=1, max_history=0)
    assert DisclosurePolicy(max_comparisons=1, max_history=1).max_history == 1
