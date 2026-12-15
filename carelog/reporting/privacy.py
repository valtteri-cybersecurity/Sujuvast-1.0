"""Conservative classifications for reporting disclosure decisions."""

from carelog.reporting.metrics import METRIC_REGISTRY
from types import MappingProxyType


AGGREGATED_BUSINESS = "aggregated_business"
CONFIDENTIAL_BUSINESS = "confidential_business"
PERSONAL = "personal"
SPECIAL_CATEGORY = "special_category"
SECRET = "secret"
UNKNOWN = "unknown"
CLASSIFICATIONS = (AGGREGATED_BUSINESS, CONFIDENTIAL_BUSINESS, PERSONAL,
                   SPECIAL_CATEGORY, SECRET, UNKNOWN)

_FIELDS = MappingProxyType({
    "period_kind": AGGREGATED_BUSINESS,
    "period_length": AGGREGATED_BUSINESS,
    "client_name": PERSONAL,
    "worker_name": PERSONAL,
    "client_id": PERSONAL,
    "worker_id": PERSONAL,
    "user_id": PERSONAL,
    "organization_id": PERSONAL,
    "email": PERSONAL,
    "address": PERSONAL,
    "phone": PERSONAL,
    "health_data": SPECIAL_CATEGORY,
    "clinical_notes": SPECIAL_CATEGORY,
    "password": SECRET,
    "api_key": SECRET,
    "access_token": SECRET,
})


def classify_field(field_name):
    if type(field_name) is not str:
        return UNKNOWN
    if field_name in METRIC_REGISTRY:
        return classify_metric(field_name)
    return _FIELDS.get(field_name, UNKNOWN)


def classify_derived(metric_ids):
    if type(metric_ids) is not tuple or not metric_ids or len(metric_ids) > len(METRIC_REGISTRY):
        return UNKNOWN
    for metric_id in metric_ids:
        if classify_metric(metric_id) != CONFIDENTIAL_BUSINESS:
            return UNKNOWN
    return CONFIDENTIAL_BUSINESS


def classify_metric(metric_id):
    if type(metric_id) is not str or metric_id not in METRIC_REGISTRY:
        return UNKNOWN
    # Registry entries currently require explicit disclosure approval. A number
    # is not automatically public or anonymous merely because it is aggregated.
    if METRIC_REGISTRY[metric_id].privacy_classification != "deny_by_default":
        return UNKNOWN
    return CONFIDENTIAL_BUSINESS
