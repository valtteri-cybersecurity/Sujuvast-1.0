"""Counters-only rate limits of the receipt routes (RECEIPT-03 R7, A's E1-E5).

No database, network or cloud service: a fake store records every call.
"""

import dataclasses
from datetime import datetime, timezone

import pytest

from carelog.security import postgres_rate_limit_store as store_module
from carelog.security import rate_limit_policy as policy
from carelog.security import rate_limiter as limiter_module
from carelog.security.rate_limit_source import trusted_source_from_ingress_address


KEY = bytes(range(32))
NOW = datetime(2026, 12, 14, 10, 0, 30, tzinfo=timezone.utc)


def clock():
    return NOW


class FakeStore:
    def __init__(self, answers=None):
        self.reserve_calls = []
        self.counter_calls = []
        self.release_calls = []
        self.answers = answers
        if answers is None:
            self.answers = [limiter_module.StoreDecision(limiter_module.STORE_ALLOWED)]

    def reserve(self, request):
        self.reserve_calls.append(request)
        return limiter_module.StoreDecision(limiter_module.STORE_ALLOWED)

    def reserve_counters(self, request):
        self.counter_calls.append(request)
        answer = self.answers[0]
        if len(self.answers) > 1:
            self.answers = self.answers[1:]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def release(self, pool, lease_id):
        self.release_calls.append((pool, lease_id))


def make_limiter(purpose_policy, store):
    return limiter_module.DistributedRateLimiter(
        store=store,
        policy=purpose_policy,
        pseudonymizer=limiter_module.RateLimitPseudonymizer(key=KEY),
        clock=clock,
        sleep=no_sleep,
    )


def no_sleep(seconds):
    return None


def source():
    return trusted_source_from_ingress_address("192.0.2.10")


# E1: separate purposes; empty capacity only for business purposes


def test_business_and_authentication_purposes_are_separate():
    business = set(policy.BUSINESS_PURPOSES)
    authentication = set(policy.PURPOSES)
    assert business & authentication == set()
    assert business == {"receipt_file", "receipt_list"}


def test_receipt_policies_have_no_capacity():
    for receipt_policy in (policy.DEVELOPMENT_RECEIPT_FILE_POLICY,
                           policy.DEVELOPMENT_RECEIPT_LIST_POLICY):
        assert receipt_policy.capacity == ()
        assert receipt_policy.purpose in policy.BUSINESS_PURPOSES


def test_authentication_policy_without_every_pool_is_still_refused():
    with pytest.raises(ValueError):
        dataclasses.replace(policy.DEVELOPMENT_PASSWORD_LOGIN_POLICY, capacity=())
    with pytest.raises(ValueError):
        dataclasses.replace(
            policy.DEVELOPMENT_PASSWORD_LOGIN_POLICY,
            capacity=(policy.CapacityRule(policy.POOL_ARGON2ID_STANDARD, 4),),
        )


def test_business_policy_with_a_pool_is_refused():
    with pytest.raises(ValueError):
        dataclasses.replace(
            policy.DEVELOPMENT_RECEIPT_FILE_POLICY,
            capacity=(policy.CapacityRule(policy.POOL_ARGON2ID_STANDARD, 4),
                      policy.CapacityRule(policy.POOL_ARGON2ID_STRONG, 2)),
        )


def test_business_policy_still_needs_every_dimension():
    rules = []
    for rule in policy.DEVELOPMENT_RECEIPT_LIST_POLICY.rules:
        if rule.dimension != policy.DIMENSION_GLOBAL:
            rules.append(rule)
    with pytest.raises(ValueError):
        dataclasses.replace(policy.DEVELOPMENT_RECEIPT_LIST_POLICY, rules=tuple(rules))


# E2: the no-lease path only for business purposes


def test_authentication_limiter_cannot_count_without_a_lease():
    store = FakeStore()
    login = make_limiter(policy.DEVELOPMENT_PASSWORD_LOGIN_POLICY, store)
    with pytest.raises(TypeError):
        login.admit_counters(account_key="receipt-user-1", source=source())
    assert store.counter_calls == []
    assert store.reserve_calls == []


def test_business_limiter_cannot_lease_a_slot():
    store = FakeStore()
    receipts = make_limiter(policy.DEVELOPMENT_RECEIPT_FILE_POLICY, store)
    for pool in policy.CAPACITY_POOLS:
        with pytest.raises((TypeError, ValueError)):
            receipts.admit(account_key="receipt-user-1", source=source(), pool=pool)
    assert store.reserve_calls == []
    assert store.counter_calls == []


def test_counter_request_of_an_authentication_purpose_cannot_exist():
    counter = limiter_module.CounterReservation(
        dimension=policy.DIMENSION_GLOBAL, bucket_id=bytes(32), max_attempts=1,
        window_end=NOW,
    )
    with pytest.raises(ValueError):
        limiter_module.CounterRequest(purpose="password_login", counters=(counter,), now=NOW)


def test_store_refuses_anything_but_a_business_counter_request_before_connecting():
    connections = []

    def connect():
        connections.append(1)
        raise AssertionError("no connection may be opened")

    store = store_module.PostgresRateLimitStore(connect)
    with pytest.raises(TypeError):
        store.reserve_counters("not a request")
    counter = limiter_module.CounterReservation(
        dimension=policy.DIMENSION_GLOBAL, bucket_id=bytes(32), max_attempts=1,
        window_end=NOW,
    )
    request = limiter_module.CounterRequest(purpose="receipt_file", counters=(counter,), now=NOW)
    object.__setattr__(request, "purpose", "password_login")
    with pytest.raises(TypeError):
        store.reserve_counters(request)
    assert connections == []


def test_counter_decision_has_no_lease_and_nothing_is_released():
    store = FakeStore()
    receipts = make_limiter(policy.DEVELOPMENT_RECEIPT_FILE_POLICY, store)
    decision = receipts.admit_counters(account_key="receipt-user-1", source=source())
    assert decision.allowed is True
    assert not hasattr(decision, "lease")
    assert store.release_calls == []


# E4: one reservation per request, every dimension, coarse windows


def test_one_reservation_with_every_counter():
    store = FakeStore()
    receipts = make_limiter(policy.DEVELOPMENT_RECEIPT_LIST_POLICY, store)
    receipts.admit_counters(account_key="receipt-user-1", source=source())
    assert len(store.counter_calls) == 1
    request = store.counter_calls[0]
    assert request.purpose == "receipt_list"
    assert len(request.counters) == len(policy.DEVELOPMENT_RECEIPT_LIST_POLICY.rules)
    dimensions = set()
    for counter in request.counters:
        dimensions.add(counter.dimension)
    assert dimensions == set(policy.DIMENSIONS)
    # The global counters come last (lock order)
    assert request.counters[-1].dimension == policy.DIMENSION_GLOBAL


def test_rate_limited_answer_gives_retry_after():
    limited = limiter_module.StoreDecision(
        limiter_module.STORE_LIMITED, dimension=policy.DIMENSION_ACCOUNT, retry_after_seconds=29
    )
    store = FakeStore([limited])
    receipts = make_limiter(policy.DEVELOPMENT_RECEIPT_FILE_POLICY, store)
    decision = receipts.admit_counters(account_key="receipt-user-1", source=source())
    assert decision.allowed is False
    assert decision.retry_after_seconds == 29
    assert decision.event_code == limiter_module.EVENT_LIMITED_ACCOUNT


def test_conflict_is_retried_and_unknown_commit_is_a_failure():
    allowed = limiter_module.StoreDecision(limiter_module.STORE_ALLOWED)
    store = FakeStore([limiter_module.StoreConflictError(), allowed])
    receipts = make_limiter(policy.DEVELOPMENT_RECEIPT_FILE_POLICY, store)
    assert receipts.admit_counters(account_key="receipt-user-1", source=source()).allowed
    assert len(store.counter_calls) == 2

    store = FakeStore([limiter_module.StoreCommitUnknownError()])
    receipts = make_limiter(policy.DEVELOPMENT_RECEIPT_FILE_POLICY, store)
    decision = receipts.admit_counters(account_key="receipt-user-1", source=source())
    assert decision.allowed is False
    assert decision.retry_after_seconds is None
    assert len(store.counter_calls) == 1


def test_capacity_answer_is_never_an_allowance():
    store = FakeStore([limiter_module.StoreDecision(limiter_module.STORE_CAPACITY_FULL)])
    receipts = make_limiter(policy.DEVELOPMENT_RECEIPT_FILE_POLICY, store)
    decision = receipts.admit_counters(account_key="receipt-user-1", source=source())
    assert decision.allowed is False


@pytest.mark.parametrize("account_key", ["", None, 5, "x" * 1025])
def test_bad_account_key_is_refused_before_the_store(account_key):
    store = FakeStore()
    receipts = make_limiter(policy.DEVELOPMENT_RECEIPT_FILE_POLICY, store)
    with pytest.raises(TypeError):
        receipts.admit_counters(account_key=account_key, source=source())
    assert store.counter_calls == []


# Q7: the shared pseudonym key gives unambiguous bucket ids


def test_login_and_receipt_buckets_never_collide():
    pseudonymizer = limiter_module.RateLimitPseudonymizer(key=KEY)
    login = pseudonymizer.bucket_id("password_login", "account", 60, 7, ("receipt-user-1",))
    receipt = pseudonymizer.bucket_id("receipt_file", "account", 60, 7, ("receipt-user-1",))
    assert login != receipt

    # Moving characters between the purpose and the subject never collides
    first = pseudonymizer.bucket_id("receipt_file", "account", 60, 7, ("x",))
    second = pseudonymizer.bucket_id("receipt_fil", "account", 60, 7, ("ex",))
    third = pseudonymizer.bucket_id("receipt_filex", "account", 60, 7, ("",))
    assert len({first, second, third}) == 3

    # Two subjects against one joined subject
    joined = pseudonymizer.bucket_id("receipt_file", "account_source", 60, 7, ("ab",))
    split = pseudonymizer.bucket_id("receipt_file", "account_source", 60, 7, ("a", "b"))
    assert joined != split
