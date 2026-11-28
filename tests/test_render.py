from linguadub.render import wrap_subtitle


def test_wrap_subtitle_keeps_short_text() -> None:
    assert wrap_subtitle("短字幕") == "短字幕"


def test_wrap_subtitle_uses_at_most_two_lines() -> None:
    text = "重要原则只有一个：让字幕、配音和画面准确对齐在同一条时间轴上。"
    wrapped = wrap_subtitle(text, max_chars=18)
    assert wrapped.count("\n") == 1
    assert wrapped.replace("\n", "") == text

