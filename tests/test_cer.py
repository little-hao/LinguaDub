from linguadub.cer import character_error_rate, normalize_chinese


def test_normalize_chinese_ignores_punctuation_and_case() -> None:
    assert normalize_chinese("你好，LinguaDub！") == "你好linguadub"


def test_character_error_rate() -> None:
    assert character_error_rate("你好世界", "你好世界。") == 0
    assert character_error_rate("你好世界", "你好") == 0.5
    assert character_error_rate("你好世界", "你号世界") == 0.25


def test_character_error_rate_normalizes_script_but_not_wrong_words() -> None:
    assert character_error_rate("第三句完成后进程退出并释放内存", "第三句完成後進程退出並釋放內存") == 0
    assert character_error_rate("继续生成第二句", "繼續生成第二劇") > 0

