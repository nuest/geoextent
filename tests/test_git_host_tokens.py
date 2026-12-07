"""Offline tests: git host API tokens are sent only to the hosts they are meant for.

``GITLAB_TOKEN`` goes to gitlab.com and ``FORGEJO_TOKEN`` to codeberg.org only.
Tokens for other instances come from ``GEOEXTENT_GIT_TOKENS`` ("host=token" pairs).
Detection probes of unknown hosts never carry a token.
"""

import logging

import pytest
import requests

from geoextent.lib.content_providers.Forgejo import Forgejo
from geoextent.lib.content_providers.GitHostProvider import host_tokens
from geoextent.lib.content_providers.GitLab import GitLab
from geoextent.lib.content_providers.providers import create_session

_ENV = ("GITLAB_TOKEN", "FORGEJO_TOKEN", "GEOEXTENT_GIT_TOKENS")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)


def _response(status=404, body=b""):
    r = requests.Response()
    r.status_code = status
    r._content = body
    return r


def _record_requests(provider, response=None):
    """Replace the provider's HTTP layer; return the list of (url, headers) sent."""
    sent = []

    def fake(method, url, **kwargs):
        sent.append((url, dict(kwargs.get("headers") or {})))
        return response if response is not None else _response()

    provider._send_with_rate_limit = fake
    return sent


def _has_token(headers):
    return "PRIVATE-TOKEN" in headers or "Authorization" in headers


# --- Platform tokens go to their platform only --------------------------------


@pytest.mark.parametrize(
    "provider_cls,env,url,header",
    [
        (GitLab, "GITLAB_TOKEN", "https://gitlab.com/g/p", "PRIVATE-TOKEN"),
        (Forgejo, "FORGEJO_TOKEN", "https://codeberg.org/o/r", "Authorization"),
    ],
    ids=["gitlab", "forgejo"],
)
def test_platform_token_is_used_for_its_platform(
    provider_cls, env, url, header, monkeypatch
):
    monkeypatch.setenv(env, "SECRET")
    provider = provider_cls()
    assert provider.validate_provider(url)
    assert "SECRET" in provider._api_headers[header]


@pytest.mark.parametrize(
    "provider_cls,env,url",
    [
        # known instance, hostname heuristic, other known instance
        (GitLab, "GITLAB_TOKEN", "https://git.geomar.de/g/p"),
        (GitLab, "GITLAB_TOKEN", "https://gitlab.example.org/g/p"),
        (Forgejo, "FORGEJO_TOKEN", "https://hub.datalad.org/o/r"),
        (Forgejo, "FORGEJO_TOKEN", "https://gitea.example.org/o/r"),
    ],
    ids=["gitlab-known", "gitlab-heuristic", "forgejo-known", "forgejo-heuristic"],
)
def test_platform_token_is_not_sent_to_other_instances(
    provider_cls, env, url, monkeypatch
):
    monkeypatch.setenv(env, "SECRET")
    provider = provider_cls()
    assert provider.validate_provider(url)
    assert not _has_token(provider._api_headers)


@pytest.mark.parametrize(
    "provider_cls,probe_body",
    [(GitLab, b"[]"), (Forgejo, b'{"version": "1.21"}')],
    ids=["gitlab", "forgejo"],
)
def test_probe_of_unknown_host_carries_no_token(provider_cls, probe_body, monkeypatch):
    monkeypatch.setenv("GITLAB_TOKEN", "SECRET")
    monkeypatch.setenv("FORGEJO_TOKEN", "SECRET")
    monkeypatch.setenv("GEOEXTENT_GIT_TOKENS", "codeberg.org=SECRET")
    provider = provider_cls()
    sent = _record_requests(provider, _response(200, probe_body))
    assert provider.validate_provider("https://attacker.example/o/r")
    assert len(sent) == 1
    assert not _has_token(sent[0][1])
    assert not _has_token(provider._api_headers)


# --- Tokens for further hosts --------------------------------------------------


@pytest.mark.parametrize(
    "provider_cls,url,header,value",
    [
        (GitLab, "https://git.geomar.de/g/p", "PRIVATE-TOKEN", "TOK1"),
        (Forgejo, "https://hub.datalad.org/o/r", "Authorization", "token TOK2"),
    ],
    ids=["gitlab", "forgejo"],
)
def test_extra_tokens_for_named_hosts(provider_cls, url, header, value, monkeypatch):
    monkeypatch.setenv(
        "GEOEXTENT_GIT_TOKENS", "Git.GEOMAR.de=TOK1, hub.datalad.org=TOK2"
    )
    provider = provider_cls()
    assert provider.validate_provider(url)
    assert provider._api_headers[header] == value


def test_extra_token_takes_precedence_over_platform_token(monkeypatch):
    monkeypatch.setenv("GITLAB_TOKEN", "PLATFORM")
    monkeypatch.setenv("GEOEXTENT_GIT_TOKENS", "gitlab.com=SPECIFIC")
    provider = GitLab()
    assert provider.validate_provider("https://gitlab.com/g/p")
    assert provider._api_headers["PRIVATE-TOKEN"] == "SPECIFIC"


def test_host_tokens_parsing_skips_malformed_entries_without_logging_them(
    monkeypatch, caplog
):
    monkeypatch.setenv(
        "GEOEXTENT_GIT_TOKENS",
        "a.example=t1 b.example=t=2,,LEAKED-TOKEN =t3 c.example=",
    )
    with caplog.at_level(logging.WARNING, logger="geoextent"):
        assert host_tokens() == {"a.example": "t1", "b.example": "t=2"}
    assert "LEAKED-TOKEN" not in caplog.text
    assert "GEOEXTENT_GIT_TOKENS" in caplog.text


def test_no_token_over_plain_http(monkeypatch, caplog):
    monkeypatch.setenv("GEOEXTENT_GIT_TOKENS", "git.geomar.de=SECRET")
    provider = GitLab()
    with caplog.at_level(logging.WARNING, logger="geoextent"):
        assert provider.validate_provider("http://git.geomar.de/g/p")
    assert not _has_token(provider._api_headers)
    assert "unencrypted" in caplog.text
    assert "SECRET" not in caplog.text


# --- Redirects ----------------------------------------------------------------


def _redirect(session, old_url, new_url, headers):
    prepared = requests.Request("GET", old_url, headers=headers).prepare()
    response = requests.Response()
    response.request = prepared
    new = prepared.copy()
    new.url = new_url
    session.rebuild_auth(new, response)
    return new.headers


def test_private_token_dropped_on_redirect_to_other_host():
    headers = _redirect(
        create_session(),
        "https://gitlab.com/api/v4/x",
        "https://other.example/y",
        {"PRIVATE-TOKEN": "SECRET", "Authorization": "token SECRET"},
    )
    assert "PRIVATE-TOKEN" not in headers
    assert "Authorization" not in headers


def test_private_token_kept_on_same_host_redirect():
    headers = _redirect(
        create_session(),
        "https://gitlab.com/api/v4/x",
        "https://gitlab.com/api/v4/y",
        {"PRIVATE-TOKEN": "SECRET"},
    )
    assert headers["PRIVATE-TOKEN"] == "SECRET"
