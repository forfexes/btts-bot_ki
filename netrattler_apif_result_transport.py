"""Process-local result transport using the existing conservative quota guard."""
import time

import requests

from netrattler_apif_history import BASE, HistoryQuotaGuard, HistoryQuotaPaused
from netrattler_apif_response import checked_response, PlanLimitError


class ResultTransport:
    def __init__(self, key, cap, *, deadline=None, timeout=None, guard=None):
        self.key = key
        self.cap = max(0, int(cap))
        self.calls = 0
        self.deadline = deadline
        self.guard = guard if guard is not None else HistoryQuotaGuard()
        self.timeout = min(self.guard.TIMEOUT, timeout) if timeout else self.guard.TIMEOUT

    def _admit(self):
        if self.guard.stopped:
            self.guard.stop(self.guard.stopped)
        if self.calls >= self.cap:
            self.guard.stop('local_request_cap')
        if self.deadline is not None and time.monotonic() >= self.deadline:
            self.guard.stop('local_deadline')

    def _request(self, path, params):
        self._admit()
        timeout = self.timeout
        if self.deadline is not None:
            timeout = min(timeout, self.deadline - time.monotonic())
            if timeout <= 0:
                self.guard.stop('local_deadline')
        self.calls += 1
        started = self.guard.clock()
        try:
            response = requests.get(BASE + path, params=params,
                                    headers={'x-apisports-key': self.key},
                                    timeout=timeout, allow_redirects=False)
        except requests.RequestException:
            self.guard.stop('provider_transport_error')
        self.guard.observe(response, started, status=path == '/status')
        return response

    def fetch_response(self, path, params):
        """Strict raw response; caller retains its original envelope checks."""
        if not self.key:
            self.guard.stop('missing_key')
        if path not in ('/fixtures', '/fixtures/players', '/fixtures/statistics'):
            raise ValueError('Unsupported result endpoint')
        self._admit()
        guard = self.guard
        if guard.snapshot is None:
            if self.calls + 1 >= self.cap:
                guard.stop('local_request_cap')
            self._request('/status', {})
        if self.calls + 1 < self.cap:
            guard.wait_for_refresh_window()
        if guard.refresh_needed() is True:
            if self.calls + 1 >= self.cap:
                guard.stop('local_request_cap')
            guard.before_refresh()
            self._request('/status', {})
        guard.before_data()
        return self._request(path, params)

    def fetch(self, path, params):
        if not self.key or self.guard.stopped:
            return []
        if path not in ('/fixtures', '/fixtures/players', '/fixtures/statistics'):
            raise ValueError('Unsupported result endpoint')
        try:
            response = self.fetch_response(path, params)
            try:
                return checked_response(response)
            except PlanLimitError:
                return []
            except (RuntimeError, ValueError, KeyError, TypeError, AttributeError):
                self.guard.stop('provider_response_error')
        except HistoryQuotaPaused:
            return []
