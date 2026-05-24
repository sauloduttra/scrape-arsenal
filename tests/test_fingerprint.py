"""Tests for the three-layer fingerprint coherence validator."""
from __future__ import annotations

from arsenal.fingerprint import (
    FingerprintProfile,
    check_coherence,
    is_coherent,
)


# Realistic Chrome 120 on Windows for the "happy path"
COHERENT_CHROME_WINDOWS = FingerprintProfile(
    user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"),
    tls_impersonation="chrome120",
    sec_ch_ua='"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"',
    sec_ch_ua_platform='"Windows"',
    sec_ch_ua_mobile='"?0"',
    accept_language="en-US,en;q=0.9",
    timezone="America/New_York",
    proxy_country="US",
)


def test_happy_path_no_issues():
    assert is_coherent(COHERENT_CHROME_WINDOWS)
    assert check_coherence(COHERENT_CHROME_WINDOWS) == []


def test_ua_chrome_but_tls_firefox_flagged():
    bad = FingerprintProfile(
        user_agent=COHERENT_CHROME_WINDOWS.user_agent,
        tls_impersonation="firefox118",
    )
    issues = check_coherence(bad)
    assert any("transport-vs-browser" in i for i in issues)


def test_ua_chrome_120_but_tls_chrome_70_flagged_version_skew():
    bad = FingerprintProfile(
        user_agent=COHERENT_CHROME_WINDOWS.user_agent,
        tls_impersonation="chrome70",
    )
    issues = check_coherence(bad)
    assert any("transport-version-skew" in i for i in issues)


def test_sec_ch_ua_mismatch():
    """Sec-CH-UA claims Firefox but UA says Chrome."""
    bad = FingerprintProfile(
        user_agent=COHERENT_CHROME_WINDOWS.user_agent,
        sec_ch_ua='"Firefox";v="120"',
    )
    issues = check_coherence(bad)
    assert any("sec-ch-ua-mismatch" in i for i in issues)


def test_platform_mismatch_macos_ua_with_windows_hint():
    bad = FingerprintProfile(
        user_agent=("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"),
        sec_ch_ua_platform='"Windows"',
    )
    issues = check_coherence(bad)
    assert any("platform-mismatch" in i for i in issues)


def test_mobile_mismatch():
    """Desktop UA but Sec-CH-UA-Mobile says it's mobile."""
    bad = FingerprintProfile(
        user_agent=COHERENT_CHROME_WINDOWS.user_agent,
        sec_ch_ua_mobile='"?1"',
    )
    issues = check_coherence(bad)
    assert any("mobile-mismatch" in i for i in issues)


def test_timezone_vs_proxy_country():
    """Brazilian proxy but New York timezone."""
    bad = FingerprintProfile(
        user_agent=COHERENT_CHROME_WINDOWS.user_agent,
        timezone="America/New_York",
        proxy_country="BR",
    )
    issues = check_coherence(bad)
    assert any("timezone-vs-proxy" in i for i in issues)


def test_timezone_plausible_for_country_passes():
    ok = FingerprintProfile(
        user_agent=COHERENT_CHROME_WINDOWS.user_agent,
        timezone="America/Sao_Paulo",
        proxy_country="BR",
    )
    issues = check_coherence(ok)
    assert not any("timezone" in i for i in issues)


def test_language_region_vs_proxy():
    """pt-BR language but US proxy is at least flagged for review."""
    bad = FingerprintProfile(
        user_agent=COHERENT_CHROME_WINDOWS.user_agent,
        accept_language="pt-BR,pt;q=0.9",
        proxy_country="US",
    )
    issues = check_coherence(bad)
    assert any("language-region-vs-proxy" in i for i in issues)


def test_unknown_country_is_not_falsely_flagged():
    """If we don't have data for a country, we should NOT generate a
    false-positive timezone warning."""
    p = FingerprintProfile(
        user_agent=COHERENT_CHROME_WINDOWS.user_agent,
        timezone="Pacific/Auckland",
        proxy_country="NZ",       # not in our table
    )
    issues = check_coherence(p)
    assert not any("timezone-vs-proxy" in i for i in issues)


def test_edge_browser_with_chrome_tls_is_allowed():
    """Edge ships with Chrome's TLS stack; flag would be a false-positive."""
    p = FingerprintProfile(
        user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0"),
        tls_impersonation="chrome120",
    )
    issues = check_coherence(p)
    assert not any("transport-vs-browser" in i for i in issues)
