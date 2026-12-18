import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from backend.mobster.db_pool import (
    ConnectionLease, DatabaseConnector, DatabasePoolUnavailable, reset_connection,
    validate_direct_pool_hosts, require_direct_pool_dsn,
)


class FakeConnection:
    def __init__(self):
        self.closed = False
        self.autocommit = False
        self.commit = Mock()
        self.rollback = Mock()
        self.cursor = Mock()


class FakePool:
    created = []
    check_connection = staticmethod(lambda connection: None)

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.open = Mock()
        self.close = Mock()
        self.getconn = Mock(side_effect=FakeConnection)
        self.putconn = Mock()
        self.created.append(self)


class DatabasePoolTests(unittest.TestCase):
    def setUp(self):
        FakePool.created.clear()

    def make_connector(self, **kwargs):
        return DatabaseConnector("test-dsn", Mock(), enabled=True,
                                 pool_factory=FakePool, **kwargs)

    def test_disabled_uses_existing_direct_factory(self):
        direct = Mock()
        connect = DatabaseConnector("test-dsn", direct, pool_factory=FakePool)
        self.assertIs(connect(), direct.return_value)
        direct.assert_called_once_with("test-dsn", connect_timeout=10)
        self.assertFalse(FakePool.created)

    def test_lazy_bounded_pool_shared_by_callers(self):
        connect = self.make_connector(max_size=4)
        self.assertFalse(FakePool.created)
        with ThreadPoolExecutor(max_workers=8) as workers:
            leases = list(workers.map(lambda _: connect(), range(32)))
        self.assertEqual(len(FakePool.created), 1)
        pool = FakePool.created[0]
        self.assertEqual(pool.kwargs["min_size"], 0)
        self.assertEqual(pool.kwargs["max_size"], 4)
        self.assertEqual(pool.kwargs["max_waiting"], 16)
        self.assertEqual(pool.kwargs["timeout"], 12)
        self.assertIs(pool.kwargs["reset"], reset_connection)
        self.assertIsNone(pool.kwargs["kwargs"]["prepare_threshold"])
        pool.open.assert_called_once_with(wait=False)
        for lease in leases:
            lease.close()
        self.assertEqual(pool.putconn.call_count, 32)
        connect.close()
        pool.close.assert_called_once()

    def test_checkout_failure_never_falls_back_to_direct_connection(self):
        direct = Mock()
        connect = DatabaseConnector("test-dsn", direct, enabled=True, pool_factory=FakePool)
        connect().close()
        pool = FakePool.created[0]
        pool.getconn.side_effect = TimeoutError("pool full")
        with self.assertRaises(DatabasePoolUnavailable):
            connect()
        direct.assert_not_called()

    def test_pool_exhaustion_cannot_bypass_rate_limit(self):
        from backend.mobster.rate_limit import DatabaseRateLimitMiddleware
        application = Mock()
        factory = Mock(side_effect=DatabasePoolUnavailable("pool full"))
        middleware = DatabaseRateLimitMiddleware(application, factory, b"x" * 32)
        start_response = Mock()
        with patch.object(middleware, "_policy", return_value=("test", 1, 60)):
            response = middleware({"PATH_INFO": "/feed", "REQUEST_METHOD": "GET",
                                   "REMOTE_ADDR": "127.0.0.1"}, start_response)
        self.assertIn(b'"status":503', b"".join(response))
        self.assertEqual(start_response.call_args.args[0], "503 Service Unavailable")
        self.assertIn(("Retry-After", "2"), start_response.call_args.args[1])
        application.assert_not_called()

    def test_direct_hosts_reject_known_neon_transaction_pooler(self):
        for hosts in ("ep-example-pooler.eu-central-1.aws.neon.tech",
                      "EP-example-POOLER.neon.tech.",
                      "ep-direct.neon.tech,ep-other-pooler.neon.tech",
                      "", None, "ep-direct.neon.tech,"):
            with self.subTest(hosts=hosts), self.assertRaises(ValueError):
                validate_direct_pool_hosts(hosts)
        validate_direct_pool_hosts("ep-direct.neon.tech,ep-other.neon.tech")

    def test_driver_dsn_guard_if_available(self):
        try:
            import psycopg
        except ImportError:
            self.skipTest("requires psycopg conninfo parser")
        for dsn in (
            "postgresql://user:dummy@ep-test-pooler.neon.tech/db",
            "host=ep-test-pooler.neon.tech dbname=db",
            "service=unknown",
            "host=direct.neon.tech hostaddr=192.0.2.1",
            "dbname=db",
        ):
            with self.subTest(dsn=dsn), self.assertRaises(ValueError) as error:
                require_direct_pool_dsn(dsn)
            self.assertNotIn("dummy", str(error.exception))
        require_direct_pool_dsn("postgresql://user:dummy@ep-test.neon.tech/db")

    def test_invalid_pool_sizes_rejected(self):
        for size in (0, 1, 17, "6", True):
            with self.assertRaises(ValueError):
                self.make_connector(max_size=size)

    def test_explicit_close_does_not_commit_or_return_twice(self):
        pool = Mock()
        raw = FakeConnection()
        lease = ConnectionLease(pool, raw)
        lease.close()
        lease.close()
        raw.commit.assert_not_called()
        pool.putconn.assert_called_once_with(raw)
        self.assertTrue(lease.closed)
        with self.assertRaises(RuntimeError):
            lease.cursor()

    def test_context_commits_and_returns_on_success(self):
        pool, raw = Mock(), FakeConnection()
        with ConnectionLease(pool, raw) as lease:
            lease.cursor()
        raw.cursor.assert_called_once()
        raw.commit.assert_called_once()
        raw.rollback.assert_not_called()
        pool.putconn.assert_called_once_with(raw)

    def test_context_rolls_back_and_returns_on_error(self):
        pool, raw = Mock(), FakeConnection()
        with self.assertRaisesRegex(ValueError, "request failed"):
            with ConnectionLease(pool, raw):
                raise ValueError("request failed")
        raw.commit.assert_not_called()
        raw.rollback.assert_called_once()
        pool.putconn.assert_called_once_with(raw)

    def test_failed_commit_still_returns_lease(self):
        pool, raw = Mock(), FakeConnection()
        raw.commit.side_effect = OSError("commit failed")
        with self.assertRaisesRegex(OSError, "commit failed"):
            with ConnectionLease(pool, raw):
                pass
        pool.putconn.assert_called_once_with(raw)

    def test_forked_child_does_not_reuse_open_parent_pool(self):
        connect = self.make_connector()
        connect().close()
        with patch("backend.mobster.db_pool.os.getpid", return_value=os.getpid()+1):
            with self.assertRaisesRegex(RuntimeError, "worker fork"):
                connect()
            connect.close()
        pool = FakePool.created[0]
        pool.close.assert_not_called()

    def test_reset_discards_session_state_in_autocommit(self):
        connection = FakeConnection()
        cursor = Mock()
        cursor.__enter__ = Mock(return_value=cursor)
        cursor.__exit__ = Mock(return_value=False)
        connection.cursor.return_value = cursor

        def execute(*args, **kwargs):
            self.assertTrue(connection.autocommit)

        cursor.execute.side_effect = execute
        reset_connection(connection)
        cursor.execute.assert_called_once_with("DISCARD ALL", prepare=False)
        self.assertFalse(connection.autocommit)

    def test_failed_reset_propagates_for_pool_disposal(self):
        connection = FakeConnection()
        cursor = Mock()
        cursor.__enter__ = Mock(return_value=cursor)
        cursor.__exit__ = Mock(return_value=False)
        connection.cursor.return_value = cursor
        cursor.execute.side_effect = OSError("reset failed")
        with self.assertRaisesRegex(OSError, "reset failed"):
            reset_connection(connection)
        self.assertFalse(connection.autocommit)

    @unittest.skipUnless(os.getenv("MOBSTER_TEST_DB_POOL_DSN"),
                         "requires disposable direct PostgreSQL DSN")
    def test_real_pool_reuse_and_session_reset(self):
        import psycopg
        connect = DatabaseConnector(os.environ["MOBSTER_TEST_DB_POOL_DSN"],
                                    psycopg.connect, enabled=True, max_size=2)
        try:
            # DISCARD ALL runs asynchronously. Hold the other slot so
            # every probe checks the very same session, even on busy hosts.
            with connect() as reserved:
                reserved_pid = reserved.execute("SELECT pg_backend_pid()").fetchone()[0]
                with connect() as first:
                    pid, original = first.execute(
                        "SELECT pg_backend_pid(), current_setting('application_name')"
                    ).fetchone()
                    first.execute("SELECT set_config('application_name', 'mobster-pool-probe', false)")
                    first.execute("CREATE TEMP TABLE mobster_pool_committed_probe(id integer)")
                second = connect()
                try:
                    self.assertEqual(second.execute(
                        "SELECT pg_backend_pid(), current_setting('application_name')"
                    ).fetchone(), (pid, original))
                    self.assertIsNone(second.execute(
                        "SELECT to_regclass('pg_temp.mobster_pool_committed_probe')"
                    ).fetchone()[0])
                    second.execute("CREATE TEMP TABLE mobster_pool_rollback_probe(id integer)")
                finally:
                    second.close()
                with connect() as third:
                    self.assertEqual(third.execute("SELECT pg_backend_pid()").fetchone(), (pid,))
                    self.assertIsNone(third.execute(
                        "SELECT to_regclass('pg_temp.mobster_pool_rollback_probe')"
                    ).fetchone()[0])
                self.assertNotEqual(pid, reserved_pid)
        finally:
            connect.close()


    @unittest.skipUnless(os.getenv("MOBSTER_TEST_DB_POOL_DSN"),
                         "requires disposable direct PostgreSQL DSN")
    def test_real_pool_concurrent_recovery_and_bound(self):
        import psycopg
        connect = DatabaseConnector(os.environ["MOBSTER_TEST_DB_POOL_DSN"],
                                    psycopg.connect, enabled=True, max_size=2)
        try:
            def query(i):
                with connect() as lease:
                    pid, value = lease.execute("SELECT pg_backend_pid(), %s::int", (i,)).fetchone()
                    return pid, value

            with ThreadPoolExecutor(max_workers=4) as workers:
                results = list(workers.map(query, range(24)))
            self.assertEqual([value for _, value in results], list(range(24)))
            self.assertLessEqual(len({pid for pid, _ in results}), 2)

            with self.assertRaises(psycopg.errors.DivisionByZero):
                with connect() as lease:
                    lease.execute("SELECT 1/0")
            self.assertEqual(query(99)[1], 99)

            # Hold every slot. The official pool must time out, not open an
            # unbounded fallback connection; it must recover after release.
            first = connect()
            try:
                second = connect()
                try:
                    with self.assertRaises(DatabasePoolUnavailable):
                        connect()
                finally:
                    second.close()
            finally:
                first.close()
            self.assertEqual(query(100)[1], 100)
        finally:
            connect.close()


if __name__ == "__main__":
    unittest.main()
