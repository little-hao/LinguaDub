from linguadub.media import srt_timestamp


def test_srt_timestamp() -> None:
    assert srt_timestamp(3_661_007) == "01:01:01,007"

