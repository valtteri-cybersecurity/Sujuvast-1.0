"""Behaviour that cannot be checked without a real Aurora DSQL cluster.

These tests are skipped on purpose. They document what the offline mock tests cannot prove,
so nobody mistakes a green offline run for a verified mechanism.
"""

import pytest


def test_abort_socket_sends_no_terminate_message():
    pytest.skip("needs real DSQL: abort_socket and send_commit_and_abort work on a live libpq socket (os.dup, shutdown)")


def test_transaction_cut_off_by_the_client_is_never_committed_later():
    pytest.skip("needs real DSQL: TO-02 compares row state before and after the server side 300 s transaction bound")


def test_h1_versus_h2_revocation_timing():
    pytest.skip("needs real DSQL: RV-02 and RV-08 measure how long a revoked role keeps working on an open connection")


def test_iam_mapping_removal_refuses_new_connections():
    pytest.skip("needs real DSQL: RV-01 depends on the authentication denial text and timing of the real cluster")


def test_definer_function_owner_transfer_and_elevation():
    pytest.skip("needs real DSQL: DF-01 to DF-09 need ALTER FUNCTION OWNER TO, pg_shdepend and SECURITY DEFINER semantics")


def test_optimistic_concurrency_conflicts_between_two_connections():
    pytest.skip("needs real DSQL: OC-01 to OC-12 need real 40001 conflicts between concurrent transactions")


def test_documented_transaction_limits_3000_rows_and_10_mib():
    pytest.skip("needs real DSQL: LM-01 row, byte and age limits are enforced by the service, not by the client code")


def test_tls_handshake_with_a_wrong_ca_and_a_wrong_host_name():
    pytest.skip("needs real DSQL: libpq verify-full behaviour is only observable against a real TLS server")


def test_disabled_key_stops_open_sessions():
    pytest.skip("needs real DSQL: RV-11 needs a real customer managed key and a cluster outage")


def test_catalog_drift_detection():
    pytest.skip("needs real DSQL: CT-01 and CT-02 read the real pg_catalog and sys views of the cluster")


def test_async_index_jobs():
    pytest.skip("needs real DSQL: MG-01 and MG-02 use CREATE INDEX ASYNC and sys.wait_for_job")
