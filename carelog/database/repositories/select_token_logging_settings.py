from psycopg import Cursor

from carelog.database.repositories.auth_statement import execute_auth_statement


def select_token_logging_settings(cursor: Cursor) -> dict:

    # Used by the "activation" database capability, on the connection and in
    # the transaction that will send a raw lifecycle token to a definer
    # function, right before that call. Reads the values of THIS session of
    # the settings that decide whether the server logs bind parameters
    # (design 20.7), and of the settings that must have their approved value
    # before a token may leave (SEC-V1-04D-R3): the parser, the transaction
    # characteristics, the timeouts and the effective schemas. The last
    # column counts the persistent role settings of the login role that are
    # not one of the two approved entries, in any database
    # (pg_db_role_setting), so a role setting changed after the installation
    # check is refused even before a new connection inherits it. The column
    # after it counts the values that THIS session inherited from a role
    # setting (pg_settings.source 'user' or 'database user') other than the
    # two approved ones, so a setting that was set, inherited by this
    # connection and then removed from the catalog is refused too.
    # current_setting(name, true) gives NULL for a setting the server does
    # not know (an extension that is not loaded). It reads no application
    # table, changes no setting and sends no token.
    execute_auth_statement(
        cursor,
        """
        SELECT current_setting('log_parameter_max_length', true),
               current_setting('log_parameter_max_length_on_error', true),
               current_setting('debug_print_plan', true),
               current_setting('auto_explain.log_parameter_max_length', true),
               current_setting('pgaudit.log_parameter', true),
               current_setting('dsql_audit.log_parameter', true),
               current_setting('debug_print_parse', true),
               current_setting('debug_print_rewritten', true),
               current_setting('standard_conforming_strings', true),
               current_setting('default_transaction_read_only', true),
               current_setting('transaction_read_only', true),
               current_setting('default_transaction_isolation', true),
               current_setting('transaction_isolation', true),
               current_setting('statement_timeout', true),
               current_setting('idle_in_transaction_session_timeout', true),
               current_setting('transaction_timeout', true),
               pg_catalog.current_schemas(true)::text,
               (
                   SELECT pg_catalog.count(*)::text
                   FROM pg_catalog.pg_db_role_setting AS s
                   CROSS JOIN LATERAL pg_catalog.unnest(s.setconfig) AS e(entry)
                   WHERE s.setrole = (
                             SELECT r.oid
                             FROM pg_catalog.pg_roles AS r
                             WHERE r.rolname = session_user
                         )
                     AND (e.entry = ANY (ARRAY[
                             'log_parameter_max_length=0',
                             'log_parameter_max_length_on_error=0'
                         ])) IS NOT TRUE
               ),
               (
                   SELECT pg_catalog.count(*)::text
                   FROM pg_catalog.pg_settings AS ps
                   WHERE ps.source IN ('user', 'database user')
                     AND ps.name <> ALL (ARRAY[
                             'log_parameter_max_length',
                             'log_parameter_max_length_on_error'
                         ])
               )
        """,
        ()
    )

    result = cursor.fetchone()

    return {
        "log_parameter_max_length": result[0],
        "log_parameter_max_length_on_error": result[1],
        "debug_print_plan": result[2],
        "auto_explain.log_parameter_max_length": result[3],
        "pgaudit.log_parameter": result[4],
        "dsql_audit.log_parameter": result[5],
        "debug_print_parse": result[6],
        "debug_print_rewritten": result[7],
        "standard_conforming_strings": result[8],
        "default_transaction_read_only": result[9],
        "transaction_read_only": result[10],
        "default_transaction_isolation": result[11],
        "transaction_isolation": result[12],
        "statement_timeout": result[13],
        "idle_in_transaction_session_timeout": result[14],
        "transaction_timeout": result[15],
        "effective_schemas": result[16],
        "unapproved_role_settings": result[17],
        "inherited_role_settings": result[18],
    }
