-- Teardown of the synthetic phase 0 objects (synthetic data only).
-- Same format as setup_synthetic.sql: one statement per "-- step".
-- Every step is optional: a missing object must not stop the cleanup.
-- Placeholders: __RUNTIME_A_ARN__  __RUNTIME_B_ARN__
--
-- The IAM mappings are removed first so that no runtime role can connect
-- while the objects are dropped.

-- step optional
AWS IAM REVOKE probe_runtime_a FROM '__RUNTIME_A_ARN__'

-- step optional
AWS IAM REVOKE probe_runtime_b FROM '__RUNTIME_B_ARN__'

-- step optional
DROP FUNCTION IF EXISTS probe.redeem_invitation(bytea, bigint, bigint)

-- step optional
DROP FUNCTION IF EXISTS probe.read_owner_only()

-- step optional
DROP FUNCTION IF EXISTS probe.edit_note(bigint, bigint, bigint, bigint, text)

-- step optional
DROP FUNCTION IF EXISTS probe_attack.sha256(bytea)

-- step optional
DROP SCHEMA IF EXISTS probe_attack

-- step optional
DROP FUNCTION IF EXISTS probe.rv09_direct()

-- step optional
DROP FUNCTION IF EXISTS probe.rv09_member()

-- step optional
DROP FUNCTION IF EXISTS probe.rv10_function()

-- step optional
DROP FUNCTION IF EXISTS probe.df02_fixed(bytea)

-- step optional
DROP FUNCTION IF EXISTS probe.df02_loose(bytea)

-- step optional
DROP FUNCTION IF EXISTS probe.df03_fn()

-- step optional
DROP FUNCTION IF EXISTS probe.df04_allowed()

-- step optional
DROP FUNCTION IF EXISTS probe.df04_secret()

-- step optional
DROP FUNCTION IF EXISTS probe.df06_fn1()

-- step optional
DROP FUNCTION IF EXISTS probe.df06_fn2()

-- step optional
DROP FUNCTION IF EXISTS probe.df07_strict(integer)

-- step optional
DROP FUNCTION IF EXISTS probe.df07_clock()

-- step optional
DROP FUNCTION IF EXISTS probe.df08_plpgsql()

-- step optional
DROP PROCEDURE IF EXISTS probe.df08_proc()

-- step optional
DROP FUNCTION IF EXISTS probe.attacker_fn()

-- step optional
DROP TABLE IF EXISTS probe.mg_b2

-- step optional
DROP TABLE IF EXISTS probe.rt_made

-- step optional
DROP FUNCTION IF EXISTS probe.ct02_fn(bytea)

-- step optional
DROP FUNCTION IF EXISTS probe.ct02_fn(bytea, bigint)

-- step optional
DROP FUNCTION IF EXISTS probe.ct02_extra_fn()

-- step optional
DROP VIEW IF EXISTS probe.pr02_view

-- step optional
DROP VIEW IF EXISTS probe.pr02_records_view

-- step optional
DROP VIEW IF EXISTS probe.rv10_view

-- step optional
DROP TABLE IF EXISTS probe.pr01_records

-- step optional
DROP TABLE IF EXISTS probe.pr03_a

-- step optional
DROP TABLE IF EXISTS probe.pr03_b

-- step optional
DROP TABLE IF EXISTS probe.pr04_t

-- step optional
DROP TABLE IF EXISTS probe.pr05_child

-- step optional
DROP TABLE IF EXISTS probe.pr05_composite_child

-- step optional
DROP TABLE IF EXISTS probe.pr05_parent

-- step optional
DROP TABLE IF EXISTS probe.pr05_composite_parent

-- step optional
DROP TABLE IF EXISTS probe.rv10_new

-- step optional
DROP TABLE IF EXISTS probe.rv10_data

-- step optional
DROP TABLE IF EXISTS probe.dg_generated

-- step optional
DROP TABLE IF EXISTS probe.dg_fallback

-- step optional
DROP TABLE IF EXISTS probe.dg04_bytea_unique

-- step optional
DROP TABLE IF EXISTS probe.dg05_rows

-- step optional
DROP TABLE IF EXISTS probe.mg_a

-- step optional
DROP TABLE IF EXISTS probe.mg_b

-- step optional
DROP TABLE IF EXISTS probe.mg_c

-- step optional
DROP TABLE IF EXISTS probe.mg_d

-- step optional
DROP TABLE IF EXISTS probe.mg_dup

-- step optional
DROP TABLE IF EXISTS probe.mg_async

-- step optional
DROP TABLE IF EXISTS probe.mg_state

-- step optional
DROP TABLE IF EXISTS probe.mg_s1

-- step optional
DROP TABLE IF EXISTS probe.mg_s2

-- step optional
DROP TABLE IF EXISTS probe.mg_s3

-- step optional
DROP TABLE IF EXISTS probe.mg_s4

-- step optional
DROP TABLE IF EXISTS probe.mg_s5

-- step optional
DROP TABLE IF EXISTS probe.mg_s6

-- step optional
DROP TABLE IF EXISTS probe.lm_rows

-- step optional
DROP TABLE IF EXISTS probe.lm_big

-- step optional
DROP TABLE IF EXISTS probe.to_rows

-- step optional
DROP TABLE IF EXISTS probe.rate_buckets

-- step optional
DROP TABLE IF EXISTS probe.dg06_users

-- step optional
DROP TABLE IF EXISTS probe.owner_only_data

-- step optional
DROP TABLE IF EXISTS probe.membership_markers

-- step optional
DROP TABLE IF EXISTS probe.capacity_slots

-- step optional
DROP TABLE IF EXISTS probe.records

-- step optional
DROP TABLE IF EXISTS probe.note_history

-- step optional
DROP TABLE IF EXISTS probe.notes

-- step optional
DROP TABLE IF EXISTS probe.secrets

-- step optional
DROP TABLE IF EXISTS probe.sessions

-- step optional
DROP TABLE IF EXISTS probe.invitation_consumptions

-- step optional
DROP TABLE IF EXISTS probe.invitations

-- step optional
DROP TABLE IF EXISTS probe.memberships

-- step optional
DROP TABLE IF EXISTS probe.account_fences

-- step optional
DROP TABLE IF EXISTS probe.organizations

-- step optional
DROP TABLE IF EXISTS probe.platform_guard

-- step optional
DROP TABLE IF EXISTS probe_pr03s.t

-- step optional
-- Last schema step: the marker table goes with the schema in ONE statement, so there is
-- never a state with the schema present and the marker gone. The teardown code checks
-- before this file runs that the schema is the phase 0 schema (marker present or absent).
DROP SCHEMA IF EXISTS probe CASCADE

-- step optional
DROP SCHEMA IF EXISTS probe_pr03s

-- step optional
DROP SCHEMA IF EXISTS probe_rt_schema

-- step optional
DROP SCHEMA IF EXISTS probe_rv10_p0

-- step optional
DROP SCHEMA IF EXISTS probe_rv10_p1

-- step optional
DROP SCHEMA IF EXISTS probe_rv10_p2

-- step optional
DROP SCHEMA IF EXISTS probe_rv10_p3

-- step optional
DROP SCHEMA IF EXISTS probe_rv10_p4

-- step optional
DROP SCHEMA IF EXISTS probe_rv10_p5

-- step optional
DROP SCHEMA IF EXISTS probe_rv10_p6

-- step optional
DROP SCHEMA IF EXISTS probe_rv10_p7

-- step optional
DROP SCHEMA IF EXISTS probe_rv10_p8

-- step optional
DROP SCHEMA IF EXISTS probe_rv10_p9

-- step optional
DROP ROLE IF EXISTS probe_pr04_parent

-- step optional
DROP ROLE IF EXISTS probe_pr04_grandparent

-- step optional
DROP ROLE IF EXISTS probe_exec_group

-- step optional
DROP ROLE IF EXISTS probe_rv10_group

-- step optional
DROP ROLE IF EXISTS probe_alias

-- step optional
DROP ROLE IF EXISTS probe_note_owner

-- step optional
DROP ROLE IF EXISTS probe_ct01_dummy

-- step optional
DROP ROLE IF EXISTS probe_nogrant

-- step optional
DROP ROLE IF EXISTS probe_definer_owner

-- step optional
DROP ROLE IF EXISTS probe_runtime_a

-- step optional
DROP ROLE IF EXISTS probe_runtime_b
