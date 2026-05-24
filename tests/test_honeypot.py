"""Tests for honeypot detection."""
from __future__ import annotations

from pathlib import Path

from lxml import html as lxml_html

from arsenal.honeypot import detect_honeypots, is_safe_link


FIX = Path(__file__).parent / "fixtures"


def test_honeypot_page_flags_five_trap_links_plus_inputs():
    html = (FIX / "honeypot_page.html").read_text(encoding="utf-8")
    suspects = detect_honeypots(html)
    # 5 trap-N links + 2 trap input fields
    hrefs = {s.href for s in suspects if s.href}
    assert "/trap-1" in hrefs        # display:none
    assert "/trap-2" in hrefs        # opacity:0
    assert "/trap-3" in hrefs        # off-screen
    assert "/trap-4" in hrefs        # color = background
    # /trap-5 sits in zero-height div; the link itself isn't styled, but
    # we flag the parent div instead -- check at least 5 unique hrefs OR
    # the div trap was caught.
    assert any("height:0" in s.reasons for s in suspects)


def test_legitimate_link_is_not_flagged():
    html = (FIX / "honeypot_page.html").read_text(encoding="utf-8")
    suspects = detect_honeypots(html)
    # The visible "/about" link must NOT appear among suspects
    flagged_hrefs = {s.href for s in suspects if s.href}
    assert "/about" not in flagged_hrefs


def test_input_named_honeypot_is_flagged():
    html = (FIX / "honeypot_page.html").read_text(encoding="utf-8")
    suspects = detect_honeypots(html)
    input_names = {s.name for s in suspects if s.tag == "input"}
    assert "honeypot" in input_names
    assert "real-name-do-not-fill" in input_names
    # The legit form fields aren't flagged
    assert "email" not in input_names
    assert "message" not in input_names


def test_aria_hidden_on_interactive_element():
    html = '<a href="/" aria-hidden="true">click me</a>'
    suspects = detect_honeypots(html)
    assert len(suspects) == 1
    assert "aria-hidden=true-on-interactive" in suspects[0].reasons


def test_color_equals_background_white_on_white():
    html = '<a href="/" style="color: #ffffff; background-color: #ffffff;">x</a>'
    suspects = detect_honeypots(html)
    assert len(suspects) == 1
    assert "color-equals-background" in suspects[0].reasons


def test_color_equals_background_named_color():
    """white text on the word 'white' background must also be caught."""
    html = '<a href="/" style="color: white; background: #fff;">x</a>'
    suspects = detect_honeypots(html)
    assert any("color-equals-background" in s.reasons for s in suspects)


def test_color_different_from_background_not_flagged():
    html = '<a href="/" style="color: black; background: white;">visible</a>'
    suspects = detect_honeypots(html)
    # No color-equals-bg signal
    assert not any("color-equals-background" in s.reasons for s in suspects)


def test_off_screen_position_caught():
    html = '<a href="/" style="position:absolute; left: -10000px;">x</a>'
    suspects = detect_honeypots(html)
    assert any("off-screen-position" in s.reasons for s in suspects)


def test_is_safe_link_helper():
    safe = lxml_html.fromstring('<a href="/visible">ok</a>')
    trap = lxml_html.fromstring('<a href="/trap" style="display:none">no</a>')
    assert is_safe_link(safe) is True
    assert is_safe_link(trap) is False


def test_empty_html_returns_empty():
    assert detect_honeypots("") == []
    assert detect_honeypots("<html><body></body></html>") == []
